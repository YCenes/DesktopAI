"""Dar Core Audio MTA adapter; capture/stream/shell açmaz."""
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
import hashlib
import math
import sys
import uuid
from nova.domain.tasks import TaskError

def audio_error(code='AUDIO_UNAVAILABLE'):
    return TaskError(code,'Sistem çıkış aygıtı güvenle okunamadı veya değiştirilemedi. Otomatik tekrar yapılmadı.',409)

def guid(text):return (c.c_ubyte*16).from_buffer_copy(uuid.UUID(text).bytes_le)

def checked(result):
    if result<0:raise audio_error()

class Endpoint:
    def __init__(self,pointer,reference):self.pointer=pointer;self.reference=reference
    def invoke(self,index,argtypes,*args):
        table=c.cast(self.pointer,c.POINTER(c.POINTER(c.c_void_p))).contents
        method=c.WINFUNCTYPE(c.c_long,c.c_void_p,*argtypes)(table[index])
        checked(method(self.pointer,*args))
    def read(self):
        volume=c.c_float();muted=w.BOOL()
        self.invoke(9,[c.POINTER(c.c_float)],c.byref(volume))
        self.invoke(15,[c.POINTER(w.BOOL)],c.byref(muted))
        if not math.isfinite(volume.value) or not 0<=volume.value<=1:raise audio_error()
        return round(volume.value*100,4),bool(muted.value)
    def set_volume(self,percent):self.invoke(7,[c.c_float,c.c_void_p],percent/100,None)
    def set_mute(self,muted):self.invoke(14,[w.BOOL,c.c_void_p],muted,None)

class CoreAudio:
    @contextmanager
    def endpoint(self):
        if sys.platform!='win32':raise audio_error()
        ole=c.WinDLL('ole32.dll',winmode=0x800)
        ole.CoInitializeEx.argtypes=[c.c_void_p,w.DWORD];ole.CoInitializeEx.restype=c.c_long
        ole.CoCreateInstance.argtypes=[c.c_void_p,c.c_void_p,w.DWORD,c.c_void_p,c.POINTER(c.c_void_p)];ole.CoCreateInstance.restype=c.c_long
        ole.CoTaskMemFree.argtypes=[c.c_void_p]
        ole.CoUninitialize.restype=None
        checked(ole.CoInitializeEx(None,0));pointers=[]
        def call(pointer,index,argtypes,*args):
            return Endpoint(pointer,'').invoke(index,argtypes,*args)
        try:
            enumerator=c.c_void_p()
            checked(ole.CoCreateInstance(c.byref(guid('bcde0395-e52f-467c-8e3d-c4579291692e')),None,1,c.byref(guid('a95664d2-9614-4f35-a746-de8db63617e6')),c.byref(enumerator)))
            if not enumerator:raise audio_error()
            pointers.append(enumerator)
            device=c.c_void_p();call(enumerator,4,[c.c_int,c.c_int,c.POINTER(c.c_void_p)],0,1,c.byref(device));pointers.append(device)
            if not device:raise audio_error()
            raw=c.c_void_p()
            try:
                call(device,5,[c.POINTER(c.c_void_p)],c.byref(raw))
                if not raw:raise audio_error()
                text=c.wstring_at(raw)
                if not 1<=len(text)<=4096:raise audio_error()
                reference=hashlib.sha256(text.encode()).hexdigest()
            finally:
                if raw:ole.CoTaskMemFree(raw)
            volume=c.c_void_p();call(device,3,[c.c_void_p,w.DWORD,c.c_void_p,c.POINTER(c.c_void_p)],c.byref(guid('5cdf2c82-841e-4546-9722-0cf74078229a')),1,None,c.byref(volume));pointers.append(volume)
            if not volume:raise audio_error()
            yield Endpoint(volume,reference)
        except TaskError:raise
        except Exception:raise audio_error() from None
        finally:
            cleanup_failed=False
            try:
                for pointer in reversed(pointers):
                    if pointer:
                        try:
                            table=c.cast(pointer,c.POINTER(c.POINTER(c.c_void_p))).contents
                            c.WINFUNCTYPE(w.ULONG,c.c_void_p)(table[2])(pointer)
                        except Exception:cleanup_failed=True
            finally:ole.CoUninitialize()
            if cleanup_failed:raise audio_error()
