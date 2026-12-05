"""Backend-fixed authenticated SQLite records. DPAPI is not a same-user sandbox."""
from contextlib import contextmanager
import ctypes
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
from nova.domain.tasks import TaskError

def invalid():raise TaskError('CAPABILITY_STORE_INVALID','Uyumluluk kaydı doğrulanamadı; model yetkisi verilmedi.',503)

def _dpapi(data,decrypt=False):
    if os.name!='nt':invalid()
    from ctypes import wintypes
    class Blob(ctypes.Structure):_fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]
    raw=(ctypes.c_ubyte*len(data)).from_buffer_copy(data);source=Blob(len(data),raw);out=Blob()
    crypt=ctypes.WinDLL('crypt32',use_last_error=True);kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
    fn=crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
    fn.restype=wintypes.BOOL
    if not fn(ctypes.byref(source),None,None,None,None,1,ctypes.byref(out)):invalid()
    try:return ctypes.string_at(out.data,out.size)
    finally:kernel.LocalFree(ctypes.cast(out.data,ctypes.c_void_p))

def _key(path,existing):
    if path.is_symlink() or path.exists() and getattr(path.stat(),'st_file_attributes',0)&0x400:invalid()
    if not path.exists():
        if existing:invalid()
        value=_dpapi(secrets.token_bytes(32))
        try:
            with path.open('xb') as f:f.write(value);f.flush();os.fsync(f.fileno())
        except FileExistsError:pass
    if not 1<=path.stat().st_size<=4096:invalid()
    key=_dpapi(path.read_bytes(),True)
    if len(key)!=32:invalid()
    return key

class CapabilityStore:
    def __init__(self,path:Path,*,key=None):
        self.path=path;self.lock=threading.RLock()
        for parent in path.parents:
            if parent.is_symlink() or parent.exists() and getattr(parent.stat(),'st_file_attributes',0)&0x400:invalid()
        path.parent.mkdir(parents=True,exist_ok=True)
        if path.is_symlink() or path.exists() and getattr(path.stat(),'st_file_attributes',0)&0x400:invalid()
        self.key=key if key is not None else _key(path.with_suffix('.key.dpapi'),path.exists())
        if type(self.key) is not bytes or len(self.key)!=32:invalid()
        self.db=sqlite3.connect(path,timeout=5,isolation_level=None,check_same_thread=False)
        self.db.row_factory=sqlite3.Row
        try:
            self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('PRAGMA synchronous=FULL')
            with self.transaction() as db:
                version=db.execute('PRAGMA user_version').fetchone()[0]
                if version not in (0,1):invalid()
                if version==0:
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():invalid()
                    db.execute('CREATE TABLE records (key TEXT PRIMARY KEY, body TEXT NOT NULL, mac TEXT NOT NULL) STRICT')
                    db.execute('PRAGMA user_version=1')
                if [x[1] for x in db.execute('PRAGMA table_info(records)')]!=['key','body','mac']:invalid()
        except BaseException:
            self.db.close();raise

    @contextmanager
    def transaction(self):
        with self.lock:
            try:
                self.db.execute('BEGIN IMMEDIATE');yield self.db;self.db.execute('COMMIT')
            except BaseException as error:
                if self.db.in_transaction:
                    try:self.db.execute('ROLLBACK')
                    except sqlite3.Error:pass
                if isinstance(error,sqlite3.Error):invalid()
                raise

    def _mac(self,key,body):return hmac.new(self.key,(key+'\0'+body).encode(),hashlib.sha256).hexdigest()
    def get(self,db,key):
        row=db.execute('SELECT body,mac FROM records WHERE key=?',(key,)).fetchone()
        if row is None:return None
        if type(row['body']) is not str or len(row['body'])>32768 or type(row['mac']) is not str or not hmac.compare_digest(row['mac'],self._mac(key,row['body'])):invalid()
        try:value=json.loads(row['body'])
        except (ValueError,RecursionError):invalid()
        if type(value) is not dict:invalid()
        return value
    def put(self,db,key,value):
        body=json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
        if len(body)>32768:invalid()
        db.execute('INSERT INTO records VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET body=excluded.body,mac=excluded.mac',(key,body,self._mac(key,body)))
    def close(self):
        with self.lock:self.db.close()
