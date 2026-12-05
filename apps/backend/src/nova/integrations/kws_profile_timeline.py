"""Yalnız offline profiler: bounded numeric timeline, callback'te kaynak sorgusu yok."""
from collections import deque
import threading
import time

STAGES = frozenset(('model_load fixture_prepare reset replay_total engine_feed '
    'native_accept native_ready native_decode native_result native_create native_result_reset '
    'injected_consumer_wait complete_feed queue_get_wait').split())


class ResourceSampler:
    """Consumer dışı seyrek snapshot; page-fault total hard/soft ayrımı değildir."""
    def __init__(self, sample, interval=.5, limit=32):
        self.sample = sample
        self.interval = interval
        self.rows = deque(maxlen=limit)
        self.sequence = 0
        self.stop = threading.Event()
        self.thread = None

    def start(self):
        def run():
            while not self.stop.is_set():
                started = time.perf_counter()
                try:
                    row = self.sample()
                except Exception:
                    row = dict(valid=False)
                self.sequence += 1
                self.rows.append(dict(sample_id=self.sequence, monotonic_s=started,
                    duration_ms=(time.perf_counter()-started)*1000, **row))
                self.stop.wait(self.interval)
        self.thread = threading.Thread(target=run, name='can-offline-resource', daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(2)
            if self.thread.is_alive():
                raise RuntimeError('RESOURCE_SAMPLER_ACTIVE')

    def latest(self):
        return self.rows[-1] if self.rows else None


class Timeline:
    """En fazla256recent +4×17window event; pre/post sekizer completion event."""
    def __init__(self, capacity=128, threshold_ms=80, windows=4, clock=time.perf_counter):
        self.capacity, self.threshold, self.window_limit = capacity, threshold_ms, windows
        self.clock = clock
        self.started = clock()
        self.recent = deque(maxlen=capacity or 1)
        self.windows = deque(maxlen=windows or 1)
        self.total = self.triggers = self.evicted_windows = self.span = 0
        self.outlier_events=self.coalesced=self.startup_count=0
        self.last_unretained_group=None
        self.startup=deque(maxlen=4)
        self.queue = lambda: dict(depth=None, high_water=None, oldest_age_ms=None)
        self.resource = lambda: None

    def begin(self):
        if not self.capacity:
            return None
        self.span += 1
        return dict(span_id=self.span, queue_before=self.queue(), resource_before=self.resource())

    @staticmethod
    def append(window,row):
        if window['events'] and window['events'][-1]['event_id']==row['event_id']:return
        window['events'].append(row)
        if len(window['events'])>window['prefix_count']+8:
            del window['events'][window['prefix_count']]

    def record(self, stage, start, durations, context, opened=None,thread_cycles=None,cycle_status='disabled'):
        if not self.capacity:
            return
        if stage not in STAGES:
            raise ValueError('Geçersiz offline timeline stage.')
        opened = opened or self.begin()
        self.total += 1
        start_ms=(start-self.started)*1000
        row = dict(event_id=self.total, stage=stage,
            start_ms=start_ms, end_ms=start_ms+durations[0],
            wall_ms=durations[0], thread_ms=durations[1], process_ms=durations[2],
            **context, **opened, queue_after=self.queue(), resource_after=self.resource(),
            thread_cycles=thread_cycles,cycle_status=cycle_status)
        row['phase']=context.get('phase','runtime')
        if row['phase'] not in ('startup','runtime'):raise ValueError('Geçersiz diagnostic phase.')
        # Önceki trigger'ların post-context'i: overlap'ler aynı event_id ile görünür.
        for window in self.windows:
            if window['remaining']:
                self.append(window,row)
                window['remaining'] -= 1
            if (row.get('feed_id',0)>0 and window['group']==('feed',row['feed_id'])
                    and stage.startswith('native_')):
                native=window['native_representative']
                if native is None or row['wall_ms']>native['wall_ms']:window['native_representative']=row
        if durations[0] > self.threshold:
            if row['phase']=='startup':
                self.startup_count+=1;self.startup.append(row)
            else:
                self.outlier_events+=1
                # feed_id=0 means no active feed; do not merge stale invocation context.
                key=('feed',row['feed_id']) if row.get('feed_id',0)>0 else ('span',row['span_id'])
                existing=next((w for w in self.windows if w['group']==key),None)
                if not self.window_limit:
                    if key==self.last_unretained_group:self.coalesced+=1
                    else:self.triggers+=1
                    self.last_unretained_group=key
                elif existing is not None:
                    self.coalesced+=1;existing['trigger_count']+=1;existing['remaining']=8
                    self.append(existing,row)
                    if row['wall_ms']>existing['representative']['wall_ms']:existing['representative']=row
                    native=existing['native_representative']
                    if stage.startswith('native_') and (native is None or row['wall_ms']>native['wall_ms']):
                        existing['native_representative']=row
                else:
                    self.triggers+=1
                    if self.window_limit:
                        if len(self.windows)==self.window_limit:self.evicted_windows+=1
                        pre=list(self.recent)[-8:]
                        natives=[r for r in [*pre,row] if r.get('feed_id',0)>0
                            and r.get('feed_id')==row.get('feed_id') and r['stage'].startswith('native_')]
                        self.windows.append(dict(trigger_event_id=self.total,remaining=8,group=key,
                            trigger_count=1,representative=row,native_representative=max(natives,key=lambda r:r['wall_ms'],default=None),
                            prefix_count=len(pre)+1,events=[*pre,row]))
        self.recent.append(row)

    def summary(self):
        return dict(enabled=bool(self.capacity), capacity=self.capacity, threshold_ms=self.threshold,
            origin_monotonic_s=self.started,
            window_limit=self.window_limit, events_total=self.total,
            recent_evicted=max(0, self.total-self.capacity), triggers=self.triggers,
            windows_evicted=self.evicted_windows, recent=list(self.recent), windows=list(self.windows),
            runtime_outlier_events=self.outlier_events,coalesced_outlier_events=self.coalesced,
            startup_outlier_count=self.startup_count,startup_outliers=list(self.startup),
            coverage='Python call brackets; native reset/locks/GIL reacquisition remain opaque',
            queue_coverage='consumer snapshots; no callback diagnostics; no queue for unpaced runs')
