import {afterEach,expect,it,vi} from 'vitest';
import {cleanup,render,screen,fireEvent,waitFor} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {SystemPermissionPanel,decodeSystemPermissions} from '../src/SystemPermissionPanel';
import {SystemResult} from '../src/SystemResult';
import {validSystemAction,validSystemDetails,type SystemDetails} from '../src/systemTools';
import {decodeRouting,proposalAction} from '../src/routing';
import {decodeTask} from '../src/tasks';
const off={revision:0,system_information:false,visible_applications:false,audio_mutations:false,pending:false,session_only:true};
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('oturum izinleri OFF; kutu değişimi tek başına API/task çağırmaz',async()=>{
 vi.mocked(invoke).mockResolvedValue(off);const changed=vi.fn();render(<SystemPermissionPanel connected onPolicyChanged={changed}/>);
 const boxes=await screen.findAllByRole('checkbox');expect(boxes.every(b=>!(b as HTMLInputElement).checked)).toBe(true);
 fireEvent.click(boxes[0]);expect(invoke).toHaveBeenCalledTimes(1);
 vi.mocked(invoke).mockResolvedValue({...off,revision:1,system_information:true});
 fireEvent.click(screen.getByRole('button',{name:'Oturum izinlerini kaydet'}));
 await waitFor(()=>expect(changed).toHaveBeenCalledOnce());
 expect(invoke).toHaveBeenLastCalledWith('configure_system_permissions',{revision:0,systemInformation:true,visibleApplications:false,audioMutations:false});
 expect(vi.mocked(invoke).mock.calls.every(([name])=>['system_permissions','configure_system_permissions'].includes(name))).toBe(true);
});
it('bozuk izin yanıtı, disconnect ve sonuç belirsizliği grant uydurmaz',async()=>{
 for(const patch of [{session_only:false},{revision:true},{extra:'x'},{system_information:'yes'}])expect(()=>decodeSystemPermissions({...off,...patch})).toThrow();
 vi.mocked(invoke).mockResolvedValue({...off,extra:true});render(<SystemPermissionPanel connected onPolicyChanged={vi.fn()}/>);
 await screen.findByRole('alert');expect(screen.queryByRole('checkbox')).toBeNull();
});
it('system routing rule-only; bool/yüzde/path enjeksiyonu reddedilir',()=>{
 const route={schema_version:1,source:'rule',kind:'tool_request',tool_id:'windows.set_output_volume',arguments:{percent:30}};
 const parsed=decodeRouting(route);expect(parsed.kind).toBe('tool_request');
 if(parsed.kind==='tool_request')expect(proposalAction(parsed,'00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000002').scope).toBe('windows.audio.control');
 for(const args of [{percent:true},{percent:30.5},{percent:101},{percent:30,path:'cmd.exe'}])expect(validSystemAction(route.tool_id,args,'windows.audio.control')).toBe(false);
 expect(()=>decodeRouting({...route,source:'model'})).toThrow();
 expect(validSystemAction('windows.get_disk_usage',{drive:'C:\\'},'windows.system.read')).toBe(false);
});
const memory:SystemDetails={completion:'system_snapshot',observed_at_utc_ms:1000,duration_ms:1,availability:'available',reason_code:null,data:{kind:'memory',total_bytes:8*2**30,available_bytes:2*2**30,used_bytes:6*2**30,utilization_percent:75}};
it('typed task sonucu ve birimler; legacy files shape ile karıştırılmaz',()=>{
 const task={api_version:'1',simulated:false,external_calls:0,action:{task_id:'00000000-0000-0000-0000-000000000001',action_id:'00000000-0000-0000-0000-000000000002',tool_id:'windows.get_memory_info',arguments:{},scope:'windows.system.read'},status:'succeeded',result:{status:'succeeded',message:'Yerel ölçüm.',simulated:false,details:memory},error_code:null,approval:null,events:[{sequence:1,kind:'execution_result',status:'succeeded',created_at:1}]};
 expect(decodeTask(task).result?.details).toEqual(memory);
 expect(validSystemDetails({...memory,data:{...memory.data,used_bytes:3}})).toBe(false);
 expect(validSystemDetails({...memory,data:{...memory.data,command_line:'private'}})).toBe(false);
 render(<SystemResult details={memory}/>);expect(screen.getByText('2 GiB')).toBeTruthy();expect(screen.getByText(/Kullanılabilir RAM boş RAM/)).toBeTruthy();
});
it('app adları text olarak render edilir; raw endpoint kimliği gösterilmez',()=>{
 const apps:SystemDetails={...memory,data:{kind:'apps',apps:[{observed_name:'<img onerror=alert(1)>.exe'}],skipped_count:1,truncated:false}};
 const {container,rerender}=render(<SystemResult details={apps}/>);expect(container.querySelector('img')).toBeNull();expect(screen.getByText('<img onerror=alert(1)>.exe')).toBeTruthy();
 rerender(<SystemResult details={{...memory,data:{kind:'audio',endpoint_ref:'a'.repeat(64),role:'multimedia',percent:30,muted:false}}}/>);
 expect(screen.queryByText('a'.repeat(64))).toBeNull();
});
