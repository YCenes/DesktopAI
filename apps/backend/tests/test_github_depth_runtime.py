from pathlib import Path
from github_depth_host_fixture import fixture

def test_isolated_desktop_bootstrap_api_depth_and_historical_diagnostic():
 data=fixture();runtime=data['runtime'];root=Path(__file__).resolve().parents[3]
 assert runtime['isolated']==1 and runtime['no_site']==1 and runtime['discovery_depth']==64
 for name,file in [('nova.domain.github_mcp','domain/github_mcp.py'),('nova.integrations.mcp_http','integrations/mcp_http.py')]:
  assert Path(runtime['modules'][name]['file'])==(root/'apps/backend/src/nova'/file)
