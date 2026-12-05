"""Typed local outcomes and closed V3 recovery syntax. No OS/provider access."""
from dataclasses import dataclass,asdict
from enum import Enum
import math
import re
from nova.domain.tasks import TaskError,identifier
from nova.domain.planning import READ_TOOLS,KINDS
from nova.domain.system_tools import argument_type,valid_arguments
from nova.domain.plans import measurement
from dataclasses import fields

class Outcome(str,Enum):
    COMPLETED='completed'
    MISSING='missing'
    PERMISSION='permission_denied'
    TRANSIENT='transient_read'
    TERMINAL='terminal_failure'
    UNAVAILABLE='unavailable'
    CANCELLED='cancelled'
    SESSION='session_expired'
    TIMEOUT='timeout'
    UNKNOWN='unknown'

@dataclass(frozen=True)
class Observation:
    step_id:str
    outcome:Outcome
    reason:str

class ResultObserver:
    def observe(self,step,child,native_completed=False):
        if child is None:return Observation(step['step_id'],Outcome.MISSING,'not_executed')
        status=child['status'];code=child.get('error_code') or ''
        if code in ('SESSION_EXPIRED','TASK_SESSION_INVALID','RECOVERY_REQUIRED'):kind=Outcome.SESSION
        elif status=='unknown' or code=='OUTCOME_UNKNOWN':kind=Outcome.UNKNOWN
        elif status=='cancelled' or child.get('cancel_requested'):kind=Outcome.CANCELLED
        elif 'TIMEOUT' in code:kind=Outcome.TIMEOUT
        elif code=='SYSTEM_PERMISSION_DENIED':kind=Outcome.PERMISSION
        elif status=='succeeded':
            try:measurement(child.get('result'),KINDS[step['tool_id']]);kind=Outcome.COMPLETED
            except (ValueError,TypeError,KeyError):kind=Outcome.UNAVAILABLE
        elif status=='failed' and code=='CPU_SAMPLE_INVALID' and native_completed:kind=Outcome.TRANSIENT
        else:kind=Outcome.TERMINAL
        return Observation(step['step_id'],kind,code or kind.value)

def invalid():raise TaskError('RECOVERY_INVALID','Devam sözleşmesi doğrulanamadı; yürütülmedi.',422)

def validate_recovery_spec(s):
    try:
        if type(s) is not dict or set(s)!={'schema_version','plan_id','goal','template','drive','threshold','steps','recovery'}:invalid()
        if type(s['schema_version']) is not int or s['schema_version']!=3 or s['template']!='recovery_read' or s['drive'] is not None or s['threshold'] is not None:invalid()
        identifier(s['plan_id'])
        if type(s['goal']) is not str or not 1<=len(s['goal'])<=500:invalid()
        r=s['recovery']
        if type(r) is not dict or set(r)!={'root_plan_id','root_revision','root_spec_sha256','policy_version','reason','retained'}:invalid()
        if r['reason'] not in ('permission_restored','transient_read'):invalid()
        identifier(r['root_plan_id'])
        if r['root_plan_id']==s['plan_id'] or type(r['root_revision']) is not int or not 0<=r['root_revision']<=2**53-2:invalid()
        if type(r['root_spec_sha256']) is not str or not re.fullmatch('[a-f0-9]{64}',r['root_spec_sha256']):invalid()
        if type(r['policy_version']) is not str or not re.fullmatch('[a-zA-Z0-9_.:-]{1,128}',r['policy_version']):invalid()
        if type(r['retained']) is not list or len(r['retained'])>3:invalid()
        ids=set()
        for ref in r['retained']:
            if type(ref) is not dict or set(ref)!={'step_id','task_id','result_sha256'} or ref['step_id'] in ids:invalid()
            if ref['step_id'] not in ('cpu','memory','power','disk','apps','s1','s2','s3','s4'):invalid()
            identifier(ref['task_id'])
            if type(ref['result_sha256']) is not str or not re.fullmatch('[a-f0-9]{64}',ref['result_sha256']):invalid()
            ids.add(ref['step_id'])
        if type(s['steps']) is not list or not 1<=len(s['steps'])<=4:invalid()
        previous=[];tools=set()
        for step in s['steps']:
            if type(step) is not dict or set(step)!={'step_id','tool_id','arguments','depends_on','condition'}:invalid()
            sid=step['step_id'];tool=step['tool_id']
            if sid not in ('cpu','memory','power','disk','apps','s1','s2','s3','s4') or sid in ids or sid in previous or tool not in READ_TOOLS or tool in tools or step['condition'] is not None:invalid()
            args=step['arguments'];deps=step['depends_on']
            if type(args) is not dict or set(args)!={f.name for f in fields(argument_type(tool))} or not valid_arguments(tool,argument_type(tool)(**args)):invalid()
            if type(deps) is not list or len(deps)>3 or any(type(d) is not str or d not in previous for d in deps) or len(set(deps))!=len(deps):invalid()
            previous.append(sid);tools.add(tool)
    except (ValueError,TypeError,KeyError):invalid()
    return s
