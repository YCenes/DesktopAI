"""Fixed-location, revisioned app policy. Does not read/import legacy JSON."""
from contextlib import contextmanager, ExitStack
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import math
from uuid import uuid4

from nova.domain.tasks import TaskError
from nova.infrastructure.windows_native import WindowsNative, FileInformation


def store_error():
    return TaskError('APP_STORE_UNAVAILABLE', 'Uygulama izin deposu güvenle okunamadı. İzinler kapalı; dosyayı silerek veya eski ayara dönerek izin açılmaz.', 409)


def readonly_extended_allow_ace(kind, size, mask):
    return kind in (5,9,11) and size>=8 and not mask & 0x500d0156


def check_acl(handle, *, protected_install=False, metrics_data=False):
    """Reject writable access by principals other than this user/SYSTEM/Admins."""
    advapi = c.WinDLL('advapi32.dll', use_last_error=True, winmode=0x800)
    kernel = c.WinDLL('kernel32.dll', use_last_error=True, winmode=0x800)
    advapi.GetSecurityInfo.argtypes = [w.HANDLE, w.DWORD, w.DWORD, c.POINTER(c.c_void_p), c.c_void_p, c.POINTER(c.c_void_p), c.c_void_p, c.POINTER(c.c_void_p)]
    advapi.GetSecurityInfo.restype = w.DWORD
    advapi.ConvertSidToStringSidW.argtypes = [c.c_void_p, c.POINTER(w.LPWSTR)]
    advapi.ConvertSidToStringSidW.restype = w.BOOL
    advapi.GetAce.argtypes = [c.c_void_p, w.DWORD, c.POINTER(c.c_void_p)]
    advapi.GetAce.restype = w.BOOL
    advapi.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)]
    advapi.GetTokenInformation.argtypes = [w.HANDLE, w.DWORD, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)]
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.LocalFree.argtypes = [c.c_void_p]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    def sid_text(sid):
        output = w.LPWSTR()
        if not advapi.ConvertSidToStringSidW(sid, c.byref(output)):
            raise store_error()
        try: return output.value
        finally: kernel.LocalFree(c.cast(output, c.c_void_p))
    token = w.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, c.byref(token)):
        raise store_error()
    try:
        needed = w.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, c.byref(needed))
        if not 0 < needed.value < 65536: raise store_error()
        buffer = c.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(token, 1, buffer, needed, c.byref(needed)): raise store_error()
        user = sid_text(c.cast(buffer, c.POINTER(c.c_void_p))[0])
    finally: kernel.CloseHandle(token)
    owner = c.c_void_p(); dacl = c.c_void_p(); descriptor = c.c_void_p()
    if advapi.GetSecurityInfo(handle, 1, 5, c.byref(owner), None, c.byref(dacl), None, c.byref(descriptor)) != 0:
        raise store_error()
    try:
        allowed = {'S-1-5-18', 'S-1-5-32-544'}
        if protected_install:
            allowed.add('S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464')
        else:allowed.add(user)
        if not owner or sid_text(owner) not in allowed or not dacl: raise store_error()
        allowed.add('S-1-3-4')  # OWNER RIGHTS, only after the owner itself was verified.
        # ACL header: revision, sbz, size, ace-count, sbz2.
        count = c.cast(dacl, c.POINTER(c.c_ushort))[2]
        if count > 128: raise store_error()
        for index in range(count):
            ace = c.c_void_p()
            if not advapi.GetAce(dacl, index, c.byref(ace)): raise store_error()
            header = c.cast(ace, c.POINTER(c.c_ubyte))
            kind, flags = header[0], header[1]
            if flags & 8 and not metrics_data: continue  # metrics role also constrains inherited child grants
            if kind == 1: continue  # deny ACE cannot grant writes
            if protected_install and kind in (5,9,11):
                # Object/callback allow ACEs all have ACCESS_MASK at byte 4.
                # A condition cannot add rights absent from this mask. We do not
                # evaluate conditions or accept any such ACE granting writes.
                size=c.cast(ace,c.POINTER(c.c_ushort))[1]
                if size<8 or not readonly_extended_allow_ace(kind,size,c.cast(ace.value+4,c.POINTER(w.DWORD))[0]):
                    raise store_error()
                continue
            if kind != 0: raise store_error()  # unfamiliar/object/callback ACL: fail closed
            mask = c.cast(ace.value + 4, c.POINTER(w.DWORD))[0]
            principal=sid_text(c.c_void_p(ace.value + 8))
            if metrics_data and protected_install and principal=='S-1-5-11':
                if mask & ~0x1200c9 or flags & ~0x13:raise store_error()
                continue
            if metrics_data and principal=='S-1-3-0' and flags==0x1b and mask==0x10000000:
                # Reviewed Windows inherited CREATOR OWNER template, inherit-only.
                # No effective rights on this directory; ordinary create remains denied.
                # Existing data-file effective ACL/owner is checked independently.
                continue
            if mask & 0x500d0156 and principal not in allowed:
                raise store_error()
    finally: kernel.LocalFree(descriptor)


@contextmanager
def windows_store_guard(path: Path, create: bool):
    if os.name != 'nt': raise store_error()
    native = WindowsNative()
    kernel = native.kernel
    with native.guarded(path.parent) as directory:
        check_acl(directory.handle)
        with ExitStack() as handles:
            for leaf in (path, Path(str(path) + '-journal')):
                handle = kernel.CreateFileW(str(leaf), 0xc0020000, 3, None, 4 if create or leaf != path else 3, 0x02300000, None)
                if handle == c.c_void_p(-1).value: raise store_error()
                handles.callback(kernel.CloseHandle, handle)
                info = FileInformation(); final = c.create_unicode_buffer(32768)
                if not kernel.GetFileInformationByHandle(handle, c.byref(info)) or info.attributes & (0x400 | 0x1000 | 0x40000) or info.links != 1:
                    raise store_error()
                if not kernel.GetFinalPathNameByHandleW(handle, final, len(final), 0): raise store_error()
                if os.path.normcase(final.value.removeprefix('\\\\?\\')) != os.path.normcase(str(leaf)): raise store_error()
                check_acl(handle)
            if Path(str(path) + '-wal').exists() or Path(str(path) + '-shm').exists(): raise store_error()
            yield


class AppPermissionStore:
    def __init__(self, directory: Path, guard=windows_store_guard):
        self.path = directory / 'application-permissions.sqlite3'
        self.guard = guard
        self.lock = threading.RLock()
        self.seen = False
        self.broken = False
        self._seen_state = None

    @contextmanager
    def database(self, create=False):
        if self.broken: raise store_error()
        exists = self.path.exists()
        if exists and self.path.stat().st_size > 1024*1024:
            self.broken=True
            raise store_error()
        if not exists and self.seen:
            self.broken = True
            raise store_error()
        if not exists and not create:
            if self.seen: self.broken = True; raise store_error()
            yield None
            return
        try:
            with self.guard(self.path, create):
                db = sqlite3.connect(self.path, timeout=1, isolation_level=None)
                try:
                    db.execute('PRAGMA trusted_schema=OFF')
                    db.execute('PRAGMA journal_mode=TRUNCATE')
                    db.execute('PRAGMA synchronous=FULL')
                    db.execute('BEGIN IMMEDIATE')
                    version = db.execute('PRAGMA user_version').fetchone()[0]
                    if not exists and create:
                        db.execute('CREATE TABLE policy (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, generation TEXT NOT NULL, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), pin TEXT, evidence TEXT, decided_at REAL NOT NULL)')
                        db.execute('INSERT INTO policy VALUES (1,0,?,0,NULL,NULL,0.0)', (str(uuid4()),))
                        db.execute('PRAGMA user_version=1')
                        version = 1
                    if version == 1:
                        objects = db.execute("SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
                        if objects != [('table', 'policy')] or db.execute('SELECT COUNT(*) FROM policy').fetchone()[0] != 1:
                            raise store_error()
                        if [r[1] for r in db.execute('PRAGMA table_info(policy)')] != ['id','revision','generation','enabled','pin','evidence','decided_at']:
                            raise store_error()
                        old = self.legacy_snapshot(db)
                        db.execute('ALTER TABLE policy RENAME TO legacy_policy')
                        db.execute('CREATE TABLE policy (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, generation TEXT NOT NULL)')
                        db.execute('INSERT INTO policy VALUES (1,?,?)', (old['revision'], str(uuid4())))
                        db.execute('CREATE TABLE applications (app_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), pin TEXT, evidence TEXT, decided_at REAL NOT NULL)')
                        db.execute('INSERT INTO applications VALUES (?,?,?,?,?)', ('windows.notepad', int(old['enabled']), old['pin'], json.dumps(old['evidence']) if old['evidence'] else None, old['decided_at']))
                        db.execute("INSERT INTO applications VALUES ('windows.explorer',0,NULL,NULL,0.0)")
                        db.execute('DROP TABLE legacy_policy')
                        db.execute('PRAGMA user_version=2')
                    elif version != 2:
                        raise store_error()
                    objects = db.execute("SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
                    if sorted(objects) != [('table', 'applications'), ('table', 'policy')] or db.execute('SELECT COUNT(*) FROM policy').fetchone()[0] != 1:
                        raise store_error()
                    if [r[1] for r in db.execute('PRAGMA table_info(policy)')] != ['id','revision','generation'] or [r[1] for r in db.execute('PRAGMA table_info(applications)')] != ['app_id','enabled','pin','evidence','decided_at']:
                        raise store_error()
                    self.snapshot(db)
                    yield db
                    db.execute('COMMIT')
                    self.seen = True
                except BaseException:
                    if db.in_transaction: db.execute('ROLLBACK')
                    raise
                finally: db.close()
        except (OSError, sqlite3.Error, ValueError, TypeError):
            self.broken = True
            raise store_error() from None

    @staticmethod
    def legacy_snapshot(db):
        if db is None: return {'revision': 0, 'generation': 'missing', 'enabled': False, 'pin': None, 'evidence': None, 'decided_at': None}
        row = db.execute('SELECT id,revision,generation,enabled,pin,evidence,decided_at FROM policy').fetchone()
        return AppPermissionStore.validate_row(row)

    @staticmethod
    def validate_row(row):
        if not row or row[0] != 1 or type(row[1]) is not int or not 0 <= row[1] <= 2**53-2:
            raise store_error()
        from uuid import UUID
        if not isinstance(row[2],str) or len(row[2])!=36 or str(UUID(row[2])) != row[2] or type(row[3]) is not int or row[3] not in (0,1): raise store_error()
        import re
        if row[4] is not None and (not isinstance(row[4], str) or not re.fullmatch('[a-f0-9]{64}', row[4])): raise store_error()
        if row[5] is not None and (not isinstance(row[5],str) or len(row[5])>2048): raise store_error()
        evidence = json.loads(row[5]) if row[5] is not None else None
        if row[3]:
            from nova.domain.application_identity import valid_identity
            if row[4] is None or not valid_identity(evidence) or evidence['sha256']!=row[4]:raise store_error()
        elif row[4] is not None or evidence is not None: raise store_error()
        if type(row[6]) not in (int,float) or not math.isfinite(row[6]) or not 0<=row[6]<=2**53:raise store_error()
        return {'revision': row[1], 'generation': row[2], 'enabled': bool(row[3]), 'pin': row[4], 'evidence': evidence, 'decided_at': row[6]}

    @staticmethod
    def snapshot(db, app_id='windows.notepad'):
        from nova.domain.application_aliases import APPLICATIONS
        if app_id not in APPLICATIONS: raise store_error()
        if db is None:
            return {'revision': 0, 'generation': 'missing', 'enabled': False, 'pin': None, 'evidence': None, 'decided_at': None}
        meta = db.execute('SELECT id,revision,generation FROM policy').fetchone()
        rows = db.execute('SELECT app_id,enabled,pin,evidence,decided_at FROM applications ORDER BY app_id').fetchall()
        keys=[r[0] for r in rows]
        if len(set(keys))!=len(keys) or not {'windows.notepad','windows.explorer'}<=set(keys) or not set(keys)<=set(APPLICATIONS): raise store_error()
        states = {r[0]: AppPermissionStore.validate_row((*meta, *r[1:])) for r in rows}
        from nova.domain.application_identity import INSTALL_FIELDS,identity_for_app
        for app,state in states.items():
            if state['evidence'] and set(state['evidence']) & INSTALL_FIELDS and not identity_for_app(state['evidence'],app):raise store_error()
        return states.get(app_id,AppPermissionStore.validate_row((*meta,0,None,None,0.0)))

    @staticmethod
    def stamp(db):
        from nova.domain.application_aliases import APPLICATIONS
        return json.dumps({app:AppPermissionStore.snapshot(db,app) for app in APPLICATIONS},sort_keys=True)

    def read(self, app_id='windows.notepad'):
        with self.lock:
            with self.database() as db:
                state=self.snapshot(db,app_id)
                stamp=self.stamp(db)
            if self._seen_state is not None and self._seen_state!=stamp:
                self.broken=True
                raise store_error()
            self._seen_state=stamp
            return state

    def change(self, expected, identity, app_id='windows.notepad'):
        with self.lock:
            initializing=not self.path.exists()
            with self.database(create=True) as db:
                old = self.snapshot(db,app_id)
                if self._seen_state is not None and self._seen_state!=self.stamp(db) and not (initializing and self._seen_state==self.stamp(None)):
                    self.broken=True
                    raise store_error()
                if old['revision'] != expected: raise TaskError('APP_POLICY_CONFLICT', 'İzinler değişti. Listeyi yenileyip yeniden açıkça karar verin.', 409)
                db.execute('UPDATE policy SET revision=?,generation=? WHERE id=1',(expected+1,str(uuid4())))
                db.execute('INSERT INTO applications(app_id,enabled,pin,evidence,decided_at) VALUES (?,?,?,?,?) ON CONFLICT(app_id) DO UPDATE SET enabled=excluded.enabled,pin=excluded.pin,evidence=excluded.evidence,decided_at=excluded.decided_at',
                           (app_id,int(identity is not None), identity.sha256 if identity else None, json.dumps(identity.public()) if identity else None,time.time()))
                state=self.snapshot(db,app_id)
                stamp=self.stamp(db)
            self._seen_state=stamp
            return state
