"""Sabit boyutlu sayaçlar; callback içinde IO/log/IPC veya model çağrısı yapmaz."""
import time
from nova.domain.kws_audio import COUNTERS,TIMINGS,CONTEXT_FIELDS


class AudioCounters:
    def __init__(self,rate,channels,clock=time.perf_counter,thread_clock=time.thread_time,process_clock=time.process_time):
        self.clock=clock;self.started=clock();self.utc_ms=time.time_ns()//1000000
        self.thread_clock=thread_clock;self.process_clock=process_clock
        self.inflight=self.error_feed=None;self.feed_sequence=0
        self.context={k:None for k in CONTEXT_FIELDS}
        self.last_callback=None;self.first_error=None;self.hist=[0]*7;self.stage='starting'
        self.v={k:0 for k in COUNTERS+TIMINGS}
        self.v.update(rate=rate,channels=channels,queue_capacity=8)

    def fail(self,kind,stage):
        if self.first_error is None:
            self.first_error=(kind,stage,(self.clock()-self.started)*1000,self.stage)
            self.error_feed=self.inflight
            if stage in ('callback','queue') and self.last_callback is not None:
                self.context['error_callback_start_ms']=(self.last_callback-self.started)*1000

    def callback(self,frames):
        now=self.clock();self.v['callback_count']+=1;self.v['produced_frames']+=frames
        if self.last_callback is not None:
            self.v['callback_gap_max_ms']=max(self.v['callback_gap_max_ms'],(now-self.last_callback)*1000)
        self.last_callback=now
        return now

    def callback_end(self,start):
        end=self.clock();ms=(end-start)*1000;c=self.context
        if ms>=self.v['callback_max_ms']:
            self.v['callback_max_ms']=ms
            c.update(max_callback_start_ms=(start-self.started)*1000,max_callback_end_ms=(end-self.started)*1000)
        if c['error_callback_start_ms']==(start-self.started)*1000:
            c['error_callback_end_ms']=(end-self.started)*1000

    def feed(self,engine,samples,replay=False):
        start=self.clock();thread_start=self.thread_clock();process_start=self.process_clock()
        self.feed_sequence+=1
        ticket=(self.feed_sequence,start,thread_start,process_start);self.inflight=ticket
        try:return engine.feed(samples)
        finally:
            end=self.clock();self.inflight=None
            ms=(end-start)*1000;v=self.v;c=self.context
            thread_ms=max(0.,(self.thread_clock()-thread_start)*1000)
            process_ms=max(0.,(self.process_clock()-process_start)*1000)
            v['feed_count']+=1;v['feed_ms_sum']+=ms
            if ms>=v['feed_ms_max']:
                v['feed_ms_max']=ms
                c.update(max_feed_start_ms=(start-self.started)*1000,max_feed_end_ms=(end-self.started)*1000,
                         max_feed_thread_ms=thread_ms,max_feed_process_ms=process_ms)
            if self.error_feed is ticket and (start-self.started)*1000<=self.first_error[2]<=(end-self.started)*1000:
                c.update(overlap_feed_seq=ticket[0],overlap_feed_start_ms=(start-self.started)*1000,
                         overlap_feed_end_ms=(end-self.started)*1000,overlap_feed_wall_ms=ms,
                         overlap_feed_thread_ms=thread_ms,overlap_feed_process_ms=process_ms)
            self.hist[next((i for i,limit in enumerate((1,5,10,20,50,100)) if ms<=limit),6)]+=1
            if replay:v['replay_feed_count']+=1

    def sample(self,depth,final=False):
        # Canlı callback sayımları yaklaşık snapshot; final stream kapandıktan sonra alınır.
        v=self.v.copy();v['queue_depth']=depth;v['queue_high_water']=max(v['queue_high_water'],depth)
        v.update(feed_hist=self.hist.copy(),timing_context=self.context.copy(),elapsed_ms=(self.clock()-self.started)*1000,final=final,
                 first_error_kind=None,first_error_stage=None,consumer_stage_at_error=None,first_error_ms=None,first_error_utc_ms=None)
        if self.first_error:
            kind,stage,ms,consumer=self.first_error
            v.update(first_error_kind=kind,first_error_stage=stage,consumer_stage_at_error=consumer,first_error_ms=ms,first_error_utc_ms=self.utc_ms+int(ms))
        return v
