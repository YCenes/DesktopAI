import {StrictMode} from 'react';
import {afterEach,beforeEach,expect,it,vi} from 'vitest';
import {act,cleanup,fireEvent,render,screen,waitFor} from '@testing-library/react';
vi.mock('../src/applicationPermissions',async original=>({...await original<typeof import('../src/applicationPermissions')>(),applicationPermissions:vi.fn(),verifyApplicationIdentity:vi.fn(),grantApplicationPermission:vi.fn(),revokeApplicationPermission:vi.fn()}));
import {ApplicationPermissionPanel} from '../src/ApplicationPermissionPanel';
import {applicationPermissions,verifyApplicationIdentity,grantApplicationPermission,revokeApplicationPermission,AppPermissionError,type AppPermission,type AppReceipt} from '../src/applicationPermissions';
const state:AppPermission={app_id:'windows.notepad',name:'Not Defteri',source:'managed',source_path:'C:/synthetic/application-permissions.sqlite3',read_only:false,revision:0,enabled:false,stored_sha256:null,identity_status:'not_checked',verification:null,error_code:null,task_approval_required:true};
const list=(v:AppPermission)=>[v,{...state,app_id:'windows.explorer' as const,name:'Dosya Gezgini' as const,revision:v.revision},{...state,app_id:'windows.edge' as const,name:'Microsoft Edge' as const,revision:v.revision},{...state,app_id:'windows.vscode' as const,name:'Visual Studio Code' as const,revision:v.revision}];
const identity={path:'C:/Windows/System32/notepad.exe',sha256:'a'.repeat(64),identity:'b'.repeat(64),publisher:'Microsoft Corporation' as const};
const receipt:AppReceipt={state:{...state,identity_status:'verified',verification:identity},receipt_id:'00000000-0000-0000-0000-000000000001',revision:0};
beforeEach(()=>{
  vi.mocked(applicationPermissions).mockResolvedValue(list({...state}));
  vi.mocked(verifyApplicationIdentity).mockResolvedValue(receipt);
  vi.mocked(grantApplicationPermission).mockResolvedValue({...receipt.state,enabled:true,stored_sha256:identity.sha256,revision:1});
  vi.mocked(revokeApplicationPermission).mockResolvedValue({...state,revision:2});
});
afterEach(()=>{cleanup();vi.resetAllMocks();});

it.each([['windows.vscode','APP_INSTALLATION_UNSUPPORTED'],['windows.edge','APP_INSTALLATION_UNSAFE']])('kurulum reddi receipt/grant oluşturmaz: %s',async(app,code)=>{
  vi.mocked(verifyApplicationIdentity).mockRejectedValue(new AppPermissionError(code));
  render(<ApplicationPermissionPanel connected onPolicyChanged={vi.fn()}/>);
  await screen.findByText('İzin kapalı');
  fireEvent.change(screen.getByLabelText('İzin yönetilecek uygulama'),{target:{value:app}});
  await screen.findByText('İzin kapalı');
  fireEvent.click(screen.getByRole('button',{name:'Kimliği doğrula / yeniden doğrula'}));
  await screen.findAllByRole('alert');
  if(app==='windows.vscode')expect(verifyApplicationIdentity).toHaveBeenCalledExactlyOnceWith(app,'machine');
  else expect(verifyApplicationIdentity).toHaveBeenCalledExactlyOnceWith(app);
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(grantApplicationPermission).not.toHaveBeenCalled();
});

it('uygulama seçimi receipt/onayı temizler; Explorer bağımsız doğrulanır ve grant edilir',async()=>{
  const explorer:AppPermission={...state,app_id:'windows.explorer',name:'Dosya Gezgini'};
  const exReceipt:AppReceipt={...receipt,state:{...explorer,identity_status:'verified',verification:{...identity,path:'C:/Windows/explorer.exe',sha256:'c'.repeat(64)}}};
  const changed=vi.fn();
  vi.mocked(applicationPermissions).mockResolvedValue([state,explorer,...list(state).slice(2)]);
  render(<ApplicationPermissionPanel connected onPolicyChanged={changed}/>);
  await screen.findByText('İzin kapalı');
  fireEvent.click(screen.getByRole('button',{name:'Kimliği doğrula / yeniden doğrula'}));
  await screen.findByRole('checkbox');
  fireEvent.change(screen.getByLabelText('İzin yönetilecek uygulama'),{target:{value:'windows.explorer'}});
  await screen.findByRole('article',{name:'Dosya Gezgini izni'});
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(grantApplicationPermission).not.toHaveBeenCalled();
  vi.mocked(verifyApplicationIdentity).mockResolvedValue(exReceipt);
  vi.mocked(grantApplicationPermission).mockResolvedValue({...exReceipt.state,enabled:true,stored_sha256:'c'.repeat(64),revision:1});
  fireEvent.click(screen.getByRole('button',{name:'Kimliği doğrula / yeniden doğrula'}));
  await screen.findByRole('checkbox');
  expect(verifyApplicationIdentity).toHaveBeenLastCalledWith('windows.explorer');
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(screen.getByRole('button',{name:'Kalıcı izni onayla'}));
  await screen.findByText('İzin açık');
  expect(grantApplicationPermission).toHaveBeenCalledExactlyOnceWith(exReceipt);
});

it('yanlış uygulama verify yanıtı gösterilmez veya grant edilmez',async()=>{
  const explorer:AppPermission={...state,app_id:'windows.explorer',name:'Dosya Gezgini'};
  vi.mocked(applicationPermissions).mockResolvedValue([state,explorer,...list(state).slice(2)]);
  render(<ApplicationPermissionPanel connected onPolicyChanged={vi.fn()}/>);
  await screen.findByText('İzin kapalı');
  fireEvent.change(screen.getByLabelText('İzin yönetilecek uygulama'),{target:{value:'windows.explorer'}});
  await screen.findByRole('article',{name:'Dosya Gezgini izni'});
  fireEvent.click(screen.getByRole('button',{name:'Kimliği doğrula / yeniden doğrula'}));
  await screen.findAllByRole('alert');
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(screen.queryByText('Microsoft Corporation')).toBeNull();
  expect(grantApplicationPermission).not.toHaveBeenCalled();
});

it('tek readonly mount isteği yapar; izin veya doğrulama kendiliğinden başlamaz',async()=>{
  render(<StrictMode><ApplicationPermissionPanel connected onPolicyChanged={vi.fn()}/></StrictMode>);
  await screen.findByText('İzin kapalı');expect(applicationPermissions).toHaveBeenCalledOnce();
  for(const action of [verifyApplicationIdentity,grantApplicationPermission,revokeApplicationPermission])expect(action).not.toHaveBeenCalled();
});

it('verify izin vermez; ayrı checkbox ve explicit grant gerekir',async()=>{
  const changed=vi.fn();render(<ApplicationPermissionPanel connected onPolicyChanged={changed}/>);
  await screen.findByText('İzin kapalı');
  fireEvent.click(screen.getByRole('button',{name:'Kimliği doğrula / yeniden doğrula'}));
  await screen.findByText('Microsoft Corporation');
  const grant=screen.getByRole('button',{name:'Kalıcı izni onayla'}) as HTMLButtonElement;
  expect(grant.disabled).toBe(true);expect(grantApplicationPermission).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('checkbox'));fireEvent.click(grant);
  await screen.findByText('İzin açık');expect(grantApplicationPermission).toHaveBeenCalledExactlyOnceWith(receipt);expect(changed).toHaveBeenCalledOnce();
});

it('revoke açık onay ister ve mevcut uygulamaları kapatacağını iddia etmez',async()=>{
  vi.mocked(applicationPermissions).mockResolvedValue(list({...state,enabled:true,revision:1,stored_sha256:'a'.repeat(64)}));
  const changed=vi.fn();render(<ApplicationPermissionPanel connected onPolicyChanged={changed}/>);
  await screen.findByText('İzin açık');fireEvent.click(screen.getByRole('button',{name:'İzni geri al'}));
  expect(revokeApplicationPermission).not.toHaveBeenCalled();
  expect(screen.getByText(/Önceden açılmış pencereler kapatılmaz/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Geri almayı onayla'}));
  await screen.findByText('İzin kapalı');expect(revokeApplicationPermission).toHaveBeenCalledOnce();expect(changed).toHaveBeenCalledOnce();
});

it('temporary override salt okunur ve kalıcı import/grant/revoke sunmaz',async()=>{
  vi.mocked(applicationPermissions).mockResolvedValue(list({...state,source:'temporary_external',read_only:true,enabled:true}));
  vi.mocked(verifyApplicationIdentity).mockResolvedValue({...receipt,state:{...receipt.state,source:'temporary_external',read_only:true}});
  render(<ApplicationPermissionPanel connected onPolicyChanged={vi.fn()}/>);
  await screen.findByText(/Geçici yapılandırma · salt okunur/);
  expect((screen.getByRole('button',{name:'İzni geri al'}) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole('button',{name:'Kimliği doğrula / yeniden doğrula'}));await screen.findByText('Microsoft Corporation');
  expect(screen.queryByRole('checkbox')).toBeNull();expect(screen.queryByText('Kalıcı izni onayla')).toBeNull();
  expect(grantApplicationPermission).not.toHaveBeenCalled();
});

it('bağlantısız veya yükleniyor durumunda mutasyon yapmaz',async()=>{
  let resolve!:(v:AppPermission[])=>void;
  vi.mocked(applicationPermissions).mockReturnValue(new Promise(done=>{resolve=done;}));
  const view=render(<ApplicationPermissionPanel connected onPolicyChanged={vi.fn()}/>);
  await screen.findByText('İzinler yükleniyor…');
  view.rerender(<ApplicationPermissionPanel connected={false} onPolicyChanged={vi.fn()}/>);
  expect(screen.getByText(/Backend bağlantısı yok/)).toBeTruthy();
  await act(async()=>resolve(list({...state,enabled:true})));
  expect(screen.queryByText('İzin açık')).toBeNull();expect(verifyApplicationIdentity).not.toHaveBeenCalled();
});

it('signature hatasını gösterir; publisher veya grant kanıtı uydurmaz',async()=>{
  vi.mocked(verifyApplicationIdentity).mockRejectedValue(new AppPermissionError('APP_SIGNATURE_INVALID'));
  render(<ApplicationPermissionPanel connected onPolicyChanged={vi.fn()}/>);await screen.findByText('İzin kapalı');
  fireEvent.click(screen.getByRole('button',{name:'Kimliği doğrula / yeniden doğrula'}));
  await screen.findAllByText(/Güvenilir Microsoft imzası doğrulanamadı/);
  expect(screen.queryByText('Microsoft Corporation')).toBeNull();expect(screen.queryByRole('checkbox')).toBeNull();
  expect(grantApplicationPermission).not.toHaveBeenCalled();
});

it('stale receipt veya ambiguous grant sonrası otomatik tekrar yok',async()=>{
  vi.mocked(grantApplicationPermission).mockRejectedValue(new AppPermissionError('APP_POLICY_CONFLICT'));
  render(<ApplicationPermissionPanel connected onPolicyChanged={vi.fn()}/>);await screen.findByText('İzin kapalı');
  fireEvent.click(screen.getByRole('button',{name:'Kimliği doğrula / yeniden doğrula'}));await screen.findByRole('checkbox');
  fireEvent.click(screen.getByRole('checkbox'));fireEvent.click(screen.getByRole('button',{name:'Kalıcı izni onayla'}));
  await screen.findAllByText(/İzin durumu değişti/);expect(screen.queryByRole('checkbox')).toBeNull();
  expect(grantApplicationPermission).toHaveBeenCalledOnce();expect(verifyApplicationIdentity).toHaveBeenCalledOnce();
  expect(screen.queryByText('Microsoft Corporation')).toBeNull();
});

it('pending revoke başarı olarak gösterilmez; yalnız explicit yeniden deneme mümkün',async()=>{
  vi.mocked(applicationPermissions).mockResolvedValue(list({...state,enabled:true,revision:1}));
  vi.mocked(revokeApplicationPermission).mockRejectedValue(new AppPermissionError('APP_REVOCATION_PENDING'));
  render(<ApplicationPermissionPanel connected onPolicyChanged={vi.fn()}/>);await screen.findByText('İzin açık');
  fireEvent.click(screen.getByRole('button',{name:'İzni geri al'}));fireEvent.click(screen.getByRole('button',{name:'Geri almayı onayla'}));
  await screen.findByText('Geri alma tamamlanmadı');expect(revokeApplicationPermission).toHaveBeenCalledOnce();
  expect(screen.queryByText(/İzin kararı kaydedildi/)).toBeNull();
});

it('çift verify tıklaması bir istek üretir',async()=>{
  let resolve!:(v:AppReceipt)=>void;vi.mocked(verifyApplicationIdentity).mockReturnValue(new Promise(done=>{resolve=done;}));
  render(<ApplicationPermissionPanel connected onPolicyChanged={vi.fn()}/>);await screen.findByText('İzin kapalı');
  const button=screen.getByRole('button',{name:'Kimliği doğrula / yeniden doğrula'});fireEvent.click(button);fireEvent.click(button);
  expect(verifyApplicationIdentity).toHaveBeenCalledOnce();
  await act(async()=>resolve(receipt));
});

it('local focus reddi kimlik hatası uydurmaz; explicit refresh hata bannerını temizler',async()=>{
  vi.mocked(verifyApplicationIdentity).mockRejectedValue(new AppPermissionError('APP_MANAGEMENT_APPROVAL_UNKNOWN'));
  render(<ApplicationPermissionPanel connected onPolicyChanged={vi.fn()}/>);
  await screen.findByText('Bu oturumda henüz doğrulanmadı');
  fireEvent.click(screen.getByRole('button',{name:'Kimliği doğrula / yeniden doğrula'}));
  await screen.findByText(/Bu, bekleyen onay bulunduğu anlamına gelmez/);
  expect(screen.getByText('Bu oturumda henüz doğrulanmadı')).toBeTruthy();
  expect(screen.queryByText(/Doğrulama kullanılamıyor/)).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'İzin durumunu yenile'}));
  await waitFor(()=>expect(screen.queryByText(/Bu, bekleyen onay bulunduğu anlamına gelmez/)).toBeNull());
  expect(grantApplicationPermission).not.toHaveBeenCalled();expect(revokeApplicationPermission).not.toHaveBeenCalled();
});

it('bozuk refresh stale durumunu görünür tutar ve başarılı yenileme geri getirir',async()=>{
  vi.mocked(applicationPermissions).mockResolvedValueOnce(list({...state,enabled:true,revision:1}));
  render(<ApplicationPermissionPanel connected onPolicyChanged={vi.fn()}/>);await screen.findByText('İzin açık');
  vi.mocked(applicationPermissions).mockRejectedValueOnce(new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT'));
  fireEvent.click(screen.getByRole('button',{name:'İzin durumunu yenile'}));
  await screen.findByText(/Son istek doğrulanamadı/);
  expect((screen.getByRole('button',{name:'İzni geri al'}) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole('button',{name:'İzin durumunu yenile'}));
  await screen.findByText('İzin kapalı');
  expect(screen.queryByText(/Son istek doğrulanamadı/)).toBeNull();
  expect(grantApplicationPermission).not.toHaveBeenCalled();
});

it('kullanıcı Code risk onayı tek başına grant yapmaz; iki açık onay gerekir ve kurulum seçimi receipt temizler',async()=>{
  const userReceipt:AppReceipt={...receipt,state:{...state,app_id:'windows.vscode',name:'Visual Studio Code',identity_status:'verified',verification:{...identity,path:'C:/synthetic/Local/Programs/Microsoft VS Code/Code.exe',installation_kind:'user',trust_policy:'user_vscode_c',policy_version:'c'.repeat(64),signer_sha256:'d'.repeat(64),user_sid:'S-1-5-21-1-2-3-1001',risk_acknowledged:false}}};
  render(<ApplicationPermissionPanel connected onPolicyChanged={vi.fn()}/>);await screen.findByText('İzin kapalı');
  fireEvent.change(screen.getByLabelText('İzin yönetilecek uygulama'),{target:{value:'windows.vscode'}});
  await screen.findByRole('article',{name:'Visual Studio Code izni'});
  fireEvent.change(screen.getByLabelText('VS Code kurulum türü'),{target:{value:'user'}});
  vi.mocked(verifyApplicationIdentity).mockResolvedValue(userReceipt);
  fireEvent.click(screen.getByRole('button',{name:'Kimliği doğrula / yeniden doğrula'}));
  const risk=await screen.findByLabelText('VS Code kullanıcı kurulumu risk onayı') as HTMLInputElement;
  expect(risk.checked).toBe(false);expect(verifyApplicationIdentity).toHaveBeenLastCalledWith('windows.vscode','user');
  const button=screen.getByRole('button',{name:'Kalıcı izni onayla'}) as HTMLButtonElement;
  fireEvent.click(risk);expect(button.disabled).toBe(true);expect(grantApplicationPermission).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText(/Doğrulanan Visual Studio Code kimliğine kalıcı izin/));expect(button.disabled).toBe(false);
  vi.mocked(grantApplicationPermission).mockResolvedValue({...userReceipt.state,enabled:true,revision:1});
  fireEvent.click(button);await screen.findByText('İzin açık');
  expect(grantApplicationPermission).toHaveBeenCalledExactlyOnceWith(userReceipt,true);
  fireEvent.click(screen.getByRole('button',{name:'Kimliği doğrula / yeniden doğrula'}));
  expect((await screen.findByLabelText('VS Code kullanıcı kurulumu risk onayı') as HTMLInputElement).checked).toBe(false);
  fireEvent.change(screen.getByLabelText('VS Code kurulum türü'),{target:{value:'machine'}});
  expect(screen.queryByRole('form')).toBeNull();expect(screen.queryByRole('checkbox')).toBeNull();
  expect(grantApplicationPermission).toHaveBeenCalledOnce();
});
