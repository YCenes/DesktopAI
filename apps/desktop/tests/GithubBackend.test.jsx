import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,cleanup} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {decodeGithub,decodeGithubPreview} from '../src/githubMcp';
import {decodeTask} from '../src/tasks';
import {GithubPanel,GithubResult} from '../src/GithubPanel';
let data;
beforeAll(()=>{const root=resolve(process.cwd(),'../..');data=JSON.parse(execFileSync(resolve(root,'.venv/Scripts/python.exe'),[resolve(root,'apps/backend/tests/github_contract_fixture.py')],{cwd:root,encoding:'utf8',timeout:30000,maxBuffer:262144}));},35000);
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('actual backend API SQLite SDK HTTP fixture payloads',()=>{
 for(const k of ['initial','saved','listed','state','disconnected','removed'])expect(decodeGithub(data[k]).profile_id).toBe('github_remote_read_v1');
 data.previews.forEach(x=>expect(decodeGithubPreview(x).ttl_seconds).toBe(120));data.tasks.forEach(x=>expect(decodeTask(x).status).toBe('succeeded'));
});
it.each(['endpoint','secret','tool','epoch','duplicate','permission'])('strict state %s',mode=>{const d=structuredClone(data.state);if(mode==='endpoint')d.endpoint='http://localhost';if(mode==='secret')d.secret='never';if(mode==='tool')d.tools[0].tool_id='mcp.github.create_issue';if(mode==='epoch')d.connection_epoch=null;if(mode==='duplicate')d.tools[1]=d.tools[0];if(mode==='permission')d.permission_enabled='yes';expect(()=>decodeGithub(d)).toThrow();});
it.each(['scope','args','provenance','result','pagination','token'])('strict task %s',mode=>{const d=structuredClone(data.tasks[1]);if(mode==='scope')d.action.scope='mcp.can_help.read';if(mode==='args')d.action.arguments.parameters.perPage=true;if(mode==='provenance')d.result.details.contract_sha256='0'.repeat(64);if(mode==='result')d.result.details.data.items[0].body='unrequested';if(mode==='pagination')d.result.details.data.page=2;if(mode==='token')d.action.arguments.secret='forbidden';expect(()=>decodeTask(d)).toThrow();});
it('preview and submit are separate without skill or model',async()=>{
 const seen=[];vi.mocked(invoke).mockImplementation((cmd,args)=>{seen.push(args.operation);expect(cmd).toBe('plan_request');if(args.operation==='mcp_github_state')return Promise.resolve(data.state);if(args.operation==='mcp_github_preview')return Promise.resolve(data.previews[1]);if(args.operation==='mcp_github_submit'){const t=structuredClone(data.tasks[1]);t.action.task_id=args.mcpBody.request_id;return Promise.resolve(t);}throw Error('Unexpected IPC');});
 render(<GithubPanel connected/>);await screen.findByText('GitHub g\u00f6revini haz\u0131rla');expect(seen).toEqual(['mcp_github_state']);fireEvent.change(screen.getByLabelText('Repository'),{target:{value:'example/demo'}});fireEvent.click(screen.getByText('GitHub g\u00f6revini haz\u0131rla'));await screen.findByText('A\u00e7\u0131k\u00e7a g\u00f6nder ve bilgiyi getir');expect(seen).toEqual(['mcp_github_state','mcp_github_preview']);fireEvent.click(screen.getByText('A\u00e7\u0131k\u00e7a g\u00f6nder ve bilgiyi getir'));await waitFor(()=>expect(seen).toEqual(['mcp_github_state','mcp_github_preview','mcp_github_submit','mcp_github_state']));expect(document.querySelector('script')).toBeNull();expect(screen.getByText(/<script>untrusted<\/script>/)).toBeTruthy();
});
it('save is explicit, masked and clears token without network action',async()=>{
 const seen=[];vi.mocked(invoke).mockImplementation((_,args)=>{seen.push(args.operation);return Promise.resolve(args.operation==='mcp_github_state'?data.initial:data.saved);});render(<GithubPanel connected/>);const input=await screen.findByLabelText('Fine-grained PAT');expect(input.type).toBe('password');fireEvent.change(input,{target:{value:'github_pat_synthetic_not_real'}});fireEvent.change(screen.getByLabelText(/\u0130zinli repository/),{target:{value:'example/demo'}});expect(seen).toEqual(['mcp_github_state']);fireEvent.click(screen.getByText('Token ve repository se\u00e7imini kaydet / de\u011fi\u015ftir'));await waitFor(()=>expect(seen).toEqual(['mcp_github_state','mcp_github_credential']));expect(input.value).toBe('');expect(localStorage.length).toBe(0);
});
