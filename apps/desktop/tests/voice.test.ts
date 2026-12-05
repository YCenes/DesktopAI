import { describe, expect, it, vi } from 'vitest';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import { invoke } from '@tauri-apps/api/core';
import { decodeVoice, decodeOutput, voiceCommand, voiceErrorMessage } from '../src/voice';
export const idle={routing:null,session_id:null,state:'idle',microphone_active:false,transcript:'',reply:'',error_code:null,message:null,volume:0.7,max_seconds:15,metrics:{}};
describe('Ses IPC güven sınırı',()=>{
  it('mikrofon, boyut, ek alan ve volume tutarlılığı',()=>{
    expect(decodeVoice(idle).state).toBe('idle');
    for(const bad of [{...idle,microphone_active:true},{...idle,volume:NaN},{...idle,volume:2},
      {...idle,transcript:'a'.repeat(1025)},{...idle,pcm:'audio'},{...idle,metrics:{seconds:-1}}, {...idle,session_id:'invalid'}])
      expect(()=>decodeVoice(bad)).toThrow();
  });
});
it('speaking için playback başlangıcı zorunludur',()=>{
  expect(()=>decodeVoice({...idle,state:'speaking',metrics:{tts_seconds:1}})).toThrow();
  expect(decodeVoice({...idle,state:'speaking',metrics:{playback_started:1}}).state).toBe('speaking');
});
it('çıkış aygıtı cevabı serbest yol veya bilinmeyen etkin aygıt kabul etmez',()=>{
  const output={selected_id:null,effective_id:3,devices:[{id:3,name:'Test',host_api:'Test'}],error_code:null};
  expect(decodeOutput(output).effective_id).toBe(3);
  for(const bad of [{...output,path:'private'},{...output,effective_id:99},{...output,devices:[...output.devices,...output.devices]}])
    expect(()=>decodeOutput(bad)).toThrow();
});
it('taşıma hatasını mikrofon izni olarak göstermez ve ham ayrıntıyı sızdırmaz',async()=>{
  vi.mocked(invoke).mockRejectedValue(new Error('synthetic-private-detail'));
  try {await voiceCommand('start','00000000-0000-0000-0000-000000000001');throw new Error('Beklenen hata yok');}
  catch(error){expect(voiceErrorMessage(error)).toContain('Ses bağlantısı');expect(voiceErrorMessage(error)).not.toContain('Windows');expect(voiceErrorMessage(error)).not.toContain('private');}
});
it('bilinen backend ve Tauri komut hatalarını ayırır',async()=>{
  vi.mocked(invoke).mockRejectedValue({error_code:'MIC_PERMISSION',message:'synthetic-private-detail'});
  await expect(voiceCommand('start','id')).rejects.toThrow('Mikrofon erişimi kapalı');
  vi.mocked(invoke).mockRejectedValue('Command voice_command not found');
  await expect(voiceCommand('start','id')).rejects.toThrow('Masaüstü ses komutu');
  vi.mocked(invoke).mockRejectedValue({error_code:'VOICE_BUSY',message:'private'});
  await expect(voiceCommand('start','id')).rejects.toThrow('Ses işlemi sürüyor');
});
