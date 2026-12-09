import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,it,expect} from 'vitest';
import {decodeGithub} from '../src/githubMcp';
import {boundedGithub} from '../src/githubMcpContracts';
let data;
beforeAll(()=>{const root=resolve(process.cwd(),'../..');data=JSON.parse(execFileSync(resolve(root,'.venv/Scripts/python.exe'),[resolve(root,'apps/backend/tests/github_depth_fixture.py')],{cwd:root,encoding:'utf8',timeout:30000,maxBuffer:262144}));},35000);
it.each(['json','sse'])('actual backend discovery payload crosses strict TypeScript contract: %s',encoding=>{
 const v=data[encoding];expect(v.wire_nesting).toBeGreaterThan(16);
 expect(decodeGithub(v.state).connection_stage).toBe('tools_ready');
 expect(v.request_methods).toEqual(['server/discover','tools/list']);
 expect(v.state.tool_call_count).toBe(0);
});
const deep=n=>{let v='value';while(n--)v=[v];return v;};
it('64 container levels apply only to discovered schema subtrees',()=>{
 expect(boundedGithub({tools:[{schema:deep(64)}]})).toBe(true);
 expect(boundedGithub({tools:[{schema:deep(65)}]})).toBe(false);
 expect(boundedGithub({diagnostic:deep(21)})).toBe(false);
 expect(boundedGithub({tools:[{schema:{description:'x'.repeat(262144)}}]})).toBe(false);
});
