"""Skills A: synthetic tools, temporary SQLite, no cloud or native dispatch."""
import copy
import json
from dataclasses import replace
from datetime import datetime,timezone
import pytest
from nova.domain import skills
from nova.domain.skills import BUILTINS,BUILTIN_DEFINITIONS,SkillRegistry,compile_steps,validate_inputs
from nova.domain.tasks import TaskError,ExecutionResult
from nova.domain.plans import validate_spec,goal_request,steps_for
from nova.domain.system_tools import AudioData,SystemDetails
from nova.api.plan_schemas import PlanView,SkillList,RecoveryView
from test_plans import fake_service,grant,wait,A,B,C
from test_recovery import permissions

def prepare(s,selector,values=None):
    x=BUILTINS.by_selector(selector)
    return s.plans.skills.prepare(x.skill_id,x.version,x.manifest_sha256,values or {})

@pytest.mark.parametrize('mode',['extra','duplicate','version','tool','mutation','binding','dependency','cycle','condition','profile','input','args'])
def test_manifest_rejection(mode):
    raw=copy.deepcopy(BUILTIN_DEFINITIONS[0])
    if mode=='extra':raw['grant']=True
    if mode=='duplicate':
        with pytest.raises(TaskError):SkillRegistry([raw,raw])
        return
    if mode=='version':raw['version']='latest'
    if mode=='tool':raw['workflow'][0]['tool_id']='windows.unknown'
    if mode=='mutation':raw['workflow'][0]['tool_id']='windows.set_output_volume'
    if mode=='binding':raw['workflow'][3]['arguments']['drive']['input']='path'
    if mode=='dependency':raw['workflow'][0]['depends_on']=['memory']
    if mode=='cycle':raw['workflow'][0]['depends_on']=['cpu']
    if mode=='condition':raw['workflow'][1]['condition']={'kind':'eval','expression':'true'}
    if mode=='profile':raw['execution_profile']='privileged'
    if mode=='input':raw['inputs'].append({'name':'path','kind':'string'})
    if mode=='args':raw['workflow'][0]['arguments']={'command':'bad'}
    with pytest.raises(TaskError):SkillRegistry([raw])

def test_duplicate_versions_and_tool_compatibility():
    first=copy.deepcopy(BUILTIN_DEFINITIONS[0]);other=copy.deepcopy(first);other['version']='2.0.0'
    with pytest.raises(TaskError):SkillRegistry([first,other])
    s=BUILTINS.by_selector('system_overview')
    from nova.application.tools import ToolRegistry
    from nova.infrastructure.windows_tools import WindowsTools
    registry=ToolRegistry(WindowsTools())
    assert BUILTINS.compatibility(s,registry.resolve) is None
    assert BUILTINS.compatibility(s,lambda x:replace(registry.resolve(x),risk='high'))=='TOOL_INCOMPATIBLE'
    assert BUILTINS.compatibility(s,lambda x:replace(registry.resolve(x),argument_schema=('path',)))=='TOOL_INCOMPATIBLE'
    assert BUILTINS.compatibility(s,ToolRegistry().resolve)=='TOOL_UNAVAILABLE'

@pytest.mark.parametrize('threshold',[0,1,65,99,100])
def test_exact_threshold_and_legacy_compiler_parity(threshold):
    x=BUILTINS.by_selector('memory_condition')
    steps=compile_steps(x,{'threshold':threshold})
    assert steps==steps_for('memory_condition',None,threshold)
    assert steps[1]['condition']=={'kind':'memory_usage_above','source_step_id':'memory','percent':threshold}
    assert steps[1]['depends_on']==['memory']

@pytest.mark.parametrize('value',[True,-1,101,1.5,'65',None])
def test_invalid_threshold(value):
    with pytest.raises(TaskError):validate_inputs(BUILTINS.by_selector('memory_condition'),{'threshold':value})

@pytest.mark.parametrize('values',[{}, {'drive':'C:'},{'drive':'c'},{'drive':'\\server'},{'drive':'C','path':'secret'}])
def test_drive_never_defaulted(values):
    with pytest.raises(TaskError):validate_inputs(BUILTINS.by_selector('system_overview'),values)

def test_discovery_and_all_four_compilations_no_execution(tmp_path):
    s,calls=fake_service(tmp_path/'db')
    try:
        listing=s.plans.skills.listing();SkillList.model_validate(listing)
        assert len(listing['skills'])==4 and all(x['available'] for x in listing['skills'])
        for x in listing['skills']:
            inputs={'drive':'D'} if x['inputs'] and x['inputs'][0]['name']=='drive' else {'threshold':0} if x['inputs'] else {}
            p=s.plans.skills.prepare(x['skill_id'],x['version'],x['manifest_sha256'],inputs)
            PlanView.model_validate(p);assert p['spec']['schema_version']==4
            assert p['spec']['skill']['inputs']==inputs
            assert len(p['required_scopes'])>=1
        assert not calls and not s.list_tasks()
        for key,drive,threshold in [('system_overview','D',None),('performance_assessment',None,None)]:
            assert compile_steps(BUILTINS.by_selector(key),{'drive':drive} if drive else {})==steps_for(key,drive,threshold)
    finally:s.close()

@pytest.mark.parametrize('mutation',['hash','version','origin','tool','args','goal','bool','extra'])
def test_provenance_and_exact_workflow_fail_closed(tmp_path,mutation):
    s,calls=fake_service(tmp_path/'db')
    try:
        spec=prepare(s,'memory_condition',{'threshold':1})['spec'];bad=copy.deepcopy(spec)
        if mutation in ('hash','version','origin'):bad['skill'][{'hash':'manifest_sha256','version':'version','origin':'origin'}[mutation]]={'hash':'0'*64,'version':'2.0.0','origin':'frontend'}[mutation]
        if mutation=='tool':bad['steps'][1]['tool_id']='windows.get_cpu_info'
        if mutation=='args':bad['steps'][0]['arguments']={'path':'bad'}
        if mutation=='goal':bad['goal']=A
        if mutation=='bool':bad['steps'][1]['condition']['percent']=True
        if mutation=='extra':bad['skill']['authorized']=True
        with pytest.raises(TaskError):validate_spec(bad)
        assert not calls and not s.list_tasks()
    finally:s.close()

def test_archived_manifest_remains_readable_but_not_executable(tmp_path,monkeypatch):
    s,calls=fake_service(tmp_path/'db')
    try:
        p=prepare(s,'performance_assessment');originals=copy.deepcopy(BUILTIN_DEFINITIONS)
        changed=copy.deepcopy(list(originals));changed[1]['version']='2.0.0';changed[1]['description']='Yeni sürüm'
        registry=SkillRegistry(changed,archives=[originals[1]])
        monkeypatch.setattr(skills,'BUILTINS',registry);s.plans.skills.registry=registry
        assert s.plans.view(p['spec']['plan_id'])['spec']==p['spec']
        with pytest.raises(TaskError,match='Beceri'):s.plans.submit(p['spec']['plan_id'],0)
        assert not calls and not s.list_tasks()
    finally:s.close()

@pytest.mark.parametrize('level,threshold,executed',[(0,0,False),(1,0,True),(100,100,False)])
def test_v4_condition_strictly_greater(tmp_path,level,threshold,executed):
    s,calls=fake_service(tmp_path/'db',level);grant(s)
    try:
        p=prepare(s,'memory_condition',{'threshold':threshold});s.plans.submit(p['spec']['plan_id'],0);v=wait(s,p['spec']['plan_id'])
        assert v['status']=='completed' and calls==(['memory','apps'] if executed else ['memory'])
        assert s.plans.recovery.view(p['spec']['plan_id'])['reason']=='unsupported'
    finally:s.close()

def test_v4_permission_and_c1_recovery(tmp_path):
    s,calls=fake_service(tmp_path/'db')
    try:
        permissions(s,apps=False);p=prepare(s,'performance_assessment');pid=p['spec']['plan_id']
        s.plans.submit(pid,0);root=wait(s,pid)
        assert root['status']=='partially_completed' and calls==['cpu','memory']
        assert s.plans.recovery.view(pid)['reason']=='permission_required'
        permissions(s);preview=s.plans.recovery.prepare(pid,root['revision']);RecoveryView.model_validate(preview)
        assert preview['proposal']['schema_version']==3 and len(preview['proposal']['recovery']['retained'])==2
        r=s.plans.recovery.submit(pid,root['revision']);wait(s,r['continuation']['spec']['plan_id'])
        assert s.plans.recovery.view(pid)['assessment']=='satisfied'
        assert s.plans.view(pid)['status']=='partially_completed' and calls==['cpu','memory','apps']
    finally:s.close()

@pytest.mark.parametrize('goal',[A,B,C,'Pil ve sistem sesi durumunu göster.'])
def test_known_goal_and_negative_quote_barriers(goal):
    from nova.domain.router import IntentRouter
    assert IntentRouter().resolve(goal)[1].kind=='plan_proposal'
    assert goal_request('"'+goal+'"') is None
    assert goal_request(goal+' Bunu yapma.') is None

def test_new_grounding_does_not_inherit_old_live_admission():
    from nova.application.planning_request import build_request,PROBE_GOAL
    from nova.application.tools import ToolRegistry
    from nova.infrastructure.model_catalog import ModelCatalog
    catalog=ModelCatalog(clock=lambda:datetime(2026,12,3,17,tzinfo=timezone.utc))
    request=build_request(catalog.get('mistral/mistral-small'),PROBE_GOAL,ToolRegistry(object()))
    assert not catalog.supports_planner(request)

def test_authenticated_api_sqlite_fixture():
    from skills_contract_fixture import fixture
    result=fixture()
    assert result['final']['status']=='completed' and result['final']['spec']['schema_version']==4
    assert len(result['history']['tasks'])==2

def test_new_skill_voice_proposal_stays_behind_review(tmp_path):
    from nova.application.voice import VoiceService
    from nova.infrastructure.chat_runtime import ChatRuntime
    from test_voice import Audio,Speech,record,wait as voice_wait
    goal='Pil ve sistem sesi durumunu göster.'
    runtime=ChatRuntime(tmp_path/'budget');voice=VoiceService(Audio(),Speech(goal),runtime.get,review_required=True)
    try:
        session=record(voice);v=voice_wait(voice)
        assert v['state']=='reviewing' and v['routing'] is None and runtime.service is None
        voice.confirm(session,goal);v=voice_wait(voice)
        assert v['routing']['kind']=='plan_proposal' and v['routing']['template']=='power_audio_snapshot'
        assert runtime.get().state()['usage']['requests']==0
    finally:voice.close();runtime.close()
