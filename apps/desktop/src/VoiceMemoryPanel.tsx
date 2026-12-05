import {useEffect,useRef,useState} from 'react';
import {invoke} from '@tauri-apps/api/core';
type Mode='normal'|'experimental_low_memory';
interface MemoryView {mode:Mode;busy:boolean;cleanup_active:boolean;error_code:string|null;last_cleanup:{status:string;exit_code:number|null;forced:boolean|null;ack:boolean|null;duration_ms:number|null}|null}
export function VoiceMemoryPanel({connected}:{connected:boolean}) {
  const [view,setView]=useState<MemoryView|null>(null),[draft,setDraft]=useState<Mode>('normal');
  const [consent,setConsent]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const lastMode=useRef<Mode|null>(null);
  useEffect(()=>{
    let stopped=false,pending=false;
    const poll=async()=>{
      if(!connected||pending)return;pending=true;
      try{
        const v=await invoke<MemoryView>('voice_memory');
        if(!stopped&&v){setView(v);if(lastMode.current!==v.mode){lastMode.current=v.mode;setDraft(v.mode);}}
      }catch{if(!stopped)setError('Ses bellek modu okunamadı. Bağlantıyı kontrol edin.');}
      finally{pending=false;}
    };
    void poll();const timer=setInterval(()=>void poll(),500);
    return()=>{stopped=true;clearInterval(timer);};
  },[connected]);
  async function apply(){
    if(!connected||busy||view?.busy||view?.error_code||draft==='experimental_low_memory'&&!consent)return;
    setBusy(true);
    try{const v=await invoke<MemoryView>('voice_memory',{mode:draft});setView(v);lastMode.current=v.mode;setError('');}
    catch{setError('Mod değiştirilemedi. Ses işleminin ve model temizliğinin bitmesini bekleyin; kaynak hatasında CAN’ı yeniden başlatın.');}
    finally{setBusy(false);}
  }
  return <section className="voice-panel" aria-label="Ses bellek modu">
    <h2>Ses bellek modu</h2>
    <p>Normal mod sıcak model cache’ini korur. Deneysel düşük bellek modu STT sonrası ve ses yanıtı bittiğinde kullanılmayan modeli kapatır; yeniden yükleme ilk yanıtı yavaşlatabilir. Bu seçim yalnız bu oturum içindir.</p>
    <label>Mod <select aria-label="Ses bellek modu seçimi" value={draft} disabled={!connected||busy||view?.busy||!!view?.error_code} onChange={e=>{setDraft(e.target.value as Mode);setConsent(false);}}>
      <option value="normal">Normal</option><option value="experimental_low_memory">Deneysel düşük bellek</option>
    </select></label>
    {draft==='experimental_low_memory'&&<label><input type="checkbox" checked={consent} disabled={busy||view?.busy} onChange={e=>setConsent(e.target.checked)}/>Bu oturumda deneysel modu ve daha yavaş model başlangıçlarını kabul ediyorum.</label>}
    <button disabled={!connected||!view||busy||view.busy||!!view.error_code||draft===view.mode||draft==='experimental_low_memory'&&!consent} onClick={()=>void apply()}>Ses bellek modunu uygula</button>
    <p role="status">Etkin mod: {view?.mode==='experimental_low_memory'?'Deneysel düşük bellek':'Normal'}{view?.cleanup_active?' · Ses modeli temizleniyor; dinleme bekliyor.':''}</p>
    <p>Mod seçimi mikrofonu, Wake Word’ü, bulut yanıtını veya Windows araçlarını açmaz. Uyandırma dinlemesi için ayrı açık izin gerekir.384/192 MiB koruması geçerlidir;241,7 MiB’de destek garantisi yoktur.</p>
    {view?.last_cleanup&&<p>Son model temizliği: {view.last_cleanup.status}; exit: {view.last_cleanup.exit_code??'yok/bilinmiyor'}; forced: {view.last_cleanup.forced===null?'yok':String(view.last_cleanup.forced)}; ACK: {view.last_cleanup.ack===null?'yok':String(view.last_cleanup.ack)}.</p>}
    {(error||view?.error_code)&&<p role="alert">{error||`Yerel ses motoru hatası (${view?.error_code}). Metniniz korundu; dinleme kapalı kalır. CAN’ı yeniden başlatın.`}</p>}
  </section>;
}
