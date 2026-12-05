"""Real desktop bootstrap + authenticated HTTP; connection/discovery only."""
import json,os,secrets,subprocess,sys,time
from pathlib import Path
from tempfile import TemporaryDirectory
import httpx
from test_process import read_line_with_timeout

def fixture():
    root=Path(__file__).resolve().parents[3]
    with TemporaryDirectory(prefix='can-mcp-host-') as folder:
        env={**os.environ,'NOVA_LOAD_LOCAL_ENV':'0','NOVA_LLM_MODE':'disabled','NOVA_TASK_DATA_DIR':folder}
        for key in ('AI_GATEWAY_API_KEY','NOVA_WINDOWS_TOOLS_CONFIG'):env.pop(key,None)
        process=subprocess.Popen([sys._base_executable,'-I','-S','-u',str(root/'scripts/dev_backend.py')],cwd=root,env=env,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf8',creationflags=subprocess.CREATE_NO_WINDOW)
        token=secrets.token_hex(32);private=secrets.token_hex(32)
        try:
            process.stdin.write(json.dumps(dict(protocol=1,token=token,permission_token=private))+'\n');process.stdin.flush()
            handshake=json.loads(read_line_with_timeout(process.stdout,15))
            with httpx.Client(base_url=f"http://127.0.0.1:{handshake['port']}",headers={'Authorization':'Bearer '+token,'x-can-permission-token':private},trust_env=False,timeout=8) as client:
                def post(op,data={}):return client.post('/api/v1/plans/mcp/'+op,json=data)
                end=time.monotonic()+10
                while True:
                    try:
                        ready=client.get('/api/v1/ready').status_code==200
                    except httpx.TransportError:ready=False
                    if ready:break
                    if time.monotonic()>=end:raise AssertionError('Readiness timeout')
                    time.sleep(.05)
                initial=client.get('/api/v1/plans/mcp/state');initial.raise_for_status()
                admitted=post('server-admit',dict(config_sha256=initial.json()['config_sha256']));admitted.raise_for_status()
                response=post('connect');report=dict(connect_http=response.status_code,connect=response.json())
                if response.status_code==200:
                    discover=post('discover');report.update(discover_http=discover.status_code,discovery=discover.json())
                    disconnected=post('disconnect');report.update(disconnect_http=disconnected.status_code,disconnected=disconnected.json())
                    history=client.get('/api/v1/windows/tasks');history.raise_for_status();assert history.json()=={'tasks':[]}
                return report
        finally:
            if process.poll() is None:
                process.stdin.close()
                try:process.wait(4)
                except subprocess.TimeoutExpired:process.kill();process.wait(4)
            process.stdout.close()

if __name__=='__main__':
    # No credentials, paths, configuration payloads or unrestricted errors.
    r=fixture();print(json.dumps({k:(v.get('error_code') if isinstance(v,dict) and 'error_code' in v else v.get('connected') if isinstance(v,dict) else v) for k,v in r.items()}))
