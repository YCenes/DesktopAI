"""Skills B: explicit synthetic JSON, temp authenticated store, fake native tools."""
import copy
import json
import threading
from pathlib import Path
import pytest
from nova.domain.skills import parse_import,parse_manifest,MAX_IMPORT_BYTES
from nova.domain.tasks import TaskError
from nova.domain.planning import manifest,GROUNDING_VERSION
from nova.infrastructure.capability_store import CapabilityStore
from nova.api.plan_schemas import PlanView,SkillList,ImportedRecordView
from nova.api.skill_import_schemas import ImportPreview
from test_plans import fake_service,grant,wait
from test_recovery import permissions

EXAMPLE=Path(__file__).resolve().parents[3]/'docs/examples/skills/quick-system.json'
def definition():return json.loads(EXAMPLE.read_text(encoding='utf8'))
def setup(tmp_path):
    s,calls=fake_service(tmp_path/'tasks');s.plans.skills.imports._store=CapabilityStore(tmp_path/'imported-skills.sqlite3',key=b'i'*32)
    return s,calls,s.plans.skills.imports
def admitted(imports,raw=None):
    p=imports.preview(json.dumps(raw or definition(),ensure_ascii=False),'synthetic.json');ImportPreview.model_validate(p)
    r=imports.admit(p['ticket'],p['replaces_version'] is not None);ImportedRecordView.model_validate(r);return r
def enable(imports,r):return imports.change(r['skill_id'],r['version'],r['manifest_sha256'],r['revision'],enabled=True)
def prepare(s,r):return s.plans.skills.prepare(r['skill_id'],r['version'],r['manifest_sha256'],{},revision=r['revision'])

def test_complete_offline_import_compile_execution_disable_history(tmp_path):
    s,calls,imports=setup(tmp_path);grant(s)
    try:
        r=admitted(imports);assert r['origin']=='imported' and not r['enabled'] and not calls and not s.list_tasks()
        with pytest.raises(TaskError):prepare(s,r)
        r=enable(imports,r);assert not calls
        p=prepare(s,r);PlanView.model_validate(p);assert p['spec']['schema_version']==5 and p['spec']['skill']['origin']=='imported'
        assert not calls and not s.list_tasks()
        s.plans.submit(p['spec']['plan_id'],0);final=wait(s,p['spec']['plan_id'])
        assert final['status']=='completed' and calls==['cpu','memory','power']
        imports.change(r['skill_id'],r['version'],r['manifest_sha256'],r['revision'],enabled=False)
        assert s.plans.view(p['spec']['plan_id'])==final
        assert len(s.plans.skills.listing()['skills'])==5
    finally:s.close()

@pytest.mark.parametrize('mode',['unknown','mutation','builtin','unknown_field','cycle','condition','binding','permission','limits','path','url','script','version','duplicate_tool','input'])
def test_invalid_external_definitions(mode):
    d=definition()
    if mode=='unknown':d['workflow'][0]['tool_id']='windows.unknown'
    if mode=='mutation':d['workflow'][0]['tool_id']='windows.set_output_volume'
    if mode=='builtin':d['skill_id']='can.system.overview'
    if mode=='unknown_field':d['surprise']=True
    if mode=='cycle':d['workflow'][0]['depends_on']=['s3']
    if mode=='condition':d['workflow'][1]['condition']={'kind':'eval','expression':'1'}
    if mode=='binding':d['workflow'][0]['arguments']={'input':'path'}
    if mode=='permission':d['required_scopes']=['*']
    if mode=='limits':d['budget_seconds']=100
    if mode=='path':d['description']='C:\\private\\secret.txt'
    if mode=='url':d['description']='https://example.invalid/skill'
    if mode=='script':d['script']='print(1)'
    if mode=='version':d['version']='01.0.0'
    if mode=='duplicate_tool':d['workflow'][1]['tool_id']=d['workflow'][0]['tool_id']
    if mode=='input':d['inputs']=[{'name':'path','kind':'string'}]
    with pytest.raises(TaskError):parse_import(json.dumps(d))

@pytest.mark.parametrize('raw',['','{','[]','{"x":1,"x":2}','NaN','['*100+'0'+']'*100,' '* (MAX_IMPORT_BYTES+1),'\ud800'])
def test_bounded_parse(raw):
    with pytest.raises(TaskError):parse_import(raw)

def test_optional_description_and_no_nl_or_capability_change():
    d=definition();del d['description'];assert parse_import(json.dumps(d)).description==''
    assert manifest('CPU ve RAM kullanımımı birlikte göster.') is not None
    assert GROUNDING_VERSION=='turkish-grounding-3-skills'
    d['display_name']='Sistem durumu'
    with pytest.raises(TaskError):parse_import(json.dumps(d))

def test_explicit_upgrade_snapshot_and_stale_draft(tmp_path):
    s,calls,imports=setup(tmp_path)
    try:
        old=enable(imports,admitted(imports));p=prepare(s,old)
        d=definition();d['description']='Changed source only'
        with pytest.raises(TaskError):imports.preview(json.dumps(d),'changed.json')
        assert s.plans.view(p['spec']['plan_id'])['spec']==p['spec']
        d['version']='2.0.0';preview=imports.preview(json.dumps(d),'changed.json')
        with pytest.raises(TaskError):imports.admit(preview['ticket'],False)
        new=imports.admit(preview['ticket'],True);assert not new['enabled']
        with pytest.raises(TaskError):s.plans.submit(p['spec']['plan_id'],0)
        assert s.plans.view(p['spec']['plan_id'])['spec']==p['spec'] and not calls
        new=enable(imports,new);fresh=prepare(s,new)
        imports.change(new['skill_id'],new['version'],new['manifest_sha256'],new['revision'],archive=True)
        assert s.plans.view(fresh['spec']['plan_id'])['spec']==fresh['spec']
        with pytest.raises(TaskError):s.plans.submit(fresh['spec']['plan_id'],0)
    finally:s.close()

def test_disable_reenable_never_revives_old_draft(tmp_path):
    s,calls,imports=setup(tmp_path)
    try:
        r=enable(imports,admitted(imports));p=prepare(s,r)
        off=imports.change(r['skill_id'],r['version'],r['manifest_sha256'],r['revision'],enabled=False)
        enable(imports,off)
        with pytest.raises(TaskError):s.plans.submit(p['spec']['plan_id'],0)
        assert not calls
    finally:s.close()

def test_single_use_stale_preview_and_tamper(tmp_path):
    s,calls,imports=setup(tmp_path)
    try:
        p=imports.preview(EXAMPLE.read_text(encoding='utf8'),'example.json')
        imports.clock=lambda:float('inf')
        with pytest.raises(TaskError):imports.admit(p['ticket'],False)
        imports.clock=__import__('time').monotonic
        r=admitted(imports)
        with pytest.raises(TaskError):imports.admit(p['ticket'],False)
        with imports._store.transaction() as db:db.execute("UPDATE records SET body='{}' WHERE key=?",(r['admission_id'],))
        with pytest.raises(TaskError):s.plans.skills.listing()
        assert not calls
    finally:s.close()

def test_c1_unconditional_imported_root_uses_original_limits(tmp_path):
    s,calls,imports=setup(tmp_path)
    try:
        d=definition();d['workflow'][2]['tool_id']='windows.list_visible_apps'
        r=enable(imports,admitted(imports,d));permissions(s,apps=False);p=prepare(s,r);pid=p['spec']['plan_id']
        s.plans.submit(pid,0);root=wait(s,pid);assert root['status']=='partially_completed'
        permissions(s);v=s.plans.recovery.prepare(pid,root['revision']);assert v['proposal']['schema_version']==3
        rr=s.plans.recovery.submit(pid,root['revision']);wait(s,rr['continuation']['spec']['plan_id'])
        assert s.plans.recovery.view(pid)['assessment']=='satisfied' and s.plans.view(pid)['status']=='partially_completed'
        assert calls==['cpu','memory','apps']
    finally:s.close()

def test_actual_worker_lease_blocks_disable_after_caller_timeout(tmp_path):
    s,calls,imports=setup(tmp_path);grant(s);entered=threading.Event();release=threading.Event();original=s.registry.windows.system.measure
    def blocking(*a,**kw):entered.set();release.wait(3);return original(*a,**kw)
    s.registry.windows.system.measure=blocking;s.execution.native_timeout=.03
    try:
        r=enable(imports,admitted(imports));p=prepare(s,r);s.plans.submit(p['spec']['plan_id'],0)
        assert entered.wait(2);s.plans.thread.join(2)
        assert s.plans.view(p['spec']['plan_id'])['status']=='unknown'
        with pytest.raises(TaskError,match='native'):imports.change(r['skill_id'],r['version'],r['manifest_sha256'],r['revision'],enabled=False)
        release.set()
    finally:release.set();s.close()

def test_api_sqlite_transport_roundtrip():
    from skill_import_contract_fixture import fixture
    data=fixture();assert data['final']['spec']['schema_version']==5
    SkillList.model_validate(data['listing'])

def test_source_file_change_and_restart_never_replays_or_reloads(tmp_path):
    source=tmp_path/'source.json';source.write_text(EXAMPLE.read_text(encoding='utf8'),encoding='utf8')
    s,calls,imports=setup(tmp_path)
    preview=imports.preview(source.read_text(encoding='utf8'),'source.json');r=enable(imports,imports.admit(preview['ticket'],False));p=prepare(s,r)
    source.write_text('{"script":"untrusted"}',encoding='utf8');assert s.plans.view(p['spec']['plan_id'])['spec']==p['spec'];s.close()
    s,calls=fake_service(tmp_path/'tasks');s.plans.skills.imports._store=CapabilityStore(tmp_path/'imported-skills.sqlite3',key=b'i'*32)
    try:
        assert s.plans.skills.detail(r['skill_id'])['enabled']
        view=s.plans.view(p['spec']['plan_id']);assert view['status']=='cancelled' and view['spec']==p['spec'] and not calls
    finally:s.close()

def test_conditional_import_recovery_stays_out_of_scope(tmp_path):
    s,calls,imports=setup(tmp_path)
    try:
        from nova.domain.skills import BUILTIN_DEFINITIONS
        d=copy.deepcopy(BUILTIN_DEFINITIONS[2]);d.update(skill_id='imported.conditional',selector_key='explicit',display_name='İçe aktarılan RAM koşulu')
        r=enable(imports,admitted(imports,d));permissions(s,apps=False)
        p=s.plans.skills.prepare(r['skill_id'],r['version'],r['manifest_sha256'],{'threshold':0},revision=r['revision'])
        s.plans.submit(p['spec']['plan_id'],0);wait(s,p['spec']['plan_id'])
        permissions(s);assert s.plans.recovery.view(p['spec']['plan_id'])['reason']=='unsupported'
    finally:s.close()
