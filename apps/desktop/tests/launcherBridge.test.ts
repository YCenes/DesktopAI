import { afterEach,expect,it,vi } from 'vitest';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import { invoke } from '@tauri-apps/api/core';
import { launcherSnapshot,launcherError } from '../src/launcherBridge';
const valid={draft:'',review_id:null,review_draft:'',pending:null,reply:null,submitted:'',visible:false,error:null,last_open_ms:null,lifecycle:{created:0,destroyed:0,last_create_ms:null,last_destroy_ms:null}};
afterEach(()=>vi.clearAllMocks());
it('snapshot rejects secret fields, stale IDs and oversized data',async()=>{
  vi.mocked(invoke).mockResolvedValue(valid);expect((await launcherSnapshot()).visible).toBe(false);
  for(const bad of [{...valid,token:'synthetic'},{...valid,pending:'bad'},{...valid,review_draft:'a'.repeat(1025)},{...valid,last_open_ms:NaN}]){
    vi.mocked(invoke).mockResolvedValue(bad);await expect(launcherSnapshot()).rejects.toThrow();
  }
});
it('raw transport/provider errors never appear in launcher errors',()=>{
  expect(launcherError(new Error('synthetic-private-content'))).not.toContain('private');
  expect(launcherError({error_code:'BUDGET_EXHAUSTED',message:'private'})).toContain('limit');
});
