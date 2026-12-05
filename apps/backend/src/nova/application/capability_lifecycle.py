"""Explicit fixed-probe verification/admission. No plans, tasks or native access."""
from datetime import datetime,timedelta,timezone
import copy
import sqlite3
import threading
import time
from uuid import uuid4
from nova.application.planning_request import build_request,instruction_request,PROBE_GOAL
from nova.application.tools import ToolRegistry
from nova.application.capability_probe import validation_branches,CAP
from nova.domain.capability_lifecycle import MODEL,PROVIDER,configuration
from nova.domain.planning import manifest
from nova.domain.planner_capability import digest,evidence,authorizes
from nova.domain.tasks import TaskError,identifier
from nova.domain.llm import ProviderError
from nova.infrastructure.budget_store import estimate,usd
from nova.infrastructure.capability_store import CapabilityStore
from nova.infrastructure.evaluation_pacing import RequestPacer
from nova.integrations.gateway_usage import VERSION as USAGE_POLICY

def deny(code='CAPABILITY_STALE'):
    raise TaskError(code,'Uyumluluk işlemi güncel değil veya önkoşullar sağlanmıyor. Yerel durumu yeniden inceleyin; otomatik çağrı yapılmadı.',409)

class CapabilityLifecycle:
    def __init__(self,chat,*,store=None,clock=None,monotonic=time.monotonic,profile='ordinary'):
        self.profile=profile
        if profile not in ('ordinary','instruction'):raise ValueError('profile')
        self.chat=chat;self._store=store;self.clock=clock or (lambda:datetime.now(timezone.utc));self.mono=monotonic
        self.registry=ToolRegistry(object());self.session=str(uuid4());self.tickets={};self.thread=None;self.closed=False
        self.initialized=False;self.anchor=None;self.pacer=getattr(chat,'capability_pacer',None) or RequestPacer(monotonic=monotonic);chat.capability_pacer=self.pacer

    def storage(self):
        if self._store is None:
            try:self._store=CapabilityStore(self.chat.store.path.with_name(('planner-instruction-capabilities.sqlite3' if self.profile=='instruction' else 'planner-capabilities.sqlite3')))
            except sqlite3.Error:deny('CAPABILITY_STORE_INVALID')
        return self._store

    def timestamp(self):
        now=self.clock()
        if now.tzinfo is None or now.utcoffset()!=timedelta(0):deny('CAPABILITY_CLOCK_INVALID')
        tick=self.mono()
        if self.anchor:
            wall,mono=self.anchor;drift=(now-wall).total_seconds()-(tick-mono)
            if drift < -5 or drift > 300:deny('CAPABILITY_CLOCK_INVALID')
        self.anchor=(now,tick)
        return now

    def metadata(self,db,now):
        store=self.storage();meta=store.get(db,'index')
        if meta is None:meta=dict(latest=None,last_seen=now.timestamp(),cooldown_until=0,pacing_blocked=False)
        if set(meta)!={'latest','last_seen','cooldown_until','pacing_blocked'} or type(meta['last_seen']) not in (int,float) or type(meta['cooldown_until']) not in (int,float) or type(meta['pacing_blocked']) is not bool or now.timestamp()<meta['last_seen']:deny('CAPABILITY_CLOCK_INVALID')
        if not self.initialized:
            if meta['latest']:
                op=store.get(db,meta['latest'])
                if op is None:deny('CAPABILITY_STORE_INVALID')
                if op['phase'] in ('prepared','running','passed'):
                    op.update(phase='unknown' if op['phase']=='running' else 'failed',failure_code='CAPABILITY_SESSION_EXPIRED')
                    store.put(db,meta['latest'],op)
                    meta['cooldown_until']=max(meta['cooldown_until'],now.timestamp()+20)
            self.initialized=True
        meta['last_seen']=now.timestamp();store.put(db,'index',meta)
        return meta

    def current(self,budget=True):
        cfg=self.chat.store.settings()
        if not cfg['enabled']:deny('PROVIDER_DISABLED')
        if self.chat.provider is None:deny('CREDENTIAL_UNAVAILABLE')
        if not callable(getattr(self.chat.provider,'diagnostic',None)):deny('CAPABILITY_DIAGNOSTICS_UNAVAILABLE')
        if cfg['model']!=MODEL:deny('CAPABILITY_MODEL_UNSUPPORTED')
        profile=self.chat.catalog.get(cfg['model'])
        if profile.provider_id!=PROVIDER:deny('CAPABILITY_PROVIDER_MISMATCH')
        if manifest(PROBE_GOAL) is None:deny('CAPABILITY_GOAL_INELIGIBLE')
        request=(instruction_request if self.profile=='instruction' else build_request)(profile,PROBE_GOAL,self.registry)
        upper=estimate(request)
        if upper>int(CAP*1_000_000_000):deny('BUDGET_EXHAUSTED')
        if budget:self.chat.store.preflight('capability-preflight',request)
        return request,configuration(request,cfg,self.registry,USAGE_POLICY),upper

    def pacing_preflight(self):
        now=self.timestamp();store=getattr(self.chat,'capabilities',self).storage()
        with store.transaction() as db:
            pacing=store.get(db,'shared_pacing')
            if pacing and (set(pacing)!={'until','blocked'} or type(pacing['until']) not in (int,float) or type(pacing['blocked']) is not bool):deny('CAPABILITY_STORE_INVALID')
            if pacing and (pacing['blocked'] or now.timestamp()<pacing['until']):deny('PROVIDER_RATE_LIMIT')
        if self.pacer.next_submission is not None and self.mono()<self.pacer.next_submission:deny('PROVIDER_RATE_LIMIT')

    def record_pacing(self,observations):
        now=self.timestamp();hint=observations.get('retry_after_seconds') or 0
        blocked=observations.get('retry_after_status','absent') not in ('absent','valid')
        if type(hint) not in (int,float) or not 0<=hint<=86400:blocked=True;hint=86400
        self.pacer.completed(hint)
        store=getattr(self.chat,'capabilities',self).storage()
        with store.transaction() as db:
            old=store.get(db,'shared_pacing') or dict(until=0,blocked=False)
            store.put(db,'shared_pacing',dict(until=max(old['until'],now.timestamp()+max(20,hint)),blocked=old['blocked'] or blocked))

    def _admitted(self,db,bound,now,request):
        store=self.storage();record=store.get(db,'admission')
        if record is None:return 'unverified',None
        if set(record)!={'operation_id','binding_sha256','accepted_at','evidence_sha256','invalidated'} or type(record['invalidated']) is not bool:deny('CAPABILITY_STORE_INVALID')
        op=store.get(db,record['operation_id'])
        if op is None or op['phase']!='accepted' or not op['accounting_valid'] or not op['schema_valid'] or not op['grounding_valid'] or op['reservation_state']!='recorded' or digest(op['evidence'])!=record['evidence_sha256']:deny('CAPABILITY_STORE_INVALID')
        if record['invalidated']:return 'binding_mismatch',op
        if record['binding_sha256']!=digest(bound) or op['binding_sha256']!=digest(bound):
            record['invalidated']=True;store.put(db,'admission',record)
            return 'binding_mismatch',op
        start=datetime.fromisoformat(op['verified_at']);end=datetime.fromisoformat(op['expires_at'])
        if not start<=now<end:return ('expired' if now>=end else 'verification_failed'),op
        if end>start+timedelta(hours=24) or end>self.chat.catalog.valid_until:deny('CAPABILITY_STORE_INVALID')
        reviewed=copy.deepcopy(op['evidence']);reviewed['approved_for_live']=True
        if not authorizes(reviewed,request,now):deny('CAPABILITY_STORE_INVALID')
        return 'valid',op

    def binding_status(self):
        request,bound,_=self.current(budget=False)
        return digest(bound) if self.authorized(request) else None

    def authorized(self,request):
        try:
            with self.chat.lock:
                now=self.timestamp();cfg=self.chat.store.settings()
                from nova.domain.planner_capability import binding
                expected=(instruction_request if self.profile=='instruction' else build_request)(self.chat.catalog.get(cfg['model']),PROBE_GOAL,self.registry)
                if binding(request)!=binding(expected):return False
                bound=configuration(request,cfg,self.registry,USAGE_POLICY)
                with self.storage().transaction() as db:
                    self.metadata(db,now);status,_=self._admitted(db,bound,now,request)
                    return status=='valid'
        except Exception:return False

    def state(self,*,authorization_id=None):
        with self.chat.lock:
            view=dict(status='unverified',model_id=self.chat.store.settings()['model'],requested_provider=PROVIDER,
                actual_provider=None,binding_sha256=None,evidence_binding_sha256=None,verified_at=None,expires_at=None,failure_code=None,
                phase='idle',operation_id=None,authorization_id=authorization_id,probe_goal=PROBE_GOAL,estimated_usd=None,recorded_usd=None,
                reservation_state='not_reserved',schema_valid=None,grounding_valid=None,accounting_valid=None,http_status=None,finish_status=None,
                input_tokens=None,output_tokens=None,latency_ms=None,cooldown_seconds=0,inference_count=0)
            if self.profile=='instruction':
                from nova.domain.instruction_skills import FIXTURE
                view['probe_instructions']=FIXTURE
            try:
                now=self.timestamp()
                with self.storage().transaction() as db:
                    meta=self.metadata(db,now)
                    op=self.storage().get(db,meta['latest']) if meta['latest'] else None
                    if op:
                        for key in ('phase','operation_id','failure_code','recorded_usd','reservation_state','schema_valid','grounding_valid','accounting_valid','http_status','finish_status','input_tokens','output_tokens','latency_ms','inference_count'):
                            view[key]=op[key]
                        view.update(verified_at=op['verified_at'],expires_at=op['expires_at'],actual_provider=op['actual_provider'],evidence_binding_sha256=op['binding_sha256'])
                    view['cooldown_seconds']=max(0,min(86400,int(meta['cooldown_until']-now.timestamp()+.999)))
                request,bound,upper=self.current(budget=False);view.update(binding_sha256=digest(bound),estimated_usd=usd(upper))
                with self.storage().transaction() as db:
                    status,accepted=self._admitted(db,bound,now,request)
                    view['status']=status
                    if accepted and status=='valid':view.update(verified_at=accepted['verified_at'],expires_at=accepted['expires_at'],actual_provider=accepted['actual_provider'],evidence_binding_sha256=accepted['binding_sha256'])
                if op and op['phase'] in ('failed','unknown') and status=='unverified':view['status']='verification_failed'
                if op and op['binding_sha256']!=digest(bound) and status!='valid':view['status']='binding_mismatch'
                if meta['pacing_blocked']:view.update(status='verification_failed',failure_code='PROVIDER_RATE_LIMIT')
                self.chat.store.preflight('capability-preflight',request)
            except (TaskError,ProviderError) as e:
                view.update(status={'PROVIDER_DISABLED':'provider_disabled','CREDENTIAL_UNAVAILABLE':'credential_unavailable','PRICING_INVALID':'pricing_unavailable','BUDGET_EXHAUSTED':'budget_unavailable','BUDGET_INVALID':'budget_unavailable'}.get(e.code,'verification_failed'),failure_code=e.code)
            except Exception:view.update(status='verification_failed',failure_code='CAPABILITY_STORE_INVALID')
            return view

    def prepare(self):
        with self.chat.lock:
            if self.chat.active or self.closed:deny('CHAT_BUSY')
            self.pacing_preflight()
            now=self.timestamp();request,bound,upper=self.current();store=self.storage()
            with store.transaction() as db:
                meta=self.metadata(db,now)
                if meta['pacing_blocked'] or meta['cooldown_until']>now.timestamp() or self.pacer.next_submission is not None and self.mono()<self.pacer.next_submission:deny('PROVIDER_RATE_LIMIT')
                if meta['latest'] and store.get(db,meta['latest'])['phase']=='running':deny('CHAT_BUSY')
                oid=str(uuid4());ticket=str(uuid4())
                op=dict(operation_id=oid,phase='prepared',binding_sha256=digest(bound),binding=bound,session=self.session,generation=self.chat.generation,
                    failure_code=None,recorded_usd=None,reservation_state='not_reserved',schema_valid=None,grounding_valid=None,accounting_valid=None,
                    http_status=None,finish_status=None,input_tokens=None,output_tokens=None,latency_ms=None,inference_count=0,
                    verified_at=None,expires_at=None,actual_provider=None,evidence=None,estimated_usd=usd(upper))
                store.put(db,oid,op);meta['latest']=oid;store.put(db,'index',meta)
            self.tickets={ticket:(oid,digest(bound),self.mono()+120,self.chat.generation)}
            return self.state(authorization_id=ticket)

    def start(self,operation_id,authorization_id):
        identifier(operation_id);identifier(authorization_id)
        with self.chat.lock:
            if self.chat.active or self.closed:deny('CHAT_BUSY')
            self.pacing_preflight()
            now=self.timestamp();request,bound,upper=self.current()
            ticket=self.tickets.get(authorization_id)
            if not ticket or ticket[:2]!=(operation_id,digest(bound)) or self.mono()>=ticket[2] or ticket[3]!=self.chat.generation:deny()
            provider=self.chat.provider.diagnostic(lambda value:self.observe(operation_id,value))
            store=self.storage()
            with store.transaction() as db:
                meta=self.metadata(db,now);op=store.get(db,operation_id)
                if meta['latest']!=operation_id or meta['pacing_blocked'] or meta['cooldown_until']>now.timestamp() or self.pacer.next_submission is not None and self.mono()<self.pacer.next_submission or op is None or op['phase']!='prepared' or op['session']!=self.session or op['binding_sha256']!=digest(bound):deny()
                # Reservation remains uncertain on a crash between these two ledgers.
                self.chat.store.reserve(operation_id,operation_id,request)
                op.update(phase='running',reservation_state='uncertain',inference_count=0)
                store.put(db,operation_id,op)
            del self.tickets[authorization_id];self.chat.active='capability:'+operation_id
            self.latest={};self.thread=threading.Thread(target=self.run,args=(operation_id,request,provider),daemon=True,name='nova-capability')
            try:self.thread.start()
            except BaseException:
                with store.transaction() as db:
                    op=store.get(db,operation_id);op.update(phase='unknown',failure_code='CAPABILITY_START_FAILED');store.put(db,operation_id,op)
                self.chat.active=None;raise
            return self.state()

    def observe(self,oid,value):self.latest=copy.deepcopy(value)

    def run(self,oid,request,provider):
        try:self._run(oid,request,provider)
        except Exception:
            # No provider-controlled exception/body reaches logs or IPC. Never retry.
            try:
                with self.storage().transaction() as db:
                    op=self.storage().get(db,oid)
                    op.update(phase='unknown',failure_code='CAPABILITY_INTERNAL_ERROR');self.storage().put(db,oid,op)
            except Exception:pass # Corrupt storage remains fail-closed on every read.
        finally:
            with self.chat.lock:
                if self.chat.active=='capability:'+oid:self.chat.active=None

    def _run(self,oid,request,provider):
        start=self.mono();response=None;error=None
        with self.chat.lock,self.storage().transaction() as db:
            op=self.storage().get(db,oid)
            if self.closed:deny('CAPABILITY_SESSION_EXPIRED')
            op['inference_count']=1;self.storage().put(db,oid,op)
        try:response=provider.complete(request)
        except Exception as e:error=e.code if isinstance(e,ProviderError) else 'PROVIDER_UNAVAILABLE'
        observations=response.observations if response and response.observations else self.latest
        self.record_pacing(observations)
        diagnostics,pair,candidate_ok,transport=validation_branches(request,response,observations)
        if observations.get('retry_after_status','absent') not in ('absent','valid'):
            transport=False;error='CAPABILITY_PACING_INVALID'
        with self.chat.lock:
            actual=None;accounting=False
            if pair is not None:
                try:actual=self.chat.store.reconcile(oid,pair);accounting=actual is not None
                except ProviderError:error='CAPABILITY_ACCOUNTING_INVALID'
            try:
                now=self.timestamp();store=self.storage()
                with store.transaction() as db:
                    meta=self.metadata(db,now);op=store.get(db,oid)
                    passed=accounting and candidate_ok and transport and not self.closed and now<self.chat.catalog.valid_until
                    if now>=self.chat.catalog.valid_until:error='PRICING_INVALID'
                    if self.closed:error='CAPABILITY_SESSION_EXPIRED'
                    op.update(phase='passed' if passed else 'failed' if accounting else 'unknown',failure_code=None if passed else error or ('CAPABILITY_ACCOUNTING_INVALID' if not accounting else 'CAPABILITY_TRANSPORT_INVALID' if not transport else 'CAPABILITY_CANDIDATE_INVALID'),
                        schema_valid=diagnostics['strict_candidate_valid'],grounding_valid=diagnostics['semantic_grounding_valid'],accounting_valid=accounting,
                        reservation_state='recorded' if accounting else 'uncertain',recorded_usd=usd(actual) if accounting else None,
                        http_status=observations.get('http_status'),finish_status=observations.get('finish_status'),actual_provider=observations.get('provider_identity'),
                        input_tokens=pair.input_tokens if pair else None,output_tokens=pair.output_tokens if pair else None,latency_ms=round((self.mono()-start)*1000,4))
                    op['usage_diagnostics']=observations.get('usage_diagnostics',[])
                    op['accounting_metadata']=observations.get('accounting_metadata',{})
                    op['generation_id']=observations.get('generation_id')
                    if passed:
                        end=min(now+timedelta(hours=24),self.chat.catalog.valid_until)
                        op.update(verified_at=now.isoformat(),expires_at=end.isoformat())
                        report=dict(operation_id=oid,candidate_diagnostics=diagnostics,accounting=dict(input_tokens=pair.input_tokens,output_tokens=pair.output_tokens,recorded_usd=usd(actual)),http_status=observations.get('http_status'),finish_status=observations.get('finish_status'))
                        op['evidence']=evidence(request,observations,report,now,end)
                    store.put(db,oid,op)
                    if observations.get('retry_after_status') in ('invalid','exceeds_wait_bound'):meta['pacing_blocked']=True
                    hint=observations.get('retry_after_seconds') or 0
                    self.pacer.completed(hint)
                    meta['cooldown_until']=now.timestamp()+max(20,hint);store.put(db,'index',meta)
            finally:
                if self.chat.active=='capability:'+oid:self.chat.active=None

    def accept(self,operation_id):
        identifier(operation_id)
        with self.chat.lock:
            now=self.timestamp();request,bound,upper=self.current(budget=False);store=self.storage()
            with store.transaction() as db:
                meta=self.metadata(db,now);op=store.get(db,operation_id)
                if op is None or meta['latest']!=operation_id or op['phase']!='passed' or op['session']!=self.session or op['generation']!=self.chat.generation or op['binding_sha256']!=digest(bound) or not op['schema_valid'] or not op['grounding_valid'] or not op['accounting_valid'] or not datetime.fromisoformat(op['verified_at'])<=now<datetime.fromisoformat(op['expires_at']):deny()
                store.put(db,'admission',dict(operation_id=operation_id,binding_sha256=digest(bound),accepted_at=now.isoformat(),evidence_sha256=digest(op['evidence']),invalidated=False))
                op['phase']='accepted';store.put(db,operation_id,op)
            return self.state()

    def configuration_changed(self):
        """Trusted settings change leaves an irreversible admission tombstone."""
        if self._store is None and not self.chat.store.path.with_name(('planner-instruction-capabilities.sqlite3' if self.profile=='instruction' else 'planner-capabilities.sqlite3')).exists():return
        with self.storage().transaction() as db:
            record=self.storage().get(db,'admission')
            if record:
                record['invalidated']=True;self.storage().put(db,'admission',record)
        self.tickets.clear()

    def close(self):
        with self.chat.lock:self.closed=True;self.tickets.clear()
        if self.thread and self.thread.is_alive():self.thread.join(11)
        if self.thread and self.thread.is_alive():deny('CAPABILITY_CLEANUP_PENDING')
        if self._store:self._store.close();self._store=None
