"""Bounded GitHub inline file representations; no resource/network resolution."""
import re
from urllib.parse import unquote
from nova.domain.tasks import TaskError

REASONS={
 'representation':'Tek gömülü metin dosyası bekleniyor; dizin, binary ve haricî resource link desteklenmiyor.',
 'ambiguous':'Dosya sonucu birden fazla veya çelişkili kaynak içeriyor.',
 'uri_mismatch':'Dönen kaynak repository, dosya yolu veya açık ref/SHA ile eşleşmiyor.',
 'mime':'Dosyanın MIME türü desteklenen metin türlerinden değil.',
 'encoding':'Dosya geçerli UTF-8 metin değil veya desteklenmeyen encoding/karakter içeriyor.',
 'size':'Dosya metni 12 KiB sınırını aşıyor.',
 'unsafe_reference':'Sunucu örtük referans değişimi veya symlink çözümü bildirdi; sonuç kullanılmadı.',
 'schema':'Dosya sonucu kabul edilmiş output schema ile eşleşmiyor.',
 'content_mismatch':'Structured ve content temsilleri aynı dosya sonucunu göstermiyor.',
}
def reject(reason):
 raise TaskError('MCP_REMOTE_FILE_UNSUPPORTED',f'GitHub dosya sonucu [{reason}]: {REASONS[reason]} Otomatik tekrar yapılmadı.',409)

def utf8(value):
 if type(value) is not str:reject('representation')
 try:raw=value.encode('utf8',errors='strict')
 except UnicodeError:reject('encoding')
 if any(ord(c)<32 and c not in '\n\r\t' for c in value):reject('encoding')
 return raw

def uri_matches(uri,args):
 # Decode once, component by component. No URL resolution, path normalization,
 # ref-to-SHA inference, case folding of paths/refs, query or fragment support.
 if type(uri) is not str or len(uri)>2048 or not uri.lower().startswith('repo://') or '?' in uri or '#' in uri:return False
 parts=uri[7:].split('/')
 try:
  if any(re.search(r'%(?![A-Fa-f0-9]{2})',p) for p in parts):return False
  parts=[unquote(p,encoding='utf8',errors='strict') for p in parts]
 except UnicodeError:return False
 if len(parts)<6 or [p.lower() for p in parts[:2]]!=[args['owner'].lower(),args['repo'].lower()]:return False
 if 'sha' in args:
  return parts[2]=='sha' and parts[3].lower()==args['sha'].lower() and parts[4]=='contents' and parts[5:]==args['path'].split('/')
 ref=args['ref'].split('/',2)
 return len(parts)>=7 and parts[2:4]==ref[:2] and parts[4]==ref[2] and parts[5]=='contents' and parts[6:]==args['path'].split('/')

def blocks(values,args):
 if type(values) is not list or not 1<=len(values)<=8:reject('representation')
 resources=[];projection=[]
 for block in values:
  if type(block) is not dict:reject('representation')
  kind=block.get('type')
  if kind=='text':
   if set(block)-{'type','text','annotations','_meta'}:reject('representation')
   value=block.get('text');utf8(value)
   if len(value)>2048:reject('representation')
   if any(x in value.lower() for x in ('symlink','dereferenced','default branch')):reject('unsafe_reference')
   projection.append(dict(type='text',text=value))
  elif kind=='resource':
   if set(block)-{'type','resource','annotations','_meta'}:reject('representation')
   r=block.get('resource')
   if type(r) is not dict or 'blob' in r or set(r)-{'uri','mimeType','text','_meta'}:reject('representation')
   raw=utf8(r.get('text'))
   if len(raw)>12288:reject('size')
   if not uri_matches(r.get('uri'),args):reject('uri_mismatch')
   mime=r.get('mimeType')
   # TextResourceContents identifies decoded text even when optional MIME is absent.
   if mime is not None:
    if type(mime) is not str or len(mime)>160:reject('mime')
    fields=[p.strip().lower() for p in mime.split(';')];media=fields[0]
    if not re.fullmatch(r'text/[a-z0-9.+-]+',media) and media not in ('application/json','application/javascript','application/xml'):reject('mime')
    if len(fields)>2:reject('encoding')
    if len(fields)==2 and not re.fullmatch(r'charset\s*=\s*(?:"(?:utf-8|utf8|us-ascii)"|utf-8|utf8|us-ascii)',fields[1]):reject('encoding')
    if len(fields)==2 and 'us-ascii' in fields[1] and not raw.isascii():reject('encoding')
   resources.append(r['text'])
   # Only validated data participates in consistency checks, never metadata.
   projection.append(dict(type='resource',resource=dict(uri='bound-to-request',text=r['text'],mimeType=mime.lower().strip() if type(mime) is str else None)))
  else:reject('representation')
 if len(resources)!=1:reject('ambiguous')
 return resources[0],projection

def file_data(args,result,schema):
 from jsonschema import Draft202012Validator
 from nova.domain.github_mcp import parse
 content=result.get('content');data=result.get('structuredContent')
 if data is None:
  # Standard MCP TextContent + EmbeddedResource are already returned data.
  blocks(content,args)
  data=dict(content=[{k:({rk:rv for rk,rv in v.items() if rk!='_meta'} if k=='resource' else v) for k,v in b.items() if k not in ('annotations','_meta')} for b in content])
 elif type(data) is not dict or set(data)!={'content'}:reject('representation')
 if not Draft202012Validator(schema).is_valid(data):reject('schema')
 text,expected=blocks(data.get('content'),args)
 if content:
  if all(type(b) is dict and b.get('type')=='text' for b in content):
   # Existing JSON text mirror remains strict; no free-form JSON extraction.
   for b in content:
    if set(b)-{'type','text','annotations','_meta'} or type(b.get('text')) is not str:reject('content_mismatch')
    try:copy=parse(b['text'].encode('utf8'))
    except Exception:reject('content_mismatch')
    if copy!=data:reject('content_mismatch')
  else:
   _,actual=blocks(content,args)
   if actual!=expected:reject('content_mismatch')
 return dict(kind='file',path=args['path'],reference=args.get('ref') or args['sha'],text=text,completeness='complete')
