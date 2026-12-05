"""Çevrimdışı, yan etkisiz politika karşılaştırması. Üretim tarafından kullanılmaz."""
import math

STAGES = ('wake_load', 'wake_listening', 'wake_shutdown', 'stt_load', 'stt', 'stt_idle',
          'tts_load', 'tts', 'playback', 'speech_shutdown', 'wake_resume', 'complete_cycle')


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def legacy(available, trigger, enabled):
    if not number(available): return 'UNKNOWN_BLOCK'
    if trigger == 'enable': return 'BLOCK' if available < 384 else 'ALLOW'
    if trigger == 'tick' and enabled: return 'CRITICAL_OFF' if available < 192 else 'ALLOW'
    return 'NOT_APPLICABLE'


def admission(sample, requirement, now_ms, profile):
    """RSS düşülmez. Rezerv/marj/envelope yalnız verilen deney profiline aittir."""
    try:
        age = now_ms-sample['monotonic_ms']
        values = [sample[k] for k in ('available_mib','commit_total_mib','commit_limit_mib','commit_headroom_mib')]
        keys = ('reserve_physical_mib','reserve_commit_mib','margin_physical_mib','margin_commit_mib','max_age_ms')
        if (sample['valid'] is not True or sample['reason'] != 'ok' or not all(map(number, values))
                or not number(age) or not all(number(profile[k]) for k in keys)
                or age > profile['max_age_ms'] or not number(sample['duration_ms'])
                or sample['duration_ms'] > min(1000,profile['max_age_ms'])
                or abs(values[2]-values[1]-values[3]) > .000001):
            return 'UNKNOWN_BLOCK'
        physical, commit = requirement['physical_increment_mib'], requirement['commit_increment_mib']
        if not number(physical) or not number(commit): return 'UNKNOWN_BLOCK'
        if values[0] < profile['reserve_physical_mib'] or values[3] < profile['reserve_commit_mib']:
            return 'RESERVE_BLOCK'
        if (values[0] < profile['reserve_physical_mib']+profile['margin_physical_mib']+physical
                or values[3] < profile['reserve_commit_mib']+profile['margin_commit_mib']+commit):
            return 'DEFER_NEW_LOAD'
        return 'ALLOW'
    except (KeyError, TypeError):
        return 'UNKNOWN_BLOCK'


def replay(cases, profile):
    if not isinstance(profile,dict):raise ValueError('Deney profili nesne olmalı.')
    if not isinstance(cases,list) or len(cases)>10000: raise ValueError('En fazla10000 vaka.')
    rows=[]
    for index,case in enumerate(cases):
        if (set(case)-{'stage','path','trigger','enabled','now_ms','snapshot','after_release'}
                or case.get('stage') not in STAGES or case.get('path') not in ('cold','warm')
                or case.get('trigger') not in ('enable','tick') or type(case.get('enabled')) is not bool):
            raise ValueError('İzinli aşama/yol/tetik bilgisi gerekir; serbest içerik kabul edilmez.')
        requirements = profile.get('envelopes',{}).get(case['stage'],{}).get(case['path'],{})
        before=case.get('snapshot') or {}
        now=case.get('now_ms')
        rows.append(dict(index=index,stage=case['stage'],path=case['path'],
            legacy=legacy(before.get('available_mib') if before.get('valid') else None,case['trigger'],case['enabled']),
            proposed=admission(before,requirements,now,profile),
            after_release=admission(case.get('after_release') or {},
                profile.get('released_envelopes',{}).get(case['stage'],{}).get(case['path'],{}),now,profile)))
    return dict(kind='offline_policy_replay',production_policy_changed=False,calibrated=False,rows=rows)
