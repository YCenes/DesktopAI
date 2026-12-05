"""CAN-owned readonly MCP contracts. No SDK, process, provider or filesystem."""
from dataclasses import dataclass
import hashlib,json,math,re,unicodedata

PROTOCOL='2026-07-28'
POLICY='can-help-1'
SERVER='can_help'
SCOPE='mcp.can_help.read'
TOOLS=('mcp.can_help.search_topics','mcp.can_help.get_topic')
TOPICS=('memory_basics','storage_basics','power_basics')
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
def invalid(code='MCP_CONTRACT_INVALID'):
    from nova.domain.tasks import TaskError
    raise TaskError(code,'Bağlantı, araç kimliği veya veri sözleşmesi doğrulanamadı; otomatik tekrar yapılmadı.',409)
def text(v,n):
    return type(v) is str and 1<=len(v)<=n and not any(unicodedata.category(c) in ('Cc','Cf','Cs') for c in v)
def bounded(v,limit=65536):
    count=0
    def visit(x,depth):
        nonlocal count
        count+=1
        if count>1024 or depth>8:invalid('MCP_DATA_LIMIT')
        if type(x) is dict:
            if any(type(k) is not str or len(k)>128 for k in x):invalid()
            for k,a in x.items():visit(a,depth+1)
        elif type(x) is list:
            if len(x)>1024:invalid('MCP_DATA_LIMIT')
            for a in x:visit(a,depth+1)
        elif x is not None and type(x) not in (str,int,float,bool):invalid()
        elif type(x) is float and not math.isfinite(x):invalid()
    visit(v,0)
    try:
        if len(json.dumps(v,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf8'))>limit:invalid('MCP_DATA_LIMIT')
    except (UnicodeError,ValueError):invalid('MCP_DATA_LIMIT')
    return v
def parse_frame(raw):
    if type(raw) is not bytes or not 1<=len(raw)<=65536:invalid('MCP_FRAME_LIMIT')
    # Depth is checked before the JSON parser can construct an excessive tree.
    depth=0;quoted=False;escaped=False
    for c in raw:
        if quoted:
            if escaped:escaped=False
            elif c==92:escaped=True
            elif c==34:quoted=False
        elif c==34:quoted=True
        elif c in (91,123):
            depth+=1
            if depth>8:invalid('MCP_DATA_LIMIT')
        elif c in (93,125):depth-=1
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result:invalid()
            result[k]=v
        return result
    try:value=json.loads(raw.decode('utf8'),object_pairs_hook=unique,parse_constant=lambda _:invalid())
    except (ValueError,UnicodeError,RecursionError):invalid()
    bounded(value)
    if type(value) is not dict or value.get('jsonrpc')!='2.0':invalid()
    return value
def closed(properties):return dict(type='object',properties=properties,required=list(properties),additionalProperties=False)
ENUM=lambda values:dict(type='string',enum=list(values),maxLength=64)
INPUTS={
 'search_topics':closed(dict(category=ENUM(('all','memory','storage','power')),limit=dict(type='integer',minimum=1,maximum=3))),
 'get_topic':closed(dict(topic_id=ENUM(TOPICS))),
}
OUTPUTS={
 'search_topics':closed(dict(ids=dict(type='array',items=dict(type='string',minLength=1,maxLength=64),maxItems=3),data_origin=ENUM(('demo',)))),
 'get_topic':closed(dict(topic_id=ENUM(TOPICS),title=dict(type='string',minLength=1,maxLength=80),advice=dict(type='string',minLength=1,maxLength=1024),data_origin=ENUM(('demo',)))),
}
DESCRIPTIONS={'search_topics':'Örnek destek kataloğunda sınırlı konu kimliklerini listeler. Gerçek makine verisi değildir.','get_topic':'Seçilen örnek destek konusunu okur; sistemde değişiklik yapmaz.'}
def definition(name):
    if name not in INPUTS:invalid('MCP_TOOL_UNKNOWN')
    return dict(name=name,description=DESCRIPTIONS[name],inputSchema=INPUTS[name],outputSchema=OUTPUTS[name])
def schema_valid(v,depth=0):
    bounded(v,4096)
    if type(v) is not dict or depth>4:invalid('MCP_SCHEMA_UNSUPPORTED')
    kind=v.get('type');allowed={
        'object':{'type','properties','required','additionalProperties'},'array':{'type','items','maxItems'},
        'string':{'type','enum','minLength','maxLength'},'integer':{'type','minimum','maximum'},'boolean':{'type'}}
    if kind not in allowed or set(v)-allowed[kind]:invalid('MCP_SCHEMA_UNSUPPORTED')
    if kind=='object':
        if set(v)!=allowed[kind] or v['additionalProperties'] is not False or type(v['properties']) is not dict or len(v['properties'])>8 or type(v['required']) is not list or any(type(x) is not str for x in v['required']) or len(v['required'])!=len(v['properties']) or set(v['required'])!=set(v['properties']):invalid('MCP_SCHEMA_UNSUPPORTED')
        for x in v['properties'].values():schema_valid(x,depth+1)
    elif kind=='array':
        if set(v)!=allowed[kind] or type(v['maxItems']) is not int or not 0<=v['maxItems']<=8:invalid()
        schema_valid(v['items'],depth+1)
    elif kind=='string':
        if type(v.get('maxLength')) is not int or not 1<=v['maxLength']<=2048:invalid()
        if 'enum' in v and (type(v['enum']) is not list or not 1<=len(v['enum'])<=8 or any(not text(x,v['maxLength']) for x in v['enum'])):invalid()
    elif kind=='integer':
        if set(v)!=allowed[kind] or any(type(v[x]) is not int for x in ('minimum','maximum')) or not -1000<=v['minimum']<=v['maximum']<=1000:invalid()
    return v
def validate_value(v,s):
    kind=s['type']
    if kind=='object':
        if type(v) is not dict or set(v)!=set(s['properties']):invalid('MCP_ARGUMENTS_INVALID')
        for k,x in v.items():validate_value(x,s['properties'][k])
    elif kind=='array':
        if type(v) is not list or len(v)>s['maxItems']:invalid()
        for x in v:validate_value(x,s['items'])
    elif kind=='string':
        if not text(v,s['maxLength']) or 'enum' in s and v not in s['enum']:invalid('MCP_ARGUMENTS_INVALID')
    elif kind=='integer':
        if type(v) is not int or not s['minimum']<=v<=s['maximum']:invalid('MCP_ARGUMENTS_INVALID')
    elif kind=='boolean' and type(v) is not bool:invalid()
    return v
def validate_definition(raw):
    bounded(raw,8192)
    if type(raw) is not dict or set(raw)!={'name','description','inputSchema','outputSchema'} or raw.get('name') not in INPUTS or not text(raw.get('description'),400):invalid('MCP_TOOL_UNSUPPORTED')
    schema_valid(raw['inputSchema']);schema_valid(raw['outputSchema'])
    if raw!=definition(raw['name']):invalid('MCP_SCHEMA_CHANGED')
    return raw
@dataclass(frozen=True)
class McpArguments:
    server_admission_id:str
    tool_admission_id:str
    connection_epoch:str
    revision:int
    config_sha256:str
    contract_sha256:str
    parameters:dict
def validate_arguments(tool,args):
    from nova.domain.tasks import identifier
    if tool not in TOOLS or type(args) is not McpArguments:invalid('MCP_ARGUMENTS_INVALID')
    for x in (args.server_admission_id,args.tool_admission_id,args.connection_epoch):identifier(x)
    if type(args.revision) is not int or not 0<=args.revision<=2**53-2:invalid()
    for x in (args.config_sha256,args.contract_sha256):
        if type(x) is not str or not re.fullmatch('[a-f0-9]{64}',x):invalid()
    name=tool.rsplit('.',1)[1]
    if args.contract_sha256!=digest(definition(name)):invalid('MCP_SCHEMA_CHANGED')
    bounded(args.parameters,1024);validate_value(args.parameters,INPUTS[name])
@dataclass(frozen=True)
class McpDetails:
    completion:str
    server_id:str
    tool_id:str
    contract_sha256:str
    data:dict
def normalize_result(tool,result):
    name=tool.rsplit('.',1)[1]
    bounded(result,4096)
    if type(result) is dict and '_meta' in result:
        meta=result['_meta']
        if type(meta) is not dict or set(meta)-{'io.modelcontextprotocol/serverInfo'}:invalid('MCP_RESULT_INVALID')
        if 'io.modelcontextprotocol/serverInfo' in meta:
            info=meta['io.modelcontextprotocol/serverInfo']
            if type(info) is not dict or set(info)!={'name','version'} or not text(info['name'],80) or not text(info['version'],32):invalid('MCP_RESULT_INVALID')
        result={k:v for k,v in result.items() if k!='_meta'} # display-only; not authority/history
    if type(result) is not dict or result.get('resultType')!='complete' or result.get('isError') is not False or set(result)-{'resultType','isError','content','structuredContent'}:invalid('MCP_RESULT_INVALID')
    content=result.get('content',[])
    if type(content) is not list or len(content)>8:invalid('MCP_RESULT_INVALID')
    for block in content:
        if type(block) is not dict or set(block)!={'type','text'} or block['type']!='text' or not text(block['text'],2048):invalid('MCP_RESULT_INVALID')
    data=result.get('structuredContent');validate_value(data,OUTPUTS[name])
    if name=='search_topics' and (any(x not in TOPICS for x in data['ids']) or len(set(data['ids']))!=len(data['ids'])):invalid('MCP_RESULT_INVALID')
    return McpDetails('mcp_result',SERVER,tool,digest(definition(name)),data)
