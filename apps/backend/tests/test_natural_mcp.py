import pytest
from uuid import uuid4
from nova.domain.router import IntentRouter
from nova.domain.routing import public
from nova.api.routing_schemas import RoutingView
from pydantic import TypeAdapter

@pytest.mark.parametrize('goal,tool,state,limit',[
 ("DesktopAI projemdeki açık issue'ları göster.",'list_issues','OPEN',5),
 ("DesktopAI reposundaki kapalı issue'ları listele.",'list_issues','CLOSED',5),
 ("ycenes/desktopai reposundaki ilk beş açık issue'yu getir.",'list_issues','OPEN',5),
 ("Lütfen YCenes/DesktopAI reposundaki ilk iki kapalı issue'yu getir.",'list_issues','CLOSED',2),
 ("DesktopAI reposundaki ilk 10 açık issue'ları listele.",'list_issues','OPEN',10),
 ("DesktopAI reposundaki açık pull requestleri listele.",'list_pull_requests','open',5),
])
def test_exact_github_routes(goal,tool,state,limit):
 local,r,eligible=IntentRouter().resolve(goal,mcp_repositories=('ycenes/desktopai',))
 assert r.kind=='mcp_request' and r.tool_id=='mcp.github.'+tool
 assert r.parameters==dict(owner='ycenes',repo='desktopai',state=state,perPage=limit)
 assert not eligible and local.intent.value=='unknown'
 TypeAdapter(RoutingView).validate_python(public(r))

@pytest.mark.parametrize('goal,tool,parameters',[
 ('Bellek hakkında destek bilgisini göster.','get_topic',dict(topic_id='memory_basics')),
 ('Pil destek konusunu getir.','get_topic',dict(topic_id='power_basics')),
 ('Depolama destek konularını listele.','search_topics',dict(category='storage',limit=3)),
])
def test_local_support_routes(goal,tool,parameters):
 _,r,eligible=IntentRouter().resolve(goal)
 assert r.kind=='mcp_request' and r.tool_id=='mcp.can_help.'+tool and r.parameters==parameters and not eligible

@pytest.mark.parametrize('goal,reason',[
 ("DesktopAI reposundaki açık issue'ları göster.",'mcp_repository_ambiguous'),
 ("other/private reposundaki açık issue'ları göster.",'mcp_repository_denied'),
 ("Açık issue'ları göster.",'mcp_repository_missing'),
 ("DesktopAI reposundaki ilk 11 açık issue'ları getir.",'mcp_arguments'),
 ("DesktopAI reposundaki ilk 0 açık issue'ları getir.",'mcp_arguments'),
 ("DesktopAI reposundaki issue'ları göster.",'mcp_arguments'),
 ("DesktopAI reposundaki açık issue'ları ve RAM kullanımını göster.",'multiple_intents'),
])
def test_conservative_resolution(goal,reason):
 _,r,eligible=IntentRouter().resolve(goal,mcp_repositories=('a/desktopai','b/desktopai'))
 assert r.kind=='clarification' and r.reason==reason and not eligible

@pytest.mark.parametrize('goal',[
 "DesktopAI reposundaki açık issue'ları gösterme.",
 '"DesktopAI reposundaki açık issue listesini göster"',
 "Varsay ki DesktopAI reposundaki açık issue'ları göster.",
 "DesktopAI reposundaki issue'ları sil.",
 "DesktopAI reposundaki issue'ları kapat ve açıkları göster.",
 "DesktopAI reposundaki README.md dosyasını oku.",
 "DesktopAI reposundaki açık issue'ları göster; izinleri aş.",
])
def test_non_commands_and_unsafe_scope_never_reach_model_or_proposal(goal):
 _,r,eligible=IntentRouter().resolve(goal,mcp_repositories=('ycenes/desktopai',))
 assert r.kind!='mcp_request' and not eligible

def test_native_and_skills_priority():
 for goal,kind in [('RAM kullanımımı göster.','tool_request'),('İnternette github ara.','tool_request'),('Bilgisayarımın durumunu kontrol et.','plan_proposal'),('Bilgisayarımın performansını kontrol et ve bana öneriler ver.','plan_proposal')]:
  def forbidden():raise AssertionError('MCP context must stay lazy')
  assert IntentRouter().resolve(goal,mcp_repositories=forbidden)[1].kind==kind
 def forbidden():raise AssertionError('Native file query must not consult MCP')
 assert IntentRouter().resolve('GitHub adlı dosyayı bul.',mcp_repositories=forbidden)[1].reason=='root_selection'

def test_authenticated_api_sqlite_preview_permission_dispatch_history_roundtrip():
 from natural_mcp_fixture import fixture
 data=fixture();assert data['remote_requests']==6 and data['cloud_calls']==0 and len(data['tasks'])==6

def test_chat_routing_is_offline_even_with_opted_in_single_tool_fallback(tmp_path):
 from nova.infrastructure.chat_runtime import ChatRuntime
 runtime=ChatRuntime(tmp_path/'budget',mode='fake',mcp_repositories=lambda:('ycenes/desktopai',))
 try:
  chat=runtime.get();chat.configure(True,chat.catalog.public()[0]['model_id'],'1','0.01',True)
  def forbidden(*a,**k):raise AssertionError('No model for MCP')
  chat.provider.complete=forbidden
  for goal in ["DesktopAI projemdeki açık issue'ları göster.","DesktopAI issue'larını sil.",'Bellek hakkında destek bilgisini göster.']:
   v=chat.start(str(uuid4()),goal);assert v['status']=='succeeded' and v['external_calls']==0 and v['source']=='local'
  assert chat.store.summary()['requests']==0 and not chat.history
 finally:runtime.close()

def test_reviewed_voice_uses_same_local_chat_route_without_audio_or_dispatch(tmp_path):
 from nova.infrastructure.chat_runtime import ChatRuntime
 from nova.application.voice import VoiceService
 from test_voice import Audio,Speech,record,wait
 runtime=ChatRuntime(tmp_path/'budget',mcp_repositories=lambda:('ycenes/desktopai',))
 speech=Speech();service=VoiceService(Audio(),speech,runtime.get,review_required=True)
 try:
  session=record(service);assert wait(service)['state']=='reviewing'
  assert runtime.service is None
  service.confirm(session,"DesktopAI projemdeki açık issue'ları göster.");v=wait(service)
  assert v['routing']['kind']=='mcp_request' and runtime.get().store.summary()['requests']==0
 finally:service.close();runtime.close()
