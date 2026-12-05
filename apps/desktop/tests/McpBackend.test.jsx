import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,cleanup} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {decodeMcp,decodeMcpPreview} from '../src/mcp';
import {decodeTask} from '../src/tasks';
import {McpPanel} from '../src/McpPanel';
let data;
// Harness limit includes Python/SDK startup and all authenticated API operations.
// It does not change the production 5s discovery or 2s tool-call deadlines.
beforeAll(()=>{const root=resolve(process.cwd(),'../..');data=JSON.parse(execFileSync(resolve(root,'.venv/Scripts/python.exe'),[resolve(root,'apps/backend/tests/mcp_contract_fixture.py')],{cwd:root,encoding:'utf8',timeout:60000,maxBuffer:131072}));},65000);
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('actual authenticated API, SQLite and owned modern stdio transport contracts',()=>{
 for(const k of ['initial','listed','state','disconnected'])expect(decodeMcp(data[k]).server_id).toBe('can_help');
 data.previews.forEach(x=>expect(decodeMcpPreview(x).ttl_seconds).toBe(120));
 [...data.tasks,...data.history.tasks].forEach(x=>expect(decodeTask(x).status).toBe('succeeded'));
});
it.each(['unknown','schema','tool','permission','epoch','duplicate'])('strict management rejection: %s',mode=>{
 const v=structuredClone(data.state);
 if(mode==='unknown')v.launch=['arbitrary'];
 if(mode==='schema')v.tools[0].input_schema.additionalProperties=true;
 if(mode==='tool')v.tools[0].tool_id='windows.set_output_mute';
 if(mode==='permission')v.permission_enabled='yes';
 if(mode==='epoch')v.connection_epoch=null;
 if(mode==='duplicate')v.tools[1]=v.tools[0];
 expect(()=>decodeMcp(v)).toThrow();
});
it.each(['unknown','bounds','hash','result','private'])('strict MCP task transport rejection: %s',mode=>{
 const v=structuredClone(data.tasks[0]);
 if(mode==='unknown')v.action.arguments.approval=true;
 if(mode==='bounds')v.action.arguments.parameters.limit=true;
 if(mode==='hash')v.result.details.contract_sha256='0'.repeat(64);
 if(mode==='result')v.result.details.data.ids=['unknown'];
 if(mode==='private')v.result.details.data.path='private';
 expect(()=>decodeTask(v)).toThrow();
});
it('UI preview and explicit submission are separate and do not call a model',async()=>{
 const seen=[];
 vi.mocked(invoke).mockImplementation((cmd,args)=>{
  seen.push(args.operation);expect(cmd).toBe('plan_request');
  if(args.operation==='mcp_state')return Promise.resolve(data.state);
  if(args.operation==='mcp_preview')return Promise.resolve(data.previews[0]);
  if(args.operation==='mcp_submit'){const t=structuredClone(data.tasks[0]);t.action.task_id=args.mcpBody.request_id;return Promise.resolve(t);}
  throw Error('Unexpected IPC');
 });
 render(<McpPanel connected/>);
 await screen.findByText('Görevi hazırla');
 expect(seen).toEqual(['mcp_state']);
 fireEvent.click(screen.getByText('Görevi hazırla'));
 await screen.findByText('Bilgiyi getir');
 expect(seen).toEqual(['mcp_state','mcp_preview']);
 fireEvent.click(screen.getByText('Bilgiyi getir'));
 await waitFor(()=>expect(seen).toEqual(['mcp_state','mcp_preview','mcp_submit','mcp_state']));
 expect(screen.getByText('memory_basics')).toBeTruthy();
});
