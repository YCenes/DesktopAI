"""Trusted GitHub read policy; external schemas/content never grant authority."""
from dataclasses import dataclass
import json,re,math
from nova.domain.mcp import digest,invalid,text
PROFILE='github_remote_read_v1'
from nova.domain.mcp_profiles import PROFILES
ENDPOINT=PROFILES[PROFILE].endpoint
PROTOCOL=PROFILES[PROFILE].protocol
NAMES=('get_file_contents','list_issues','list_pull_requests')
TOOLS=tuple('mcp.github.'+n for n in NAMES)
SCOPE='mcp.github.read'
FIELDS={'list_issues':['number','title','state','updated_at'],'list_pull_requests':['number','title','state','draft','html_url']}
PROFILE_HASH=digest(dict(id=PROFILE,endpoint=ENDPOINT,protocol=PROTOCOL,tools=NAMES,policy='github-read-1',fields=FIELDS))
CONNECTION_STAGES=('disconnected','client_ready','protocol_verified','tools_ready','failed')
PUBLIC_VERSIONS=('2026-07-28','2025-11-25','2025-06-18','2025-03-26','2024-11-05')
LIMIT_STAGES=('transport','sse','json','schema','discovery','arguments','result')
LIMIT_CATEGORIES=('response_bytes','sse_line_bytes','sse_event_bytes','json_bytes','json_depth','json_nodes','key_characters','array_items','schema_visits','schema_depth','tool_count')
DISCOVERY_JSON_DEPTH=64
def validate_resource_limit(v):
    if type(v) is not dict or set(v)!={'stage','category','configured','observed_min'} or v['stage'] not in LIMIT_STAGES or v['category'] not in LIMIT_CATEGORIES:invalid('MCP_DIAGNOSTIC_INVALID')
    if any(type(v[k]) is not int or not 1<=v[k]<=2**53-2 for k in ('configured','observed_min')) or v['observed_min']<=v['configured']:invalid('MCP_DIAGNOSTIC_INVALID')
    return v

def limit_error(stage,category,configured,observed_min):
    from nova.domain.tasks import TaskError
    detail=validate_resource_limit(dict(stage=stage,category=category,configured=configured,observed_min=observed_min))
    names={'response_bytes':'HTTP yanıt byte','sse_line_bytes':'SSE satır byte','sse_event_bytes':'SSE event byte','json_bytes':'JSON temsil byte','json_depth':'JSON derinlik','json_nodes':'JSON düğüm','key_characters':'JSON alan adı karakter','array_items':'JSON liste öğe','schema_visits':'schema ziyaret','schema_depth':'schema referans derinliği','tool_count':'keşfedilen araç sayısı'}
    e=TaskError('MCP_REMOTE_DATA_LIMIT',f'MCP {stage}: {names[category]} sınırı {configured}; gözlenen en az {observed_min}. Otomatik tekrar yapılmadı.',409)
    e.resource_limit=detail
    raise e
def validate_diagnostic(v):
    from nova.domain.tasks import identifier
    bound(v,2048)
    required={'diagnostic_id','operation','error_code','category','method','http_status','response_kind','jsonrpc_error_code','server_versions','unrecognized_version','validation_locations','credential_revision','recorded_at_ms'}
    if type(v) is not dict or not required<=set(v) or set(v)-required-{'resource_limit'}:invalid('MCP_DIAGNOSTIC_INVALID')
    if v.get('resource_limit') is not None:validate_resource_limit(v['resource_limit'])
    identifier(v['diagnostic_id'])
    if v['operation'] not in ('connect','discover','listing') or v['category'] not in ('authentication','protocol','schema','timeout','transport','configuration','unknown') or type(v['error_code']) is not str or not re.fullmatch('[A-Z_]{1,64}',v['error_code']):invalid('MCP_DIAGNOSTIC_INVALID')
    if v['method'] not in (None,'server/discover','tools/list','tools/call') or v['response_kind'] not in (None,'json','sse','other'):invalid('MCP_DIAGNOSTIC_INVALID')
    if v['http_status'] is not None and (type(v['http_status']) is not int or not 100<=v['http_status']<=599):invalid('MCP_DIAGNOSTIC_INVALID')
    if v['jsonrpc_error_code'] is not None and (type(v['jsonrpc_error_code']) is not int or not -(2**31)<=v['jsonrpc_error_code']<2**31):invalid('MCP_DIAGNOSTIC_INVALID')
    if type(v['unrecognized_version']) is not bool or v['server_versions'] is not None and (type(v['server_versions']) is not list or len(v['server_versions'])>5 or any(s not in PUBLIC_VERSIONS for s in v['server_versions'])):invalid('MCP_DIAGNOSTIC_INVALID')
    for k in ('credential_revision','recorded_at_ms'):
        if type(v[k]) is not int or not 0<=v[k]<=2**53-2:invalid('MCP_DIAGNOSTIC_INVALID')
    if type(v['validation_locations']) is not list or len(v['validation_locations'])>8 or any(type(x) is not str or not re.fullmatch('[A-Za-z0-9_.?]{1,96}',x) for x in v['validation_locations']):invalid('MCP_DIAGNOSTIC_INVALID')
    return v
def bound(v,limit=262144,*,stage='json',discovery=False):
    nodes=0
    def walk(x,d):
        nonlocal nodes
        nodes+=1
        if nodes>8192:limit_error(stage,'json_nodes',8192,nodes)
        # Discovery counts containers from root=1, matching the pre-parse scan.
        # Other contracts retain their existing depth policy/counting.
        depth=d+int(type(x) in (dict,list)) if discovery else d
        ceiling=DISCOVERY_JSON_DEPTH if discovery else 16
        if depth>ceiling:limit_error(stage,'json_depth',ceiling,depth)
        if type(x) is dict:
            for k in x:
                if type(k) is not str:invalid('MCP_REMOTE_JSON_INVALID')
                if len(k)>128:limit_error(stage,'key_characters',128,len(k))
            for a in x.values():walk(a,d+1)
        elif type(x) is list:
            if len(x)>8192:limit_error(stage,'array_items',8192,len(x))
            for a in x:walk(a,d+1)
        elif x is not None and type(x) not in (str,int,float,bool):invalid('MCP_REMOTE_JSON_INVALID')
        elif type(x) is float and not math.isfinite(x):invalid('MCP_REMOTE_JSON_INVALID')
    walk(v,0)
    size=len(json.dumps(v,ensure_ascii=False,allow_nan=False).encode('utf8'))
    if size>limit:limit_error(stage,'json_bytes',limit,size)
    return v
def parse(raw,limit=262144,*,discovery=False):
    if len(raw)>limit:limit_error('json','json_bytes',limit,len(raw))
    depth=0;quoted=False;escape=False
    for c in raw:
        if quoted:
            if escape:escape=False
            elif c==92:escape=True
            elif c==34:quoted=False
        elif c==34:quoted=True
        elif c in (91,123):
            depth+=1
            ceiling=DISCOVERY_JSON_DEPTH if discovery else 16
            if depth>ceiling:limit_error('json','json_depth',ceiling,depth)
        elif c in (93,125):depth-=1
    def pairs(items):
        d={}
        for k,v in items:
            if k in d:invalid('MCP_REMOTE_JSON_INVALID')
            d[k]=v
        return d
    try:return bound(json.loads(raw.decode('utf8'),object_pairs_hook=pairs,parse_constant=lambda _:invalid()),limit,discovery=discovery)
    except (ValueError,UnicodeError,RecursionError):invalid('MCP_REMOTE_JSON_INVALID')
def repository(owner,repo):
    if type(owner) is not str or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9-]{0,38}',owner) or type(repo) is not str or not re.fullmatch('[A-Za-z0-9_.-]{1,100}',repo) or repo in ('.','..'):invalid('MCP_REPOSITORY_INVALID')
    return owner.lower()+'/'+repo.lower()
def parameters(name,v,canonical=False):
    if name not in NAMES or type(v) is not dict:invalid('MCP_ARGUMENTS_INVALID')
    repository(v.get('owner'),v.get('repo'))
    if name=='get_file_contents':
        if not any(type(v.get(k)) is str and v[k] for k in ('ref','sha')):
            from nova.domain.tasks import TaskError
            raise TaskError('MCP_REFERENCE_REQUIRED','Dosya okumak için açık refs/heads/... veya refs/tags/... referansı ya da tam commit SHA girin.',409)
        if set(v) not in ({'owner','repo','path','ref'},{'owner','repo','path','sha'}):invalid('MCP_ARGUMENTS_INVALID')
        p=v['path']
        if not text(p,240) or any(c in p for c in ('\\',':','%')) or any(x in ('','..','.') for x in p.split('/')) or any(re.search(r'(?i)^(\.env(?:\..*)?|id_rsa|id_ed25519|credentials|.*\.pem)$',x) for x in p.split('/')):invalid('MCP_FILE_SCOPE_DENIED')
        if 'ref' in v and (type(v['ref']) is not str or len(v['ref'])>160 or not re.fullmatch(r'refs/(heads|tags)/[A-Za-z0-9_./-]+',v['ref']) or '..' in v['ref'] or v['ref'].endswith(('/','.lock','.'))):invalid('MCP_REFERENCE_INVALID')
        if 'sha' in v and (type(v['sha']) is not str or not re.fullmatch('[a-fA-F0-9]{40}|[a-fA-F0-9]{64}',v['sha'])):invalid('MCP_REFERENCE_INVALID')
    else:
        extra={'fields'}|({'page'} if name=='list_pull_requests' else set())
        if set(v)!={'owner','repo','state','perPage'}|(extra if canonical else set()):invalid('MCP_ARGUMENTS_INVALID')
        if v['state'] not in (('OPEN','CLOSED') if name=='list_issues' else ('open','closed','all')) or type(v['perPage']) is not int or not 1<=v['perPage']<=10:invalid('MCP_ARGUMENTS_INVALID')
        if canonical and (v['fields']!=FIELDS[name] or name=='list_pull_requests' and (type(v['page']) is not int or v['page']!=1)):invalid('MCP_ARGUMENTS_INVALID')
    bound(v,2048,stage='arguments')
    return {**v,**({} if name=='get_file_contents' or canonical else {'fields':FIELDS[name],**({'page':1} if name=='list_pull_requests' else {})})}

def validate_schema(schema):
    bound(schema,32768,stage='schema',discovery=True)
    visits=0
    allowed={'type','properties','required','additionalProperties','items','enum','const','default','description','title','minLength','maxLength','minimum','maximum','minItems','maxItems','anyOf','oneOf','allOf','not','$defs','$ref','$schema','x-mcp-header'}
    def check(s,stack=()):
        nonlocal visits
        visits+=1
        if visits>8192:limit_error('schema','schema_visits',8192,visits)
        if len(stack)>16:limit_error('schema','schema_depth',16,len(stack))
        if type(s) is bool:return
        if type(s) is not dict or set(s)-allowed:invalid('MCP_REMOTE_SCHEMA_UNSUPPORTED')
        if '$ref' in s:
            ref=s['$ref']
            if type(ref) is not str or not ref.startswith('#/$defs/') or ref in stack:invalid('MCP_REMOTE_SCHEMA_UNSUPPORTED')
            key=ref[len('#/$defs/'):]
            if '/' in key or key not in schema.get('$defs',{}):invalid('MCP_REMOTE_SCHEMA_UNSUPPORTED')
            check(schema['$defs'][key],(*stack,ref))
        for k in ('properties','$defs'):
            if k in s:
                if type(s[k]) is not dict:invalid('MCP_REMOTE_SCHEMA_UNSUPPORTED')
                for a in s[k].values():check(a,stack)
        for k in ('items','not','additionalProperties'):
            if k in s:check(s[k],stack)
        for k in ('anyOf','oneOf','allOf'):
            if k in s:
                if type(s[k]) is not list or not 1<=len(s[k])<=16:invalid('MCP_REMOTE_SCHEMA_UNSUPPORTED')
                for a in s[k]:check(a,stack)
        if 'x-mcp-header' in s and (type(s['x-mcp-header']) is not str or not re.fullmatch('[A-Za-z][A-Za-z0-9-]{0,63}',s['x-mcp-header'])):invalid('MCP_REMOTE_SCHEMA_UNSUPPORTED')
    check(schema)
    from jsonschema import Draft202012Validator
    try:Draft202012Validator.check_schema(schema)
    except Exception:invalid('MCP_REMOTE_SCHEMA_UNSUPPORTED')
    return schema
def definition(raw):
    bound(raw,70000,stage='schema',discovery=True)
    if type(raw) is not dict or raw.get('name') not in NAMES or set(raw)-{'name','title','description','inputSchema','outputSchema','annotations','_meta','icons'}:invalid('MCP_TOOL_UNSUPPORTED')
    s=validate_schema(raw.get('inputSchema'));validate_schema(raw.get('outputSchema'))
    def headers(node,path=()):
        if type(node) is dict:
            if 'x-mcp-header' in node and (len(path)!=2 or path[0]!='properties' or path[1] not in ('owner','repo','path','ref','sha','state','perPage','page') or node['x-mcp-header'].lower()!=path[1].lower()):invalid('MCP_REMOTE_SCHEMA_UNSUPPORTED')
            for k,v in node.items():headers(v,(*path,k))
        elif type(node) is list:
            for i,v in enumerate(node):headers(v,(*path,i))
    headers(s)
    def no_headers(node):
        if type(node) is dict:
            if 'x-mcp-header' in node:invalid('MCP_REMOTE_SCHEMA_UNSUPPORTED')
            for v in node.values():no_headers(v)
        elif type(node) is list:
            for v in node:no_headers(v)
    no_headers(raw['outputSchema'])
    n=raw['name'];props=s.get('properties',{});required=s.get('required',[])
    expected={'get_file_contents':{'owner','repo','path','ref','sha','fields'},'list_issues':{'owner','repo','state','labels','orderBy','direction','since','field_filters','fields','after','perPage','page'},'list_pull_requests':{'owner','repo','state','head','base','sort','direction','fields','page','perPage'}}[n]
    if s.get('type')!='object' or set(required)!={'owner','repo'} or len(required)!=2 or set(props)-expected or not {'owner','repo'}<=set(props):invalid('MCP_REMOTE_SCHEMA_CHANGED')
    for k in ('owner','repo',*({'path','ref','sha'} if n=='get_file_contents' else {'state'})):
        if props.get(k,{}).get('type')!='string':invalid('MCP_REMOTE_SCHEMA_CHANGED')
    if n!='get_file_contents':
        if props.get('perPage',{}).get('type') not in ('integer','number') or set(props['state'].get('enum',[]))!=set(('OPEN','CLOSED') if n=='list_issues' else ('open','closed','all')):invalid('MCP_REMOTE_SCHEMA_CHANGED')
    return raw
def validate_wire(name,args,tool):
    parameters(name,args,True)
    from jsonschema import Draft202012Validator
    if not Draft202012Validator(tool['inputSchema']).is_valid(args):invalid('MCP_REMOTE_SCHEMA_CHANGED')
@dataclass(frozen=True)
class GithubArguments:
    profile_sha256:str
    credential_revision:int
    server_admission_id:str
    tool_admission_id:str
    connection_epoch:str
    revision:int
    contract_sha256:str
    parameters:dict
def validate_arguments(tool,a):
    from nova.domain.tasks import identifier
    if tool not in TOOLS or type(a) is not GithubArguments or a.profile_sha256!=PROFILE_HASH:invalid('MCP_ARGUMENTS_INVALID')
    for v in (a.server_admission_id,a.tool_admission_id,a.connection_epoch):identifier(v)
    for v in (a.revision,a.credential_revision):
        if type(v) is not int or not 0<=v<=2**53-2:invalid('MCP_ARGUMENTS_INVALID')
    if type(a.contract_sha256) is not str or not re.fullmatch('[a-f0-9]{64}',a.contract_sha256):invalid('MCP_ARGUMENTS_INVALID')
    parameters(tool.rsplit('.',1)[1],a.parameters,True)
@dataclass(frozen=True)
class GithubDetails:
    completion:str
    profile_id:str
    tool_id:str
    contract_sha256:str
    repository:str
    data:dict

def tool_error(result,observation):
    """Public error categories only; never persist arbitrary provider error text."""
    from nova.domain.tasks import TaskError
    reason='GitHub aracı isError=true döndürdü; ayrıntılı uzak neden doğrulanamadı. Dosya, açık referans ve token erişimini kontrol edin.'
    known=(
        ('failed to resolve git reference:', 'GitHub git referansını çözemedi. Açık dal/tag veya SHA ve repository erişimini kontrol edin.'),
        ('failed to inspect repository file', 'GitHub dosya içeriğini inceleyemedi; uzak dosya okuma başarısız oldu.'),
        ('failed to get file contents', 'GitHub dosya içeriğini döndüremedi; dosya yolu, açık referans ve erişimi kontrol edin.'),
        ('failed to get GitHub client', 'GitHub sunucusu dosya erişim istemcisini hazırlayamadı.'),
    )
    content=result.get('content')
    if type(content) is list and len(content)<=8:
        texts=[b.get('text') for b in content if type(b) is dict and b.get('type')=='text']
        if len(texts)==1 and type(texts[0]) is str and len(texts[0])<=2048:
            for prefix,message in known:
                if texts[0].startswith(prefix):reason=message;break
    status=observation.get('http_status') if type(observation) is dict else None
    http=f' HTTP {status}.' if type(status) is int and 100<=status<=599 else ' HTTP durumu kaydedilmedi.'
    raise TaskError('MCP_TOOL_ERROR',reason+http+' Yerel dosya normalizasyonu çalışmadı. Otomatik tekrar yapılmadı.',409)
def normalize(tool,args,result,definition,secret):
    try:bound(result,stage='result')
    except UnicodeError:
        if tool=='mcp.github.get_file_contents':
            from nova.domain.github_file import reject
            reject('encoding')
        raise
    if secret and secret in json.dumps(result,ensure_ascii=False):invalid('MCP_REMOTE_SECRET_ECHO')
    if result.get('resultType')!='complete' or result.get('isError') is not False:invalid('MCP_REMOTE_RESULT_INVALID')
    data=result.get('structuredContent')
    if set(result)-{'resultType','isError','content','structuredContent','_meta'}:invalid('MCP_REMOTE_RESULT_INVALID')
    # Text is a redundant representation, never a second source of authority.
    content=result.get('content')
    if type(content) is not list or len(content)>8:invalid('MCP_REMOTE_RESULT_INVALID')
    if tool!='mcp.github.get_file_contents':
        for block in content:
            if type(block) is not dict or set(block)-{'type','text','annotations','_meta'} or block.get('type')!='text' or type(block.get('text')) is not str:invalid('MCP_REMOTE_RESULT_INVALID')
            try:copy=parse(block['text'].encode('utf8'))
            except Exception:invalid('MCP_REMOTE_RESULT_INVALID')
            if copy!=data:invalid('MCP_REMOTE_RESULT_MISMATCH')
        from jsonschema import Draft202012Validator
        if not Draft202012Validator(definition['outputSchema']).is_valid(data):invalid('MCP_REMOTE_RESULT_INVALID')
    n=tool.rsplit('.',1)[1]
    if n=='get_file_contents':
        from nova.domain.github_file import file_data
        data=file_data(args,result,definition['outputSchema'])
    else:
        if n=='list_issues' and (type(data) is not dict or set(data)-{'issues','totalCount','pageInfo'} or 'issues' not in data):invalid('MCP_REMOTE_RESULT_INVALID')
        rows=data.get('issues') if n=='list_issues' and type(data) is dict else data
        if type(rows) is not list or len(rows)>args['perPage']:invalid('MCP_REMOTE_RESULT_INVALID')
        for row in rows:
            if type(row) is not dict or set(row)-set(FIELDS[n]) or not {'number','title','state'}<=set(row) or type(row['number']) is not int or row['number']<1 or not text(row['title'],512) or row['state'] not in ('OPEN','CLOSED','open','closed'):invalid('MCP_REMOTE_RESULT_INVALID')
            if 'draft' in row and type(row['draft']) is not bool:invalid('MCP_REMOTE_RESULT_INVALID')
            for k in ('updated_at','html_url'):
                if k in row and not text(row[k],512):invalid('MCP_REMOTE_RESULT_INVALID')
        page_info=data.get('pageInfo') if n=='list_issues' else None;total=data.get('totalCount') if n=='list_issues' else None
        if total is not None and (type(total) is not int or total<len(rows)):invalid('MCP_REMOTE_RESULT_INVALID')
        more=page_info.get('hasNextPage') if type(page_info) is dict else None
        if more is not None and type(more) is not bool:invalid('MCP_REMOTE_RESULT_INVALID')
        data=dict(kind='issues' if n=='list_issues' else 'pull_requests',items=rows,total=total,has_next=more,page=1,per_page=args['perPage'],completeness='page_only')
    bound(data,16384,stage='result')
    details=GithubDetails('mcp_remote_result',PROFILE,tool,digest(definition),repository(args['owner'],args['repo']),data)
    from dataclasses import asdict
    validate_details(asdict(details))
    return details

def validate_details(v):
    bound(v,16384)
    if type(v) is not dict or set(v)!={'completion','profile_id','tool_id','contract_sha256','repository','data'} or v['completion']!='mcp_remote_result' or v['profile_id']!=PROFILE or v['tool_id'] not in TOOLS or not re.fullmatch('[a-f0-9]{64}',v['contract_sha256']):invalid('MCP_REMOTE_RESULT_INVALID')
    if type(v['repository']) is not str or len(v['repository'].split('/'))!=2 or repository(*v['repository'].split('/'))!=v['repository']:invalid('MCP_REMOTE_RESULT_INVALID')
    d=v['data'];n=v['tool_id'].rsplit('.',1)[1]
    if type(d) is not dict:invalid('MCP_REMOTE_RESULT_INVALID')
    if n=='get_file_contents':
        if set(d)!={'kind','path','reference','text','completeness'} or d['kind']!='file' or d['completeness']!='complete' or type(d['text']) is not str or len(d['text'].encode('utf8'))>12288 or '\0' in d['text']:invalid('MCP_REMOTE_RESULT_INVALID')
        parameters(n,dict(owner=v['repository'].split('/')[0],repo=v['repository'].split('/')[1],path=d['path'],**({'ref':d['reference']} if str(d['reference']).startswith('refs/') else {'sha':d['reference']})))
    else:
        if set(d)!={'kind','items','total','has_next','page','per_page','completeness'} or d['kind']!=('issues' if n=='list_issues' else 'pull_requests') or d['completeness']!='page_only' or type(d['page']) is not int or d['page']!=1 or type(d['per_page']) is not int or not 1<=d['per_page']<=10 or type(d['items']) is not list or len(d['items'])>d['per_page']:invalid('MCP_REMOTE_RESULT_INVALID')
        if d['total'] is not None and (type(d['total']) is not int or not len(d['items'])<=d['total']<=2**53-1) or d['has_next'] is not None and type(d['has_next']) is not bool:invalid('MCP_REMOTE_RESULT_INVALID')
        for row in d['items']:
            if type(row) is not dict or set(row)-set(FIELDS[n]) or not {'number','title','state'}<=set(row) or type(row['number']) is not int or not 1<=row['number']<=2**53-1 or not text(row['title'],512) or row['state'] not in ('OPEN','CLOSED','open','closed'):invalid('MCP_REMOTE_RESULT_INVALID')
            if 'draft' in row and type(row['draft']) is not bool:invalid('MCP_REMOTE_RESULT_INVALID')
            for k in ('updated_at','html_url'):
                if k in row and not text(row[k],512):invalid('MCP_REMOTE_RESULT_INVALID')
    return v
