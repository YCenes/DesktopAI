import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
vi.mock('../src/voice',async original=>({...await original<typeof import('../src/voice')>(),voiceStatus:vi.fn(),voiceCommand:vi.fn(),voiceVolume:vi.fn(),voiceOutput:vi.fn(),voiceInput:vi.fn(),voiceConfirm:vi.fn()}));
import { VoicePanel } from '../src/VoicePanel';
import { voiceCommand, voiceStatus, voiceOutput, voiceInput,voiceConfirm,type VoiceView } from '../src/voice';
const idle:VoiceView={routing:null,session_id:null,state:'idle',microphone_active:false,transcript:'',reply:'',error_code:null,message:null,volume:0.7,max_seconds:15,metrics:{}};
it('cleanup sırasında review düzenlenebilir fakat gönderilemez; cleanup hatası metni korur',async()=>{
  const id=crypto.randomUUID();let current:VoiceView={...idle,session_id:id,state:'reviewing',transcript:'Üç artı iki?',metrics:{worker_active:1,cleanup_active:1}};
  vi.mocked(voiceStatus).mockImplementation(async()=>current);
  render(<VoicePanel connected compact/>);
  const field=await screen.findByRole('textbox',{name:'Metni düzelt'}) as HTMLTextAreaElement;
  expect(field.disabled).toBe(false);fireEvent.change(field,{target:{value:'İki artı iki?'}});
  expect((screen.getByText('Metni kullan ve yanıtla') as HTMLButtonElement).disabled).toBe(true);
  current={...current,metrics:{worker_active:0},error_code:'VOICE_RECYCLE_FAILED',message:'Temizlik başarısız.'};
  await screen.findByText('Temizlik başarısız.');expect(field.value).toBe('İki artı iki?');
  fireEvent.submit(field.closest('form')!);expect(voiceConfirm).not.toHaveBeenCalled();
});
it('wake kaydı açıkça bitirilebilir; otomatik confirm veya yeni PTT yok',async()=>{
  const id=crypto.randomUUID();vi.mocked(voiceStatus).mockResolvedValue({...idle,session_id:id,state:'listening',microphone_active:true,metrics:{wake_capture:1}});
  vi.mocked(voiceCommand).mockResolvedValue({...idle,session_id:id,state:'transcribing'});
  render(<VoicePanel connected compact/>);
  const stop=await screen.findByRole('button',{name:'Komut kaydını bitir'});
  expect((screen.getByRole('button',{name:'Basılı tutarak konuş'}) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(stop);await waitFor(()=>expect(voiceCommand).toHaveBeenCalledWith('stop',id));
  expect(voiceConfirm).not.toHaveBeenCalled();
});
afterEach(()=>{cleanup();vi.clearAllMocks();});
it('kompakt gizli görünüm aygıt sorgusu veya ses polling başlatmaz',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue(idle);
  const {rerender}=render(<VoicePanel connected compact active={false}/>);
  expect(voiceOutput).not.toHaveBeenCalled();expect(voiceInput).not.toHaveBeenCalled();expect(voiceStatus).not.toHaveBeenCalled();
  rerender(<VoicePanel connected compact active/>);await screen.findByText('Ses hazır');
  expect(voiceCommand).not.toHaveBeenCalled();
});
it('global modifier chord PTT başlatmaz ve diğer pencerenin lease durumunda engellenir',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue(idle);render(<VoicePanel connected compact/>);await screen.findByText('Ses hazır');
  fireEvent.keyDown(screen.getByRole('button',{name:'Basılı tutarak konuş'}),{key:' ',ctrlKey:true,altKey:true});
  expect(voiceCommand).not.toHaveBeenCalled();
});
it('diğer pencerenin ses sahipliği durumunda PTT disabled kalır',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue({...idle,metrics:{other_owner:1}});
  render(<VoicePanel connected compact/>);await screen.findByText('Ses hazır');
  expect((screen.getByRole('button',{name:'Basılı tutarak konuş'}) as HTMLButtonElement).disabled).toBe(true);
  expect(voiceCommand).not.toHaveBeenCalled();
});
it('inceleme unmount ile silinmez; ham ve düzeltilmiş metin açık gönderim bekler',async()=>{
  const id=crypto.randomUUID();vi.mocked(voiceStatus).mockResolvedValue({...idle,session_id:id,state:'reviewing',transcript:'Üç artı iki?'});
  const {unmount}=render(<VoicePanel connected compact restoredReview={{id,text:'İki artı iki?'}}/>);
  const field=await screen.findByRole('textbox',{name:'Metni düzelt'});expect((field as HTMLTextAreaElement).value).toBe('İki artı iki?');
  unmount();expect(voiceConfirm).not.toHaveBeenCalled();expect(voiceCommand).not.toHaveBeenCalled();
});
it('geç handoff kullanıcının yeni inceleme düzeltmesini ezmez',async()=>{
  const id=crypto.randomUUID();vi.mocked(voiceStatus).mockResolvedValue({...idle,session_id:id,state:'reviewing',transcript:'Üç artı iki?'});
  const {rerender}=render(<VoicePanel connected/>);
  const field=await screen.findByRole('textbox',{name:'Metni düzelt'});fireEvent.change(field,{target:{value:'Benim yeni düzeltmem'}});
  rerender(<VoicePanel connected restoredReview={{id,text:'Eski penceredeki düzeltme'}}/>);
  expect((field as HTMLTextAreaElement).value).toBe('Benim yeni düzeltmem');expect(voiceConfirm).not.toHaveBeenCalled();
});
it('mevcut süreleri ve review dahil playback gözlem süresini gösterir; duyum iddia etmez',async()=>{
  let now=10;const clock=vi.spyOn(performance,'now').mockImplementation(()=>now);
  let current:VoiceView=idle;
  const idView=(id:string,extra:Partial<VoiceView>)=>(current={...idle,session_id:id,...extra});
  // Backend son voice state'i saklar; polling eski idle snapshot'a dönmemeli.
  vi.mocked(voiceStatus).mockImplementation(async()=>current);
  vi.mocked(voiceCommand).mockImplementation(async(op,id)=>op==='start'
    ?idView(id,{state:'listening',microphone_active:true})
    :idView(id,{state:'reviewing',transcript:'İki artı iki kaç?',metrics:{stt_seconds:3.5}}));
  vi.mocked(voiceConfirm).mockImplementation(async(id)=>idView(id,{state:'speaking',transcript:'İki artı iki kaç?',
    metrics:{stt_seconds:3.5,tts_seconds:.125,playback_started:1,pcm_bytes:44100,pcm_rate:22050}}));
  try{
    render(<VoicePanel connected/>);await screen.findByText('Ses hazır');
    const button=screen.getByRole('button',{name:'Basılı tutarak konuş'});
    fireEvent.keyDown(button,{key:' '});await waitFor(()=>expect(button.getAttribute('aria-pressed')).toBe('true'));
    now=200;fireEvent.keyUp(button,{key:' '});await screen.findByRole('textbox',{name:'Metni düzelt'});
    expect(voiceConfirm).not.toHaveBeenCalled();now=700;
    fireEvent.click(screen.getByRole('button',{name:'Metni kullan ve yanıtla'}));
    await screen.findByText(/Bırakış → playback görüldü: 500.0 ms; inceleme → açık gönderim: 500.0 ms/);
    expect(screen.getByText(/STT: 3.5000 sn; Piper TTS: 0.1250 sn/)).toBeTruthy();
    expect(screen.getByText(/PCM süresi: 1.0000 sn/)).toBeTruthy();
    expect(screen.getByText('Kaynak ölçümü için UI zaman çizelgesi')).toBeTruthy();
  }finally{clock.mockRestore();}
});
it('gerçek UI olayları için başlangıç/bırakış IPC sürelerini oturuma bağlar',async()=>{
  let now=10;const clock=vi.spyOn(performance,'now').mockImplementation(()=>now);
  let start!:(v:VoiceView)=>void,stop!:(v:VoiceView)=>void;
  vi.mocked(voiceStatus).mockResolvedValue(idle);
  vi.mocked(voiceCommand).mockImplementation((op)=>new Promise(resolve=>{if(op==='start')start=resolve;else stop=resolve;}));
  try{
    render(<VoicePanel connected/>);await screen.findByText('Ses hazır');
    const button=screen.getByRole('button',{name:'Basılı tutarak konuş'});
    fireEvent.keyDown(button,{key:' '});const id=vi.mocked(voiceCommand).mock.calls[0][1];now=35;
    start({...idle,session_id:id,state:'listening',microphone_active:true,metrics:{cfg_model:2,cfg_vad:1,cfg_pad_ms:300}});
    await screen.findByText('Basış → dinleniyor yanıtı: 25.0 ms.');
    now=40;fireEvent.keyUp(button,{key:' '});await waitFor(()=>expect(voiceCommand).toHaveBeenCalledTimes(2));now=75;
    stop({...idle,session_id:id,state:'transcribing',metrics:{cfg_model:2,cfg_vad:1,cfg_pad_ms:300,capture_tail_seconds:.18,capture_stop_seconds:.02}});
    await screen.findByText('Bırakış → kapalı durum yanıtı toplamı: 35.0 ms.');
    expect(screen.getByText(/Yapılandırılan STT: small; VAD: 300 ms pad/)).toBeTruthy();
  }finally{clock.mockRestore();}
});
it('yüksek güvenli metni de kullanıcı göndermeden işleme almaz',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue({...idle,session_id:crypto.randomUUID(),state:'reviewing',transcript:'Not defterini aç',metrics:{uncertain:0}});
  render(<VoicePanel connected />);
  await screen.findByRole('textbox',{name:'Metni düzelt'});
  expect(voiceConfirm).not.toHaveBeenCalled();expect(voiceCommand).not.toHaveBeenCalled();
  expect(screen.getByText(/Sayıları, uygulama adını ve olumsuz ifadeleri kontrol edin/)).toBeTruthy();
});
it('gönderim sürerken metin değiştirilemez ve ikinci gönderim yapılmaz',async()=>{
  const session_id=crypto.randomUUID();
  vi.mocked(voiceStatus).mockResolvedValue({...idle,session_id,state:'reviewing',transcript:'2 artı 2'});
  let finish!:(value:VoiceView)=>void;
  vi.mocked(voiceConfirm).mockReturnValue(new Promise(resolve=>{finish=resolve;}));
  render(<VoicePanel connected />);
  const field=await screen.findByRole('textbox',{name:'Metni düzelt'});
  fireEvent.change(field,{target:{value:'5 artı 2'}});
  fireEvent.click(screen.getByRole('button',{name:'Metni kullan ve yanıtla'}));
  await waitFor(()=>expect(voiceConfirm).toHaveBeenCalledWith(session_id,'5 artı 2'));
  expect((field as HTMLTextAreaElement).disabled).toBe(true);
  fireEvent.submit(field.closest('form')!);expect(voiceConfirm).toHaveBeenCalledTimes(1);
  finish({...idle,session_id,state:'processing',transcript:'2 artı 2'});
  await screen.findByText(/Gönderilen düzeltme:/);
});
it('bağlantı kesildikten sonra eski review formu gönderilemez',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue({...idle,session_id:crypto.randomUUID(),state:'reviewing',transcript:'Notepad aç'});
  const {rerender}=render(<VoicePanel connected />);
  const field=await screen.findByRole('textbox',{name:'Metni düzelt'});
  rerender(<VoicePanel connected={false}/>);
  fireEvent.submit(field.closest('form')!);
  expect(voiceConfirm).not.toHaveBeenCalled();
  expect((screen.getByRole('button',{name:'Metni kullan ve yanıtla'}) as HTMLButtonElement).disabled).toBe(true);
});
beforeEach(()=>{vi.mocked(voiceOutput).mockResolvedValue({selected_id:null,effective_id:3,devices:[{id:3,name:'Sentetik hoparlör',host_api:'Test'}],error_code:null});vi.mocked(voiceInput).mockResolvedValue({selected_id:null,effective_id:1,devices:[{id:1,name:'Sentetik mikrofon',host_api:'Test'}],error_code:null});});
it('ham metni korur ve düzenlenen metni yalnız açık onayda gönderir',async()=>{
  const session_id=crypto.randomUUID();
  vi.mocked(voiceStatus).mockResolvedValue({...idle,session_id,state:'reviewing',transcript:'Üç artı iki kaçtır?',metrics:{uncertain:1}});
  vi.mocked(voiceConfirm).mockResolvedValue({...idle,session_id,state:'processing',transcript:'Üç artı iki kaçtır?'});
  render(<VoicePanel connected />);
  const field=await screen.findByRole('textbox',{name:'Metni düzelt'});
  expect(voiceCommand).not.toHaveBeenCalled();expect(voiceConfirm).not.toHaveBeenCalled();
  fireEvent.change(field,{target:{value:'İki artı iki kaçtır?'}});
  fireEvent.click(screen.getByRole('button',{name:'Metni kullan ve yanıtla'}));
  await waitFor(()=>expect(voiceConfirm).toHaveBeenCalledWith(session_id,'İki artı iki kaçtır?'));
  expect(screen.getByText(/Algılanan:/).parentElement?.textContent).toContain('Üç artı iki kaçtır?');
  expect(await screen.findByText(/Gönderilen düzeltme:/)).toBeTruthy();
});
it('inceleme boşken gönderemez; iptal ve yeniden PTT kullanılabilir',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue({...idle,session_id:crypto.randomUUID(),state:'reviewing',transcript:'açma'});
  render(<VoicePanel connected />);
  const field=await screen.findByRole('textbox',{name:'Metni düzelt'});
  fireEvent.change(field,{target:{value:' '}});
  expect((screen.getByRole('button',{name:'Metni kullan ve yanıtla'}) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole('button',{name:'Basılı tutarak konuş'}) as HTMLButtonElement).disabled).toBe(false);
  expect((screen.getByRole('button',{name:'Ses etkileşimini iptal et'}) as HTMLButtonElement).disabled).toBe(false);
});
it('mikrofon seçimini yalnız sınırlı aygıt kimliğiyle gönderir',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue(idle);
  render(<VoicePanel connected />);await screen.findByText('Etkin mikrofon: Sentetik mikrofon');
  fireEvent.change(screen.getByRole('combobox',{name:'Mikrofon'}),{target:{value:'1'}});
  await waitFor(()=>expect(voiceInput).toHaveBeenCalledWith(true,1));
});
it('klavyeyle PTT basma/bırakma ve hızlı bırakma',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue(idle);
  vi.mocked(voiceCommand).mockImplementation(async(operation,id)=>({...idle,session_id:id,state:operation==='start'?'listening':'transcribing',microphone_active:operation==='start'}));
  render(<VoicePanel connected />);await screen.findByText('Ses hazır');
  const button=screen.getByRole('button',{name:'Basılı tutarak konuş'});
  fireEvent.keyDown(button,{key:' '});fireEvent.keyUp(button,{key:' '});
  await waitFor(()=>expect(voiceCommand).toHaveBeenCalledTimes(2));
  expect(vi.mocked(voiceCommand).mock.calls.map(call=>call[0])).toEqual(['start','stop']);
  expect(vi.mocked(voiceCommand).mock.calls[0][1]).toBe(vi.mocked(voiceCommand).mock.calls[1][1]);
});
it('ses kesme task iptali göndermez',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue({...idle,state:'speaking',session_id:crypto.randomUUID(),metrics:{tts_seconds:.1,playback_started:1}});
  vi.mocked(voiceCommand).mockResolvedValue(idle);
  render(<VoicePanel connected />);await screen.findByText('NOVA konuşuyor');
  fireEvent.click(screen.getByRole('button',{name:'Sesi kes'}));
  await waitFor(()=>expect(voiceCommand).toHaveBeenCalledWith('interrupt',expect.any(String)));
});
it('bağlantı kapalıyken mikrofon açılamaz',()=>{
  render(<VoicePanel connected={false} />);
  expect((screen.getByRole('button',{name:'Basılı tutarak konuş'}) as HTMLButtonElement).disabled).toBe(true);
});
it('pencere odağı kaybolunca kayıt iptal edilir',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue(idle);
  vi.mocked(voiceCommand).mockImplementation(async(op,id)=>({...idle,session_id:id,state:op==='start'?'listening':'cancelled',microphone_active:op==='start'}));
  render(<VoicePanel connected />);await screen.findByText('Ses hazır');
  fireEvent.keyDown(screen.getByRole('button',{name:'Basılı tutarak konuş'}),{key:' '});
  await screen.findByText('Mikrofon açık — dinleniyor');
  fireEvent(window,new Event('blur'));
  await waitFor(()=>expect(voiceCommand).toHaveBeenCalledWith('cancel',expect.any(String)));
});
it('başlatma başarısızken bırakma asıl hatayı ezmez',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue(idle);
  let reject!:(error:unknown)=>void;
  vi.mocked(voiceCommand).mockReturnValue(new Promise((_,fail)=>{reject=fail;}));
  render(<VoicePanel connected />);await screen.findByText('Ses hazır');
  const button=screen.getByRole('button',{name:'Basılı tutarak konuş'});
  fireEvent.keyDown(button,{key:' '});fireEvent.keyUp(button,{key:' '});
  reject({error_code:'BACKEND_UNAVAILABLE',message:'private'});
  await screen.findByText(/Backend'e bağlanılamadı/);
  expect(voiceCommand).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('alert').textContent).not.toContain('Windows');
});
it('bırakma isteği bitmeden ikinci PTT oturumu başlatmaz',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue(idle);
  let finishStop!:(value:VoiceView)=>void;
  vi.mocked(voiceCommand).mockImplementation(async(op,id)=>{
    if(op==='stop')return new Promise(resolve=>{finishStop=resolve;});
    return {...idle,session_id:id,state:'listening',microphone_active:true};
  });
  render(<VoicePanel connected />);await screen.findByText('Ses hazır');
  const button=screen.getByRole('button',{name:'Basılı tutarak konuş'});
  fireEvent.keyDown(button,{key:' '});await screen.findByText('Mikrofon açık — dinleniyor');
  fireEvent.keyUp(button,{key:' '});
  await waitFor(()=>expect(voiceCommand).toHaveBeenCalledTimes(2));
  fireEvent.keyDown(button,{key:' '});
  expect(voiceCommand).toHaveBeenCalledTimes(2);
  const id=vi.mocked(voiceCommand).mock.calls[0][1];
  expect(vi.mocked(voiceCommand).mock.calls[1]).toEqual(['stop',id]);
  finishStop({...idle,session_id:id});await screen.findByText('Ses hazır');
  fireEvent.keyDown(button,{key:' '});
  await waitFor(()=>expect(vi.mocked(voiceCommand).mock.calls.filter(c=>c[0]==='start')).toHaveLength(2));
});
it('kayıt bırakıldıktan sonra pencere odağı kaybı hazırlanmış yanıtı kesmez',async()=>{
  let current:VoiceView=idle;
  vi.mocked(voiceStatus).mockImplementation(async()=>current);
  vi.mocked(voiceCommand).mockImplementation(async(op,id)=>{
    current={...idle,session_id:id,state:op==='start'?'listening':'speaking',microphone_active:op==='start',
      reply:op==='start'?'':'Dört.',metrics:op==='start'?idle.metrics:{tts_seconds:.1,playback_started:1}};
    return current;
  });
  render(<VoicePanel connected />);await screen.findByText('Ses hazır');
  const button=screen.getByRole('button',{name:'Basılı tutarak konuş'});
  fireEvent.keyDown(button,{key:' '});await screen.findByText('Mikrofon açık — dinleniyor');
  fireEvent.keyUp(button,{key:' '});await screen.findByText('NOVA konuşuyor');
  fireEvent(window,new Event('blur'));
  expect(vi.mocked(voiceCommand).mock.calls.map(c=>c[0])).toEqual(['start','stop']);
  expect(screen.getByText('NOVA konuşuyor')).toBeTruthy();
});
it('synthesis bitmeden sesin çaldığını iddia etmez',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue({...idle,state:'processing',session_id:crypto.randomUUID(),reply:'Dört.',metrics:{tts_requested:1}});
  render(<VoicePanel connected />);
  await screen.findByText('Türkçe ses hazırlanıyor; ilk yükleme biraz sürebilir.');
  expect(screen.queryByText('NOVA konuşuyor')).toBeNull();
  expect(screen.getByRole('button',{name:'Sesi kes'})).toBeTruthy();
});
it('çıkış aygıtı seçimi ve sabit test sesi mikrofon başlatmaz',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue(idle);
  vi.mocked(voiceCommand).mockResolvedValue({...idle,session_id:crypto.randomUUID(),state:'processing',metrics:{tts_requested:1,worker_active:1}});
  render(<VoicePanel connected />);await screen.findByText('Etkin çıkış: Sentetik hoparlör');
  fireEvent.change(screen.getByRole('combobox',{name:'Ses çıkış aygıtı'}),{target:{value:'3'}});
  await waitFor(()=>expect(voiceOutput).toHaveBeenCalledWith(true,3));
  fireEvent.click(screen.getByRole('button',{name:'Türkçe test sesini çal'}));
  await waitFor(()=>expect(voiceCommand).toHaveBeenCalledWith('test',expect.any(String)));
  expect(vi.mocked(voiceCommand).mock.calls.some(c=>c[0]==='start')).toBe(false);
});
it('playback hatası görünür ve yeni PTT kullanılabilir',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue({...idle,state:'error',reply:'Dört.',message:'Ses çıkış aygıtı kullanılamıyor.',error_code:'OUTPUT_UNAVAILABLE',metrics:{worker_active:0,tts_requested:1,pcm_bytes:200,pcm_rate:22050}});
  render(<VoicePanel connected />);await screen.findByText('Ses çıkış aygıtı kullanılamıyor.');
  expect((screen.getByRole('button',{name:'Basılı tutarak konuş'}) as HTMLButtonElement).disabled).toBe(false);
  expect(screen.queryByText('NOVA konuşuyor')).toBeNull();
});
it('PCM hazır fakat aygıt başlamadıysa sentez sürüyor demez',async()=>{
  vi.mocked(voiceStatus).mockResolvedValue({...idle,state:'processing',metrics:{tts_requested:1,pcm_bytes:201216,pcm_rate:22050,worker_active:1}});
  render(<VoicePanel connected />);
  await screen.findByText('Ses aygıtı başlatılıyor…');
  expect(screen.queryByText('Türkçe ses hazırlanıyor; ilk yükleme biraz sürebilir.')).toBeNull();
  expect(screen.queryByText('NOVA konuşuyor')).toBeNull();
});
