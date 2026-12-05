"""Trusted declarative built-ins and a pure compiler. No file/provider/OS loading."""
from dataclasses import dataclass,asdict
import copy
import hashlib
import json
import re
import unicodedata
from nova.domain.tasks import TaskError,identifier
from nova.domain.system_tools import SYSTEM_TOOLS
from nova.domain.planning import READ_TOOLS
from nova.domain.text import normalize_text,matching_text

def fail(code='SKILL_INVALID'):
    raise TaskError(code,'Beceri tanımı, sürümü veya girdileri doğrulanamadı; işlem başlatılmadı.',422)

def fingerprint(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()

@dataclass(frozen=True)
class SkillInput:
    name:str
    kind:str

@dataclass(frozen=True)
class SkillDefinition:
    manifest_schema_version:int
    skill_id:str
    version:str
    display_name:str
    description:str
    selector_key:str
    inputs:tuple[SkillInput,...]
    workflow_json:str
    presentation_profile:str
    privacy_profile:str
    execution_profile:str

    def manifest(self):
        d=asdict(self);d['inputs']=[asdict(x) for x in self.inputs];d['workflow']=json.loads(d.pop('workflow_json'));return d
    @property
    def manifest_sha256(self):return fingerprint(self.manifest())
    @property
    def workflow(self):return json.loads(self.workflow_json)

def parse_manifest(raw,origin='builtin'):
    try:
        keys={'manifest_schema_version','skill_id','version','display_name','description','selector_key','inputs','workflow','presentation_profile','privacy_profile','execution_profile'}
        if type(raw) is not dict:fail()
        if origin=='imported' and 'description' not in raw:raw={**raw,'description':''}
        if set(raw)!=keys or origin not in ('builtin','imported'):fail()
        if type(raw['manifest_schema_version']) is not int or raw['manifest_schema_version']!=1:fail()
        if type(raw['skill_id']) is not str or not re.fullmatch(r'(?:can\.[a-z][a-z0-9_.]{1,60})' if origin=='builtin' else r'imported\.[a-z][a-z0-9_]{0,23}(?:\.[a-z][a-z0-9_]{0,23})?',raw['skill_id']):fail()
        if type(raw['version']) is not str or not re.fullmatch(r'[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}',raw['version']):fail()
        if origin=='imported' and any(str(int(x))!=x for x in raw['version'].split('.')):fail()
        if any(type(raw[k]) is not str or not (0 if origin=='imported' and k=='description' else 1)<=len(raw[k])<=n or any(unicodedata.category(c) in ('Cc','Cs','Cf') for c in raw[k]) for k,n in [('display_name',80),('description',400)]):fail()
        if origin=='imported' and any(re.search(r'(?:[a-z][a-z0-9+.-]*://|www\.|[a-z]:[\\/]|\\\\|(?:^|\s)[/~])',raw[k],re.I) for k in ('display_name','description')):fail()
        if origin=='imported' and any(matching_text(normalize_text(raw['display_name']))==matching_text(normalize_text(d['display_name'])) for d in BUILTIN_DEFINITIONS):fail('SKILL_BUILTIN_COLLISION')
        if raw['selector_key'] not in (('system_overview','performance_assessment','memory_condition','power_audio_snapshot') if origin=='builtin' else ('explicit',)) or raw['presentation_profile'] not in ('local_metrics','local_performance') or raw['privacy_profile']!='local_results_only' or raw['execution_profile']!='read_plan':fail()
        inputs=raw['inputs']
        if type(inputs) is not list or len(inputs)>1:fail()
        for x in inputs:
            if type(x) is not dict or set(x)!={'name','kind'} or (x['name'],x['kind']) not in (('drive','local_drive'),('threshold','ram_threshold')):fail()
        names={x['name'] for x in inputs};used=set();previous={};tools=set();steps=raw['workflow']
        if type(steps) is not list or not 2<=len(steps)<=4:fail()
        for s in steps:
            if type(s) is not dict or set(s)!={'step_id','tool_id','arguments','depends_on','condition'}:fail()
            sid=s['step_id'];tool=s['tool_id'];deps=s['depends_on']
            if sid not in ('cpu','memory','power','disk','apps','s1','s2','s3','s4') or sid in previous or tool not in READ_TOOLS or tool in tools:fail()
            if type(deps) is not list or len(set(deps))!=len(deps) or any(type(d) is not str or d not in previous for d in deps):fail()
            if tool=='windows.get_disk_usage':
                if s['arguments']!={'drive':{'input':'drive'}} or 'drive' not in names:fail()
                used.add('drive')
            elif s['arguments']!={}:fail()
            c=s['condition']
            if c is not None:
                if type(c) is not dict or set(c)!={'kind','source_step_id','percent'} or c['kind']!='memory_usage_above' or c['percent']!={'input':'threshold'} or 'threshold' not in names or type(c['source_step_id']) is not str or previous.get(c['source_step_id'])!='windows.get_memory_info' or c['source_step_id'] not in deps or tool!='windows.list_visible_apps':fail()
                used.add('threshold')
            previous[sid]=tool;tools.add(tool)
        if names!=used:fail()
        return SkillDefinition(raw['manifest_schema_version'],raw['skill_id'],raw['version'],raw['display_name'],raw['description'],raw['selector_key'],tuple(SkillInput(**x) for x in inputs),json.dumps(steps,ensure_ascii=False),raw['presentation_profile'],raw['privacy_profile'],raw['execution_profile'])
    except (TypeError,ValueError,KeyError):fail()

def validate_inputs(skill,values):
    if type(values) is not dict or set(values)!={x.name for x in skill.inputs}:fail('SKILL_INPUT_INVALID')
    for x in skill.inputs:
        value=values[x.name]
        if x.kind=='local_drive' and (type(value) is not str or not re.fullmatch('[A-Z]',value)):fail('SKILL_INPUT_INVALID')
        if x.kind=='ram_threshold' and (type(value) is not int or not 0<=value<=100):fail('SKILL_INPUT_INVALID')
    return copy.deepcopy(values)

def compile_steps(skill,values):
    values=validate_inputs(skill,values);steps=skill.workflow
    for s in steps:
        if s['tool_id']=='windows.get_disk_usage':s['arguments']={'drive':values['drive']}
        if s['condition']:s['condition']['percent']=values['threshold']
    return steps

class SkillRegistry:
    def __init__(self,definitions=(),archives=()):
        self._active={};self._archive={}
        for raw in definitions:self.register(raw)
        for raw in archives:
            s=parse_manifest(raw);key=(s.skill_id,s.version,s.manifest_sha256)
            if any(k[:2]==key[:2] for k in self._archive) or s.skill_id in self._active and self._active[s.skill_id].version==s.version:fail('SKILL_DUPLICATE')
            self._archive[key]=s
    def register(self,raw):
        s=parse_manifest(raw)
        if s.skill_id in self._active or any(x.selector_key==s.selector_key for x in self._active.values()):fail('SKILL_DUPLICATE')
        self._active[s.skill_id]=s
    def fork(self):
        result=SkillRegistry();result._active=dict(self._active);result._archive=dict(self._archive);return result
    def imported(self,records,current):
        self._active={k:v for k,v in self._active.items() if not k.startswith(('imported.','instruction.'))}
        self._archive={k:v for k,v in self._archive.items() if not k[0].startswith(('imported.','instruction.'))}
        for record in records:
            s=parse_admitted(record['manifest']);self._archive[(s.skill_id,s.version,s.manifest_sha256)]=s
            if record['admission_id'] in current:self._active[s.skill_id]=s
    def lookup(self,skill_id,version,manifest_hash=None,current=True):
        s=self._active.get(skill_id)
        if s and s.version==version and (manifest_hash is None or s.manifest_sha256==manifest_hash):return s
        if not current and manifest_hash is not None:
            s=self._archive.get((skill_id,version,manifest_hash))
            if s:return s
        fail('SKILL_STALE')
    def by_selector(self,key):
        for s in self._active.values():
            if s.selector_key==key:return s
        fail('SKILL_UNKNOWN')
    def definitions(self):return tuple(self._active.values())
    def compatibility(self,skill,resolve):
        try:
            for name in (skill.allowed_tools if hasattr(skill,'instructions') else [s['tool_id'] for s in skill.workflow]):
                step={'tool_id':name}
                tool=resolve(name)
                if tool.simulated or tool.risk!='low' or tool.side_effect!='system_read' or tuple(tool.allowed_scopes)!=(SYSTEM_TOOLS[step['tool_id']],) or tuple(tool.argument_schema)!= (('drive',) if step['tool_id']=='windows.get_disk_usage' else ()):return 'TOOL_INCOMPATIBLE'
        except TaskError:return 'TOOL_UNAVAILABLE'
        return None

def step(sid,tool,deps=(),args=None,condition=None):
    return dict(step_id=sid,tool_id='windows.'+tool,arguments=args or {},depends_on=list(deps),condition=condition)

def definition(sid,name,description,key,inputs,steps,presentation='local_metrics'):
    return dict(manifest_schema_version=1,skill_id=sid,version='1.0.0',display_name=name,description=description,selector_key=key,inputs=inputs,workflow=steps,presentation_profile=presentation,privacy_profile='local_results_only',execution_profile='read_plan')

BUILTIN_DEFINITIONS=(
    definition('can.system.overview','Sistem durumu','CPU, RAM, güç ve açıkça seçilen yerel diski ölçer.','system_overview',[dict(name='drive',kind='local_drive')],[step('cpu','get_cpu_info'),step('memory','get_memory_info',['cpu']),step('power','get_power_status',['memory']),step('disk','get_disk_usage',['power'],{'drive':{'input':'drive'}})]),
    definition('can.system.performance','Performans değerlendirmesi','CPU, RAM ve görünen uygulama adlarından sınırlı yerel öneriler sunar.','performance_assessment',[],[step('cpu','get_cpu_info'),step('memory','get_memory_info',['cpu']),step('apps','list_visible_apps',['memory'])],'local_performance'),
    definition('can.memory.conditional_apps','Koşullu uygulama bilgisi','RAM yüzdesi açık eşikten büyükse görünür uygulama adlarını getirir.','memory_condition',[dict(name='threshold',kind='ram_threshold')],[step('memory','get_memory_info'),step('apps','list_visible_apps',['memory'],condition=dict(kind='memory_usage_above',source_step_id='memory',percent={'input':'threshold'}))]),
    definition('can.power_audio.snapshot','Güç ve ses bilgisi','Pil/priz ve sistem çıkış sesi bilgisini okur; sesi değiştirmez.','power_audio_snapshot',[],[step('s1','get_power_status'),step('s2','get_output_volume',['s1'])]),
)
BUILTINS=SkillRegistry(BUILTIN_DEFINITIONS)
LEGACY={s.selector_key:s for s in BUILTINS.definitions() if s.selector_key!='power_audio_snapshot'}

def legacy_steps(template,drive,threshold):
    if template not in LEGACY:fail('PLAN_INVALID')
    if template=='system_overview':
        if threshold is not None:fail('PLAN_INVALID')
        if type(drive) is not str or not re.fullmatch('[A-Z]',drive):raise TaskError('PLAN_DRIVE_REQUIRED','Disk harfini açıkça seçin; otomatik disk seçilmez.',422)
        values={'drive':drive}
    elif template=='memory_condition':
        if drive is not None:fail('PLAN_INVALID')
        values={'threshold':threshold}
    else:
        if drive is not None or threshold is not None:fail('PLAN_INVALID')
        values={}
    return compile_steps(LEGACY[template],values)

def match_goal(text):
    key=matching_text(normalize_text(text)).replace('’',"'").rstrip('.!?').strip()
    if len(text)>500 or any(c in key for c in ('"','“','”','`','\\',':')) or re.search(r"(?:^|\s)'[^']+'(?:\s|$)",key):return None
    key=re.sub(r'^(?:lütfen |bana )','',key)
    if re.fullmatch(r'bilgisayarımın (?:durumunu|genel durumunu) kontrol (?:et|eder misin)',key):return dict(template='system_overview',drive=None,threshold=None)
    if re.fullmatch(r'bilgisayarımın performansını kontrol (?:et|eder misin)(?: ve bana öneriler ver)?',key):return dict(template='performance_assessment',drive=None,threshold=None)
    m=re.fullmatch(r"ram kullanımım (?:yüzde |%)(\d{1,3})(?:'?[ıiuü]n)? üzerindeyse açık uygulamaları göster",key)
    if m and 0<=int(m[1])<=100:return dict(template='memory_condition',drive=None,threshold=int(m[1]))
    if re.fullmatch(r'(?:pil ve sistem sesi|güç ve ses) (?:durumunu|bilgisini|bilgilerini) (?:göster|gösterir misin)',key):return dict(template='power_audio_snapshot',drive=None,threshold=None)
    return None

def skill_goal(skill,values):
    if skill.skill_id.startswith('imported.'):return 'İçe aktarılan beceri: '+skill.display_name
    return {'system_overview':'Bilgisayarımın durumunu kontrol et.','performance_assessment':'Bilgisayarımın performansını kontrol et ve bana öneriler ver.','memory_condition':f"RAM kullanımım yüzde {values.get('threshold')} üzerindeyse açık uygulamaları göster.",'power_audio_snapshot':'Pil ve sistem sesi durumunu göster.'}[skill.selector_key]

def validate_skill_spec(spec,current=False):
    try:
        if type(spec) is not dict or set(spec)!={'schema_version','plan_id','goal','template','drive','threshold','steps','skill'} or type(spec['schema_version']) is not int or spec['schema_version']!=4 or spec['template']!='builtin_skill' or spec['drive'] is not None or spec['threshold'] is not None:fail()
        identifier(spec['plan_id']);p=spec['skill']
        if type(p) is not dict or set(p)!={'skill_id','version','manifest_sha256','inputs','origin'} or p['origin']!='builtin':fail()
        s=BUILTINS.lookup(p['skill_id'],p['version'],p['manifest_sha256'],current=current)
        values=validate_inputs(s,p['inputs']);match=match_goal(spec['goal'])
        if not match or match['template']!=s.selector_key or match['threshold']!=values.get('threshold') or fingerprint(spec['steps'])!=fingerprint(compile_steps(s,values)):fail()
    except (TypeError,ValueError,KeyError):fail()
    return spec

MAX_IMPORT_BYTES=6144
def parse_import(text):
    if type(text) is not str:fail('SKILL_FILE_INVALID')
    try:size=len(text.encode('utf-8'))
    except UnicodeError:fail('SKILL_FILE_INVALID')
    if not 1<=size<=MAX_IMPORT_BYTES:fail('SKILL_FILE_INVALID')
    def pairs(items):
        result={}
        for k,v in items:
            if k in result:fail()
            result[k]=v
        return result
    def invalid_number(v):fail()
    try:
        value=json.loads(text.removeprefix('\ufeff'),object_pairs_hook=pairs,parse_constant=invalid_number,parse_float=invalid_number)
        nodes=0
        def bounds(v,depth=0):
            nonlocal nodes
            nodes+=1
            if nodes>256 or depth>8:fail()
            if type(v) is str and len(v)>400:fail()
            if type(v) in (dict,list):
                if len(v)>16:fail()
                for x in (v.values() if type(v) is dict else v):bounds(x,depth+1)
                if type(v) is dict and any(len(k)>64 for k in v):fail()
        bounds(value)
        return parse_manifest(value,'imported')
    except (ValueError,TypeError,RecursionError,UnicodeError):fail('SKILL_FILE_INVALID')

def validate_imported_spec(spec):
    """Structural boundary; application independently checks the admitted compiler snapshot."""
    try:
        if type(spec) is not dict or set(spec)!={'schema_version','plan_id','goal','template','drive','threshold','steps','skill'} or type(spec['schema_version']) is not int or spec['schema_version']!=5 or spec['template']!='imported_skill' or spec['drive'] is not None or spec['threshold'] is not None:fail()
        identifier(spec['plan_id']);p=spec['skill']
        if type(p) is not dict or set(p)!={'skill_id','version','manifest_sha256','inputs','origin','admission_id','revision'} or p['origin']!='imported' or type(p['revision']) is not int or not 0<=p['revision']<=2**53-2 or type(p['manifest_sha256']) is not str or not re.fullmatch('[a-f0-9]{64}',p['manifest_sha256']):fail()
        identifier(p['admission_id'])
        if type(spec['goal']) is not str or not 1<=len(spec['goal'])<=500 or type(p['inputs']) is not dict or len(p['inputs'])>1:fail()
        inputs=[]
        for key in p['inputs']:
            if key not in ('drive','threshold'):fail()
            inputs.append(dict(name=key,kind='local_drive' if key=='drive' else 'ram_threshold'))
        steps=copy.deepcopy(spec['steps'])
        if type(steps) is not list:fail()
        for s in steps:
            if type(s) is not dict:fail()
            if s.get('tool_id')=='windows.get_disk_usage':
                if s.get('arguments')!={'drive':p['inputs'].get('drive')}:fail()
                s['arguments']={'drive':{'input':'drive'}}
            if s.get('condition') is not None:
                if type(s['condition']) is not dict or type(s['condition'].get('percent')) is not int or s['condition']['percent']!=p['inputs'].get('threshold'):fail()
                s['condition']['percent']={'input':'threshold'}
        raw=definition(p['skill_id'],'Yapısal kontrol','','explicit',inputs,steps);raw['version']=p['version']
        temporary=parse_manifest(raw,'imported');validate_inputs(temporary,p['inputs'])
    except (ValueError,TypeError,KeyError):fail()
    return spec

def parse_admitted(raw):
    if type(raw) is dict and 'instruction_schema_version' in raw:
        from nova.domain.instruction_skills import parse_snapshot
        return parse_snapshot(raw)
    return parse_manifest(raw,'imported')
