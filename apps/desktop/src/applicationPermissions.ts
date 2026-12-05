import { invoke } from '@tauri-apps/api/core';

export interface AppIdentity { path:string; sha256:string; identity:string; publisher:'Microsoft Corporation';
  installation_kind?:'machine'|'user';trust_policy?:'machine_edge_b'|'machine_vscode_a'|'user_vscode_c';
  policy_version?:string;signer_sha256?:string;user_sid?:string|null;risk_acknowledged?:boolean }
export type ApplicationId='windows.notepad'|'windows.explorer'|'windows.edge'|'windows.vscode';
export const applicationNames={'windows.notepad':'Not Defteri','windows.explorer':'Dosya Gezgini','windows.edge':'Microsoft Edge','windows.vscode':'Visual Studio Code'} as const;
export interface AppPermission {
  app_id:ApplicationId; name:'Not Defteri'|'Dosya Gezgini'|'Microsoft Edge'|'Visual Studio Code'; source:'managed'|'temporary_external';source_path:string;read_only:boolean;
  revision:number;enabled:boolean;stored_sha256:string|null;identity_status:'not_checked'|'verified'|'changed'|'unavailable';
  verification:AppIdentity|null;error_code:string|null;task_approval_required:true;
}
export interface AppReceipt {state:AppPermission;receipt_id:string;revision:number}
const object=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const exact=(v:Record<string,unknown>,names:string[])=>Object.keys(v).sort().join()===names.sort().join();
const hash=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const bounded=(v:unknown,n:number):v is string=>typeof v==='string'&&v.length>0&&Array.from(v).length<=n;
const revision=(v:unknown):v is number=>typeof v==='number'&&Number.isSafeInteger(v)&&v>=0&&v<=Number.MAX_SAFE_INTEGER-1;
export class AppPermissionError extends Error {constructor(public readonly code:string){super(permissionError(code));}}
export function permissionError(code:string):string {
  const messages:Record<string,string>={
    APP_DISABLED:'Uygulama izni kapalı. Kimliği doğrulayıp açıkça izin verin.',
    APP_RISK_ACK_REQUIRED:'Kullanıcı kurulumu bağımlılık ve uzantı riskini ayrıca açıkça onaylayın; izin verilmedi.',
    APP_REVALIDATION_REQUIRED:'Kurulum türü veya policy değişti. Eski izin yeni kurulumda kullanılamaz; yeniden doğrulayıp açıkça izin verin.',
    APP_NOT_INSTALLED:'Seçilen sabit kurulum bulunamadı. Farklı konum veya ZIP executable seçilmez.',
    APP_INSTALLATION_UNSUPPORTED:'Seçilen kurulum desteklenmiyor. VS Code için sabit kullanıcı kurulumu ayrı tür ve açık risk onayı gerektirir; otomatik geçiş yapılmaz.',
    APP_INSTALLATION_UNSAFE:'Kurulum seçilen güvenlik politikasını sağlamadı. Beklenmeyen ACL, reparse veya kod/veri sınırı değişimi reddedildi.',
    APP_INSTALLATION_UNAVAILABLE:'Native makine kurulum kökü doğrulanamadı. İzin verilmedi.',
    APP_IDENTITY_CHANGED:'Uygulama dosyası değişti. Eski pin otomatik güncellenmedi; kimliği yeniden doğrulayın.',
    APP_SIGNATURE_INVALID:'Güvenilir Microsoft imzası doğrulanamadı. Yeni izin verilmedi; mevcut pin otomatik değiştirilmez.',
    APP_VERIFICATION_UNAVAILABLE:'Yeterli yerel imza kanıtı alınamadı. Yeni izin verilmedi; daha sonra açıkça yeniden doğrulayın.',
    APP_VERIFICATION_BUSY:'Önceki doğrulama sürüyor. Otomatik tekrar yapılmaz.',
    APP_POLICY_CONFLICT:'İzin durumu değişti. Durumu yenileyip yeniden açıkça karar verin.',
    APP_RECEIPT_INVALID:'Doğrulama sonucu eski, kullanılmış veya geçersiz. Kimliği yeniden doğrulayın.',
    APP_STORE_UNAVAILABLE:'İzin deposu güvenle okunamadı. İzinler kapalı; eski yapılandırmaya otomatik dönülmez.',
    APP_TEMPORARY_READ_ONLY:'Geçici yapılandırma salt okunur. Kalıcı yönetim için CAN’ı override olmadan yeniden başlatın.',
    APP_TEMPORARY_BLOCKED:'Geçici yapılandırma kalıcı izni veya kimlik pinini aşamaz. Önce normal modda kimliği doğrulayıp açıkça izin verin.',
    APP_REVOCATION_PENDING:'Önceden başlayan native işlem henüz sonlanmadı. İzni geri alma tamamlanmadı; otomatik tekrar yapılmaz.',
    APP_MANAGEMENT_FOCUS:'CAN ana penceresini odaklayıp işlemi yeniden açıkça başlatın. İzin değiştirilmedi.',
    APP_MANAGEMENT_CAPTURE:'Aktif ses kaydını bitirin. İzin değiştirilmedi.',
    APP_MANAGEMENT_CLOSING:'CAN kapanıyor; izin değiştirilmedi.',
    APP_MANAGEMENT_APPROVAL_PENDING:'Bekleyen görev onayını önce sonuçlandırın veya iptal edin. İzin değiştirilmedi.',
    APP_MANAGEMENT_APPROVAL_UNKNOWN:'Görev onay durumu doğrulanamadı. Bu, bekleyen onay bulunduğu anlamına gelmez. Görev geçmişini kontrol edin; izin değiştirilmedi.',
    APP_MANAGEMENT_HOST_STATE:'Masaüstü bağlantısının durumu güvenle okunamadı. CAN’ı normal biçimde kapatıp yeniden başlatın. İzin deposunu değiştirmeyin.',
    APP_PERMISSION_BACKEND_CONTRACT:'Backend izin yanıtının alanları Rust tarafından doğrulanamadı. İzin durumu güncel olmayabilir.',
    APP_PERMISSION_RENDERER_CONTRACT:'Masaüstünden gelen izin yanıtı React tarafından doğrulanamadı. İzin durumu güncel olmayabilir.',
    APP_APPROVAL_REFRESH_REQUIRED:'İzin kaydedildi; eski görev durumları yenilenemedi. Eski onaylar geçersizdir. Görev geçmişini yenileyin.',
    APP_MANAGEMENT_FORBIDDEN:'İzin yönetimi bu oturumda yetkili değil. Güncel CAN masaüstü host’unu kullanın.',
    PATH_DENIED:'Native dosya yolu güvenle doğrulanamadı. Farklı executable seçilmez; izin verilmedi.',
    REPARSE_DENIED:'Uygulama veya izin deposu yolunda reparse yönlendirmesi reddedildi.',
    PATH_UNAVAILABLE:'Doğrulanacak dosya erişilemiyor veya kilitli. İzin verilmedi; durumu kontrol edin.',
    TOOLS_CONFIG_INVALID:'Eski Windows araç yapılandırması geçersiz. Güvenilir yerel yapılandırmayı inceleyin; izinler otomatik aktarılmaz.',
    IPC_CONTRACT_ERROR:'İzin yanıtı doğrulanamadı. İzin durumunu yenileyin.',
  };
  return messages[code]??'İzin isteğinin sonucu doğrulanamadı. Otomatik tekrar yapmayın; durumu yenileyin.';
}
export function decodeAppPermission(v:unknown):AppPermission {
  if(!object(v)||!exact(v,['app_id','name','source','source_path','read_only','revision','enabled','stored_sha256','identity_status','verification','error_code','task_approval_required'])||!Object.hasOwn(applicationNames,String(v.app_id))||v.name!==applicationNames[v.app_id as ApplicationId]||!['managed','temporary_external'].includes(String(v.source))||v.read_only!==(v.source==='temporary_external')||!bounded(v.source_path,512)||!revision(v.revision)||typeof v.enabled!=='boolean'||v.stored_sha256!==null&&!hash(v.stored_sha256)||!['not_checked','verified','changed','unavailable'].includes(String(v.identity_status))||v.error_code!==null&&!bounded(v.error_code,64)||v.task_approval_required!==true)throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');
  if(v.verification!==null){
    const i=v.verification;
    const base=['path','sha256','identity','publisher'];
    if(!object(i)||!bounded(i.path,240)||!hash(i.sha256)||!hash(i.identity)||i.publisher!=='Microsoft Corporation')throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');
    if(v.app_id==='windows.notepad'||v.app_id==='windows.explorer'){
      if(!exact(i,base))throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');
    }else{
      if(!exact(i,[...base,'installation_kind','trust_policy','policy_version','signer_sha256','user_sid','risk_acknowledged'])||!hash(i.policy_version)||!hash(i.signer_sha256)||typeof i.risk_acknowledged!=='boolean')throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');
      const user=i.installation_kind==='user';
      if(user ? v.app_id!=='windows.vscode'||i.trust_policy!=='user_vscode_c'||typeof i.user_sid!=='string'||i.user_sid.length>184||!/^S-1-5-21-(?:\d+-){3}\d+$/.test(i.user_sid) : i.installation_kind!=='machine'||i.user_sid!==null||i.risk_acknowledged!==false||i.trust_policy!==(v.app_id==='windows.edge'?'machine_edge_b':'machine_vscode_a'))throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');
    }
  }else if(['verified','changed'].includes(String(v.identity_status)))throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');
  return v as unknown as AppPermission;
}
async function call(op:string,args?:Record<string,unknown>){
  try{return await invoke<unknown>(op,args);}catch(e){
    const code=object(e)&&bounded(e.error_code,64)?e.error_code:'APP_MANAGEMENT_TRANSPORT';
    throw new AppPermissionError(code);
  }
}
export async function applicationPermissions():Promise<AppPermission[]>{
  const v=await call('application_permissions');
  if(!object(v)||!exact(v,['applications'])||!Array.isArray(v.applications)||v.applications.length!==4)throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');
  const apps=v.applications.map(decodeAppPermission);
  if(apps.some((app,index)=>app.app_id!==Object.keys(applicationNames)[index]||app.revision!==apps[0].revision))throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');
  return apps;
}
export async function verifyApplicationIdentity(appId:ApplicationId='windows.notepad',installationKind?:'machine'|'user'):Promise<AppReceipt>{
  const v=await call('verify_application_identity',installationKind?{appId,installationKind}:{appId});
  if(!object(v)||!exact(v,['state','receipt_id','revision'])||typeof v.receipt_id!=='string'||!/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v.receipt_id)||!revision(v.revision))throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');
  const state=decodeAppPermission(v.state);
  if(v.revision!==state.revision||!state.verification||state.app_id!==appId||installationKind&&state.verification.installation_kind!==installationKind)throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');
  return {state,receipt_id:v.receipt_id,revision:v.revision};
}
export async function grantApplicationPermission(receipt:AppReceipt,riskAcknowledged=false){
  const result=decodeAppPermission(await call('grant_application_permission',{appId:receipt.state.app_id,receiptId:receipt.receipt_id,revision:receipt.revision,riskAcknowledged}));
  if(result.app_id!==receipt.state.app_id)throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');return result;
}
export async function revokeApplicationPermission(current:AppPermission){
  const result=decodeAppPermission(await call('revoke_application_permission',{appId:current.app_id,revision:current.revision}));
  if(result.app_id!==current.app_id)throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');return result;
}
