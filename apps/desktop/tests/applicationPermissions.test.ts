import {beforeEach,expect,it,vi} from 'vitest';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {applicationPermissions,decodeAppPermission,verifyApplicationIdentity,grantApplicationPermission,revokeApplicationPermission} from '../src/applicationPermissions';
const state={app_id:'windows.notepad',name:'Not Defteri',source:'managed',source_path:'C:/synthetic/application-permissions.sqlite3',read_only:false,revision:0,enabled:false,stored_sha256:null,identity_status:'not_checked',verification:null,error_code:null,task_approval_required:true} as const;
beforeEach(()=>vi.resetAllMocks());

it('yalnız approved Win32 ID/ad eşleşmeleri geçer; Chrome ve yanlış ad reddedilir',()=>{
  for(const [app_id,name] of [['windows.edge','Microsoft Edge'],['windows.vscode','Visual Studio Code']]){
    expect(decodeAppPermission({...state,app_id,name}).app_id).toBe(app_id);
  }
  expect(()=>decodeAppPermission({...state,app_id:'windows.chrome',name:'Google Chrome'})).toThrow();
  expect(()=>decodeAppPermission({...state,app_id:'windows.edge',name:'Not Defteri'})).toThrow();
});

it('liste eksik, duplicate veya revision karışmış kayıtları reddeder',async()=>{
  const explorer={...state,app_id:'windows.explorer',name:'Dosya Gezgini'};
  for(const applications of [[state],[state,state],[state,{...explorer,revision:1}]]){
    vi.mocked(invoke).mockResolvedValue({applications});
    await expect(applicationPermissions()).rejects.toThrow();
  }
});

it('Explorer receipt yalnız aynı uygulamanın mutation yanıtını kabul eder',async()=>{
  const explorer={...state,app_id:'windows.explorer' as const,name:'Dosya Gezgini' as const};
  const receipt={state:explorer,receipt_id:'00000000-0000-0000-0000-000000000001',revision:0};
  vi.mocked(invoke).mockResolvedValue(state);
  await expect(grantApplicationPermission(receipt)).rejects.toThrow();
  expect(invoke).toHaveBeenLastCalledWith('grant_application_permission',{appId:'windows.explorer',receiptId:receipt.receipt_id,revision:0,riskAcknowledged:false});
});
it.each([{path:'cmd.exe'},{app_id:'windows.chrome'},{source:'arbitrary'},{read_only:true},{task_approval_required:false},{revision:-1},{revision:1.2},{verification:{path:'C:/Windows/System32/notepad.exe',sha256:'a'.repeat(64),identity:'b'.repeat(64),publisher:'Unknown publisher'}}])('strict DTO ve sahte publisher kanıtı reddedilir',patch=>{
  expect(()=>decodeAppPermission({...state,...patch})).toThrow();
});
it('yalnız dar IPC ve id/revision gönderir; path/hash veya token göndermez',async()=>{
  vi.mocked(invoke).mockResolvedValue({applications:[state,{...state,app_id:'windows.explorer',name:'Dosya Gezgini'},{...state,app_id:'windows.edge',name:'Microsoft Edge'},{...state,app_id:'windows.vscode',name:'Visual Studio Code'}]});await applicationPermissions();
  const receipt={state:{...state,identity_status:'verified' as const,verification:{path:'C:/Windows/System32/notepad.exe',sha256:'a'.repeat(64),identity:'b'.repeat(64),publisher:'Microsoft Corporation' as const}},receipt_id:'00000000-0000-0000-0000-000000000001',revision:0};
  vi.mocked(invoke).mockResolvedValueOnce(receipt);expect(await verifyApplicationIdentity()).toEqual(receipt);
  vi.mocked(invoke).mockResolvedValue(state);await grantApplicationPermission(receipt);await revokeApplicationPermission(state);
  expect(vi.mocked(invoke).mock.calls).toEqual([['application_permissions',undefined],['verify_application_identity',{appId:'windows.notepad'}],['grant_application_permission',{appId:'windows.notepad',receiptId:receipt.receipt_id,revision:0,riskAcknowledged:false}],['revoke_application_permission',{appId:'windows.notepad',revision:0}]]);
});
it('raw transport mesajını kullanıcıya dökmez',async()=>{
  vi.mocked(invoke).mockRejectedValue(new Error('private detail'));
  await expect(applicationPermissions()).rejects.not.toThrow('private detail');
});

const userIdentity={path:'C:/synthetic/Local/Programs/Microsoft VS Code/Code.exe',sha256:'a'.repeat(64),identity:'b'.repeat(64),publisher:'Microsoft Corporation' as const,installation_kind:'user' as const,trust_policy:'user_vscode_c' as const,policy_version:'c'.repeat(64),signer_sha256:'d'.repeat(64),user_sid:'S-1-5-21-1-2-3-1001',risk_acknowledged:false};
it('kurulum metadata strict: alan eksikliği, çapraz policy, sahte risk ve nullable SID reddedilir',()=>{
  const code={...state,app_id:'windows.vscode',name:'Visual Studio Code',identity_status:'verified',verification:userIdentity};
  expect(decodeAppPermission(code).verification).toEqual(userIdentity);
  for(const key of Object.keys(userIdentity)){
    const missing:Record<string,unknown>={...userIdentity};delete missing[key];
    expect(()=>decodeAppPermission({...code,verification:missing})).toThrow();
  }
  for(const patch of [{trust_policy:'machine_edge_b'},{user_sid:null},{risk_acknowledged:1},{installation_kind:'zip'},{extra:true}])expect(()=>decodeAppPermission({...code,verification:{...userIdentity,...patch}})).toThrow();
  expect(()=>decodeAppPermission({...code,app_id:'windows.edge',name:'Microsoft Edge'})).toThrow();
  const machine={...userIdentity,installation_kind:'machine',trust_policy:'machine_vscode_a',user_sid:null};
  expect(decodeAppPermission({...code,verification:machine}).verification?.user_sid).toBeNull();
});
it('kullanıcı verify ve açık risk onayı yalnız dar IPC alanları gönderir',async()=>{
  const code={...state,app_id:'windows.vscode' as const,name:'Visual Studio Code' as const,identity_status:'verified' as const,verification:userIdentity};
  const receipt={state:code,receipt_id:'00000000-0000-0000-0000-000000000001',revision:0};
  vi.mocked(invoke).mockResolvedValueOnce(receipt);
  await expect(verifyApplicationIdentity('windows.vscode','user')).resolves.toEqual(receipt);
  expect(invoke).toHaveBeenLastCalledWith('verify_application_identity',{appId:'windows.vscode',installationKind:'user'});
  vi.mocked(invoke).mockResolvedValue(code);await grantApplicationPermission(receipt,true);
  expect(invoke).toHaveBeenLastCalledWith('grant_application_permission',{appId:'windows.vscode',receiptId:receipt.receipt_id,revision:0,riskAcknowledged:true});
  vi.mocked(invoke).mockResolvedValueOnce({...receipt,state:{...code,verification:{...userIdentity,installation_kind:'machine',trust_policy:'machine_vscode_a',user_sid:null}}});
  await expect(verifyApplicationIdentity('windows.vscode','user')).rejects.toThrow();
});
