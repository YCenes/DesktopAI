"""Only the standard Retry-After header; no raw header persistence."""
from datetime import datetime,timezone
from email.utils import parsedate_to_datetime
import math
import re


def retry_after_observation(value, now=None):
    result=dict(retry_after_status='absent',retry_after_seconds=None)
    if value is None:return result
    result['retry_after_status']='invalid'
    if type(value) is not str or len(value)>128 or '\r' in value or '\n' in value:return result
    value=value.strip()
    try:
        if re.fullmatch(r'[0-9]+',value):seconds=int(value)
        else:
            stamp=parsedate_to_datetime(value)
            if stamp.tzinfo is None:return result
            seconds=max(0,math.ceil((stamp-(now or datetime.now(timezone.utc))).total_seconds()))
        if seconds>86400:return dict(retry_after_status='exceeds_wait_bound',retry_after_seconds=None)
        return dict(retry_after_status='valid',retry_after_seconds=seconds)
    except (ValueError,TypeError,OverflowError):return result
