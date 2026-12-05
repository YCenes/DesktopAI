"""Dar, framework bağımsız A/B/C plan sözleşmesi. Plan yetki değildir."""
import re
import math
import json
from dataclasses import asdict,is_dataclass,fields
from typing import get_type_hints,get_origin,get_args,Literal,Union
from types import UnionType
from nova.domain.text import normalize_text, matching_text
from nova.domain.tasks import TaskError, identifier

TOOLS = {'cpu':'windows.get_cpu_info','memory':'windows.get_memory_info',
         'power':'windows.get_power_status','disk':'windows.get_disk_usage','apps':'windows.list_visible_apps'}
from nova.domain.planning import KINDS
TEMPLATES = ('system_overview','performance_assessment','memory_condition')
TERMINAL = frozenset(('completed','partially_completed','failed','cancelled','unknown'))

def valid_result(result,tool):
    """Malformed adapter results must not poison the existing JSON history."""
    from nova.domain.system_tools import SystemDetails
    def typed(value,hint):
        origin=get_origin(hint);args=get_args(hint)
        if origin is Literal:return any(type(value) is type(a) and value==a for a in args)
        if origin in (Union,UnionType):return any(typed(value,t) for t in args)
        if origin is tuple:return type(value) is tuple and len(value)<=64 and all(typed(v,args[0]) for v in value)
        if hint is type(None):return value is None
        if hint is float:return type(value) in (int,float) and math.isfinite(value) and 0<=value<=2**53-1
        if hint is int:return type(value) is int and 0<=value<=2**53-1
        if hint is str:return type(value) is str and 1<=len(value)<=64 and not any(ord(c)<32 for c in value)
        if hint is bool:return type(value) is bool
        if isinstance(hint,type) and is_dataclass(hint):
            return type(value) is hint and all(typed(getattr(value,f.name),get_type_hints(hint)[f.name]) for f in fields(hint))
        return False
    d=result.details
    if type(d) is not SystemDetails or not typed(d,SystemDetails):return False
    data=asdict(d)['data'];kind=KINDS.get(tool)
    if data['kind']!=kind:return False
    if kind in ('cpu','system') and len(data['architecture'])>32:return False
    if kind in ('cpu','memory') and data['utilization_percent'] is not None and not 0<=data['utilization_percent']<=100:return False
    if kind in ('cpu','system') and (not 1<=data['logical_processors']<=4096 or data['physical_cores'] is not None and not 1<=data['physical_cores']<=4096):return False
    if kind=='audio' and (not re.fullmatch('[a-f0-9]{64}',data['endpoint_ref']) or not 0<=data['percent']<=100):return False
    if kind=='memory' and (data['total_bytes']<=0 or data['available_bytes']>data['total_bytes'] or data['used_bytes']!=data['total_bytes']-data['available_bytes']):return False
    if kind=='disk' and (not re.fullmatch('[A-Z]',data['drive']) or data['available_to_user_bytes']>data['caller_capacity_bytes']):return False
    if kind=='power' and data['percent'] is not None and data['percent']>100:return False
    if kind=='apps' and any(not re.fullmatch(r'[^\x00-\x1f/\\:]{1,64}',a['observed_name']) for a in data['apps']):return False
    return True

def measurement(result,kind):
    if type(result) is not dict or result.get('status')!='succeeded':raise ValueError('Result unavailable')
    details=result.get('details')
    if type(details) is not dict or details.get('completion')!='system_snapshot' or details.get('availability')!='available':raise ValueError('Measurement unavailable')
    data=details.get('data')
    if type(data) is not dict or data.get('kind')!=kind:raise ValueError('Measurement kind mismatch')
    if kind in ('cpu','memory'):
        n=data.get('utilization_percent')
        if type(n) not in (int,float) or not math.isfinite(n) or not 0<=n<=100:raise ValueError('Measurement number invalid')
    return data

def goal_request(text):
    from nova.domain.skills import match_goal
    return match_goal(text)

def steps_for(template,drive,threshold):
    from nova.domain.skills import legacy_steps
    return legacy_steps(template,drive,threshold)

def validate_spec(spec):
    if type(spec) is dict and type(spec.get('schema_version')) is int and spec['schema_version']==6:
        from nova.domain.instruction_skills import validate_spec as instruction_spec
        return instruction_spec(spec)
    if type(spec) is dict and type(spec.get('schema_version')) is int and spec['schema_version']==5:
        from nova.domain.skills import validate_imported_spec
        return validate_imported_spec(spec)
    if type(spec) is dict and type(spec.get('schema_version')) is int and spec['schema_version']==4:
        from nova.domain.skills import validate_skill_spec
        return validate_skill_spec(spec)
    if type(spec) is dict and type(spec.get('schema_version')) is int and spec['schema_version']==3:
        from nova.domain.recovery import validate_recovery_spec
        return validate_recovery_spec(spec)
    if type(spec) is dict and type(spec.get('schema_version')) is int and spec['schema_version']==2:
        from nova.domain.planning import validate_steps,VERSION
        try:
            if set(spec)!={'schema_version','plan_id','goal','template','drive','threshold','steps','provenance'} or spec['template']!='dynamic_read' or spec['drive'] is not None or spec['threshold'] is not None:raise ValueError()
            identifier(spec['plan_id'])
            p=spec['provenance']
            if type(p) is not dict or set(p)!={'source','model_id','price_version','request_id','policy_version'} or p['source']!='llm' or p['policy_version']!=VERSION:raise ValueError()
            identifier(p['request_id'])
            if any(type(p[k]) is not str or not re.fullmatch(r'[a-zA-Z0-9/_.-]{1,64}',p[k]) for k in ('model_id','price_version')):raise ValueError()
            validate_steps(spec['steps'],spec['goal'])
        except (ValueError,TypeError,KeyError,RecursionError):raise TaskError('PLAN_INVALID','Dinamik plan doğrulanamadı.',422) from None
        return spec
    if type(spec) is not dict or set(spec)!={'schema_version','plan_id','goal','template','drive','threshold','steps'}:
        raise TaskError('PLAN_INVALID','Plan biçimi geçersiz.',422)
    identifier(spec['plan_id'])
    if type(spec['schema_version']) is not int or spec['schema_version']!=1 or type(spec['goal']) is not str or not 1<=len(spec['goal'])<=500:
        raise TaskError('PLAN_INVALID','Plan sürümü veya hedefi geçersiz.',422)
    request=goal_request(spec['goal'])
    if not request or request['template']!=spec['template'] or request['threshold']!=spec['threshold']:
        raise TaskError('PLAN_INVALID','Plan kullanıcı hedefiyle eşleşmiyor.',422)
    expected=steps_for(spec['template'],spec['drive'],spec['threshold'])
    if type(spec['steps']) is not list or not 1<=len(spec['steps'])<=4 or json.dumps(spec['steps'],sort_keys=True)!=json.dumps(expected,sort_keys=True):
        raise TaskError('PLAN_INVALID','Plan adımları, bağımlılıkları veya koşulu geçersiz.',422)
    return spec
