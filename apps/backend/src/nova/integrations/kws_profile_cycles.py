"""Offline opt-in current-thread cycle probe; cycles hiçbir zaman ms'ye çevrilmez."""
import sys
import threading


def windows_query():
    import ctypes
    from ctypes import wintypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.GetCurrentThread.argtypes=[];kernel.GetCurrentThread.restype=wintypes.HANDLE
    kernel.QueryThreadCycleTime.argtypes=[wintypes.HANDLE,ctypes.POINTER(ctypes.c_ulonglong)]
    kernel.QueryThreadCycleTime.restype=wintypes.BOOL
    def query():
        value=ctypes.c_ulonglong()
        if not kernel.QueryThreadCycleTime(kernel.GetCurrentThread(),ctypes.byref(value)):
            raise OSError(ctypes.get_last_error())
        return value.value
    return query


class ThreadCycles:
    def __init__(self,enabled=False,platform=None,factory=windows_query):
        self.enabled=enabled;self.status='disabled';self.query=None
        self.thread_id=threading.get_native_id();self.reads=self.failures=0
        if not enabled:return
        if (sys.platform if platform is None else platform)!='win32':
            self.status='unsupported';return
        try:self.query=factory();self.status='ready'
        except MemoryError:raise
        except Exception:self.status='api_unavailable';self.failures+=1

    def read(self):
        if self.status!='ready':return None
        if threading.get_native_id()!=self.thread_id:
            self.status='wrong_thread';self.failures+=1;return None
        self.reads+=1
        try:
            value=self.query()
            if type(value) is not int or not 0<=value<2**64:raise ValueError()
            return value
        except MemoryError:raise
        except Exception:
            self.status='api_failed';self.failures+=1;return None

    def delta(self,start,end):
        if start is None or end is None:return None
        if end<start:
            self.status='counter_regressed';self.failures+=1;return None
        return end-start

    def summary(self):
        return dict(enabled=self.enabled,status=self.status,reads=self.reads,failures=self.failures,
            calling_thread_native_id=self.thread_id,units='raw_cycles',
            scope='Calling thread only, includes probe/wrapper cost; not all ONNX workers; no ms conversion')
