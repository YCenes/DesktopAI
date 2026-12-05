"""Salt okunur Windows sayaçları. Guard/policy kararı veya ses erişimi içermez."""
import ctypes
from ctypes import wintypes
import math
from functools import lru_cache
import sys
import time

MIB = 1048576


class PerformanceInformation(ctypes.Structure):
    _fields_ = [('cb', wintypes.DWORD)] + [(name, ctypes.c_size_t) for name in (
        'CommitTotal', 'CommitLimit', 'CommitPeak', 'PhysicalTotal', 'PhysicalAvailable',
        'SystemCache', 'KernelTotal', 'KernelPaged', 'KernelNonpaged', 'PageSize')
    ] + [(name, wintypes.DWORD) for name in ('HandleCount', 'ProcessCount', 'ThreadCount')]


@lru_cache(maxsize=1)
def _api():
    if sys.platform != 'win32':
        raise OSError('Windows sayacı kullanılamıyor.')
    function = ctypes.WinDLL('psapi.dll', use_last_error=True, winmode=0x00000800).GetPerformanceInfo
    function.argtypes = [ctypes.POINTER(PerformanceInformation), wintypes.DWORD]
    function.restype = wintypes.BOOL
    return function


def native_counters():
    function = _api()
    info = PerformanceInformation()
    info.cb = ctypes.sizeof(info)
    if not function(ctypes.byref(info), info.cb):
        raise OSError('Windows bellek sayacı okunamadı.')
    return info


def snapshot(read=native_counters, clock=time.monotonic):
    start = clock()
    result = dict(utc_ms=time.time_ns() // 1000000, monotonic_ms=start * 1000,
                  duration_ms=0., valid=False, reason='api_failed', available_mib=None,
                  commit_total_mib=None, commit_limit_mib=None, commit_headroom_mib=None)
    try:
        raw = read()
        values = [raw.PageSize, raw.PhysicalTotal, raw.PhysicalAvailable, raw.CommitTotal, raw.CommitLimit]
        if (any(type(v) is not int or v < 0 for v in values) or raw.PageSize == 0
                or raw.PhysicalTotal == 0 or raw.CommitLimit == 0
                or raw.PhysicalAvailable > raw.PhysicalTotal or raw.CommitTotal > raw.CommitLimit):
            result['reason'] = 'invalid_counters'
        else:
            result.update(valid=True, reason='ok', available_mib=raw.PhysicalAvailable * raw.PageSize / MIB,
                          commit_total_mib=raw.CommitTotal * raw.PageSize / MIB,
                          commit_limit_mib=raw.CommitLimit * raw.PageSize / MIB,
                          commit_headroom_mib=(raw.CommitLimit-raw.CommitTotal) * raw.PageSize / MIB)
    except Exception:
        pass  # Ölçüm hatası karar/guard koduna taşınmaz; null ve validity korunur.
    result['duration_ms'] = max(0., (clock()-start)*1000)
    if result['duration_ms'] > 1000:
        result.update(valid=False, reason='stale')
    return result


def fresh(sample, now_ms, max_age_ms):
    """Replay kullanımı için; eşik bellek limiti değil ölçüm yaşıdır."""
    try:
        age = now_ms-sample['monotonic_ms']
        return (sample['valid'] is True and math.isfinite(age) and 0 <= age <= max_age_ms
                and 0 <= sample['duration_ms'] <= max_age_ms)
    except (KeyError, TypeError):
        return False


def process_counters(pid, ps=None):
    result = dict(rss_mib=None, private_commit_mib=None, valid=False)
    try:
        if ps is None:
            import psutil as ps
        memory = ps.Process(pid).memory_info()
        rss, private = memory.rss, getattr(memory, 'private', None)
        if type(rss) is int and rss >= 0:
            result['rss_mib'] = rss/MIB
        if type(private) is int and private >= 0:
            result['private_commit_mib'] = private/MIB
        result['valid'] = result['rss_mib'] is not None and result['private_commit_mib'] is not None
    except Exception:
        pass
    return result
