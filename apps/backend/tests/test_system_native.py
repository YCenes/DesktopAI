"""Native ABI paths with fake DLLs/COM objects; no audio endpoints accessed."""
from contextlib import contextmanager
from types import SimpleNamespace
import ctypes as c
import time
import pytest
from nova.domain.tasks import TaskError
from nova.domain.system_tools import EmptyArguments,DiskArguments
from nova.infrastructure.windows_system import WindowsSystem
from nova.infrastructure.windows_system import PowerStatus,power_data
from nova.integrations.system_audio import CoreAudio,Endpoint

class Fn:
    def __init__(self,f):self.f=f
    def __call__(self,*args):return self.f(*args)

def test_native_byte_sentinels_are_unsigned():
    raw=PowerStatus(255,255,255,0,0xffffffff,0xffffffff)
    data=power_data(raw)
    assert raw.flags==255 and data.battery_present is None and data.ac_online is None and data.percent is None

@pytest.mark.parametrize('malformed',[False,True])
def test_bounded_physical_core_topology_parser(monkeypatch,malformed):
    def topology(relation,buffer,size):
        if buffer is None:size._obj.value=16;return False
        data=c.cast(buffer,c.POINTER(c.c_uint32));data[0]=0;data[1]=8;data[2]=0;data[3]=1000 if malformed else 8;return True
    native=WindowsSystem();monkeypatch.setattr(native,'kernel',lambda:SimpleNamespace(GetLogicalProcessorInformationEx=Fn(topology)))
    assert native.physical_cores()==(None if malformed else 2)

@pytest.mark.parametrize('stage',['ok','body','initialize','create','device','id','activate'])
def test_real_com_context_cleans_interfaces_and_initialization(monkeypatch,stage):
    import nova.integrations.system_audio as module
    calls=[];refs=[];callbacks=[]
    for number in range(3):
        @c.WINFUNCTYPE(c.c_ulong,c.c_void_p)
        def release(pointer,n=number):calls.append(('release',n));return 0
        table=(c.c_void_p*3)(0,0,c.cast(release,c.c_void_p).value)
        pointer=c.pointer(c.cast(table,c.POINTER(c.c_void_p)))
        refs.append(c.cast(pointer,c.c_void_p));callbacks.extend((release,table,pointer))
    text=c.create_unicode_buffer('synthetic-audio-endpoint')
    def create(clsid,outer,ctx,iid,out):
        calls.append(('create',ctx))
        if stage=='create':return -1
        out._obj.value=refs[0].value;return 0
    def invoke(self,index,argtypes,*args):
        name={4:'device',5:'id',3:'activate'}[index]
        if stage==name:raise TaskError('AUDIO_UNAVAILABLE','synthetic',409)
        args[-1]._obj.value=refs[1 if index==4 else 2].value if index!=5 else c.addressof(text)
    ole=SimpleNamespace(CoInitializeEx=Fn(lambda *a:-1 if stage=='initialize' else 0),CoUninitialize=Fn(lambda:calls.append(('uninit',))),CoTaskMemFree=Fn(lambda p:calls.append(('free',))),CoCreateInstance=Fn(create))
    monkeypatch.setattr(c,'WinDLL',lambda *a,**k:ole);monkeypatch.setattr(Endpoint,'invoke',invoke)
    def run():
        with CoreAudio().endpoint() as endpoint:
            assert len(endpoint.reference)==64
            if stage=='body':raise ValueError('synthetic body failure')
    if stage=='ok':run()
    else:
        with pytest.raises(TaskError):run()
    expected={'initialize':0,'create':0,'device':1,'id':2,'activate':2,'ok':3,'body':3}[stage]
    assert len([v for v in calls if v[0]=='release'])==expected
    assert calls.count(('uninit',))==(0 if stage=='initialize' else 1)
    assert calls.count(('free',))==(1 if stage in ('ok','body','activate') else 0)


@pytest.mark.parametrize('kind',['network','subst','missing','api_failure','ok'])
def test_disk_native_identifiers_and_quota_semantics(monkeypatch,kind):
    calls=[]
    def free(root,available,total,global_free):
        calls.append(root);available._obj.value=20;total._obj.value=50;global_free._obj.value=200
        return kind!='api_failure'
    kernel=SimpleNamespace(GetLogicalDrives=Fn(lambda:0 if kind=='missing' else 4),GetDriveTypeW=Fn(lambda r:4 if kind=='network' else 3),GetVolumeNameForVolumeMountPointW=Fn(lambda *a:kind!='subst'),GetDiskFreeSpaceExW=Fn(free))
    native=WindowsSystem();monkeypatch.setattr(native,'kernel',lambda:kernel)
    if kind=='ok':
        result=native.disk('C');assert result.caller_capacity_bytes==50 and result.volume_free_bytes==200 and result.available_to_user_bytes==20
    else:
        with pytest.raises(TaskError):native.disk('C')
    assert calls==(['C:\\'] if kind in ('ok','api_failure') else [])


def test_cpu_sampling_invalid_deltas_and_group_coverage(monkeypatch):
    native=WindowsSystem();monkeypatch.setattr(native,'topology',lambda:('x64',8,2))
    monkeypatch.setattr(native,'physical_cores',lambda:None)
    monkeypatch.setattr(native,'times',lambda:pytest.fail('unsupported group sampled'))
    result=native.measure('windows.get_cpu_info',EmptyArguments(),time.monotonic()+1)
    assert result.details.data.utilization_percent is None and result.details.availability=='unavailable'
    monkeypatch.setattr(native,'topology',lambda:('x64',8,1));values=iter([(0,0,0),(100,200,200)])
    monkeypatch.setattr(native,'times',lambda:next(values));monkeypatch.setattr('nova.infrastructure.windows_system.time.sleep',lambda _:None)
    result=native.measure('windows.get_cpu_info',EmptyArguments(),time.monotonic()+1)
    assert result.details.data.utilization_percent==75
    values=iter([(0,0,0),(0,0,0)])
    with pytest.raises(TaskError):native.measure('windows.get_cpu_info',EmptyArguments(),time.monotonic()+1)


@pytest.mark.parametrize('many',[False,True])
def test_window_enumeration_never_reads_titles_and_returns_basenames_only(monkeypatch,many):
    handles=[];calls=[]
    def pid(hwnd,out):out._obj.value=12345;return 1
    def session(pid,out):out._obj.value=1;return 1
    def name(handle,flags,text,size):text.value='C:\\synthetic-private\\document-secret-folder\\Example.exe';return True
    def enum(callback,arg):
        for n in range(600 if many else 3):
            if not callback(n+1,arg):return False
        return True
    kernel=SimpleNamespace(ProcessIdToSessionId=session,OpenProcess=Fn(lambda *a:99),CloseHandle=Fn(lambda h:handles.append(h)),QueryFullProcessImageNameW=Fn(name))
    user=SimpleNamespace(EnumWindows=Fn(enum),IsWindowVisible=Fn(lambda h:True),GetWindow=Fn(lambda *a:0),GetWindowLongW=Fn(lambda *a:0),GetWindowThreadProcessId=Fn(pid),GetWindowTextW=Fn(lambda *a:pytest.fail('private title read')))
    dwm=SimpleNamespace(DwmGetWindowAttribute=Fn(lambda *a:0))
    native=WindowsSystem();monkeypatch.setattr(native,'kernel',lambda:kernel)
    monkeypatch.setattr(c,'WinDLL',lambda n,**k:user if n.startswith('user32') else dwm)
    result=native.apps(time.monotonic()+1)
    assert [a.observed_name for a in result.apps]==['example.exe'] and result.truncated==many
    assert len(handles)==(512 if many else 3)

@pytest.mark.parametrize('failure',['native_api','callback','deadline'])
def test_enumeration_native_failure_callback_failure_and_expired_budget(monkeypatch,failure):
    def session(pid,out):out._obj.value=1;return True
    def visible(hwnd):raise OSError('synthetic callback failure')
    def enum(callback,arg):return False if failure=='native_api' else callback(1,arg)
    kernel=SimpleNamespace(ProcessIdToSessionId=session,OpenProcess=Fn(lambda *a:pytest.fail('unexpected process access')),CloseHandle=Fn(lambda *a:None),QueryFullProcessImageNameW=Fn(lambda *a:False))
    user=SimpleNamespace(EnumWindows=Fn(enum),IsWindowVisible=Fn(visible),GetWindow=Fn(lambda *a:0),GetWindowLongW=Fn(lambda *a:0),GetWindowThreadProcessId=Fn(lambda *a:0))
    dwm=SimpleNamespace(DwmGetWindowAttribute=Fn(lambda *a:0))
    native=WindowsSystem();monkeypatch.setattr(native,'kernel',lambda:kernel)
    monkeypatch.setattr(c,'WinDLL',lambda name,**kw:user if name.startswith('user32') else dwm)
    if failure=='deadline':
        result=native.apps(time.monotonic()-1)
        assert result.truncated and result.apps==()
    else:
        with pytest.raises(TaskError) as error:native.apps(time.monotonic()+1)
        assert error.value.code=='DESKTOP_UNAVAILABLE'
