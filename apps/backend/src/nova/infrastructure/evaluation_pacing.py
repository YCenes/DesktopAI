"""Evaluation-only completion-to-next-dispatch pacing; never retries requests."""
import math
import time


class RequestPacer:
    def __init__(self, interval_seconds=20, documented_retry_after_seconds=0, *, monotonic=time.monotonic, sleep=time.sleep):
        for value in (interval_seconds,documented_retry_after_seconds):
            if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=86400:raise ValueError('EVAL_PACING_INVALID')
        if interval_seconds<20:raise ValueError('EVAL_PACING_BELOW_MINIMUM')
        self.interval=max(interval_seconds,documented_retry_after_seconds)
        self.clock,self.sleep=monotonic,sleep
        self.next_submission=None

    def completed(self, retry_after_seconds=None):
        hint=0 if retry_after_seconds is None else retry_after_seconds
        if type(hint) not in (int,float) or not math.isfinite(hint) or not 0<=hint<=86400:raise ValueError('EVAL_RETRY_AFTER_UNUSABLE')
        self.next_submission=self.clock()+max(self.interval,hint)

    def wait(self):
        start=self.clock()
        while self.next_submission is not None:
            remaining=self.next_submission-self.clock()
            if remaining<=0:break
            self.sleep(min(1.0,remaining))
        return round((self.clock()-start)*1000,4)
