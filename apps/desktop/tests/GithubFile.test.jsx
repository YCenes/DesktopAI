import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,cleanup} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {decodeTask} from '../src/tasks';
import {decodeGithubPreview,githubPreview,validateGithubPreview} from '../src/githubMcp';
import {GithubResult} from '../src/GithubPanel';
let data;
beforeAll(()=>{const root=resolve(process.cwd(),'../..');data=JSON.parse(execFileSync(resolve(root,'.venv/Scripts/python.exe'),[resolve(root,'apps/backend/tests/github_file_fixture.py')],{cwd:root,encoding:'utf8',timeout:30000,maxBuffer:262144}));},35000);
afterEach(()=>{cleanup();vi.clearAllMocks();});
it('actual API SQLite SDK payloads preserve supported file refs, SHA, errors and empty issues',()=>{
 data.tasks.forEach(t=>expect(decodeTask(t).status).toBe(t.status));
 data.previews.forEach(p=>expect(decodeGithubPreview(p).ttl_seconds).toBe(120));
 expect(data.tasks[3].error_code).toBe('MCP_TOOL_ERROR');
 expect(data.tasks[4].result.details.data.items).toEqual([]);
 expect(data.requests).toBe(7);
});
it('missing explicit reference fails locally with actionable code, never IPC or request',async()=>{
 const args={owner:'example',repo:'demo',path:'README.md',ref:''};
 await expect(githubPreview('get_file_contents',args)).rejects.toMatchObject({error_code:'MCP_REFERENCE_REQUIRED'});
 expect(invoke).not.toHaveBeenCalled();
 for(const ref of ['refs/heads/main','refs/tags/v1'])expect(()=>validateGithubPreview('get_file_contents',{...args,ref})).not.toThrow();
 expect(()=>validateGithubPreview('get_file_contents',{...args,ref:'main'})).toThrow();
});
it('historical generic message cannot hide actual MCP tool error code',()=>{
 const task=structuredClone(data.tasks[3]);task.result.message='Bağlantı, araç kimliği veya veri sözleşmesi doğrulanamadı; otomatik tekrar yapılmadı.';
 render(<GithubResult task={task}/>);
 expect(screen.getByRole('alert').textContent).toContain('MCP_TOOL_ERROR');
 expect(screen.getByRole('alert').textContent).toContain('isError=true');
 expect(screen.getByRole('alert').textContent).toContain('ayrıntılı uzak neden');
});
it('supported file is rendered as text, without script or remote image loading',()=>{
 const task=structuredClone(data.tasks[0]);task.result.details.data.text='<script>never()</script><img src="https://example.invalid/a">';
 render(<GithubResult task={task}/>);
 expect(screen.getByText(/<script>never/)).toBeTruthy();expect(document.querySelector('script,img')).toBeNull();
});
