import {useEffect,useRef,useState} from 'react';
import {invoke} from '@tauri-apps/api/core';
interface State {revision:number;system_information:boolean;visible_applications:boolean;audio_mutations:boolean;pending:boolean;session_only:true}
export function decodeSystemPermissions(v:unknown):State{
 if(!v||typeof v!=='object'||Array.isArray(v))throw Error('İzin yanıtı doğrulanamadı.');const s=v as Record<string,unknown>;
 if(Object.keys(s).sort().join()!==['revision','system_information','visible_applications','audio_mutations','pending','session_only'].sort().join()||!Number.isSafeInteger(s.revision)||Number(s.revision)<0||Number(s.revision)>Number.MAX_SAFE_INTEGER-1||s.session_only!==true||['system_information','visible_applications','audio_mutations','pending'].some(k=>typeof s[k]!=='boolean'))throw Error('İzin yanıtı doğrulanamadı.');
 return s as unknown as State;
}
export function SystemPermissionPanel({connected,onPolicyChanged}:{connected:boolean;onPolicyChanged:()=>void}){
 const [view,setView]=useState<State|null>(null),[draft,setDraft]=useState({system_information:false,visible_applications:false,audio_mutations:false});
 const [busy,setBusy]=useState(false),[error,setError]=useState('');const epoch=useRef(0),active=useRef(false);
 async function request(save=false){
  if(!connected||active.current||save&&!view)return;const ticket=epoch.current;active.current=true;setBusy(true);setError('');
  try{
   const result=decodeSystemPermissions(await invoke(save?'configure_system_permissions':'system_permissions',save?{revision:view!.revision,systemInformation:draft.system_information,visibleApplications:draft.visible_applications,audioMutations:draft.audio_mutations}:undefined));
   if(ticket!==epoch.current)return;setView(result);setDraft({system_information:result.system_information,visible_applications:result.visible_applications,audio_mutations:result.audio_mutations});if(save)onPolicyChanged();
  }catch{if(ticket===epoch.current){setView(null);setError('İzin kararı doğrulanamadı. Ana pencereyi odaklayın, aktif kaydı bitirin ve durumu yenileyin. Native işlem sürüyorsa karar tamamlanmamıştır; otomatik tekrar yapılmaz.');}}
  finally{if(ticket===epoch.current){active.current=false;setBusy(false);}}
 }
 useEffect(()=>{++epoch.current;active.current=false;setView(null);setBusy(false);setDraft({system_information:false,visible_applications:false,audio_mutations:false});if(connected)void request();return()=>{++epoch.current;};},[connected]);
 return <section id="system-permissions" className="app-permissions" aria-label="Oturumluk sistem izinleri" aria-busy={busy}>
  <h2>Yerel sistem izinleri</h2><p>Yalnız bu oturum için geçerlidir; CAN/backend yeniden başladığında kapalıdır. İzin vermek ölçüm, görev veya ses değişikliği başlatmaz.</p>
  {!connected&&<p role="status">Backend bağlantısı yok; izinler değiştirilemez.</p>}{busy&&<p role="status">Sistem izinleri işleniyor…</p>}{error&&<p role="alert">{error}</p>}
  {view&&<><p>Revision: {view.revision} · {view.pending?'Native işlem bekleniyor; izin değişikliği tamamlanmadı.':'Oturum durumu doğrulandı.'}</p>
   <form onSubmit={e=>{e.preventDefault();void request(true);}}>
    {([['system_information','Sistem bilgileri: CPU, RAM, güç, yerel sürücü ve çıkış sesini oku.'],['visible_applications','Görünen uygulama adları: başlık, belge adı ve komut satırı toplanmaz.'],['audio_mutations','Sistem çıkış sesini değiştir: ayrıca her görev için ekran onayı gerekir.']] as const).map(([key,label])=><label key={key}><input type="checkbox" checked={draft[key]} disabled={!connected||busy} onChange={e=>setDraft(old=>({...old,[key]:e.target.checked}))}/>{label} Mevcut izin: {view[key]?'açık':'kapalı'}</label>)}
    <button disabled={!connected||busy}>Oturum izinlerini kaydet</button>
   </form></>}
  <button disabled={!connected||busy} onClick={()=>void request()}>Sistem izin durumunu yenile</button>
 </section>;
}
