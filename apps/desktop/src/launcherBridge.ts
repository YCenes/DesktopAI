import { invoke } from '@tauri-apps/api/core';
import { decodeChat,type ChatReply } from './chat';
export interface LauncherLifecycle {created:number;destroyed:number;last_create_ms:number|null;last_destroy_ms:number|null}
export interface LauncherSnapshot {draft:string;review_id:string|null;review_draft:string;pending:string|null;reply:ChatReply|null;submitted:string;visible:boolean;error:string|null;last_open_ms:number|null;lifecycle:LauncherLifecycle}
export async function launcherSnapshot():Promise<LauncherSnapshot>{
  const raw=await invoke<LauncherSnapshot>('launcher_snapshot');
  const fields=['draft','review_id','review_draft','pending','reply','submitted','visible','error','last_open_ms','lifecycle'];
  const id=(value:unknown)=>value===null||(typeof value==='string'&&/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(value));
  if(!raw||Object.keys(raw).length!==fields.length||!fields.every(k=>Object.hasOwn(raw,k))||
    typeof raw.draft!=='string'||Array.from(raw.draft).length>1024||typeof raw.review_draft!=='string'||Array.from(raw.review_draft).length>1024||
    typeof raw.submitted!=='string'||Array.from(raw.submitted).length>1024||typeof raw.visible!=='boolean'||!id(raw.review_id)||!id(raw.pending)||
    (raw.error!==null&&(typeof raw.error!=='string'||raw.error.length>512))||
    (raw.last_open_ms!==null&&(!Number.isFinite(raw.last_open_ms)||raw.last_open_ms<0))||!raw.lifecycle||
    Object.keys(raw.lifecycle).sort().join(',')!=='created,destroyed,last_create_ms,last_destroy_ms'||
    !Number.isSafeInteger(raw.lifecycle.created)||raw.lifecycle.created<0||!Number.isSafeInteger(raw.lifecycle.destroyed)||raw.lifecycle.destroyed<0||
    [raw.lifecycle.last_create_ms,raw.lifecycle.last_destroy_ms].some(v=>v!==null&&(!Number.isFinite(v)||v<0)))throw new Error('Launcher durumu doğrulanamadı.');
  if(raw.reply)raw.reply=decodeChat(raw.reply,raw.reply.request_id);
  return raw;
}
export function launcherError(error:unknown){
  const code=error&&typeof error==='object'&&'error_code' in error?String(error.error_code):'';
  const known:Record<string,string>={CHAT_BUSY:'Önceki yanıt bekleniyor.',VOICE_BUSY:'Ses oturumu sürüyor. Önce kaydı bitirin.',FOCUS_PROTECTED:'Ana pencerenin odağı korunuyor.',ARITHMETIC_INVALID:'Aritmetik ifade geçersiz. Metni kontrol edin.',BUDGET_EXHAUSTED:'API harcama limiti doldu.',PROVIDER_DISABLED:'Bulut sağlayıcısı kapalı.'};
  return known[code]??'İşlem doğrulanamadı. Aynı isteği yeniden göndermeden durumunu kontrol edin.';
}
