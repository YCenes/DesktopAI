"""Kapalı filesystem sözleşmeleri; OS erişimi ve yetki üretimi yoktur."""
from dataclasses import dataclass, asdict
import hashlib
import json
import re

TOOLS = dict(zip(('windows.list_directory','windows.get_file_info','windows.read_text_file',
    'windows.create_directory','windows.create_text_file','windows.rename_path','windows.copy_file','windows.move_file'),
    ('metadata','metadata','read_text','create','create','rename','copy','move')))
MUTATIONS = frozenset(k for k,v in TOOLS.items() if v not in ('metadata','read_text'))
CATEGORIES = ('metadata','read_text','create','rename','copy','move')

def fail(code='FS_ARGUMENTS_INVALID',message='Dosya isteği güvenli sözleşmeye uymuyor.'):
    from nova.domain.tasks import TaskError
    raise TaskError(code,message,422)

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
def sha(value):return type(value) is str and bool(re.fullmatch('[a-f0-9]{64}',value))
def name(value,*,text=False):
    if type(value) is not str or not 1<=len(value)<=100 or value in ('.','..') or value.endswith((' ','.')):fail('FS_PATH_DENIED')
    if not all(c.isalnum() or c in ' ._-' for c in value) or value.startswith('.'):fail('FS_PATH_DENIED')
    stem=value.split('.')[0].upper()
    if stem in {'CON','PRN','AUX','NUL','CONIN$','CONOUT$',*[f'COM{x}' for x in '0123456789¹²³'],*[f'LPT{x}' for x in '0123456789¹²³']}:fail('FS_PATH_DENIED')
    if re.search('credential|password|secret|token|cookie|private|login',value.casefold()):fail('FS_PATH_DENIED')
    if text and (value.count('.')!=1 or not value.casefold().endswith('.txt')):fail('FS_FILE_TYPE','Yalnız basit adlı .txt dosyaları desteklenir.')
    return value

@dataclass(frozen=True)
class RootRef:
    root_id:str
    grant_revision:int

@dataclass(frozen=True)
class ExistingRef:
    root:RootRef
    relative_path:str
    identity_sha256:str

@dataclass(frozen=True)
class NewPath:
    parent:ExistingRef
    name:str

@dataclass(frozen=True)
class ListArguments:
    directory:ExistingRef
    limit:int
@dataclass(frozen=True)
class SourceArguments:
    source:ExistingRef
@dataclass(frozen=True)
class DirectoryArguments:
    destination:NewPath
@dataclass(frozen=True)
class TextArguments:
    destination:NewPath
    content_ticket:str
    content_sha256:str
    utf8_bytes:int
@dataclass(frozen=True)
class RenameArguments:
    source:ExistingRef
    parent:ExistingRef
    new_name:str
@dataclass(frozen=True)
class TransferArguments:
    source:ExistingRef
    destination:NewPath

MODELS=dict(zip(TOOLS,(ListArguments,SourceArguments,SourceArguments,DirectoryArguments,TextArguments,RenameArguments,TransferArguments,TransferArguments)))
def closed(value,fields):
    if type(value) is not dict or set(value)!=set(fields):fail()
def root(value):
    closed(value,('root_id','grant_revision'))
    if not isinstance(value['root_id'],str) or not re.fullmatch('[a-z][a-z0-9_-]{0,31}',value['root_id']) or type(value['grant_revision']) is not int or value['grant_revision']<1:fail()
    return RootRef(**value)
def existing(value):
    closed(value,('root','relative_path','identity_sha256'))
    p=value['relative_path']
    if type(p) is not str or len(p)>180 or not sha(value['identity_sha256']):fail()
    if p:
        for part in p.split('/'):name(part)
    return ExistingRef(root(value['root']),p,value['identity_sha256'])
def destination(value):
    closed(value,('parent','name'));name(value['name'])
    return NewPath(existing(value['parent']),value['name'])
def arguments(tool,value):
    from dataclasses import fields
    if tool not in MODELS:fail()
    closed(value,[f.name for f in fields(MODELS[tool])]);d=dict(value)
    for k in ('directory','source','parent'):
        if k in d:d[k]=existing(d[k])
    if 'destination' in d:d['destination']=destination(d['destination'])
    if tool.endswith('list_directory') and (type(d['limit']) is not int or not 1<=d['limit']<=50):fail()
    if tool.endswith('create_text_file'):
        from nova.domain.tasks import identifier
        identifier(d['content_ticket'])
        if not sha(d['content_sha256']) or type(d['utf8_bytes']) is not int or not 0<=d['utf8_bytes']<=12288:fail()
    if tool.endswith('rename_path'):name(d['new_name'],text=True)
    if tool not in ('windows.list_directory','windows.get_file_info','windows.create_directory'):
        if 'source' in d:
            if not d['source'].relative_path:fail('FS_FILE_TYPE')
            name(d['source'].relative_path.split('/')[-1],text=True)
        if 'destination' in d:name(d['destination'].name,text=True)
    return MODELS[tool](**d)

@dataclass(frozen=True)
class Entry:
    name:str
    reference:ExistingRef
    kind:str
    size:int

@dataclass(frozen=True)
class FilesystemDetails:
    completion:str
    operation:str
    paths:tuple[str,...]=()
    source:ExistingRef|None=None
    destination:NewPath|None=None
    entries:tuple[Entry,...]=()
    complete:bool=True
    reason:str|None=None
    kind:str|None=None
    size:int|None=None
    content_ticket:str|None=None
    content_sha256:str|None=None
    effect:str='none'
    bytes_written:int=0
    error_code:str|None=None

def bounded(value,limit=16384):
    if len(json.dumps(value,ensure_ascii=False,separators=(',',':')).encode())>limit:fail('FS_RESULT_LIMIT','Dosya sonucu boyut sınırını aşıyor; içerik kısaltılmadı.')
    return value

def valid_result(action,result):
    d=result.details;a=action.arguments
    if type(d) is not FilesystemDetails or d.operation!=action.tool_id:return False
    expected='filesystem_mutation' if action.tool_id in MUTATIONS else 'filesystem_directory' if action.tool_id.endswith('list_directory') else 'filesystem_text' if action.tool_id.endswith('read_text_file') else 'filesystem_info'
    if d.completion!=expected or d.source!=getattr(a,'source',getattr(a,'directory',None)):return False
    target=NewPath(a.parent,a.new_name) if isinstance(a,RenameArguments) else getattr(a,'destination',None)
    if d.destination!=target or d.effect not in ('none','complete','partial','unknown') or type(d.bytes_written) is not int or not 0<=d.bytes_written<=1048576 or len(d.entries)>50:return False
    if not 1<=len(d.paths)<=2 or any(type(p) is not str or len(p)>240 for p in d.paths):return False
    if type(d.complete) is not bool or d.reason not in (None,'count','scan','deadline','result_bytes','policy') or d.kind not in (None,'file','directory'):return False
    if d.size is not None and (type(d.size) is not int or d.size<0):return False
    if d.content_sha256 is not None and not sha(d.content_sha256):return False
    if d.content_ticket is not None:
        from nova.domain.tasks import identifier
        try:identifier(d.content_ticket)
        except Exception:return False
    if expected=='filesystem_text' and result.status=='succeeded' and (d.content_ticket is None or d.content_sha256 is None or d.size is None or d.size>12288):return False
    if expected!='filesystem_mutation' and d.effect!='none':return False
    if expected=='filesystem_mutation' and result.status=='succeeded' and d.effect!='complete':return False
    if isinstance(a,ListArguments):
        if d.complete!=(d.reason is None) or len({e.name for e in d.entries})!=len(d.entries):return False
        prefix=a.directory.relative_path+'/' if a.directory.relative_path else ''
        for entry in d.entries:
            if entry.reference.root!=a.directory.root or entry.reference.relative_path!=prefix+entry.name or entry.kind not in ('file','directory'):return False
            try:name(entry.name);existing(asdict(entry.reference))
            except Exception:return False
    try:bounded(asdict(d))
    except Exception:return False
    return True
