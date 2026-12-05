"""USD nano-unit ledger. BEGIN IMMEDIATE farklı connection/process yarışlarını da sıralar."""
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING, Context, localcontext
from pathlib import Path
import sqlite3
import threading

from nova.domain.llm import LlmRequest, ProviderError, TokenUsage

SCALE = Decimal(1_000_000_000)


def units(value: Decimal) -> int:
    if type(value) is not Decimal or not value.is_finite() or not 0 <= value <= 100:
        raise ProviderError('BUDGET_INVALID')
    with localcontext(Context(prec=40)):
        return int((value * SCALE).to_integral_value(rounding=ROUND_CEILING))


def usd(value: int) -> str:
    with localcontext(Context(prec=40)):
        return format(Decimal(value) / SCALE, '.9f')


def cost(profile, input_tokens, output_tokens):
    profile.validate()
    with localcontext(Context(prec=40)):
        return units((input_tokens * profile.input_usd_per_million + output_tokens * profile.output_usd_per_million) / Decimal(1_000_000))


def estimate(request: LlmRequest):
    request.validate()
    return cost(request.model, request.input_upper_tokens(), request.max_output_tokens)


class BudgetStore:
    def __init__(self, path: Path, clock=None):
        self.path=path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, timeout=5, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        with self.transaction() as db:
            version=db.execute('PRAGMA user_version').fetchone()[0]
            if version > 1: raise ProviderError('BUDGET_INVALID')
            db.execute('CREATE TABLE IF NOT EXISTS cloud_settings (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, model TEXT NOT NULL, monthly INTEGER NOT NULL, per_task INTEGER NOT NULL)')
            db.execute("INSERT OR IGNORE INTO cloud_settings VALUES (1,0,'',0,0)")
            db.execute('CREATE TABLE IF NOT EXISTS reservations (request_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, month TEXT NOT NULL, model TEXT NOT NULL, price_version TEXT NOT NULL, input_rate TEXT NOT NULL, output_rate TEXT NOT NULL, upper_cost INTEGER NOT NULL, input_upper INTEGER NOT NULL, output_upper INTEGER NOT NULL, state TEXT NOT NULL, actual INTEGER, input_tokens INTEGER, output_tokens INTEGER)')
            db.execute('CREATE TABLE IF NOT EXISTS budget_flags (name TEXT PRIMARY KEY)')
            db.execute('CREATE TABLE IF NOT EXISTS lifetime_limit (id INTEGER PRIMARY KEY CHECK(id=1), amount INTEGER NOT NULL)')
            db.execute('PRAGMA user_version=1')

    @contextmanager
    def transaction(self):
        with self.lock:
            self.db.execute('BEGIN IMMEDIATE')
            try:
                yield self.db
                self.db.execute('COMMIT')
            except BaseException:
                self.db.execute('ROLLBACK')
                raise

    def month(self):
        return self.clock().astimezone(timezone.utc).strftime('%Y-%m')

    def configure(self, enabled, model, monthly, per_task):
        monthly, per_task = units(monthly), units(per_task)
        if enabled and (not model or monthly <= 0 or per_task <= 0):
            raise ProviderError('BUDGET_INVALID')
        with self.transaction() as db:
            db.execute('UPDATE cloud_settings SET enabled=?,model=?,monthly=?,per_task=? WHERE id=1', (int(enabled), model, monthly, per_task))

    def settings(self):
        with self.lock:
            return dict(self.db.execute('SELECT * FROM cloud_settings WHERE id=1').fetchone())

    def _committed(self, db, month, task_id=None):
        # Eski aylardan belirsiz rezervasyonlar yeni ayda da tutulur; reset onları silmez.
        rows=(db.execute('SELECT * FROM reservations WHERE task_id=?',(task_id,)).fetchall() if task_id is not None
            else db.execute('SELECT * FROM reservations WHERE month=? OR state != ?', (month,'recorded')).fetchall())
        return sum((r['actual'] if r['state']=='recorded' else max(r['upper_cost'],r['actual'] or 0)) for r in rows if task_id is None or r['task_id']==task_id)

    def reserve(self, request_id, task_id, request: LlmRequest):
        upper=estimate(request)
        with self.transaction() as db:
            if db.execute('SELECT 1 FROM reservations WHERE request_id=?',(request_id,)).fetchone():
                raise ProviderError('REQUEST_REPLAY')
            self._preflight(db,task_id,request,upper)
            month=self.month()
            db.execute('INSERT INTO reservations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (request_id,task_id,month,
                request.model.model_id,request.model.price_version,str(request.model.input_usd_per_million),str(request.model.output_usd_per_million),
                upper,request.input_upper_tokens(),request.max_output_tokens,'uncertain',None,None,None))
        return upper

    def preflight(self,task_id,request):
        """Read-only admission using the exact reserve rules; not a reservation."""
        upper=estimate(request)
        with self.transaction() as db:self._preflight(db,task_id,request,upper)
        return upper

    def _preflight(self,db,task_id,request,upper):
            cfg=db.execute('SELECT * FROM cloud_settings WHERE id=1').fetchone()
            if not cfg['enabled']: raise ProviderError('PROVIDER_DISABLED')
            if cfg['model']!=request.model.model_id or not cfg['monthly'] or not cfg['per_task']:
                raise ProviderError('BUDGET_INVALID')
            month=self.month()
            lifetime=db.execute('SELECT amount FROM lifetime_limit WHERE id=1').fetchone()
            lifetime_total=db.execute("SELECT COALESCE(SUM(CASE WHEN state='recorded' THEN actual ELSE MAX(upper_cost,COALESCE(actual,0)) END),0) FROM reservations").fetchone()[0] if lifetime else 0
            if (db.execute('SELECT 1 FROM budget_flags').fetchone() or
                (lifetime and lifetime_total+upper > lifetime['amount']) or
                self._committed(db,month)+upper > cfg['monthly'] or self._committed(db,month,task_id)+upper > cfg['per_task']):
                raise ProviderError('BUDGET_EXHAUSTED')

    def cap_lifetime(self, amount):
        """Ayrı canlı test ledger'ında ay devri dahi toplam cap'i sıfırlamaz."""
        amount=units(amount)
        with self.transaction() as db:
            existing=db.execute('SELECT amount FROM lifetime_limit WHERE id=1').fetchone()
            if existing: amount=min(amount,existing['amount'])
            db.execute('INSERT OR REPLACE INTO lifetime_limit VALUES (1,?)',(amount,))

    def reconcile(self, request_id, usage: TokenUsage | None):
        if usage is None: return None
        usage.validate()
        with self.transaction() as db:
            row=db.execute('SELECT * FROM reservations WHERE request_id=?',(request_id,)).fetchone()
            if row is None: raise ProviderError('REQUEST_REPLAY')
            with localcontext(Context(prec=40)):
                actual=units((usage.input_tokens*Decimal(row['input_rate'])+usage.output_tokens*Decimal(row['output_rate']))/Decimal(1_000_000))
            if row['state']=='recorded':
                if (row['input_tokens'],row['output_tokens']) != (usage.input_tokens,usage.output_tokens):
                    raise ProviderError('PROVIDER_RESPONSE')
                return actual
            breach=(usage.input_tokens>row['input_upper'] or usage.output_tokens>row['output_upper'] or actual>row['upper_cost'])
            db.execute('UPDATE reservations SET state=?,actual=?,input_tokens=?,output_tokens=? WHERE request_id=?',
                ('uncertain' if breach else 'recorded',actual,usage.input_tokens,usage.output_tokens,request_id))
            if breach: db.execute("INSERT OR IGNORE INTO budget_flags VALUES ('usage_bound_breach')")
        if breach: raise ProviderError('PROVIDER_RESPONSE')
        return actual

    def summary(self):
        with self.transaction() as db:
            cfg=db.execute('SELECT * FROM cloud_settings WHERE id=1').fetchone()
            month=self.month()
            spent=db.execute("SELECT COALESCE(SUM(actual),0) FROM reservations WHERE month=? AND state='recorded'",(month,)).fetchone()[0]
            committed=self._committed(db,month)
            last=db.execute('SELECT upper_cost,actual,input_tokens,output_tokens FROM reservations ORDER BY rowid DESC LIMIT 1').fetchone()
            return dict(month=month,monthly_usd=usd(cfg['monthly']),per_task_usd=usd(cfg['per_task']),
                recorded_usd=usd(spent),reserved_usd=usd(committed-spent),remaining_usd=usd(max(0,cfg['monthly']-committed)),
                last_estimate_usd=usd(last['upper_cost']) if last else None,last_actual_usd=usd(last['actual']) if last and last['actual'] is not None else None,
                last_input_tokens=last['input_tokens'] if last else None,last_output_tokens=last['output_tokens'] if last else None,
                requests=db.execute('SELECT COUNT(*) FROM reservations').fetchone()[0],
                blocked=bool(db.execute('SELECT 1 FROM budget_flags').fetchone()))

    def close(self):
        with self.lock: self.db.close()
