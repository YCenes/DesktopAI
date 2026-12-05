import pytest
from uuid import uuid4
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from plan_contract_fixture import fixture
from test_plans import A,B,C

def test_actual_api_graph_sqlite_and_transport():
    data=fixture()
    assert [p['spec']['template'] for p in data['plans']]==['system_overview','performance_assessment','memory_condition']
    for text,chat in zip(data['text'],data['chat']):
        assert text['routing']['kind']==chat['routing']['kind']=='plan_proposal'
        assert text['external_calls']==chat['external_calls']==0
    assert data['plans'][0]['spec']['drive']=='D'
    assert all(p['budget_seconds']==20 for p in data['plans'])

@pytest.fixture
def client(tmp_path):
    app=create_app(Settings('c'*64,43210,task_database=tmp_path/'tasks',budget_database=tmp_path/'budget',permission_management_token='d'*64))
    with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as c:yield c

@pytest.mark.parametrize('path,body',[('plans/prepare',{'goal':B}),('plans/'+str(uuid4())+'/submit',{'revision':0}),('plans/'+str(uuid4())+'/cancel',{'revision':0})])
def test_private_main_authority_required(client,path,body):
    response=client.post('/api/v1/'+path,json=body,headers={'x-can-permission-token':'incorrect'})
    assert response.status_code==403
    assert client.get('/api/v1/windows/tasks').json()['tasks']==[]

@pytest.mark.parametrize('body',[{'goal':A},{'goal':B,'tool':'shell'},{'goal':B,'drive':'C'},{'goal':A,'drive':'C:'},{'goal':B,'approved':True}])
def test_prepare_fail_closed_without_child(client,body):
    assert client.post('/api/v1/plans/prepare',json=body).status_code==422
    assert client.get('/api/v1/windows/tasks').json()['tasks']==[]

def test_missing_permission_and_no_auto_task_on_route(client):
    for goal in (A,B,C):
        assert client.post('/api/v1/text',json={'text':goal}).json()['routing']['kind']=='plan_proposal'
    assert client.get('/api/v1/windows/tasks').json()['tasks']==[]
    p=client.post('/api/v1/plans/prepare',json={'goal':B}).json();pid=p['spec']['plan_id']
    client.post('/api/v1/plans/'+pid+'/submit',json={'revision':0}).raise_for_status()
    client.app.state.tasks.get().plans.thread.join(3)
    v=client.get('/api/v1/plans/'+pid).json()
    assert v['status']=='failed' and len(client.get('/api/v1/windows/tasks').json()['tasks'])==1
    assert v['steps'][0]['child']['error_code']=='SYSTEM_PERMISSION_DENIED'

def test_revision_receipts_and_cancel_draft(client):
    p=client.post('/api/v1/plans/prepare',json={'goal':B}).json();pid=p['spec']['plan_id']
    assert client.post('/api/v1/plans/'+pid+'/submit',json={'revision':True}).status_code==422
    assert client.post('/api/v1/plans/'+pid+'/submit',json={'revision':9}).status_code==409
    assert client.post('/api/v1/plans/'+pid+'/cancel',json={'revision':0}).json()['status']=='cancelled'
    assert client.post('/api/v1/plans/'+pid+'/submit',json={'revision':0}).json()['status']=='cancelled'
    assert client.get('/api/v1/windows/tasks').json()['tasks']==[]
