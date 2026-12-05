"""Bounded data-only Agent Skills subset. No filesystem, provider or execution."""
from dataclasses import dataclass
import re
import unicodedata
import yaml
from nova.domain.skills import fail,fingerprint
from nova.domain.planning import READ_TOOLS,validate_steps
from nova.domain.tasks import identifier

PROFILE='instruction_read_planner_v1'
FIXTURE='Yalnız açıkça istenen CPU ve RAM bilgilerini seç. Araç çalıştırma veya izin verme.'

@dataclass(frozen=True)
class InstructionDefinition:
    skill_id:str
    version:str
    display_name:str
    description:str
    instructions:str
    allowed_tools:tuple[str,...]
    license:str=''
    compatibility:str=''
    selector_key:str='explicit_instruction'
    presentation_profile:str='local_metrics'
    privacy_profile:str='local_results_only'
    inputs:tuple=()
    def manifest(self):
        return dict(instruction_schema_version=1,skill_id=self.skill_id,version=self.version,name=self.display_name,description=self.description,
            instructions=self.instructions,allowed_tools=list(self.allowed_tools),license=self.license,compatibility=self.compatibility)
    @property
    def manifest_sha256(self):return fingerprint(self.manifest())

def text(value,limit,*,multiline=False,empty=False):
    if type(value) is not str or not (0 if empty else 1)<=len(value)<=limit:fail('SKILL_INSTRUCTION_INVALID')
    if any(unicodedata.category(c) in ('Cc','Cs','Cf') and not (multiline and c in '\n\t') for c in value):fail('SKILL_INSTRUCTION_INVALID')
    return value

def parse_snapshot(raw):
    if type(raw) is not dict or set(raw)!={'instruction_schema_version','skill_id','version','name','description','instructions','allowed_tools','license','compatibility'} or type(raw['instruction_schema_version']) is not int or raw['instruction_schema_version']!=1:fail()
    if not re.fullmatch(r'instruction\.[a-z][a-z0-9_]{0,31}',text(raw['skill_id'],44)):fail()
    version=text(raw['version'],11)
    if not re.fullmatch(r'(?:0|[1-9][0-9]{0,2})\.(?:0|[1-9][0-9]{0,2})\.(?:0|[1-9][0-9]{0,2})',version):fail()
    name=text(raw['name'],64)
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',name) or name.startswith(('can-','imported-')):fail()
    body=text(raw['instructions'],4096,multiline=True)
    if len(body.encode('utf8'))>1024 or len(body.splitlines())>200:fail('SKILL_INSTRUCTION_CONTEXT_LIMIT')
    tools=raw['allowed_tools']
    if type(tools) is not list or not 2<=len(tools)<=7 or any(type(t) is not str or t not in READ_TOOLS for t in tools) or len(set(tools))!=len(tools):fail()
    return InstructionDefinition(raw['skill_id'],version,name,text(raw['description'],400),body,tuple(tools),text(raw['license'],80,empty=True),text(raw['compatibility'],400,empty=True))

def parse_file(value):
    if type(value) is not str:fail()
    try:
        if len(value.encode('utf8'))>6144:fail('SKILL_FILE_INVALID')
    except UnicodeError:fail('SKILL_FILE_INVALID')
    value=value.removeprefix('\ufeff').replace('\r\n','\n')
    text(value,6144,multiline=True)
    if len(value.encode('utf8'))>6144:fail('SKILL_FILE_INVALID')
    value=value.removeprefix('\ufeff').replace('\r\n','\n')
    if not value.startswith('---\n'):fail()
    parts=value[4:].split('\n---\n',1)
    if len(parts)!=2 or len(parts[0].encode('utf8'))>2048:fail()
    header,body=parts;depth=0;nodes=0
    try:
        for event in yaml.parse(header,Loader=yaml.SafeLoader):
            nodes+=1
            if nodes>32 or getattr(event,'anchor',None) or getattr(event,'tag',None) or isinstance(event,(yaml.AliasEvent,yaml.SequenceStartEvent)):fail()
            if isinstance(event,yaml.DocumentStartEvent) and event.explicit:fail()
            if isinstance(event,yaml.MappingStartEvent):
                depth+=1
                if depth>2:fail()
            if isinstance(event,yaml.MappingEndEvent):depth-=1
        class Unique(yaml.SafeLoader):pass
        def mapping(loader,node):
            result={}
            if len(node.value)>8:fail()
            for key,value in node.value:
                k=loader.construct_object(key)
                if type(k) is not str or len(k)>64 or k in result or k=='<<':fail()
                result[k]=loader.construct_object(value)
            return result
        Unique.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,mapping)
        data=yaml.load(header,Loader=Unique)
    except (yaml.YAMLError,ValueError,TypeError,RecursionError):fail('SKILL_YAML_INVALID')
    if type(data) is not dict or not {'name','description','metadata'}<=set(data) or not set(data)<={'name','description','metadata','license','compatibility','allowed-tools'}:fail()
    meta=data['metadata']
    if type(meta) is not dict or set(meta)!={'can-id','can-version'}:fail()
    allowed=data.get('allowed-tools',' '.join(READ_TOOLS))
    if type(allowed) is not str:fail()
    return parse_snapshot(dict(instruction_schema_version=1,skill_id=meta['can-id'],version=meta['can-version'],name=data['name'],description=data['description'],instructions=body.strip(),allowed_tools=allowed.split(),license=data.get('license',''),compatibility=data.get('compatibility','')))

def validate_spec(spec):
    try:
        if set(spec)!={'schema_version','plan_id','goal','template','drive','threshold','steps','skill','provenance'} or type(spec['schema_version']) is not int or spec['schema_version']!=6 or spec['template']!='instruction_skill' or spec['drive'] is not None or spec['threshold'] is not None:fail()
        identifier(spec['plan_id']);p=spec['skill'];v=spec['provenance']
        if type(p) is not dict or set(p)!={'skill_id','version','manifest_sha256','origin','admission_id','revision','inputs'} or p['inputs']!={} or p['origin']!='imported_instruction' or not re.fullmatch(r'instruction\.[a-z][a-z0-9_]{0,31}',p['skill_id']):fail()
        if not re.fullmatch(r'(?:0|[1-9][0-9]{0,2})\.(?:0|[1-9][0-9]{0,2})\.(?:0|[1-9][0-9]{0,2})',p['version']):fail()
        identifier(p['admission_id'])
        if type(p['revision']) is not int or not 0<=p['revision']<=2**53-2:fail()
        if type(v) is not dict or set(v)!={'source','model_id','price_version','request_id','policy_version','profile','binding_sha256','goal_sha256'} or v['source']!='llm_instruction' or v['profile']!=PROFILE or v['policy_version']!='read-planner-1':fail()
        identifier(v['request_id'])
        for val in (p['manifest_sha256'],v['binding_sha256'],v['goal_sha256']):
            if type(val) is not str or not re.fullmatch('[a-f0-9]{64}',val):fail()
        for key in ('model_id','price_version'):
            if type(v[key]) is not str or not re.fullmatch(r'[a-zA-Z0-9/_.-]{1,64}',v[key]):fail()
        if v['goal_sha256']!=fingerprint(spec['goal']):fail()
        validate_steps(spec['steps'],spec['goal'])
    except (ValueError,TypeError,KeyError,RecursionError):fail('PLAN_INVALID')
    return spec
