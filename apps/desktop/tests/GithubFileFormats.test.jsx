import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,it,expect} from 'vitest';
import {decodeTask} from '../src/tasks';
import {decodeGithubPreview} from '../src/githubMcp';
let data;
beforeAll(()=>{const root=resolve(process.cwd(),'../..');data=JSON.parse(execFileSync(resolve(root,'.venv/Scripts/python.exe'),[resolve(root,'apps/backend/tests/github_file_fixture.py'),'--formats'],{cwd:root,encoding:'utf8',timeout:30000,maxBuffer:262144}));},35000);
it('actual SDK SSE API SQLite file formats cross strict desktop contracts',()=>{
 data.previews.forEach(p=>expect(decodeGithubPreview(p).ttl_seconds).toBe(120));
 data.tasks.forEach(t=>expect(decodeTask(t).status).toBe(t.status));
 expect(data.tasks[0].result.details.data.path).toBe('.gitignore');
 expect(data.tasks[0].result.details.data.text).toContain('Türkçe');
 expect(data.tasks[1].result.details.data.text).toBe('');
 expect(data.tasks[3].result.message).toContain('[uri_mismatch]');
 expect(data.tasks[4].result.details.data.items).toEqual([]);
 expect(data.requests).toBe(7);
});
