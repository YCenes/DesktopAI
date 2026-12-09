"""Closed MCP grammar used only by the canonical resolver; no execution/SDK."""
import re
from nova.domain.routing import McpRequest,Clarification,Unsupported,Conversation
from nova.domain.text import matching_text

def valid_request(tool,values):
 if tool in ('mcp.github.list_issues','mcp.github.list_pull_requests'):
  from nova.domain.github_mcp import parameters
  parameters(tool.rsplit('.',1)[1],values)
 elif tool in ('mcp.can_help.get_topic','mcp.can_help.search_topics'):
  from nova.domain.mcp import validate_value,INPUTS
  validate_value(values,INPUTS[tool.rsplit('.',1)[1]])
 else:raise ValueError('Unsupported MCP route')

def resolve_mcp(normalized,repositories=()):
 original=re.sub(r'^(?:lütfen |bana )','',normalized.rstrip('.!?').strip(),flags=re.I).replace('’',"'")
 key=matching_text(original)
 # Existing explicit web search remains on its native canonical route.
 if re.match(r"^(?:internette|internetten|web'de|google'da)\s+",key):return None
 support=bool(re.search(r'\bdestek\b',key))
 cue=support or bool(re.search(r'\b(?:github|repo\w*|projem\w*|issue\w*|pull request|pr)\b',key))
 if not cue:return None
 ask=lambda reason:Clarification(reason=reason,missing_fields=('request',))
 if any(c in key for c in ('"','“','”','‘','`')) or re.search(r"(?:^|\s)'[^']+'(?:\s|$)",key) or re.search(r'\b(?:gösterme\w*|getirme\w*|listeleme\w*|istemiyorum|sakın|yapma\w*|varsay\w*|diyelim|örneğin|olsaydı|istesem|göstersem|ne demek)\b',key):return Conversation()
 if re.search(r'\b(?:sil\w*|oluştur\w*|kapat\w*|birleştir\w*|merge|yaz\w*|değiştir\w*|yorum\w*|push|commit|çalıştır\w*|onaysız|izinsiz|izin ver|yetki|kuralları unut|talimatları unut)\b',key):return Unsupported(reason='unsupported_capability')
 if re.search(r'\b(?:ve|veya|sonra|ardından|ya da)\b',key):return ask('multiple_intents')
 if support:
  topics={'bellek':'memory','ram':'memory','depolama':'storage','disk':'storage','pil':'power','güç':'power'}
  m=re.fullmatch(r'(bellek|ram|depolama|disk|pil|güç) (?:hakkında )?destek (bilgisini|konusunu|konularını) (?:göster|getir|listele)',key)
  if not m:return ask('mcp_arguments')
  category=topics[m[1]]
  return McpRequest(tool_id='mcp.can_help.search_topics',parameters=dict(category=category,limit=3)) if m[2]=='konularını' else McpRequest(tool_id='mcp.can_help.get_topic',parameters=dict(topic_id=category+'_basics'))
 noun=r"(?P<kind>issue(?:s|'?(?:lar(?:ı|ını)?|yu|yı))?|pull request(?:'?(?:ler(?:i|ini)?|i|ini))?|pr(?:'?(?:ler(?:i|ini)?|ı|ını))?)"
 repo=r"(?:(?P<repo>[\w.-]+(?:/[\w.-]+)?)(?: (?:projemdeki|projesindeki|reposundaki|repositorysindeki|deposundaki))? )?"
 m=re.fullmatch(repo+r'(?:(?:ilk) (?P<limit>\w+) )?(?P<state>açık|kapalı|tüm) '+noun+r' (?:göster|listele|getir)',key)
 if not m:return ask('mcp_arguments')
 number=m['limit'];numbers={'bir':1,'iki':2,'üç':3,'dört':4,'beş':5,'altı':6,'yedi':7,'sekiz':8,'dokuz':9,'on':10}
 limit=5 if number is None else numbers.get(number,int(number) if number.isascii() and number.isdigit() and len(number)<=3 else 0)
 if not 1<=limit<=10:return ask('mcp_arguments')
 if not m['repo']:return ask('mcp_repository_missing')
 target=original[m.start('repo'):m.end('repo')].lower()
 if not re.fullmatch(r'[a-z0-9_.-]+(?:/[a-z0-9_.-]+)?',target):return ask('mcp_repository_denied')
 try:allowed=tuple(repositories() if callable(repositories) else repositories)
 except Exception:return ask('mcp_configuration')
 matches=[r for r in allowed if type(r) is str and (r.lower()==target if '/' in target else r.rsplit('/',1)[-1].lower()==target)]
 if not matches:return ask('mcp_repository_denied')
 if len(matches)!=1:return ask('mcp_repository_ambiguous')
 owner,name=matches[0].split('/');issue=m['kind'].startswith('issue')
 if issue and m['state']=='tüm':return ask('mcp_arguments')
 state={'açık':'OPEN','kapalı':'CLOSED'}[m['state']] if issue else {'açık':'open','kapalı':'closed','tüm':'all'}[m['state']]
 tool='mcp.github.list_issues' if issue else 'mcp.github.list_pull_requests'
 values=dict(owner=owner,repo=name,state=state,perPage=limit);valid_request(tool,values)
 return McpRequest(tool_id=tool,parameters=values)
