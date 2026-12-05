"""Kapalı KWS sayısal tanılama sözleşmesi; audio, OS ve framework bağımlılığı yok."""
import math

COUNTERS=('rate','channels','queue_capacity','queue_depth','queue_high_water','callback_count',
    'produced_frames','enqueued_frames','consumed_frames','rejected_frames','native_input_overflows',
    'native_status_count','native_status_mask','queue_full_count','oversize_count','feed_count','reset_count','replay_feed_count')
TIMINGS=('callback_max_ms','callback_gap_max_ms','feed_ms_sum','feed_ms_max','consumer_ms_max',
    'queue_delay_ms_max','replay_ms_max','elapsed_ms')
ERROR_KINDS=('native_input_overflow','native_status','packet_size','queue_full','capture_error')
ERROR_STAGES=('callback','queue','capture')
CONSUMER_STAGES=('starting','waiting','conversion','reset_replay','inference','idle')
CONTEXT_FIELDS=('max_feed_start_ms','max_feed_end_ms','max_feed_thread_ms','max_feed_process_ms',
    'max_callback_start_ms','max_callback_end_ms','error_callback_start_ms','error_callback_end_ms',
    'overlap_feed_seq','overlap_feed_start_ms','overlap_feed_end_ms','overlap_feed_wall_ms',
    'overlap_feed_thread_ms','overlap_feed_process_ms')


def valid_context(v):
    if not isinstance(v,dict) or set(v)!=set(CONTEXT_FIELDS):return False
    if any(n is not None and (type(n) not in (int,float) or not math.isfinite(n) or not 0<=n<=2**53-1) for n in v.values()):return False
    if v['overlap_feed_seq'] is not None and (type(v['overlap_feed_seq']) is not int or v['overlap_feed_seq']<1):return False
    for prefix in ('max_feed','max_callback','error_callback','overlap_feed'):
        a,b=v[prefix+'_start_ms'],v[prefix+'_end_ms']
        if b is not None and (a is None or b<a):return False
    return True


def valid_sample(v):
    keys=set(COUNTERS+TIMINGS+('feed_hist','first_error_kind','first_error_stage','consumer_stage_at_error','first_error_ms','first_error_utc_ms','final'))
    if not isinstance(v,dict):return False
    # Önceki native kayıtlar timing_context olmadan da aynı katı sözleşmeyle okunur.
    if 'timing_context' in v:
        if not valid_context(v['timing_context']):return False
        keys.add('timing_context')
    if set(v)!=keys:return False
    if any(type(v[k]) is not int or not 0<=v[k]<=2**53-1 for k in COUNTERS):return False
    if any(type(v[k]) not in (int,float) or not math.isfinite(v[k]) or not 0<=v[k]<=2**53-1 for k in TIMINGS):return False
    if v['rate'] not in (16000,22050,24000,32000,44100,48000) or v['channels']!=1 or v['queue_capacity']!=8:return False
    if not 0<=v['queue_depth']<=v['queue_high_water']<=8 or v['native_status_mask']>31 or type(v['final']) is not bool:return False
    h=v['feed_hist']
    if not isinstance(h,list) or len(h)!=7 or any(type(n) is not int or not 0<=n<=2**53-1 for n in h):return False
    if sum(h)!=v['feed_count']:return False
    if v['first_error_kind'] is None:
        return all(v[k] is None for k in ('first_error_stage','consumer_stage_at_error','first_error_ms','first_error_utc_ms'))
    return (v['first_error_kind'] in ERROR_KINDS and v['first_error_stage'] in ERROR_STAGES
        and v['consumer_stage_at_error'] in CONSUMER_STAGES
        and type(v['first_error_ms']) in (int,float) and math.isfinite(v['first_error_ms'])
        and 0<=v['first_error_ms']<=v['elapsed_ms'] and type(v['first_error_utc_ms']) is int and v['first_error_utc_ms']>=0)
