import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,cleanup} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {decodeGithub} from '../src/githubMcp';
import {GithubPanel} from '../src/GithubPanel';
let data;
beforeAll(()=>{const root=resolve(process.cwd(),'../..');data=JSON.parse(execFileSync(resolve(root,'.venv/Scripts/python.exe'),[resolve(root,'apps/backend/tests/github_discovery_fixture.py')],{cwd:root,encoding:'utf8',timeout:30000,maxBuffer:262144}));},35000);
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('authenticated API failure stages and bounded diagnostics roundtrip',()=>{
 for(const v of Object.values(data))for(const k of ['client','failed','disconnected'])expect(decodeGithub(v[k]).diagnostic?.http_status??null).toEqual(v[k].diagnostic?.http_status??null);
});
it.each(['stage','unknown','numeric','injection'])('rejects unsafe diagnostic payload: %s',mode=>{
 const v=structuredClone(data.http400.failed);
 if(mode==='stage')v.connection_stage='tools_ready';
 if(mode==='unknown')v.diagnostic.authorization='forbidden';
 if(mode==='numeric')v.diagnostic.http_status=true;
 if(mode==='injection')v.diagnostic.validation_locations=['secret\r\nvalue'];
 expect(()=>decodeGithub(v)).toThrow();
});
it.each(['http400','list401','limit'])('local client readiness is distinct; error refreshes locally without retry: %s',async mode=>{
 const v=data[mode],seen=[];let reads=0;
 vi.mocked(invoke).mockImplementation((_,args)=>{
  seen.push(args.operation);
  if(args.operation==='mcp_github_state')return Promise.resolve(reads++===0?(v.protocol??v.client):v.failed);
  return Promise.reject({...v.failure,request_id:null});
 });
 render(<GithubPanel connected/>);
 if(!v.protocol){await screen.findByText(/Yerel istemci hazır/);expect(screen.queryByText(/GitHub araçları keşfedildi/)).toBeNull();}
 const action=v.protocol?'GitHub araçlarını getir':'GitHub uyumluluğunu doğrula';
 fireEvent.click(await screen.findByText(action));
 await screen.findByText(/GitHub bağlantısı başarısız/);
 await waitFor(()=>expect(seen).toEqual(['mcp_github_state',v.protocol?'mcp_github_list_tools':'mcp_github_discover','mcp_github_state']));
 expect(screen.getByText('GitHub araçlarını getir').disabled).toBe(true);
 expect(screen.getByText('GitHub bağlantısını kapat').disabled).toBe(false);
 expect(screen.getByText('GitHub bağlantısını aç').disabled).toBe(true);
 expect(screen.queryByText(/Yerel istemci hazır/)).toBeNull();
 if(mode==='limit'){
  await screen.findByText(/sse_line_bytes/);
  expect(screen.getByText(/Yapılandırılmış sınır: 65536/)).toBeTruthy();
 }
});
it('rejects unsafe numeric limit diagnostics',()=>{
 const v=structuredClone(data.limit.failed);
 v.diagnostic.resource_limit.observed_min=true;expect(()=>decodeGithub(v)).toThrow();
 v.diagnostic.resource_limit.observed_min=65536;expect(()=>decodeGithub(v)).toThrow();
 v.diagnostic.resource_limit.observed_min=65537;v.diagnostic.resource_limit.raw='forbidden';expect(()=>decodeGithub(v)).toThrow();
});
it('failed local status refresh discards stale readiness',async()=>{
 let n=0;
 vi.mocked(invoke).mockImplementation((_,args)=>args.operation==='mcp_github_state'&&n++===0?Promise.resolve(data.http400.client):Promise.reject({error_code:'MCP_REMOTE_INCOMPATIBLE',message:'Kontrollü hata',request_id:null}));
 render(<GithubPanel connected/>);fireEvent.click(await screen.findByText('GitHub uyumluluğunu doğrula'));
 await screen.findByText(/önceki durum gösterilmiyor/);expect(screen.queryByText(/Yerel istemci hazır/)).toBeNull();
});
it('persisted depth16 failure is historical after a new successful connection',async()=>{
 const state={...structuredClone(data.http400.client),diagnostic:structuredClone(data.limit.failed.diagnostic),diagnostic_current:false};
 vi.mocked(invoke).mockResolvedValue(state);
 render(<GithubPanel connected/>);
 await screen.findByText(/Geçmiş bağlantı hatası saklanıyor/);
 expect(screen.queryByText(/^Kaynak sınırı:/)).toBeNull();
 expect(screen.getByText(/Yerel istemci hazır/)).toBeTruthy();
 expect(()=>decodeGithub({...state,diagnostic_current:true})).toThrow();
});
