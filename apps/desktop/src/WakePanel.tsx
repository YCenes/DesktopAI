import {PortalSlot} from './ui';
import { useEffect, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';

export interface MemoryPressure {utc_ms:number;available_mib:number;threshold_mib:number;trigger:string;voice_state:string;microphone_owner_before:string;microphone_owner_after:string;automatic_retry:false;resources_before:{whisper:string;piper:string;tree_rss_mib:number|null;scope:string}|null}
export interface FocusDiagnostic {attempt:number;stage:string;reason:string;event_valid:boolean;capture_requested:boolean;capture_accepted:boolean|null;windows:{label:string;exists:boolean;visible:boolean|null;focused:boolean|null}[]}
export interface WakeView {enabled:boolean;state:string;phrase:string;error_code:string|null;event_id:string|null;cleanup:{exit_code:number|null;successful:boolean;forced:boolean;shutdown_ack:boolean}|null;metrics:Record<string,number>;memory_pressure?:MemoryPressure|null;focus_diagnostic?:FocusDiagnostic|null;calibration?:{version:1;dropped:number;failures:number;events:unknown[]}|null}
const focusRecovery:Record<string,string>={
  draft_present:'Launcher taslağını gözden geçirip gönderin veya kendiniz temizleyin.',
  review_pending:'Bekleyen transkripsiyonu inceleyip gönderin ya da ses etkileşimini açıkça iptal edin.',
  chat_pending:'Bekleyen metin yanıtını kontrol edin; otomatik tekrar gönderilmedi.',
  approval_pending:'Ekrandaki onayı tamamlayın veya reddedin. Ses, işlem onayı değildir.',
  approval_unknown:'Onay durumu okunamadı. Ana pencerede bağlantı ve görev durumunu kontrol edin.',
  voice_capture_active:'Mevcut ses kaydını tamamlayın veya kendi penceresinde iptal edin.',
  focus_request_failed:'Launcher odağı alınamadı. Launcher’ı elle açıp etkinleştirin; kayıt otomatik yeniden denenmez.',
  focus_lost_during_capture:'Kayıt sırasında odak kayboldu; ses kaydı iptal edildi. Kayıt otomatik yeniden denenmez.',
  show_failed:'Launcher açılamadı. Geliştirici → Pencere kurtarma alanındaki Launcher’ı kurtar seçeneğini kullanın.',
  capture_uncertain:'Yakalama sonucu doğrulanamadı. Önce mevcut ses etkileşimini kontrol edip iptal edin.',
};
const labels:Record<string,string>={DISABLED:'Kapalı',IDLE:'Yerel model hazırlanıyor',LISTENING_FOR_WAKE_WORD:'Mikrofon açık — uyandırma ifadesi dinleniyor',PAUSED:'Dinleme duraklatıldı',WAKE_DETECTED:'Uyandırma algılandı — mikrofon devrediliyor',CAPTURING_COMMAND:'Mikrofon açık — komutunuzu söyleyin',TRANSCRIBING:'Konuşma metne çevriliyor',REVIEWING_TRANSCRIPT:'Metni kontrol edip açıkça gönderin',PROCESSING:'Can düşünüyor — wake dinleme kapalı',SPEAKING:'Can konuşuyor — wake dinleme kapalı',ERROR:'Wake dinleme hatası — kapalı'};
export function WakePanel({connected,compact=false,diagnosticsTarget,onStatusChange}:{connected:boolean;compact?:boolean;diagnosticsTarget?:string;onStatusChange?:(state:string,enabled:boolean)=>void}) {
  const [view,setView]=useState<WakeView>(),[error,setError]=useState(''),[busy,setBusy]=useState(false),[consent,setConsent]=useState(false);
  const [calibrationError,setCalibrationError]=useState('');
  useEffect(()=>{if(view)onStatusChange?.(view.state,view.enabled);},[view?.state,view?.enabled,onStatusChange]);
  useEffect(()=>{
    let cancelled=false,polling=false;
    const poll=async()=>{
      if(!connected||polling)return;polling=true;
      try{const v=await invoke<WakeView>('wake_status');if(!cancelled)setView(v);}
      catch{if(!cancelled)setError('Wake durumu doğrulanamadı. Dinlemeyi başlatmayın.');}
      finally{polling=false;}
    };
    void poll();const timer=setInterval(()=>void poll(),500);
    return()=>{cancelled=true;clearInterval(timer);};
  },[connected]);
  async function configure(enabled:boolean){
    if(busy||!connected||enabled&&!consent)return;
    setBusy(true);
    try{setView(await invoke<WakeView>('wake_configure',{enabled}));setError('');}
    catch{setError('Dinleme ayarlanamadı. Tray durumunu kontrol edin; gerekirse CAN’dan çıkın.');}
    finally{setBusy(false);}
  }
  async function refreshCalibration(){
    if(busy||!connected||compact)return;
    setBusy(true);setCalibrationError('');
    try{
      const v=await invoke<WakeView>('wake_status',{refresh:true});setView(v);
      if(!v.calibration)setCalibrationError('Bu backend kalibrasyon verisi sağlamıyor. Güncel build ve backend bağlantısını kontrol edin.');
    }catch{setCalibrationError('Kalibrasyon verisi alınamadı. Backend bağlantısını kontrol edip yeniden deneyin. Mikrofon açılmadı.');}
    finally{setBusy(false);}
  }
  return <section className="voice-panel wake-panel" aria-label="Uyandırma ifadesi">
    <h2>Uyandırma ifadesi</h2>
    <p role="status">{view?.metrics.cleanup_paused===1?'Ses modeli temizleniyor — wake dinleme bekliyor':view?labels[view.state]??'Durum doğrulanamadı':'Kapalı — durum bekleniyor'}{view?.phrase?` · ${view.phrase}`:''}</p>
    {!compact&&<>
      <p>Yalnız yerel “{view?.phrase||'Hey Jarvis'}” algılanır. “Hey Can” henüz desteklenmez. Dinleme pencereler gizliyken de sürebilir. Ham ses kaydedilmez. Yeniden açılışta kapalıdır.</p>
      <label><input type="checkbox" checked={consent} disabled={busy||view?.enabled} onChange={e=>setConsent(e.target.checked)}/>Tray mikrofon simgesini görünür yaptım; bu oturumda mikrofonun uyandırma için açık kalmasına izin veriyorum.</label>
      <button disabled={!connected||busy||!consent||view?.enabled} onClick={()=>void configure(true)}>Dinlemeyi başlat</button>
      <button disabled={!connected||busy||!view?.enabled} onClick={()=>void configure(false)}>Dinlemeyi durdur</button>
      {diagnosticsTarget&&view?.cleanup&&!view.cleanup.successful&&<p role="alert">Worker kapanışı doğrulanmadı. Dinlemeyi yeniden başlatmadan önce Geliştirici alanındaki kapanış tanılamasını kontrol edin.</p>}
      {diagnosticsTarget&&view?.error_code&&/^WAKE_(FOCUS|CAPTURE|LAUNCHER)/.test(view.error_code)&&view.focus_diagnostic&&<p>{focusRecovery[view.focus_diagnostic.reason]??'Pencere, ses ve bekleyen görev durumunu kontrol edin.'} Dinleme otomatik yeniden başlatılmaz.</p>}
      {diagnosticsTarget&&view?.error_code==='WAKE_MEMORY_PRESSURE'&&<p>Kullanılabilir sistem belleğini kontrol edin. Diğer uygulamaları kapatıp kaynakları serbest bırakabilirsiniz. Bellek koruması değiştirilmez; yeniden başlatma yalnız sizin açık işleminizle olur.</p>}
      <PortalSlot target={diagnosticsTarget}>{view?.cleanup&&<p>Son worker çıkışı: {view.cleanup.exit_code??'doğrulanmadı'}; temiz kapanış: {view.cleanup.successful?'doğrulandı':'BAŞARISIZ'}.</p>}
      {view?.cleanup&&<p>Shutdown ACK: {view.cleanup.shutdown_ack?'alındı':'alınmadı'}; zorla sonlandırma: {view.cleanup.forced?'evet':'hayır'}. Başarısız kapanışta tekrar denemeden önce aşağıdaki Kalibrasyon JSON’unu saklayın.</p>}
      <details><summary>Bellek kalibrasyonu — salt okunur</summary>
        <button disabled={!connected||busy} onClick={()=>void refreshCalibration()}>Kalibrasyonu yenile</button>
        <p>Bu düğme yalnız sayısal tanılama okur; mikrofonu veya uyandırma dinlemesini açmaz.</p>
        {calibrationError&&<p role="alert">{calibrationError}</p>}
        {view?.calibration?<>
        <label>Kalibrasyon JSON<textarea aria-label="Kalibrasyon JSON" readOnly rows={8} value={JSON.stringify(view.calibration,null,2)}/></label>
        <p>Son 48 sayısal worker/aşama olayı. Eski olay kaybı: {view.calibration.dropped}; ölçüm hatası: {view.calibration.failures}. Ses veya metin yoktur. Kopyalama test başlatmaz; guard ve model yaşam döngüsü değişmez.</p>
        </>:<p>{connected?'Kalibrasyon verisi henüz alınmadı. Kalibrasyonu yenile düğmesini kullanın.':'Backend bağlantısı hazır değil. Bağlantı hazır olduğunda kalibrasyonu yenileyin.'}</p>}
      </details>
      {view&&Object.keys(view.metrics).length>0&&<details><summary>Wake süre tanılaması</summary><pre>{JSON.stringify(view.metrics,null,2)}</pre><p>Host olay kabulü/IPC süreleridir; fiziksel son heceden başlayan gecikme değildir.</p></details>}
      {view?.memory_pressure&&<details><summary>Son bellek baskısı tanılaması</summary>
        <p>Windows kullanılabilir RAM: {view.memory_pressure.available_mib.toFixed(1)} MiB; koruma eşiği: {view.memory_pressure.threshold_mib} MiB. Bu değer CAN’ın kullandığı RAM değildir.</p>
        <p>Tetiklenen kontrol: {view.memory_pressure.trigger}; ses aşaması: {view.memory_pressure.voice_state}. Mikrofon sahibi: {view.memory_pressure.microphone_owner_before} → {view.memory_pressure.microphone_owner_after}. Otomatik yeniden başlatma yoktur.</p>
        <p>Son alınan model durumu: Whisper {view.memory_pressure.resources_before?.whisper??'bilinmiyor'}, Piper {view.memory_pressure.resources_before?.piper??'bilinmiyor'}. Yeni ölçüm olmadan bellek hatasının giderildiği kabul edilmez.</p>
        <label>Bellek tanılama JSON<textarea aria-label="Bellek tanılama JSON" readOnly rows={8} value={JSON.stringify(view.memory_pressure,null,2)}/></label>
        <p>Yalnız son olay ve sınırlı sayısal örnekler; ham ses, transkripsiyon ve sır içermez. İsterseniz seçip kopyalayın. Eski olay açıkça yeniden başlattıktan sonra da son tanılama olarak korunur.</p>
      </details>}
      {view?.focus_diagnostic&&<details><summary>Son odak tanılaması</summary>
        <p>Deneme {view.focus_diagnostic.attempt}: {view.focus_diagnostic.stage} / {view.focus_diagnostic.reason}.</p>
        {view.error_code&&/^WAKE_(FOCUS|CAPTURE|LAUNCHER)/.test(view.error_code)&&<p>{focusRecovery[view.focus_diagnostic.reason]??'Pencere, ses ve görev durumunu ana ekranda kontrol edin.'} Engel giderildikten sonra dinlemeyi kendiniz yeniden başlatın.</p>}
        <p>Yakalama isteği: {view.focus_diagnostic.capture_requested?'gönderim aşamasına ulaşıldı':'gönderilmedi'}; kabul: {view.focus_diagnostic.capture_accepted===null?'doğrulanmadı':view.focus_diagnostic.capture_accepted?'evet':'hayır'}.</p>
        <label>Odak tanılama JSON<textarea aria-label="Odak tanılama JSON" readOnly rows={8} value={JSON.stringify(view.focus_diagnostic,null,2)}/></label>
        <p>Yalnız CAN pencere etiketleri, durumlar ve bu denemenin süreleri. Harici pencere başlığı, ses, metin veya oturum kimliği içermez; otomatik tekrar veya mikrofon izni oluşturmaz.</p>
      </details>}
      </PortalSlot>
    </>}
    {(error||view?.error_code)&&<p role="alert">{error||`Dinleme güvenli biçimde kapatıldı (${view?.error_code}). Sorunu giderip yeniden açıkça başlatın.`}</p>}
  </section>;
}
