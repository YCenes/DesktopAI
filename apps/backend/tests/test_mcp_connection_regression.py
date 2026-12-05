"""Connection regression only: no tools/call, cloud or user database."""
import json,threading
import pytest
from nova.domain.tasks import TaskError
from nova.infrastructure.mcp_process import OwnedProcess,launch_configuration
from nova.integrations.mcp_client import McpConnection
from test_mcp import setup
from mcp_connection_host_fixture import fixture

def test_desktop_isolated_bootstrap_authenticated_connect_discover_disconnect():
    result=fixture()
    assert result['connect_http']==result['discover_http']==result['disconnect_http']==200,result
    assert result['connect']['connected'] and result['discovery']['discovered']
    assert not result['disconnected']['connected'] and not result['disconnected']['permission_enabled']
    assert result['disconnected']['tool_call_count']==0
    assert not any(t['admitted'] or t['enabled'] for t in result['discovery']['tools'])

@pytest.mark.parametrize('stage',['runtime','import','factory','response'])
def test_connect_failure_is_sanitized_and_cleanup_is_confirmed(tmp_path,monkeypatch,stage):
    import nova.application.mcp as module
    import builtins
    t,s,_=setup(tmp_path)
    original_import=builtins.__import__;created=[]
    def error(*a,**kw):raise RuntimeError('synthetic-secret-not-for-diagnostics')
    try:
        s.admit_server(s.state()['config_sha256'])
        if stage=='runtime':monkeypatch.setattr(module,'prepare_sdk_runtime',error)
        if stage=='import':
            def fail_import(name,*a,**kw):
                if name=='nova.integrations.mcp_client':raise ImportError('synthetic-secret-not-for-diagnostics')
                return original_import(name,*a,**kw)
            monkeypatch.setattr(builtins,'__import__',fail_import)
        if stage=='factory':s.factory=error
        if stage=='response':
            def factory(config):
                runtime=McpConnection(config);created.append(runtime);return runtime
            s.factory=factory;monkeypatch.setattr(s,'state',error)
        with pytest.raises(TaskError) as caught:s.connect()
        assert caught.value.code=={'runtime':'MCP_CONNECT_RUNTIME_FAILED','import':'MCP_CONNECT_IMPORT_FAILED','factory':'MCP_CONNECT_INIT_FAILED','response':'MCP_CONNECT_STATE_FAILED'}[stage]
        assert 'synthetic-secret' not in caught.value.message
        assert s.runtime is None and not s.permission
        for r in created:assert r.process.cleanup_confirmed and not r.process.alive() and r.ended.is_set()
    finally:t.close()

def test_failed_resume_cleans_suspended_owned_process(monkeypatch):
    import nova.infrastructure.mcp_process as module
    original=module.ctypes.WinDLL
    kernel=original('kernel32',use_last_error=True)
    def resume_failure(_):return 0xffffffff
    class Kernel:
        def __getattr__(self,name):return resume_failure if name=='ResumeThread' else getattr(kernel,name)
    monkeypatch.setattr(module.ctypes,'WinDLL',lambda name,**kw:Kernel() if name=='kernel32' else original(name,**kw))
    config,_=launch_configuration();process=OwnedProcess.__new__(OwnedProcess)
    with pytest.raises(TaskError) as caught:process.__init__(config)
    assert caught.value.code=='MCP_PROCESS_FAILED'
    assert process.cleanup_confirmed and not process.alive() and process.job is None

def test_trusted_win32_failure_code_survives_io_thread():
    def deny(_):raise TaskError('MCP_JOB_REQUIRED','Synthetic controlled failure')
    config,_=launch_configuration()
    with pytest.raises(TaskError) as caught:McpConnection(config,process_factory=deny)
    assert caught.value.code=='MCP_JOB_REQUIRED'

def test_runtime_does_not_accept_shadow_pywin32_module(tmp_path,monkeypatch):
    import nova.infrastructure.mcp_process as module
    from importlib.machinery import ModuleSpec
    original=module.importlib.util.find_spec
    def spec(name,*a,**kw):
        if name=='win32api':return ModuleSpec(name,None,origin=str(tmp_path/'untrusted.pyd'))
        return original(name,*a,**kw)
    monkeypatch.setattr(module.importlib.util,'find_spec',spec)
    with pytest.raises(TaskError) as caught:module.prepare_sdk_runtime()
    assert caught.value.code=='MCP_RUNTIME_IDENTITY_MISMATCH'
