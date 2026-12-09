import {FilesystemTask} from './FilesystemPanel';
import {PlanOffer} from './PlanPanel';
import {PortalSlot} from './ui';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { voiceCommand, voiceStatus, voiceVolume, voiceOutput, voiceInput,voiceConfirm,voiceLabels, voiceErrorMessage, type VoiceView, type VoiceOutput } from './voice';
import type {TaskProposal} from './routing';

interface PttTiming {id:string;pressed:number;release?:number;start_ms?:number;release_wait_ms?:number;stop_ms?:number;release_total_ms?:number;cancelled?:boolean;review_seen?:number;confirmed?:number;playback_seen_ms?:number;review_ms?:number}

export function VoicePanel({connected,compact=false,active=true,onReviewDraft,restoredReview,onProposal,settingsTarget,diagnosticsTarget}:{connected:boolean;compact?:boolean;active?:boolean;onReviewDraft?:(id:string|null,text:string)=>void;restoredReview?:{id:string;text:string};onProposal?:(p:TaskProposal)=>void;settingsTarget?:string;diagnosticsTarget?:string}) {
  const [view,setView]=useState<VoiceView|null>(null);
  const [error,setError]=useState('');
  const [output,setOutput]=useState<VoiceOutput|null>(null),[outputError,setOutputError]=useState('');
  const [input,setInput]=useState<VoiceOutput|null>(null),[inputError,setInputError]=useState('');
  const [draft,setDraft]=useState(''),[sentText,setSentText]=useState(''),[opening,setOpening]=useState(false);
  const editedSession=useRef<string|null>(null);
  useLayoutEffect(()=>{if(!view?.session_id||editedSession.current!==view.session_id){setDraft(restoredReview&&restoredReview.id===view?.session_id?restoredReview.text:view?.transcript??'');editedSession.current=null;}setSentText('');},[view?.session_id,view?.transcript,restoredReview?.id,restoredReview?.text]);
  const activeRef=useRef(active);activeRef.current=active;
  useEffect(()=>{if(view?.state==='reviewing')onReviewDraft?.(view.session_id,draft);},[draft,view?.session_id,view?.state,onReviewDraft]);
  const mounted=useRef(false), held=useRef(false), session=useRef<string|null>(null);
  const starting=useRef<Promise<void>|null>(null);
  const recordingStarted=useRef(false);
  const ownedSession=useRef<string|null>(null), finishing=useRef(false);
  const [releasing,setReleasing]=useState(false);
  const revision=useRef(0);
  const ptt=useRef<PttTiming|null>(null),[pttTiming,setPttTiming]=useState<PttTiming|null>(null);
  const updateTiming=(id:string,values:Partial<PttTiming>)=>{
    if(ptt.current?.id===id){ptt.current={...ptt.current,...values};if(mounted.current)setPttTiming({...ptt.current});}
  };
  const [phaseEvents,setPhaseEvents]=useState<{utc_ms:number;phase:string}[]>([]);
  const lastPhase=useRef('');
  useEffect(()=>{
    if(!view)return;
    const phase=view.state==='processing'?(view.metrics.pcm_bytes>0?'playback_open':view.metrics.tts_requested===1?'tts':'processing_reply'):view.state;
    const key=`${view.session_id}:${phase}`;
    if(key!==lastPhase.current){lastPhase.current=key;setPhaseEvents(old=>[...old,{utc_ms:Date.now(),phase}].slice(-40));}
    const timing=ptt.current;
    if(timing?.id!==view.session_id||!timing)return;
    if(view.state==='reviewing'&&timing.review_seen===undefined)updateTiming(timing.id,{review_seen:performance.now()});
    if(view.state==='speaking'&&view.metrics.playback_started===1&&timing.release!==undefined&&timing.playback_seen_ms===undefined)
      updateTiming(timing.id,{playback_seen_ms:Math.max(0,performance.now()-timing.release)});
  },[view?.session_id,view?.state,view?.metrics.tts_requested,view?.metrics.pcm_bytes,view?.metrics.playback_started]);
  useEffect(()=>{
    mounted.current=true;
    if(connected&&!compact)void voiceOutput().then(v=>{if(mounted.current)setOutput(v);}).catch(e=>{if(mounted.current)setOutputError(voiceErrorMessage(e));});
    if(connected&&!compact)void voiceInput().then(v=>{if(mounted.current)setInput(v);}).catch(e=>{if(mounted.current)setInputError(voiceErrorMessage(e));});
    let busy=false;
    const poll=async()=>{
      if(!connected||!activeRef.current||busy||starting.current)return;
      busy=true;const rev=revision.current;
      try {const next=await voiceStatus();if(mounted.current&&rev===revision.current&&!starting.current){setView(next);session.current=next.session_id;}}
      catch(error) {if(mounted.current&&rev===revision.current)setError(voiceErrorMessage(error));}
      finally {busy=false;}
    };
    void poll();const timer=setInterval(()=>void poll(),250);
    const cancelOwned=()=>{
      held.current=false;
      const id=ownedSession.current;
      if(!id)return;
      const pending=starting.current;
      if(pending)void pending.then(()=>voiceCommand('cancel',id)).catch(()=>{});
      else void voiceCommand('cancel',id).catch(()=>{});
    };
    const cancelRecording=()=>{
      // Odak kaybı mikrofonu kapatır; bırakılmış konuşmanın yanıtını kesmez.
      if(held.current||starting.current||recordingStarted.current)cancelOwned();
    };
    window.addEventListener('blur',cancelRecording);
    return ()=>{mounted.current=false;clearInterval(timer);window.removeEventListener('blur',cancelRecording);cancelRecording();};
  },[connected]);

  async function command(op:'stop'|'cancel'|'interrupt', id=session.current) {
    if(!id)return;
    revision.current++;
    try {const next=await voiceCommand(op,id);if(mounted.current){setView(next);session.current=next.session_id;setError('');}return next;}
    catch(error) {if(mounted.current)setError(voiceErrorMessage(error));return null;}
  }
  function press() {
    if(!connected||held.current||starting.current||finishing.current)return;
    held.current=true;revision.current++;
    setOpening(true);
    recordingStarted.current=false;
    const id=crypto.randomUUID();ownedSession.current=id;
    ptt.current={id,pressed:performance.now()};setPttTiming({...ptt.current});
    starting.current=(async()=>{
      try {const next=await voiceCommand('start',id);recordingStarted.current=next.microphone_active;if(next.microphone_active&&ptt.current?.id===id)updateTiming(id,{start_ms:Math.max(0,performance.now()-ptt.current.pressed)});if(mounted.current){session.current=next.session_id;setView(next);setError('');}}
      catch(error) {held.current=false;if(mounted.current)setError(voiceErrorMessage(error));}
    })().finally(()=>{starting.current=null;if(mounted.current)setOpening(false);});
  }
  async function release(cancel=false) {
    if(!held.current)return;
    held.current=false;
    finishing.current=true;setReleasing(true);
    const id=ownedSession.current;
    const released=performance.now();if(id)updateTiming(id,{release:released,cancelled:cancel});
    try {
      await starting.current;
      if(!recordingStarted.current||!id)return;
      recordingStarted.current=false;
      const sent=performance.now();updateTiming(id,{release_wait_ms:Math.max(0,sent-released)});
      const result=await command(cancel?'cancel':'stop',id);
      if(result&&!result.microphone_active){const now=performance.now();updateTiming(id,{stop_ms:Math.max(0,now-sent),release_total_ms:Math.max(0,now-released)});}
    } finally {finishing.current=false;if(mounted.current)setReleasing(false);}
  }
  async function configureOutput(select=false,deviceId:number|null=null){
    try {const next=await voiceOutput(select,deviceId);if(mounted.current){setOutput(next);setOutputError('');}}
    catch(e){if(mounted.current)setOutputError(voiceErrorMessage(e));}
  }
  async function testSpeech(){
    if(!connected||finishing.current||starting.current||held.current)return;
    const id=crypto.randomUUID();ownedSession.current=id;revision.current++;
    finishing.current=true;setReleasing(true);
    try {const next=await voiceCommand('test',id);if(mounted.current){setView(next);session.current=next.session_id;setError('');}}
    catch(e){if(mounted.current)setError(voiceErrorMessage(e));}
    finally{finishing.current=false;if(mounted.current)setReleasing(false);}
  }
  async function configureInput(select=false,deviceId:number|null=null){
    try{const next=await voiceInput(select,deviceId);if(mounted.current){setInput(next);setInputError('');}}
    catch(e){if(mounted.current)setInputError(voiceErrorMessage(e));}
  }
  async function confirm(){
    const id=session.current;
    if(!connected||!id||finishing.current||view?.state!=='reviewing'||view.error_code==='VOICE_RECYCLE_FAILED'||view.metrics.worker_active===1||!draft.trim()||Array.from(draft).length>1024)return;
    const submitted=draft;
    if(ptt.current?.id===id){const now=performance.now();updateTiming(id,{confirmed:now,review_ms:ptt.current.review_seen===undefined?undefined:Math.max(0,now-ptt.current.review_seen)});}
    finishing.current=true;setReleasing(true);revision.current++;
    try{const next=await voiceConfirm(id,submitted);if(mounted.current){setView(next);setSentText(submitted);setError('');}}
    catch(e){if(mounted.current)setError(voiceErrorMessage(e));}
    finally{finishing.current=false;if(mounted.current)setReleasing(false);}
  }
  const busy=!!view&&(['transcribing','processing','speaking'].includes(view.state)||view.error_code==='VOICE_RECYCLE_FAILED'||view.metrics.worker_active===1||view.metrics.other_owner===1);
  const statusLabel=opening?'Mikrofon açılıyor — dinleniyor göstergesini bekleyin':view?.state==='processing'&&view.metrics.pcm_bytes>0
    ?'Ses aygıtı başlatılıyor…'
    :view?.state==='processing'&&view.metrics.tts_requested===1
    ?'Türkçe ses hazırlanıyor; ilk yükleme biraz sürebilir.'
    :view?.metrics.cleanup_active===1?'Ses modeli temizleniyor — metniniz korunuyor'
    :view?.metrics.worker_active===1&&['idle','error','cancelled'].includes(view.state)?'Ses işlemi kapanıyor…'
    :view?voiceLabels[view.state]:'Ses bağlantısı bekleniyor';
  return <section aria-label="Yerel sesli konuşma" className={`voice-panel${compact?' compact-voice':''}`} onKeyDownCapture={e=>{
    if(compact&&e.key==='Escape'&&view&&['listening','transcribing','reviewing','processing','speaking'].includes(view.state)){
      e.preventDefault();e.stopPropagation();void command(view.state==='speaking'||view.metrics.tts_requested===1?'interrupt':'cancel');
    }
  }}>
    <h2>{compact?'Ses':'Sesli konuşma'}</h2>
    <p>Dinleniyor göstergesini bekleyip Türkçe konuşun; bırakınca algılanan metni kontrol ederek yanıtı başlatın. En fazla 15 saniye. Ham ses yerelde işlenir ve kaydedilmez. Genel sohbet metni, bulut açıksa mevcut bütçeyle gönderilebilir.</p>
    <p aria-live="polite" aria-atomic="true">{statusLabel}</p>
    {view?.microphone_active&&view.metrics.wake_capture===1&&<>
      <p>Uyandırma sonrası komut kaydı en fazla 6 saniye sürer; ardından metni kontrol edin.</p>
      <button onClick={()=>void command('stop')} disabled={!connected||releasing}>Komut kaydını bitir</button>
    </>}
    <button disabled={!connected||!active||busy||releasing||(view?.microphone_active&&view.metrics.wake_capture===1)} aria-label="Basılı tutarak konuş" aria-pressed={view?.microphone_active??false}
      style={{touchAction:'none'}}
      onPointerDown={e=>{if(e.button!==0)return;e.currentTarget.setPointerCapture?.(e.pointerId);press();}}
      onPointerUp={()=>void release()} onPointerCancel={()=>void release(true)}
      onLostPointerCapture={()=>void release(true)}
      onKeyDown={e=>{if((e.key===' '||e.key==='Enter')&&!e.repeat&&!e.ctrlKey&&!e.altKey&&!e.metaKey&&!e.shiftKey){e.preventDefault();press();}}}
      onKeyUp={e=>{if(e.key===' '||e.key==='Enter'){e.preventDefault();void release();}}}
      onBlur={()=>void release(true)}>Basılı tutarak konuş</button>
    <button disabled={!connected||!view||!(view.state==='speaking'||(view.state==='processing'&&view.metrics.tts_requested===1))} onClick={()=>void command('interrupt')}>Sesi kes</button>
    <button disabled={!connected||!view||(!['listening','transcribing','reviewing','processing','speaking'].includes(view.state)&&view.metrics.worker_active!==1)} onClick={()=>void command('cancel')}>Ses etkileşimini iptal et</button>
    <PortalSlot target={settingsTarget}><div className="panel voice-devices" hidden={compact}>
    {settingsTarget&&<h2>Ses aygıtları ve playback</h2>}
    <label>Mikrofon <select aria-label="Mikrofon" value={input?.selected_id??'default'} disabled={!connected||busy||releasing||opening||view?.microphone_active}
      onChange={e=>void configureInput(true,e.target.value==='default'?null:Number(e.target.value))}>
      <option value="default">Windows varsayılanı</option>{input?.devices.map(d=><option key={d.id} value={d.id}>{d.name} · {d.host_api}</option>)}
    </select></label>
    <button disabled={!connected} onClick={()=>void configureInput()}>Mikrofonları yenile</button>
    <p>Etkin mikrofon: {input?.devices.find(d=>d.id===input.effective_id)?.name??'Doğrulanmadı'}</p>
    {(inputError||input?.error_code)&&<p role="alert">{inputError||voiceErrorMessage({error_code:input?.error_code})}</p>}
    <label>Ses çıkış aygıtı <select aria-label="Ses çıkış aygıtı" value={output?.selected_id??'default'} disabled={!connected||busy||releasing||view?.microphone_active}
      onChange={e=>void configureOutput(true,e.target.value==='default'?null:Number(e.target.value))}>
      <option value="default">Windows varsayılanı</option>
      {output?.devices.map(d=><option key={d.id} value={d.id}>{d.name} · {d.host_api}</option>)}
    </select></label>
    <button disabled={!connected} onClick={()=>void configureOutput()}>Ses aygıtlarını yenile</button>
    <p>Etkin çıkış: {output?.devices.find(d=>d.id===output.effective_id)?.name??'Kullanılabilir aygıt doğrulanmadı'}</p>
    {(outputError||output?.error_code)&&<p role="alert">{outputError||voiceErrorMessage({error_code:output?.error_code})}</p>}
    <button disabled={!connected||busy||releasing||view?.microphone_active} onClick={()=>void testSpeech()}>Türkçe test sesini çal</button>
    <label>Ses düzeyi <input aria-label="Ses düzeyi" type="range" min="0" max="1" step="0.1" value={view?.volume??0.7} disabled={!connected}
      onChange={e=>{const volume=Number(e.target.value);revision.current++;void voiceVolume(volume).then(v=>{if(mounted.current)setView(v);}).catch(()=>{if(mounted.current)setError('Ses düzeyi ayarlanamadı.');});}} /></label>
    <p>Ses düzeyi: %{Math.round((view?.volume??.7)*100)}{view?.volume===0?' — ses kapalı':''}</p>
    </div></PortalSlot>
    {(error||view?.message)&&<p role="alert">{error||view?.message}</p>}
    {view?.transcript&&<p><strong>Algılanan:</strong> {view.transcript}</p>}
    {view?.state==='reviewing'&&<form onSubmit={e=>{e.preventDefault();void confirm();}} onKeyDown={e=>{if(e.key==='Enter'&&e.ctrlKey&&!e.nativeEvent.isComposing){e.preventDefault();void confirm();}}}>
      <label>Metni düzelt <textarea aria-label="Metni düzelt" aria-describedby="voice-review-help" value={draft} maxLength={4096} disabled={!connected||releasing||view.metrics.worker_active===1&&view.metrics.cleanup_active!==1} onChange={e=>{editedSession.current=view.session_id;setDraft(e.target.value);}}/></label>
      <p id="voice-review-help">Sayıları, uygulama adını ve olumsuz ifadeleri kontrol edin. NOVA bunları tahminle değiştirmez. Bu düğme metin yanıtını başlatır; Windows işlemi için ayrıca mevcut ekran onayı gerekir.</p>
      {view.metrics.uncertain===1&&<p>Tanıma güveni sınırlı; metni dikkatle kontrol edin. Bu gösterge kalibre edilmiş bir doğruluk yüzdesi değildir.</p>}
      <button disabled={!connected||releasing||view.error_code==='VOICE_RECYCLE_FAILED'||view.metrics.worker_active===1||!draft.trim()||Array.from(draft).length>1024}>Metni kullan ve yanıtla</button>
      <p>Yeniden denemek için Basılı tutarak konuş düğmesini kullanabilirsiniz.</p>
    </form>}
    {sentText&&sentText!==view?.transcript&&<p><strong>Gönderilen düzeltme:</strong> {sentText}</p>}
    {view?.reply&&<p><strong>NOVA:</strong> {view.reply}</p>}
    {view?.state==='idle'&&view.routing?.kind==='plan_proposal'&&<PlanOffer connected={connected} text={sentText||view.transcript} route={view.routing}/>}
    {!compact&&view?.state==='idle'&&view.routing?.kind==='filesystem_request'&&<FilesystemTask connected={connected} goal={sentText||view.transcript}/>}
    {!compact&&view?.state==='idle'&&view.routing?.kind==='mcp_request'&&<AssistantMcp connected={connected} route={view.routing}/>}
    {!compact&&view?.state==='idle'&&view.routing?.kind==='clarification'&&view.routing.reason==='multiple_intents'&&<PlanOffer connected={connected} text={sentText||view.transcript}/>}
    {view?.state==='idle'&&view.routing?.kind==='tool_request'&&view.session_id&&onProposal&&<button disabled={!connected} onClick={()=>{
      if(view.routing?.kind==='tool_request'&&view.session_id)onProposal({id:view.session_id,text:sentText||view.transcript,route:view.routing});
    }}>Windows görevine hazırla</button>}
    <PortalSlot target={diagnosticsTarget}><details><summary>PTT kabul tanılama</summary>
      <p>Yapılandırılan STT: {view?.metrics.cfg_model===2?'small':view?.metrics.cfg_model===1?'base':view?.metrics.cfg_model===0?'tiny':'bilgi bekleniyor'}; VAD: {view?.metrics.cfg_vad===1?`${view.metrics.cfg_pad_ms} ms pad`:view?.metrics.cfg_vad===0?'kapalı':'bilgi bekleniyor'}.</p>
      {pttTiming&&pttTiming.id===view?.session_id&&<>
        <p>Basış → dinleniyor yanıtı: {pttTiming.start_ms?.toFixed(1)??'—'} ms.</p>
        <p>Bırakış → {pttTiming.cancelled?'iptal':'stop'} gönderimi: {pttTiming.release_wait_ms?.toFixed(1)??'—'} ms; gönderim → kapalı durum yanıtı: {pttTiming.stop_ms?.toFixed(1)??'—'} ms.</p>
        <p>Bırakış → kapalı durum yanıtı toplamı: {pttTiming.release_total_ms?.toFixed(1)??'—'} ms.</p>
        <p>Bırakış → playback görüldü: {pttTiming.playback_seen_ms?.toFixed(1)??'—'} ms; inceleme → açık gönderim: {pttTiming.review_ms?.toFixed(1)??'—'} ms. Duyulan ses ölçümü değildir.</p>
      </>}
      <p>Backend stream açılışı/ilk frame: {view?.metrics.ready_seconds!==undefined?(view.metrics.ready_seconds*1000).toFixed(1):'—'} ms; tail: {view?.metrics.capture_tail_seconds!==undefined?(view.metrics.capture_tail_seconds*1000).toFixed(1):'—'} ms; stop: {view?.metrics.capture_stop_seconds!==undefined?(view.metrics.capture_stop_seconds*1000).toFixed(1):'—'} ms.</p>
      <p>UI süreleri aynı performance.now saatinde IPC yanıtına kadardır; fiziksel mikrofon, ekran boyaması veya hece sınırı ölçümü değildir. Yalnız RAM'de tutulur; yeni PTT oturumunda yenilenir.</p>
      <p>STT: {view?.metrics.stt_seconds?.toFixed(4)??'—'} sn; Piper TTS: {view?.metrics.tts_seconds?.toFixed(4)??'—'} sn; işleme: {view?.metrics.processing_seconds?.toFixed(4)??'—'} sn; playback çağrısı toplamı: {view?.metrics.playback_seconds?.toFixed(4)??'—'} sn.</p>
      <p>PCM süresi: {view&&(view.metrics.pcm_rate??0)>0?(view.metrics.pcm_bytes/(2*view.metrics.pcm_rate)).toFixed(4):'—'} sn. Süreler mevcut backend ölçümleridir; review beklemesini atlayan otomatik yanıt yoktur.</p>
      <details><summary>Kaynak ölçümü için UI zaman çizelgesi</summary>
        <p>Son 40 geçiş; UTC milisaniye ve gözlenen aşama. Polling yaklaşık 250 ms + IPC gecikebilir; kısa aşamalar kaçabilir. RAM'de, transcript/ses içermez. İşletim sistemi saatini test sırasında değiştirmeyin.</p>
        <table><thead><tr><th>UTC ms</th><th>Aşama</th></tr></thead><tbody>{phaseEvents.map((event,index)=><tr key={index}><td>{event.utc_ms}</td><td>{event.phase}</td></tr>)}</tbody></table>
      </details>
    </details></PortalSlot>
    {!!view?.metrics.tts_requested&&<details><summary>Ses tanılama</summary>
      <p>TTS isteği: oluşturuldu. PCM: {view.metrics.pcm_bytes??0} byte, {view.metrics.pcm_rate??0} Hz, {view.metrics.pcm_channels??0} kanal, {view.metrics.pcm_sample_bits??0} bit.</p>
      <p>Playback başladı: {view.metrics.playback_started===1?'Evet':'Henüz doğrulanmadı'}. Tamamlandı: {view.metrics.playback_finished===1?'Evet':'Henüz doğrulanmadı'}.</p>
      <p>Oynatılan frame: {view.metrics.playback_frames??0}; çıkış kimliği: {view.metrics.output_device_id??'henüz yok'}. Bu bilgiler sesin kullanıcı tarafından duyulduğunu kanıtlamaz.</p>
    </details>}
    <p>Sesi kesmek çalışan görevleri iptal etmez. Windows işlemleri için ayrı ekran onayı gerekir.</p>
    {!!view?.metrics.source_rate&&<details><summary>Mikrofon tanılama</summary>
      <p>Kaynak: {view.metrics.source_rate} Hz / {view.metrics.source_channels} kanal; STT: 16000 Hz mono. RMS: {view.metrics.rms?.toFixed(4)}, peak: {view.metrics.peak?.toFixed(3)}, clipping: %{((view.metrics.clipping_fraction??0)*100).toFixed(2)}.</p>
      <p>Kayıt: {view.metrics.audio_seconds?.toFixed(2)} sn. Baş/son kenar RMS: {view.metrics.start_edge_rms?.toFixed(3)} / {view.metrics.end_edge_rms?.toFixed(3)}. Yüksek kenar enerjisi kesilme olasılığına işaret edebilir; kesin kanıt değildir.</p>
    </details>}
  </section>;
}
import {AssistantMcp} from './AssistantMcp';
