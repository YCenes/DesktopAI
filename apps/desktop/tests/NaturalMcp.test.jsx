import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,cleanup} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {decodeRouting} from '../src/routing';
import {decodeChat} from '../src/chat';
import {decodeTask} from '../src/tasks';
import {AssistantMcp,mcpReadiness} from '../src/AssistantMcp';
import {ChatPanel} from '../src/ChatPanel';
let data;
beforeAll(()=>{const root=resolve(process.cwd(),'../..');data=JSON.parse(execFileSync(resolve(root,'.venv/Scripts/python.exe'),[resolve(root,'apps/backend/tests/natural_mcp_fixture.py')],{cwd:root,encoding:'utf8',timeout:60000,maxBuffer:524288}));},65000);
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('actual API chat/routing/task contracts remain local and strict',()=>{
 data.replies.forEach(r=>expect(decodeRouting(r.routing).kind).toBe('mcp_request'));
 expect(decodeChat(data.chat,data.chat.request_id).source).toBe('local');
 data.tasks.forEach(t=>expect(decodeTask(t).status).toBe('succeeded'));
 for(const edit of [v=>v.source='model',v=>v.tool_id='mcp.github.get_file_contents',v=>v.parameters.perPage=11,v=>v.parameters.grant=true]){
  const v=structuredClone(data.replies[0].routing);edit(v);expect(()=>decodeRouting(v)).toThrow();
 }
});
it.each(['credential_ready','server_admitted','connected','discovered','permission_enabled'])('missing readiness %s cannot prepare',field=>{
 const state=structuredClone(data.ready);state[field]=false;
 expect(mcpReadiness(data.replies[0].routing,state)).toBeTruthy();
});
it.each(['admitted','enabled','discovered'])('selected tool readiness %s is independent',field=>{
 const state=structuredClone(data.ready);state.tools.find(t=>t.name==='list_issues')[field]=false;
 expect(mcpReadiness(data.replies[0].routing,state)).toBeTruthy();
});
it('permission guidance reads only local state and offers Settings navigation',async()=>{
 vi.mocked(invoke).mockResolvedValue(data.denied);
 render(<AssistantMcp connected route={data.replies[0].routing}/>);
 await screen.findByText(/dış veri aktarımı oturum iznini/);
 expect(screen.getByText('İsteği önizle').disabled).toBe(true);
 expect(screen.getByRole('link').getAttribute('href')).toBe('#connections');
 expect(vi.mocked(invoke).mock.calls.map(c=>c[1].operation)).toEqual(['mcp_github_state']);
});
it('ordinary chat reaches an explicit MCP preview and separate submit',async()=>{
 const seen=[];
 vi.mocked(invoke).mockImplementation((command,args)=>{
  if(command==='cloud_settings')return Promise.resolve(data.cloud);
  if(command==='start_chat')return Promise.resolve({...data.chat,request_id:args.requestId});
  expect(command).toBe('plan_request');seen.push(args.operation);
  if(args.operation==='mcp_github_state')return Promise.resolve(data.ready);
  if(args.operation==='mcp_github_preview')return Promise.resolve(data.previews[0]);
  if(args.operation==='mcp_github_submit'){const t=structuredClone(data.tasks[0]);t.action.task_id=args.mcpBody.request_id;return Promise.resolve(t);}
  throw Error('Unexpected action');
 });
 render(<ChatPanel connected settingsTarget="absent-test-settings" onAction={()=>{throw Error('No native action');}}/>);
 fireEvent.change(screen.getByLabelText('Sohbet mesajınız'),{target:{value:"DesktopAI projemdeki açık issue'ları göster."}});
 fireEvent.click(screen.getByText('Sohbet gönder'));
 await screen.findByText('GitHub issue listesini getir');
 await waitFor(()=>expect(screen.getByText('İsteği önizle').disabled).toBe(false));
 expect(seen).toEqual(['mcp_github_state']);
 fireEvent.click(screen.getByText('İsteği önizle'));await screen.findByText('Açıkça gönder ve sonucu getir');
 expect(seen.filter(s=>s.endsWith('submit'))).toEqual([]);
 fireEvent.click(screen.getByText('Açıkça gönder ve sonucu getir'));
 await screen.findByText(/İlk sayfa · 0 kayıt/);
 expect(seen.filter(s=>s.endsWith('submit'))).toHaveLength(1);
 expect(seen.some(s=>/connect|permission|admit|cloud/.test(s))).toBe(false);
});
it('uncertain submission never automatically retries or prepares a replacement',async()=>{
 const seen=[];vi.mocked(invoke).mockImplementation((_,args)=>{
  seen.push(args.operation);
  if(args.operation==='mcp_github_state')return Promise.resolve(data.ready);
  if(args.operation==='mcp_github_preview')return Promise.resolve(data.previews[0]);
  return Promise.reject({error_code:'HOST_UNAVAILABLE',message:'Kontrollü belirsiz sonuç.',request_id:null});
 });
 render(<AssistantMcp connected route={data.replies[0].routing}/>);
 await waitFor(()=>expect(screen.getByText('İsteği önizle').disabled).toBe(false));
 fireEvent.click(screen.getByText('İsteği önizle'));fireEvent.click(await screen.findByText('Açıkça gönder ve sonucu getir'));
 await screen.findByText(/Gönderim tekrar edilmedi/);
 expect(screen.getByText('İsteği önizle').disabled).toBe(true);
 expect(seen.filter(s=>s.endsWith('submit'))).toHaveLength(1);
});
it('local support and PR use the same interface; PR remains unverified natively',async()=>{
 expect(mcpReadiness(data.replies[4].routing,data.local_ready)).toBeNull();
 vi.mocked(invoke).mockResolvedValue(data.ready);
 render(<AssistantMcp connected route={data.replies[3].routing}/>);
 expect(await screen.findByText(/Pull request listeleme native kabulü henüz doğrulanmadı/)).toBeTruthy();
});
it('voice-style status refresh preserves preview, changed goal discards it',async()=>{
 vi.mocked(invoke).mockImplementation((_,args)=>Promise.resolve(args.operation==='mcp_github_preview'?data.previews[0]:data.ready));
 const route=data.replies[0].routing;
 const {rerender}=render(<AssistantMcp connected route={route}/>);
 await waitFor(()=>expect(screen.getByText('İsteği önizle').disabled).toBe(false));
 fireEvent.click(screen.getByText('İsteği önizle'));await screen.findByText('Açıkça gönder ve sonucu getir');
 rerender(<AssistantMcp connected route={structuredClone(route)}/>);
 expect(screen.getByText('Açıkça gönder ve sonucu getir')).toBeTruthy();
 const next=structuredClone(route);next.parameters.state='CLOSED';rerender(<AssistantMcp connected route={next}/>);
 await waitFor(()=>expect(screen.queryByText('Açıkça gönder ve sonucu getir')).toBeNull());
 expect(vi.mocked(invoke).mock.calls.some(c=>c[1].operation==='mcp_github_submit')).toBe(false);
});
