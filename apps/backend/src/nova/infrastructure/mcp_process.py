"""Fixed Windows child ownership. No caller-supplied command, args, env or cwd."""
import ctypes
from ctypes import wintypes as W
import hashlib,importlib.metadata,importlib.util,os,sys,subprocess,threading,queue,time
from pathlib import Path
from nova.domain.mcp import digest,parse_frame,invalid

_runtime_lock=threading.Lock()
_runtime_dll_directory=None

def prepare_sdk_runtime():
    """Pinned pywin32 paths for the desktop's isolated -I -S backend.

    Called only after launch/admission validation. Never executes .pth files,
    probes PATH, installs packages or accepts a caller-selected directory.
    """
    global _runtime_dll_directory
    if os.name!='nt':invalid('MCP_WINDOWS_REQUIRED')
    site=safe_path(Path(__file__).parents[5]/'.venv'/'Lib'/'site-packages')
    win32=safe_path(site/'win32');lib=safe_path(win32/'lib');dll=safe_path(site/'pywin32_system32')
    if not all(p.is_dir() for p in (site,win32,lib,dll)) or importlib.metadata.version('pywin32')!='312':invalid('MCP_SDK_VERSION')
    with _runtime_lock:
        for directory in (win32,lib):
            if str(directory) not in sys.path:sys.path.append(str(directory))
        expected={'win32api':{win32/'win32api.pyd'},'win32job':{win32/'win32job.pyd'},'win32con':{lib/'win32con.py'},
            'pywintypes':{lib/'pywintypes.py',dll/f'pywintypes{sys.version_info.major}{sys.version_info.minor}.dll'}}
        for name,allowed in expected.items():
            spec=importlib.util.find_spec(name)
            if spec is None or not spec.origin or safe_path(Path(spec.origin)) not in allowed:invalid('MCP_RUNTIME_IDENTITY_MISMATCH')
        if _runtime_dll_directory is None:_runtime_dll_directory=os.add_dll_directory(str(dll))

def safe_path(p):
    p=Path(p)
    if not p.is_absolute() or any(x.is_symlink() or x.exists() and getattr(x.stat(),'st_file_attributes',0)&0x400 for x in (p,*p.parents)):invalid('MCP_LAUNCH_UNSAFE')
    return p

def source_files(root):
    # Application/package directories only. Never follow a reparse directory.
    visited=0;count=0
    for folder,dirs,files in os.walk(safe_path(root),followlinks=False):
        visited+=1
        if visited>512 or len(dirs)+len(files)>1024:invalid('MCP_LAUNCH_UNSAFE')
        for d in dirs:safe_path(Path(folder)/d)
        for name in files:
            if name.endswith('.py'):
                count+=1
                if count>512:invalid('MCP_LAUNCH_UNSAFE')
                yield safe_path(Path(folder)/name)
def launch_configuration():
    if os.name!='nt':invalid('MCP_WINDOWS_REQUIRED')
    # Base GUI interpreter avoids both the venv redirector and an implicit
    # console host. Explicit inherited pipes remain the only stdio handles.
    exe=safe_path(Path(sys._base_executable).with_name('pythonw.exe'));root=safe_path(Path(__file__).parents[1]);entry=safe_path(root/'mcp_stdio_entry.py')
    if exe.suffix.lower()!='.exe' or not entry.is_file():invalid('MCP_LAUNCH_UNSAFE')
    packages={n:importlib.metadata.version(n) for n in ('mcp','mcp-types','pywin32')}
    if packages!={'mcp':'2.3.0','mcp-types':'2.3.0','pywin32':'312'}:invalid('MCP_SDK_VERSION')
    files=[exe,entry,safe_path(Path(sys.executable))]
    cfg=root.parents[3]/'.venv'/'pyvenv.cfg'
    if cfg.exists():files.append(safe_path(cfg))
    site=root.parents[3]/'.venv'/'Lib'/'site-packages'
    files.extend(safe_path(site/p) for p in ('win32/lib/pywintypes.py','win32/lib/win32con.py','win32/_win32sysloader.pyd','win32/win32api.pyd','win32/win32job.pyd',f'pywin32_system32/pywintypes{sys.version_info.major}{sys.version_info.minor}.dll'))
    files+=sorted(source_files(root))
    for name in ('mcp','mcp_types'):
        spec=importlib.util.find_spec(name)
        if spec is None or not spec.origin:invalid('MCP_SDK_VERSION')
        files+=sorted(source_files(Path(spec.origin).parent))
    lock=root.parents[1]/'requirements-dev.lock.txt'
    if lock.exists():files.append(lock)
    h=hashlib.sha256();size=0
    if len(files)>512:invalid('MCP_LAUNCH_UNSAFE')
    for f in files:
        safe_path(f)
        expected_size=f.stat().st_size
        if expected_size>16*1024*1024-size:invalid('MCP_LAUNCH_UNSAFE')
        with f.open('rb') as stream:raw=stream.read(expected_size+1)
        if len(raw)!=expected_size:invalid('MCP_CONFIG_CHANGED')
        size+=len(raw)
        if size>16*1024*1024:invalid('MCP_LAUNCH_UNSAFE')
        h.update(str(f).encode());h.update(raw)
    env={key:os.environ[key] for key in ('SystemRoot','WINDIR','TEMP','TMP') if key in os.environ}
    if not env.get('SystemRoot'):invalid('MCP_LAUNCH_UNSAFE')
    # -S avoids arbitrary .pth/startup hooks; the fixed bootstrap inserts only
    # the reviewed repository source and its pinned .venv site-packages.
    value=dict(policy='fixed-stdio-launch-1',windows_tree='single-base-interpreter',executable=str(exe),arguments=['-I','-S',str(entry)],cwd=str(exe.parent),environment=env,packages=packages,source_sha256=h.hexdigest())
    return value,digest(value)

class OwnedProcess:
    def __init__(self,configuration):
        # No public launch vector. Recompute and compare before any CreateProcess.
        current,_=launch_configuration()
        if current!=configuration:invalid('MCP_CONFIG_CHANGED')
        self.lock=threading.RLock();self.closed=False;self.cleanup_confirmed=False;self.inbox=queue.Queue(maxsize=16);self.fault=None;self.stderr_bytes=0;self.readers=[];self.handles=[];self.job=None;self.process=None;self.attrs=None
        if os.name!='nt':invalid('MCP_WINDOWS_REQUIRED')
        import win32job
        k=ctypes.WinDLL('kernel32',use_last_error=True);self.k=k
        class SA(ctypes.Structure):_fields_=[('size',W.DWORD),('security',W.LPVOID),('inherit',W.BOOL)]
        class SI(ctypes.Structure):_fields_=[('cb',W.DWORD),('reserved',W.LPWSTR),('desktop',W.LPWSTR),('title',W.LPWSTR),('x',W.DWORD),('y',W.DWORD),('xs',W.DWORD),('ys',W.DWORD),('xc',W.DWORD),('yc',W.DWORD),('fill',W.DWORD),('flags',W.DWORD),('show',W.WORD),('res2',W.WORD),('reserved2',ctypes.POINTER(ctypes.c_byte)),('stdin',W.HANDLE),('stdout',W.HANDLE),('stderr',W.HANDLE)]
        class SIX(ctypes.Structure):_fields_=[('si',SI),('attributes',W.LPVOID)]
        class PI(ctypes.Structure):_fields_=[('process',W.HANDLE),('thread',W.HANDLE),('pid',W.DWORD),('tid',W.DWORD)]
        k.CreatePipe.argtypes=[ctypes.POINTER(W.HANDLE),ctypes.POINTER(W.HANDLE),ctypes.POINTER(SA),W.DWORD];k.CreatePipe.restype=W.BOOL
        k.SetHandleInformation.argtypes=[W.HANDLE,W.DWORD,W.DWORD];k.SetHandleInformation.restype=W.BOOL
        k.CloseHandle.argtypes=[W.HANDLE];k.CloseHandle.restype=W.BOOL
        k.InitializeProcThreadAttributeList.argtypes=[W.LPVOID,W.DWORD,W.DWORD,ctypes.POINTER(ctypes.c_size_t)];k.InitializeProcThreadAttributeList.restype=W.BOOL
        k.UpdateProcThreadAttribute.argtypes=[W.LPVOID,W.DWORD,ctypes.c_size_t,W.LPVOID,ctypes.c_size_t,W.LPVOID,W.LPVOID];k.UpdateProcThreadAttribute.restype=W.BOOL
        k.DeleteProcThreadAttributeList.argtypes=[W.LPVOID]
        k.CreateProcessW.argtypes=[W.LPCWSTR,W.LPWSTR,W.LPVOID,W.LPVOID,W.BOOL,W.DWORD,W.LPVOID,W.LPCWSTR,ctypes.POINTER(SIX),ctypes.POINTER(PI)];k.CreateProcessW.restype=W.BOOL
        k.AssignProcessToJobObject.argtypes=[W.HANDLE,W.HANDLE];k.AssignProcessToJobObject.restype=W.BOOL
        k.ResumeThread.argtypes=[W.HANDLE];k.ResumeThread.restype=W.DWORD
        k.WaitForSingleObject.argtypes=[W.HANDLE,W.DWORD];k.WaitForSingleObject.restype=W.DWORD
        k.ReadFile.argtypes=[W.HANDLE,W.LPVOID,W.DWORD,ctypes.POINTER(W.DWORD),W.LPVOID];k.ReadFile.restype=W.BOOL
        k.WriteFile.argtypes=[W.HANDLE,W.LPCVOID,W.DWORD,ctypes.POINTER(W.DWORD),W.LPVOID];k.WriteFile.restype=W.BOOL
        sa=SA(ctypes.sizeof(SA),None,True)
        def pipe():
            a=W.HANDLE();b=W.HANDLE()
            if not k.CreatePipe(ctypes.byref(a),ctypes.byref(b),ctypes.byref(sa),65536):invalid('MCP_PROCESS_FAILED')
            self.handles.extend([a.value,b.value]);return a.value,b.value
        pi=PI()
        try:
            child_in,self.stdin=pipe();self.stdout,child_out=pipe();self.stderr,child_err=pipe()
            for parent in (self.stdin,self.stdout,self.stderr):
                if not k.SetHandleInformation(parent,1,0):invalid('MCP_PROCESS_FAILED')
            self.job=win32job.CreateJobObject(None,'')
            limits=win32job.QueryInformationJobObject(self.job,win32job.JobObjectExtendedLimitInformation)
            limits['BasicLimitInformation']['LimitFlags']=win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|win32job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            limits['BasicLimitInformation']['ActiveProcessLimit']=1
            win32job.SetInformationJobObject(self.job,win32job.JobObjectExtendedLimitInformation,limits)
            count=ctypes.c_size_t();k.InitializeProcThreadAttributeList(None,1,0,ctypes.byref(count));buf=ctypes.create_string_buffer(count.value)
            if not k.InitializeProcThreadAttributeList(buf,1,0,ctypes.byref(count)):invalid('MCP_PROCESS_FAILED')
            self.attrs=buf
            inherited=(W.HANDLE*3)(child_in,child_out,child_err)
            if not k.UpdateProcThreadAttribute(buf,0,0x20002,ctypes.cast(inherited,W.LPVOID),ctypes.sizeof(inherited),None,None):invalid('MCP_PROCESS_FAILED')
            si=SIX();si.si.cb=ctypes.sizeof(SIX);si.si.flags=0x100|1;si.si.show=0;si.si.stdin=child_in;si.si.stdout=child_out;si.si.stderr=child_err;si.attributes=ctypes.cast(buf,W.LPVOID)
            cmd=ctypes.create_unicode_buffer(subprocess.list2cmdline([configuration['executable'],*configuration['arguments']]))
            env=ctypes.create_unicode_buffer('\0'.join(k+'='+v for k,v in sorted(configuration['environment'].items()))+'\0\0')
            if not k.CreateProcessW(configuration['executable'],cmd,None,None,True,0x08000000|0x4|0x80000|0x400,env,configuration['cwd'],ctypes.byref(si),ctypes.byref(pi)):invalid('MCP_PROCESS_FAILED')
            self.process=pi.process
            if not k.AssignProcessToJobObject(int(self.job),self.process):
                k.TerminateProcess.argtypes=[W.HANDLE,W.UINT];k.TerminateProcess(self.process,1);invalid('MCP_JOB_REQUIRED')
            if k.ResumeThread(pi.thread)==0xffffffff:invalid('MCP_PROCESS_FAILED')
            for h in (child_in,child_out,child_err):k.CloseHandle(h);self.handles.remove(h)
            for h,is_error in ((self.stdout,False),(self.stderr,True)):
                t=threading.Thread(target=self._read,args=(h,is_error),daemon=True,name='can-mcp-pipe');self.readers.append(t);t.start()
        except BaseException:self.close();raise
        finally:
            if pi.thread:k.CloseHandle(pi.thread)
            if self.attrs:k.DeleteProcThreadAttributeList(self.attrs);self.attrs=None

    def _read(self,handle,is_error):
        buffer=bytearray();chunk=ctypes.create_string_buffer(4096);n=W.DWORD()
        try:
            while not self.closed and self.k.ReadFile(handle,chunk,4096,ctypes.byref(n),None) and n.value:
                if is_error:
                    self.stderr_bytes=min(4096,self.stderr_bytes+n.value);continue # no provider-controlled text retained
                for part in chunk.raw[:n.value].splitlines(keepends=True):
                    buffer.extend(part)
                    if len(buffer)>65536:invalid('MCP_FRAME_LIMIT')
                    if buffer.endswith(b'\n'):
                        raw=parse_frame(bytes(buffer[:-1]));buffer.clear()
                        try:self.inbox.put_nowait(raw)
                        except queue.Full:invalid('MCP_NOTIFICATION_LIMIT')
        except BaseException as e:
            self.fault=getattr(e,'code','MCP_CONNECTION_LOST');self.abort()
        finally:
            if not is_error:
                self.fault=self.fault or 'MCP_CONNECTION_LOST'
                try:self.inbox.put_nowait(None)
                except queue.Full:pass
    def send(self,raw):
        if self.closed or self.fault:invalid(self.fault or 'MCP_DISCONNECTED')
        if len(raw)>65536:invalid('MCP_FRAME_LIMIT')
        sent=W.DWORD()
        if not self.k.WriteFile(self.stdin,raw,len(raw),ctypes.byref(sent),None) or sent.value!=len(raw):invalid('MCP_CONNECTION_LOST')
    def abort(self):
        if self.job:
            import win32job
            try:win32job.TerminateJobObject(self.job,1)
            except Exception:pass
    def alive(self):return bool(self.process and self.k.WaitForSingleObject(self.process,0)==258)
    def close(self):
        with self.lock:
            if self.closed and self.cleanup_confirmed:return
            self.closed=True
            if self.process:
                self.abort();self.k.WaitForSingleObject(self.process,400)
            self.cleanup_confirmed=True
            if self.job:
                import win32job
                until=time.monotonic()+.1
                while True:
                    active=win32job.QueryInformationJobObject(self.job,win32job.JobObjectBasicAccountingInformation)['ActiveProcesses']
                    if not active:break
                    if time.monotonic()>=until:self.cleanup_confirmed=False;break
                    time.sleep(.005)
            for h in self.handles:self.k.CloseHandle(h)
            self.handles=[]
            if self.cleanup_confirmed:
                if self.job:self.job.Close();self.job=None
                if self.process:self.k.CloseHandle(self.process);self.process=None
        for t in self.readers:
            if t is not threading.current_thread():t.join(.2)
