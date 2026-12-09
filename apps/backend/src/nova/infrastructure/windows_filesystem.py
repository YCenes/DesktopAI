"""Pinned Windows handles; no shell, overwrite, delete or path-based mutation."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes as w
import codecs
from pathlib import Path
import time
from nova.domain.tasks import TaskError
from nova.domain.filesystem import digest

class UnicodeString(ctypes.Structure):
    _fields_=[('length',w.USHORT),('maximum',w.USHORT),('buffer',w.LPWSTR)]
class ObjectAttributes(ctypes.Structure):
    _fields_=[('length',w.ULONG),('root',w.HANDLE),('name',ctypes.POINTER(UnicodeString)),('attributes',w.ULONG),('security',w.LPVOID),('qos',w.LPVOID)]
class IoStatus(ctypes.Structure):
    _fields_=[('status',ctypes.c_void_p),('information',ctypes.c_size_t)]

class WindowsFilesystem:
    def __init__(self,native):
        self.native=native;self.k=native.kernel
        self.nt=ctypes.WinDLL('ntdll.dll',winmode=0x800)
        self.nt.NtCreateFile.argtypes=[ctypes.POINTER(w.HANDLE),w.DWORD,ctypes.POINTER(ObjectAttributes),ctypes.POINTER(IoStatus),ctypes.c_void_p,w.ULONG,w.ULONG,w.ULONG,w.ULONG,w.LPVOID,w.ULONG]
        self.nt.NtCreateFile.restype=ctypes.c_long
        self.nt.NtSetInformationFile.argtypes=[w.HANDLE,ctypes.POINTER(IoStatus),w.LPVOID,w.ULONG,w.ULONG]
        self.nt.NtSetInformationFile.restype=ctypes.c_long
        self.k.ReadFile.argtypes=[w.HANDLE,w.LPVOID,w.DWORD,ctypes.POINTER(w.DWORD),w.LPVOID]
        self.k.WriteFile.argtypes=self.k.ReadFile.argtypes
        self.k.SetFileInformationByHandle.argtypes=[w.HANDLE,ctypes.c_int,w.LPVOID,w.DWORD]
        self.k.GetVolumeInformationByHandleW.argtypes=[w.HANDLE,w.LPWSTR,w.DWORD,ctypes.POINTER(w.DWORD),ctypes.POINTER(w.DWORD),ctypes.POINTER(w.DWORD),w.LPWSTR,w.DWORD]

    @staticmethod
    def identity(info):
        return digest([info.volume,info.index_high,info.index_low,info.created.dwHighDateTime,info.created.dwLowDateTime]) if info.attributes&16 else None
    def fingerprint(self,info):return self.identity(info) or self.native.fingerprint(info)
    @contextmanager
    def guard(self,path,*,rename=False,parent=False):
        with self.native.guarded(Path(path),_access=0x80000000|(0x10000 if rename else 0),_share=3 if parent else 1,_filesystem=True) as info:
            if parent and not info.attributes&16:raise TaskError('FS_DIRECTORY_REQUIRED','Mevcut bir dizin seçin.')
            fs=ctypes.create_unicode_buffer(32)
            if not self.k.GetVolumeInformationByHandleW(info.handle,None,0,None,None,None,fs,32) or fs.value!='NTFS':
                raise TaskError('FS_VOLUME_UNSUPPORTED','Yalnız yerel NTFS desteklenir.',403)
            if info.attributes&16:
                case=w.DWORD()
                if not self.k.GetFileInformationByHandleEx(info.handle,23,ctypes.byref(case),4) or case.value&1:
                    raise TaskError('FS_CASE_UNSUPPORTED','Dizin büyük/küçük harf politikası desteklenmiyor.',403)
            elif info.links!=1:raise TaskError('FS_HARDLINK_DENIED','Hard-link dosyaları desteklenmiyor.',403)
            yield info
    @contextmanager
    def create(self,parent,name,*,directory=False):
        text=ctypes.create_unicode_buffer(name)
        u=UnicodeString(len(name.encode('utf-16-le')),len(name.encode('utf-16-le'))+2,ctypes.cast(text,w.LPWSTR))
        obj=ObjectAttributes(ctypes.sizeof(ObjectAttributes),parent.handle,ctypes.pointer(u),0x40|0x1000,None,None)
        out=w.HANDLE();status=IoStatus()
        # FILE_CREATE only; synchronous, no reparse traversal, one relative leaf.
        code=self.nt.NtCreateFile(ctypes.byref(out),0x100000|(0x1 if directory else 0x40000000),ctypes.byref(obj),ctypes.byref(status),None,0x80,1,2,0x20|0x200000|(1 if directory else 0x40),None,0)
        if code>0:
            if out:self.k.CloseHandle(out)
            raise TaskError('FS_OUTCOME_UNKNOWN','Native oluşturma sonucu kesin değil; tekrar yapılmadı.')
        if code<0:
            if code&0xffffffff==0xC0000035:raise TaskError('FS_DESTINATION_EXISTS','Hedef zaten var; üzerine yazılmadı.')
            raise TaskError('FS_CREATE_FAILED','Yeni hedef güvenle oluşturulamadı.')
        try:yield out
        finally:self.k.CloseHandle(out)
    def rename(self,source,parent,name):
        if source.volume!=parent.volume:raise TaskError('FS_CROSS_VOLUME','Birimler arası taşıma desteklenmiyor.')
        raw=name.encode('utf-16-le')
        class Rename(ctypes.Structure):
            _fields_=[('replace',w.BOOLEAN),('root',w.HANDLE),('length',w.DWORD),('name',ctypes.c_ubyte*len(raw))]
        value=Rename();value.replace=0;value.root=parent.handle;value.length=len(raw)
        ctypes.memmove(ctypes.addressof(value)+Rename.name.offset,raw,len(raw))
        status=IoStatus()
        code=self.nt.NtSetInformationFile(source.handle,ctypes.byref(status),ctypes.byref(value),ctypes.sizeof(value),10)
        if code>0:raise TaskError('FS_OUTCOME_UNKNOWN','Native taşıma sonucu kesin değil; tekrar yapılmadı.')
        if code<0:
            if code&0xffffffff==0xC0000035:raise TaskError('FS_DESTINATION_EXISTS','Hedef zaten var; üzerine yazılmadı.')
            error=TaskError('FS_RENAME_FAILED','Handle tabanlı ad değişimi/taşıma tamamlanamadı.')
            error.native_status=code&0xffffffff
            raise error
    def chunks(self,handle,limit,check):
        seen=0
        while True:
            check();buf=ctypes.create_string_buffer(min(16384,limit-seen+1));n=w.DWORD()
            if not self.k.ReadFile(handle,buf,len(buf),ctypes.byref(n),None):raise TaskError('FS_READ_FAILED','Dosya okuması tamamlanamadı.')
            if not n.value:return
            seen+=n.value
            if seen>limit:raise TaskError('FS_FILE_LIMIT','Dosya boyutu izin verilen sınırı aşıyor.')
            yield buf.raw[:n.value]
    @staticmethod
    def decoder():return codecs.getincrementaldecoder('utf-8')('strict')
    def read(self,handle,limit,check):
        data=b''.join(self.chunks(handle,limit,check))
        try:text=data.decode('utf-8')
        except UnicodeError:raise TaskError('FS_ENCODING','Yalnız strict UTF-8 metin desteklenir.') from None
        if '\0' in text:raise TaskError('FS_ENCODING','Binary/NUL içerik desteklenmiyor.')
        return data,text
    def write(self,handle,data,check):
        check();n=w.DWORD();buf=ctypes.create_string_buffer(data)
        if not self.k.WriteFile(handle,buf,len(data),ctypes.byref(n),None) or n.value!=len(data):
            error=TaskError('FS_PARTIAL_WRITE','Yeni dosyada kısmi etki olabilir; dosya otomatik silinmedi.')
            error.bytes_written=n.value;raise error
        return n.value
