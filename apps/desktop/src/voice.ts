import { invoke } from '@tauri-apps/api/core';
import {decodeRouting,type RoutingDecision} from './routing';

const voiceErrors:Record<string,string> = {
  VOICE_RECYCLE_FAILED:'Ses modeli temizliği doğrulanamadı. Metniniz korundu; CAN’ı yeniden başlatın.',
  MIC_PERMISSION:'Mikrofon erişimi kapalı. Windows mikrofon izinlerini kontrol edin.',
  MIC_UNAVAILABLE:'Mikrofon bulunamadı veya başka bir uygulama tarafından kullanılıyor.',
  MIC_DEVICE_CHANGED:'Seçilen mikrofon değişmiş. Yeniden seçin.',
  AUDIO_FORMAT:'Mikrofon ses biçimi doğrulanamadı.',
  TEXT_EMPTY:'Düzeltilmiş metin boş olamaz.',TEXT_TOO_LONG:'Metin en fazla 1.024 karakter olabilir.',TEXT_INVALID:'Metin doğrulanamadı.',
  VOICE_BUSY:'Ses işlemi sürüyor. Bitmesini bekleyip yeniden deneyin.',
  VOICE_WORKER_BUSY:'Önceki ses işlemi kapanıyor. Kısa süre bekleyip yeniden deneyin.',
  VOICE_SESSION_STALE:'Bu kontrol eski bir ses oturumuna ait. Güncel durumu bekleyip yeniden deneyin.',
  VOICE_SESSION_USED:'Bu kayıt oturumu daha önce kullanıldı. Düğmeyi bırakıp yeniden basın.',
  VOICE_CLOSED:'Ses servisi kapanmış. NOVA’yı yeniden başlatın.',
  VOICE_DEPENDENCY:'Yerel ses bağımlılıkları eksik. Geliştirme kurulumunu kontrol edin.',
  OUTPUT_UNAVAILABLE:'Ses çıkış aygıtı kullanılamıyor. Aygıt seçimini kontrol edin.',
  OUTPUT_DEVICE_CHANGED:'Seçilen ses aygıtı değişmiş veya kaldırılmış. Listeyi yenileyip yeniden seçin.',
  TTS_INVALID_AUDIO:'Üretilen ses boş veya PCM biçimi geçersiz.',
  PLAYBACK_TIMEOUT:'Ses çalma zaman aşımına uğradı. Çıkış aygıtını kontrol edin.',
  BACKEND_UNAVAILABLE:"Backend'e bağlanılamadı. Yeniden bağlantı kurun.",
  HOST_UNAVAILABLE:'Masaüstü bağlantısı kullanılamıyor.',
  IPC_CONTRACT_ERROR:'Ses yanıtı doğrulanamadı. Uygulamayı yeniden başlatın.',
  TASK_REQUEST_FAILED:'Ses isteği backend’e iletilemedi. Bağlantıyı kontrol edin.',
  SESSION_UNAUTHORIZED:'Yerel backend oturumu doğrulanamadı. Uygulamayı yeniden başlatın.',
  INVALID_REQUEST:'Ses isteğinin biçimi backend tarafından kabul edilmedi.',
  IPC_COMMAND_UNAVAILABLE:'Masaüstü ses komutu kullanılamıyor. Güncel Tauri uygulamasını yeniden başlatın.',
  VOICE_TRANSPORT_ERROR:'Ses bağlantısı doğrulanamadı. Mikrofon en geç 15 saniyede kapanır.',
};
export class VoiceRequestError extends Error {
  constructor(public readonly code:string){super(voiceErrors[code]??voiceErrors.VOICE_TRANSPORT_ERROR);}
}
export function voiceErrorMessage(error:unknown):string {
  if(error instanceof VoiceRequestError)return `${error.message} (${error.code})`;
  if(error && typeof error==='object' && 'error_code' in error && typeof error.error_code==='string' && Object.hasOwn(voiceErrors,error.error_code))
    return `${voiceErrors[error.error_code]} (${error.error_code})`;
  return voiceErrors.VOICE_TRANSPORT_ERROR;
}
async function voiceInvoke(command:string,args?:Record<string,unknown>){
  try{return await invoke<unknown>(command,args);}
  catch(error){
    if(error && typeof error==='object' && 'error_code' in error && typeof error.error_code==='string' && Object.hasOwn(voiceErrors,error.error_code))
      throw new VoiceRequestError(error.error_code);
    // Sadece bilinen Tauri komut hatasını sabit metne çevir; ham exception gösterme.
    if(typeof error==='string' && /(?:voice_command|voice_status|voice_volume|voice_output|voice_input|voice_confirm)/.test(error) && /not found|not allowed|invalid args/i.test(error))
      throw new VoiceRequestError('IPC_COMMAND_UNAVAILABLE');
    throw new VoiceRequestError('VOICE_TRANSPORT_ERROR');
  }
}

export const voiceLabels = {idle:'Ses hazır', listening:'Mikrofon açık — dinleniyor', transcribing:'Konuşma metne çevriliyor',reviewing:'Algılanan metni kontrol edin',
  processing:'NOVA düşünüyor', speaking:'NOVA konuşuyor', error:'Ses hatası', cancelled:'Ses etkileşimi iptal edildi'};
export interface VoiceView {
  session_id:string|null;state:keyof typeof voiceLabels;microphone_active:boolean;transcript:string;reply:string;
  error_code:string|null;message:string|null;volume:number;max_seconds:number;metrics:Record<string,number>;
  routing:RoutingDecision|null;
}
export function decodeVoice(value:unknown):VoiceView {
  const v=value as VoiceView;
  if(!v || typeof v!=='object' || Object.keys(v).sort().join()!==['session_id','state','microphone_active','transcript','reply','error_code','message','volume','max_seconds','metrics','routing'].sort().join() ||
    !Object.hasOwn(voiceLabels,v.state) || v.microphone_active!==(v.state==='listening') ||
    (v.session_id!==null && (typeof v.session_id!=='string'||! /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(v.session_id))) ||
    typeof v.transcript!=='string'||Array.from(v.transcript).length>1024||typeof v.reply!=='string'||Array.from(v.reply).length>4096||
    typeof v.volume!=='number'||!Number.isFinite(v.volume)||v.volume<0||v.volume>1||v.max_seconds!==15||
    (v.error_code!==null&&(typeof v.error_code!=='string'||!/^[A-Z_]{1,64}$/.test(v.error_code)))||
    (v.message!==null&&(typeof v.message!=='string'||v.message.length>512))||
    !v.metrics||typeof v.metrics!=='object'||Array.isArray(v.metrics)||Object.keys(v.metrics).length>40||
    (v.state==='speaking'&&v.metrics.playback_started!==1)||
    Object.entries(v.metrics).some(([k,n])=>k.length>32||typeof n!=='number'||!Number.isFinite(n)||n<0))
      throw new VoiceRequestError('IPC_CONTRACT_ERROR');
  if(v.routing!==null){try{decodeRouting(v.routing);}catch{throw new VoiceRequestError('IPC_CONTRACT_ERROR');}}
  return v;
}
export async function voiceStatus(){return decodeVoice(await voiceInvoke('voice_status'));}
export async function voiceCommand(operation:'start'|'stop'|'cancel'|'interrupt'|'test',sessionId:string){
  return decodeVoice(await voiceInvoke('voice_command',{operation,sessionId}));
}
export async function voiceVolume(volume:number){return decodeVoice(await voiceInvoke('voice_volume',{volume}));}

export interface VoiceOutput {selected_id:number|null;effective_id:number|null;devices:{id:number;name:string;host_api:string}[];error_code:string|null}
export function decodeOutput(value:unknown):VoiceOutput {
  const v=value as VoiceOutput;
  const id=(n:unknown)=>typeof n==='number'&&Number.isInteger(n)&&n>=0&&n<=1024;
  if(!v||typeof v!=='object'||Object.keys(v).sort().join()!==['selected_id','effective_id','devices','error_code'].sort().join()||
    (v.selected_id!==null&&!id(v.selected_id))||(v.effective_id!==null&&!id(v.effective_id))||
    !Array.isArray(v.devices)||v.devices.length>32||v.devices.some(d=>!d||typeof d!=='object'||Object.keys(d).sort().join()!=='host_api,id,name'||!id(d.id)||typeof d.name!=='string'||Array.from(d.name).length>128||typeof d.host_api!=='string'||Array.from(d.host_api).length>64)||
    new Set(v.devices.map(d=>d.id)).size!==v.devices.length||
    (v.effective_id!==null&&!v.devices.some(d=>d.id===v.effective_id))||
    (v.error_code!==null&&!['OUTPUT_UNAVAILABLE','OUTPUT_DEVICE_CHANGED','MIC_UNAVAILABLE','MIC_DEVICE_CHANGED'].includes(v.error_code)))throw new VoiceRequestError('IPC_CONTRACT_ERROR');
  return v;
}
export async function voiceOutput(select=false,deviceId:number|null=null){
  return decodeOutput(await voiceInvoke('voice_output',{select,deviceId}));
}
export async function voiceInput(select=false,deviceId:number|null=null){return decodeOutput(await voiceInvoke('voice_input',{select,deviceId}));}
export async function voiceConfirm(sessionId:string,text:string){return decodeVoice(await voiceInvoke('voice_confirm',{sessionId,text}));}
