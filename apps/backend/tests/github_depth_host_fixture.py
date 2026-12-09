"""Real isolated desktop startup, loopback auth API and controlled SSE carrier."""
import os,sys,json,subprocess,secrets,time
from pathlib import Path
from tempfile import TemporaryDirectory
import httpx
from test_process import read_line_with_timeout
from github_contract_fixture import SECRET

def fixture():
 root=Path(__file__).resolve().parents[3]
 # Same interpreter selection as backend.rs::base_python, not venv site startup.
 executable=next(line.removeprefix('executable = ').strip() for line in (root/'.venv/pyvenv.cfg').read_text().splitlines() if line.startswith('executable = '))
 with TemporaryDirectory(prefix='can-github-runtime-') as folder:
  env={k:v for k,v in os.environ.items() if k.upper() in ('SYSTEMROOT','WINDIR','TEMP','TMP','LOCALAPPDATA')}
  env.update(NOVA_LOAD_LOCAL_ENV='0',NOVA_LLM_MODE='disabled',NOVA_TASK_DATA_DIR=folder)
  process=subprocess.Popen([executable,'-I','-S','-u',str(Path(__file__).with_name('github_depth_host_child.py'))],cwd=root,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8',creationflags=subprocess.CREATE_NO_WINDOW)
  token=secrets.token_hex(32);private=secrets.token_hex(32)
  try:
   process.stdin.write(json.dumps(dict(protocol=1,token=token,permission_token=private))+'\n');process.stdin.flush()
   line=read_line_with_timeout(process.stdout,15);assert line, 'Isolated bootstrap did not start'
   handshake=json.loads(line)
   with httpx.Client(base_url=f"http://127.0.0.1:{handshake['port']}",headers={'Authorization':'Bearer '+token,'x-can-permission-token':private},trust_env=False,timeout=10) as client:
    end=time.monotonic()+10
    while True:
     try:ready=client.get('/api/v1/ready').status_code==200
     except httpx.TransportError:ready=False
     if ready:break
     assert time.monotonic()<end
     time.sleep(.05)
    def state():
     r=client.get('/api/v1/plans/mcp/github/state');assert r.status_code==200,r.text;return r.json()
    def post(op,data={}):
     r=client.post('/api/v1/plans/mcp/github/'+op,json=data);assert r.status_code==200,(op,r.status_code,r.text);return r.json()
    initial=state();assert not initial['diagnostic_current'] and initial['diagnostic']['recorded_at_ms']==1000
    saved=post('credential',dict(revision=0,secret=SECRET,repositories=['example/demo']))
    post('server-admit',dict(config_sha256=saved['config_sha256']))
    connected=post('connect');assert not connected['diagnostic_current']
    post('discover');listed=post('list-tools')
    assert listed['connection_stage']=='tools_ready' and not listed['diagnostic_current']
    assert listed['diagnostic']['diagnostic_id']==initial['diagnostic']['diagnostic_id']
    post('disconnect');post('connect');post('discover')
    failed=client.post('/api/v1/plans/mcp/github/list-tools',json={});assert failed.status_code==409
    current=state();assert current['diagnostic_current']
    assert current['diagnostic']['resource_limit']==dict(stage='json',category='json_depth',configured=64,observed_min=65)
    assert current['diagnostic']['diagnostic_id']!=initial['diagnostic']['diagnostic_id']
    assert current['diagnostic']['recorded_at_ms']>1000
    disconnected=post('disconnect');assert not disconnected['diagnostic_current']
    assert disconnected['diagnostic']==current['diagnostic']
    assert client.get('/api/v1/windows/tasks').json()==dict(tasks=[])
    assert all(not s['permission_enabled'] and s['tool_call_count']==0 for s in (initial,connected,listed,current,disconnected))
    runtime=json.loads((Path(folder)/'runtime-evidence.json').read_text())
    assert runtime['requests']==['server/discover','tools/list']*2
    return dict(initial=initial,connected=connected,listed=listed,failed=current,disconnected=disconnected,runtime=runtime)
  finally:
   if process.poll() is None:
    process.stdin.close()
    try:process.wait(4)
    except subprocess.TimeoutExpired:process.kill();process.wait(4)
   process.stdout.close();process.stderr.close()

if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
