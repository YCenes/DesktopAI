import {useEffect,useRef,useState} from 'react';
import {applicationPermissions,verifyApplicationIdentity,grantApplicationPermission,revokeApplicationPermission,permissionError,AppPermissionError,type AppPermission,type AppReceipt} from './applicationPermissions';
import {applicationNames,type ApplicationId} from './applicationPermissions';

const trustPolicyNames={machine_edge_b:'B · Korumalı Edge kod yolları ve sınırlı metrics verisi',machine_vscode_a:'A · Korumalı makine kurulum ağacı',user_vscode_c:'C · İmzalı ana dosya; bağımlılık ve uzantı riski'};

export function ApplicationPermissionPanel({connected,onPolicyChanged}:{connected:boolean;onPolicyChanged:()=>void}){
  const [view,setView]=useState<AppPermission|null>(null),[receipt,setReceipt]=useState<AppReceipt|null>(null);
  const [consent,setConsent]=useState(false),[revokeConfirm,setRevokeConfirm]=useState(false);
  const [busy,setBusy]=useState(''),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [stale,setStale]=useState(false);
  const [installation,setInstallation]=useState<'machine'|'user'>('machine');
  const [riskAck,setRiskAck]=useState(false);
  const [selected,setSelected]=useState<ApplicationId>('windows.notepad');
  const selectedRef=useRef<ApplicationId>('windows.notepad');
  const mounted=useRef(false),online=useRef(false),revision=useRef(0),active=useRef(false);
  async function run(label:string,work:()=>Promise<AppPermission|AppReceipt|AppPermission[]>,changed=false){
    if(!online.current||active.current)return;
    const request=++revision.current;active.current=true;setBusy(label);setError('');setNotice('');
    try{
      const result=await work();
      if(!mounted.current||request!==revision.current)return;
      setStale(false);
      const current=Array.isArray(result)?result.find(app=>app.app_id===selectedRef.current):'state' in result?result.state:result;
      if(!current||current.app_id!==selectedRef.current)throw new AppPermissionError('APP_PERMISSION_RENDERER_CONTRACT');
      setView(current);
      if(!Array.isArray(result)&&'state' in result){setReceipt(result);setConsent(false);setRiskAck(false);}
      if(changed){setReceipt(null);setConsent(false);setRevokeConfirm(false);setNotice('İzin kararı kaydedildi. Bu işlem görev çalıştırmaz.');onPolicyChanged();}
    }catch(e){if(mounted.current&&request===revision.current){
      setReceipt(null);setConsent(false);setRiskAck(false);
      const code=e instanceof AppPermissionError?e.code:'APP_MANAGEMENT_TRANSPORT';
      setError(permissionError(code));
      const localGuard=['APP_MANAGEMENT_FOCUS','APP_MANAGEMENT_CAPTURE','APP_MANAGEMENT_CLOSING','APP_MANAGEMENT_APPROVAL_PENDING','APP_MANAGEMENT_APPROVAL_UNKNOWN'].includes(code);
      // A rejected precondition did not perform native identity verification.
      // Keep backend state distinct from local UI errors; never invent trust failure.
      if(!localGuard){
        setStale(true);
        setView(old=>old?{...old,verification:null,identity_status:['APP_SIGNATURE_INVALID','APP_VERIFICATION_UNAVAILABLE','APP_IDENTITY_CHANGED','APP_NOT_INSTALLED','APP_INSTALLATION_UNSUPPORTED','APP_INSTALLATION_UNSAFE','APP_INSTALLATION_UNAVAILABLE'].includes(code)?'unavailable':'not_checked',error_code:code,enabled:code==='APP_REVOCATION_PENDING'?false:old.enabled}:old);
      }
    }}
    finally{if(mounted.current&&request===revision.current){active.current=false;setBusy('');}}
  }
  useEffect(()=>{
    mounted.current=true;online.current=connected;++revision.current;active.current=false;
    setBusy('');setReceipt(null);setConsent(false);setRiskAck(false);setRevokeConfirm(false);
    let stopped=false;
    if(connected)queueMicrotask(()=>{if(!stopped)void run('İzinler yükleniyor…',applicationPermissions);});
    return()=>{stopped=true;mounted.current=false;online.current=false;++revision.current;};
  },[connected]);
  const writable=connected&&!!view&&!view.read_only&&!busy&&!stale;
  const canRetryRevoke=connected&&!!view&&!view.read_only&&!busy&&view.error_code==='APP_REVOCATION_PENDING';
  return <section className="app-permissions" id="application-permissions" tabIndex={-1} aria-label="Uygulama izinleri" aria-busy={!!busy}>
    <header><div><p className="eyebrow">CAN · Güvenlik</p><h2>Uygulama izinleri</h2></div><button disabled={!connected||!!busy} onClick={()=>{setReceipt(null);setConsent(false);void run('Durum yenileniyor…',applicationPermissions);}}>İzin durumunu yenile</button></header>
    <p>Yalnız kayıtlı uygulamalar desteklenir. Kalıcı uygulama izni, her görev için gereken ayrı ekran onayının yerine geçmez. İzin değişikliği eski Windows görev onaylarını geçersiz kılar.</p>
    <label>Uygulama<select aria-label="İzin yönetilecek uygulama" value={selected} disabled={!connected||!!busy} onChange={event=>{
      const app=event.target.value as ApplicationId;selectedRef.current=app;setSelected(app);setInstallation('machine');setRiskAck(false);++revision.current;setView(null);setReceipt(null);setConsent(false);setRevokeConfirm(false);setStale(false);
      void run('İzinler yükleniyor…',applicationPermissions);
    }}>{Object.entries(applicationNames).map(([id,name])=><option key={id} value={id}>{name}</option>)}</select></label>
    {selected==='windows.vscode'&&<label>Doğrulanacak kurulum<select aria-label="VS Code kurulum türü" disabled={!connected||!!busy} value={installation} onChange={event=>{
      setInstallation(event.target.value as 'machine'|'user');setReceipt(null);setConsent(false);setRiskAck(false);
      setView(old=>old?{...old,verification:null,identity_status:'not_checked'}:old);
    }}><option value="machine">Makine kurulumu · korumalı ağaç</option><option value="user">Kullanıcı kurulumu · açık risk onayı</option></select></label>}
    {!connected&&<p role="status">Backend bağlantısı yok. Gösterilen izin durumu güncel olmayabilir; değişiklik yapılamaz.</p>}
    {busy&&<p role="status">{busy}</p>}
    {error&&<p role="alert">{error}</p>}
    {stale&&<p role="status">Son istek doğrulanamadı; gösterilen izin durumu güncel olmayabilir. İzin durumunu yenileyin.</p>}
    {notice&&<p role="status">{notice}</p>}
    {view&&<article aria-label={`${view.name} izni`}>
      <h3>{view.name} <span className="task-status">{view.error_code==='APP_REVOCATION_PENDING'?'Geri alma tamamlanmadı':view.enabled?'İzin açık':'İzin kapalı'}</span></h3>
      <dl><dt>Kaynak</dt><dd>{view.read_only?'Geçici yapılandırma · salt okunur':'Kalıcı yönetilen izin deposu'}</dd>
        <dt>Etkin kaynak yolu</dt><dd>{view.source_path}</dd><dt>Politika revision</dt><dd>{view.revision}</dd>
        <dt>Kimlik durumu</dt><dd>{{not_checked:'Bu oturumda henüz doğrulanmadı',verified:'Son açık doğrulama başarılı',changed:'Kimlik değişti — açık yeniden doğrulama gerekli',unavailable:'Doğrulama kullanılamıyor; ayrıntıyı kontrol edin'}[view.identity_status]}</dd>
        <dt>Kayıtlı SHA256</dt><dd>{view.stored_sha256??'Kalıcı pin yok'}</dd></dl>
      <p>Kurulum türü: {view.verification?.installation_kind==='user'?'Kullanıcı':view.verification?.installation_kind==='machine'?'Makine':selected==='windows.notepad'||selected==='windows.explorer'?'Windows sistem uygulaması':'Henüz doğrulanmadı'} · Güven politikası: {view.verification?.trust_policy?trustPolicyNames[view.verification.trust_policy]:(selected==='windows.notepad'||selected==='windows.explorer'?'Windows production-root':'Doğrulama bekleniyor')}</p>
      {selected==='windows.vscode'&&(installation==='user'||view.verification?.installation_kind==='user')&&<p>Kullanıcı kurulumu korumalı ağaç değildir. İmzalı ana executable doğrulaması, değiştirilebilir DLL, kaynak, bağımlılık ve uzantıların bütünlüğünü garanti etmez. Uygulama mevcut kullanıcı yetkileriyle çalışır; sandbox veya yetki yükseltme sağlanmaz.</p>}
      {view.error_code&&<p role="alert">{permissionError(view.error_code)}</p>}
      {view.read_only&&<p>Geçici smoke izinleri kalıcıya taşınmaz ve kalıcı geri almayı aşamaz. Kullanım için yönetilen izin ve iki pinin eşleşmesi de gerekir. Kalıcı yönetim için CAN'ı kapatıp environment override olmadan yeniden başlatın. Mevcut dosya değiştirilmez.</p>}
      {view.verification&&<div className="app-verification"><h4>Doğrulanmış kimlik kanıtı</h4>
        <dl><dt>Native yol</dt><dd>{view.verification.path}</dd><dt>Güncel SHA256</dt><dd>{view.verification.sha256}</dd><dt>Doğrulanmış yayıncı</dt><dd>{view.verification.publisher}</dd></dl>
        <p>Aynı dosyada native yol, SHA256 ve Microsoft imza zinciri kontrol edildi. Bu son doğrulama sonucudur; dosyanın sonradan değişmediği garantisi değildir. Çalıştırmada hash yeniden kontrol edilir.</p>
      </div>}
      <button disabled={!connected||!!busy} onClick={()=>{setReceipt(null);setConsent(false);setRiskAck(false);const app=selected;void run('Kimlik doğrulanıyor…',()=>app==='windows.vscode'?verifyApplicationIdentity(app,installation):verifyApplicationIdentity(app));}}>Kimliği doğrula / yeniden doğrula</button>
      {receipt&&!view.read_only&&<form aria-label="Kalıcı uygulama izni onayı" onSubmit={event=>{
        event.preventDefault();if(!consent||!writable||receipt.revision!==view.revision||receipt.state.verification?.installation_kind==='user'&&!riskAck)return;
        const selected=receipt;setReceipt(null);void run('İzin yeniden doğrulanıp kaydediliyor…',()=>selected.state.verification?.installation_kind==='user'?grantApplicationPermission(selected,riskAck):grantApplicationPermission(selected),true);
      }}>
        <p>Yalnız {view.name} için bu hash'e kalıcı izin verilir. Eski Windows görev onayları geçersiz olur; dosya kökü ve web izinleri değişmez.</p>
        <label><input type="checkbox" checked={consent} disabled={!writable} onChange={e=>setConsent(e.target.checked)}/>Doğrulanan {view.name} kimliğine kalıcı izin vermeyi açıkça onaylıyorum.</label>
        {receipt.state.verification?.installation_kind==='user'&&<label><input aria-label="VS Code kullanıcı kurulumu risk onayı" type="checkbox" checked={riskAck} disabled={!writable} onChange={e=>setRiskAck(e.target.checked)}/>VS Code kullanıcı kurulumunun değiştirilebilir DLL, kaynak, bağımlılık ve uzantı risklerini açıkça kabul ediyorum. İmzalı ana dosya doğrulanır; uygulama sandbox edilmez. Bu onay tek başına izin vermez veya görev çalıştırmaz.</label>}
        <button disabled={!writable||!consent||receipt.revision!==view.revision||receipt.state.verification?.installation_kind==='user'&&!riskAck}>Kalıcı izni onayla</button>
      </form>}
      <button disabled={!(writable&&view.enabled||canRetryRevoke)} onClick={()=>{setRevokeConfirm(true);setReceipt(null);setConsent(false);}}>İzni geri al</button>
      {revokeConfirm&&<div role="group" aria-label="İzni geri alma onayı"><p>Yeni {view.name} kullanımları ve eski görev onayları engellenecek. Önceden açılmış pencereler kapatılmaz. Başlamış native işlem varsa tamamlanması beklenir.</p>
        <button disabled={!writable&&!canRetryRevoke} onClick={()=>{const selected=view;setRevokeConfirm(false);void run('İzin geri alınıyor…',()=>revokeApplicationPermission(selected),true);}}>Geri almayı onayla</button>
        <button disabled={!!busy} onClick={()=>setRevokeConfirm(false)}>Vazgeç</button>
      </div>}
      <p className="note">Eski izinler otomatik aktarılmaz. Dosya görüntüleyicisinin mevcut pin ve kök denetimleri ayrıca korunur.</p>
    </article>}
  </section>;
}
