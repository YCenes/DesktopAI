"""İstek üzerine bounded yerel ölçümler. Polling/shell/harici process yok."""
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import PureWindowsPath
import sys
import time
from nova.domain.tasks import TaskError,ExecutionResult
from nova.domain.system_tools import CpuData,MemoryData,PowerData,DiskData,SystemData,AudioData,AudioMutationData,AppsData,AppName,SystemDetails,MUTATIONS,valid_arguments
from nova.integrations.system_audio import CoreAudio
from nova.infrastructure.windows_memory import native_counters

def check_deadline(deadline):
    if time.monotonic()>=deadline:raise TaskError('SYSTEM_TIMEOUT','Yerel ölçüm süre sınırını aştı.',409)

def cpu_percent(first,last):
    delta=[b-a for a,b in zip(first,last)]
    idle,kernel,user=delta;total=kernel+user
    if min(delta)<0 or total<=0 or idle>total:raise TaskError('CPU_SAMPLE_INVALID','İşlemci ölçümü geçersiz; değer üretilmedi.',409)
    return 100*(total-idle)/total

class PowerStatus(c.Structure):
    _fields_=[('ac',c.c_ubyte),('flags',c.c_ubyte),('percent',c.c_ubyte),('saver',c.c_ubyte),('remaining',w.DWORD),('full',w.DWORD)]

def power_data(info):
    present=None if info.flags==255 else not bool(info.flags&128)
    return PowerData('power',present,info.ac==1 if info.ac in (0,1) else None,
        None if present is not True else bool(info.flags&8),
        info.percent if present is True and 0<=info.percent<=100 else None,
        info.remaining if present is True and info.remaining!=0xffffffff else None)

class WindowsSystem:
    def __init__(self,audio=None):self.audio=audio or CoreAudio()
    def kernel(self):
        if sys.platform!='win32':raise TaskError('WINDOWS_REQUIRED','Sistem araçları yalnız Windows üzerinde kullanılabilir.',503)
        return c.WinDLL('kernel32.dll',winmode=0x800,use_last_error=True)
    def topology(self):
        k=self.kernel();k.GetActiveProcessorCount.argtypes=[w.WORD];k.GetActiveProcessorCount.restype=w.DWORD
        k.GetActiveProcessorGroupCount.argtypes=[];k.GetActiveProcessorGroupCount.restype=w.WORD
        k.GetNativeSystemInfo.argtypes=[c.c_void_p];k.GetNativeSystemInfo.restype=None
        logical=k.GetActiveProcessorCount(0xffff);groups=k.GetActiveProcessorGroupCount()
        if not 1<=logical<=4096:raise TaskError('SYSTEM_UNAVAILABLE','İşlemci topolojisi okunamadı.',409)
        # GetNativeSystemInfo's first WORD is architecture, no host/user identifiers.
        buffer=c.create_string_buffer(128);k.GetNativeSystemInfo(c.byref(buffer))
        arch={0:'x86',9:'x64',12:'arm64'}.get(c.cast(buffer,c.POINTER(w.WORD))[0],'unknown')
        return arch,logical,groups
    def times(self):
        k=self.kernel();values=[c.c_ulonglong() for _ in range(3)]
        k.GetSystemTimes.argtypes=[c.POINTER(c.c_ulonglong)]*3
        if not k.GetSystemTimes(*(c.byref(v) for v in values)):raise TaskError('CPU_UNAVAILABLE','İşlemci sayaçları okunamadı.',409)
        return tuple(v.value for v in values)
    def physical_cores(self):
        try:
            k=self.kernel();fn=k.GetLogicalProcessorInformationEx
            fn.argtypes=[c.c_int,c.c_void_p,c.POINTER(w.DWORD)];fn.restype=w.BOOL
            size=w.DWORD();fn(0,None,c.byref(size))
            if not 8<=size.value<=1048576:return None
            buffer=c.create_string_buffer(size.value)
            if not fn(0,buffer,c.byref(size)):return None
            offset=0;count=0
            while offset<size.value:
                if offset+8>size.value:return None
                relation,length=c.cast(c.addressof(buffer)+offset,c.POINTER(w.DWORD))[:2]
                if length<8 or offset+length>size.value:return None
                if relation==0:count+=1
                offset+=length
            return count if 0<count<=4096 else None
        except (AttributeError,OSError):return None
    def memory(self):
        raw=native_counters();total=raw.PhysicalTotal*raw.PageSize;available=raw.PhysicalAvailable*raw.PageSize
        if not 0<=available<=total or total<=0:raise TaskError('SYSTEM_UNAVAILABLE','RAM ölçümü doğrulanamadı.',409)
        return MemoryData('memory',total,available,total-available,100*(total-available)/total)
    def disk(self,drive):
        if len(drive)!=1 or not 'A'<=drive<='Z':raise TaskError('ARGUMENTS_INVALID','Yalnız yerel sürücü harfi desteklenir.',422)
        k=self.kernel();root=drive+':\\';k.GetDriveTypeW.argtypes=[w.LPCWSTR]
        k.GetVolumeNameForVolumeMountPointW.argtypes=[w.LPCWSTR,w.LPWSTR,w.DWORD]
        volume=c.create_unicode_buffer(128)
        if not k.GetLogicalDrives() & (1<<(ord(drive)-65)) or k.GetDriveTypeW(root)!=3 or not k.GetVolumeNameForVolumeMountPointW(root,volume,len(volume)):
            raise TaskError('DRIVE_UNSUPPORTED','Yerel sabit volume bulunamadı; path/UNC/SUBST/çıkarılabilir sürücü kullanılmaz.',403)
        values=[c.c_ulonglong() for _ in range(3)]
        k.GetDiskFreeSpaceExW.argtypes=[w.LPCWSTR]+[c.POINTER(c.c_ulonglong)]*3
        if not k.GetDiskFreeSpaceExW(root,*(c.byref(v) for v in values)):raise TaskError('DISK_UNAVAILABLE','Sürücü alanı okunamadı.',409)
        available,total,free=(v.value for v in values)
        if available>total:raise TaskError('DISK_UNAVAILABLE','Sürücü ölçümü doğrulanamadı.',409)
        return DiskData('disk',drive,total,free,available)
    def apps(self,deadline):
        k=self.kernel();user=c.WinDLL('user32.dll',winmode=0x800);dwm=c.WinDLL('dwmapi.dll',winmode=0x800)
        callback_type=c.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
        user.EnumWindows.argtypes=[callback_type,w.LPARAM];user.IsWindowVisible.argtypes=[w.HWND]
        user.GetWindow.argtypes=[w.HWND,w.UINT];user.GetWindow.restype=w.HWND
        user.GetWindowLongW.argtypes=[w.HWND,c.c_int];user.GetWindowThreadProcessId.argtypes=[w.HWND,c.POINTER(w.DWORD)]
        dwm.DwmGetWindowAttribute.argtypes=[w.HWND,w.DWORD,c.c_void_p,w.DWORD];dwm.DwmGetWindowAttribute.restype=c.c_long
        k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE;k.CloseHandle.argtypes=[w.HANDLE]
        k.QueryFullProcessImageNameW.argtypes=[w.HANDLE,w.DWORD,w.LPWSTR,c.POINTER(w.DWORD)]
        current=w.DWORD()
        if not k.ProcessIdToSessionId(os.getpid(),c.byref(current)):raise TaskError('SYSTEM_UNAVAILABLE','Masaüstü oturumu doğrulanamadı.',409)
        names=set();skipped=0;count=0;truncated=False;failed=False;end=min(deadline,time.monotonic()+.75)
        @callback_type
        def callback(hwnd,_):
            nonlocal count,skipped,truncated,failed
            try:
                count+=1
                if count>512 or len(names)>=64 or time.monotonic()>=end:truncated=True;return False
                if not user.IsWindowVisible(hwnd) or user.GetWindow(hwnd,4) or user.GetWindowLongW(hwnd,-20)&0x80:return True
                cloaked=w.DWORD()
                if dwm.DwmGetWindowAttribute(hwnd,14,c.byref(cloaked),c.sizeof(cloaked))<0:skipped+=1;return True
                if cloaked.value:return True
                pid=w.DWORD();user.GetWindowThreadProcessId(hwnd,c.byref(pid))
                session=w.DWORD()
                if pid.value==os.getpid() or not k.ProcessIdToSessionId(pid,c.byref(session)) or session.value!=current.value:return True
                handle=k.OpenProcess(0x1000,False,pid)
                if not handle:skipped+=1;return True
                try:
                    text=c.create_unicode_buffer(32768);size=w.DWORD(len(text))
                    if not k.QueryFullProcessImageNameW(handle,0,text,c.byref(size)):skipped+=1;return True
                    name=PureWindowsPath(text.value).name.casefold()
                    if name in ('nova-desktop.exe','msedgewebview2.exe','applicationframehost.exe'):return True
                    if not name or len(name)>64 or any(ord(ch)<32 for ch in name):skipped+=1;return True
                    names.add(name)
                finally:k.CloseHandle(handle)
                return True
            except Exception:failed=True;return False
        ok=user.EnumWindows(callback,0)
        if failed or not ok and not truncated:raise TaskError('DESKTOP_UNAVAILABLE','Görünen uygulama listesi güvenle okunamadı.',409)
        return AppsData('apps',tuple(AppName(n) for n in sorted(names)),skipped,truncated)
    def endpoint_ref(self):
        with self.audio.endpoint() as endpoint:return endpoint.reference
    def audio_measure(self,tool,args,deadline,binding,before_write):
        attempted=False
        try:
            with self.audio.endpoint() as endpoint:
                if tool in MUTATIONS and endpoint.reference!=binding:raise TaskError('AUDIO_ENDPOINT_CHANGED','Çıkış aygıtı değişti; eski onay uygulanmadı.',409)
                percent,muted=endpoint.read()
                if tool not in MUTATIONS:return AudioData('audio',endpoint.reference,'multimedia',percent,muted)
                check_deadline(deadline);before_write();attempted=True
                if tool=='windows.set_output_volume':endpoint.set_volume(args.percent)
                else:endpoint.set_mute(args.muted)
                after,after_mute=endpoint.read()
                if self.endpoint_ref()!=binding:raise TaskError('AUDIO_ENDPOINT_CHANGED','İşlem sırasında varsayılan çıkış değişti; sonuç belirsiz.',409)
                verified=abs(after-args.percent)<.51 and after_mute==muted if tool=='windows.set_output_volume' else after_mute==args.muted and abs(after-percent)<.51
                if not verified:raise TaskError('AUDIO_READBACK_UNCERTAIN','Ses değişikliği doğrulanamadı; otomatik tekrar yapılmaz.',409)
                data=AudioMutationData('audio_mutation',endpoint.reference,'multimedia',percent,muted,after,after_mute,True)
            return data # Successful setter AND context/COM cleanup required.
        except Exception:
            if attempted:return ExecutionResult('unknown','Sistem ses işleminin sonucu belirsiz; otomatik tekrar yapılmaz.',False)
            raise
    def measure(self,tool,args,deadline,binding=None,before_write=lambda:None):
        if not valid_arguments(tool,args):raise TaskError('ARGUMENTS_INVALID','Sistem aracı argümanları geçersiz.',422)
        start=time.monotonic();availability='available';reason=None
        check_deadline(deadline)
        if tool=='windows.get_cpu_info':
            arch,logical,groups=self.topology()
            if groups!=1:data=CpuData('cpu',arch,logical,self.physical_cores(),None,0.,'unsupported');availability='unavailable';reason='CPU_GROUP_UNSUPPORTED'
            else:
                first=self.times();sample_start=time.monotonic();time.sleep(min(.5,max(0,deadline-time.monotonic())));check_deadline(deadline)
                last=self.times();sample_ms=(time.monotonic()-sample_start)*1000
                data=CpuData('cpu',arch,logical,self.physical_cores(),cpu_percent(first,last),sample_ms,'machine')
        elif tool=='windows.get_memory_info':data=self.memory()
        elif tool=='windows.get_power_status':
            raw=PowerStatus()
            power=self.kernel().GetSystemPowerStatus;power.argtypes=[c.POINTER(PowerStatus)];power.restype=w.BOOL
            if not power(c.byref(raw)):raise TaskError('POWER_UNAVAILABLE','Güç durumu okunamadı.',409)
            data=power_data(raw)
            if data.battery_present is not True or data.percent is None:availability='unavailable' if data.battery_present is False else 'partial';reason='BATTERY_UNAVAILABLE'
        elif tool=='windows.get_disk_usage':data=self.disk(args.drive)
        elif tool=='windows.get_system_info':
            arch,logical,_=self.topology();version=sys.getwindowsversion()
            data=SystemData('system',version.major,version.minor,version.build,arch,logical,self.physical_cores(),self.memory().total_bytes)
        elif tool=='windows.list_visible_apps':
            data=self.apps(deadline)
            if data.truncated or data.skipped_count:availability='partial';reason='DESKTOP_PARTIAL'
        else:
            data=self.audio_measure(tool,args,deadline,binding,before_write)
            if isinstance(data,ExecutionResult):return data
        check_deadline(deadline)
        details=SystemDetails('system_snapshot',time.time_ns()//1000000,(time.monotonic()-start)*1000,availability,reason,data)
        return ExecutionResult('succeeded','Yerel sistem ölçümü tamamlandı.' if availability=='available' else 'Yerel ölçüm tamamlandı; kullanılamayan veya eksik alanlar var.',False,details)
