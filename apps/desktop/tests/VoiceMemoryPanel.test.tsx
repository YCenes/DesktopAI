import {afterEach,beforeEach,describe,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,cleanup,waitFor} from '@testing-library/react';
import {VoiceMemoryPanel} from '../src/VoiceMemoryPanel';
const mock=vi.hoisted(()=>({invoke:vi.fn()}));
vi.mock('@tauri-apps/api/core',()=>({invoke:mock.invoke}));
const normal={mode:'normal',busy:false,cleanup_active:false,error_code:null,last_cleanup:null};
beforeEach(()=>{mock.invoke.mockReset();mock.invoke.mockResolvedValue(normal);});
afterEach(cleanup);
describe('Oturumluk ses bellek modu',()=>{
 it('startup Normal, yalnız readonly status ve hiçbir wake/voice/tool/cloud activation yok',async()=>{
  render(<VoiceMemoryPanel connected/>);await screen.findByText('Etkin mod: Normal');
  expect(mock.invoke.mock.calls.every(c=>c[0]==='voice_memory'&&c.length===1)).toBe(true);
  expect(screen.queryByRole('checkbox')).toBeNull();
 });
 it('deneysel mod için ayrı checkbox ve açık uygula gerekir',async()=>{
  render(<VoiceMemoryPanel connected/>);await waitFor(()=>expect(mock.invoke).toHaveBeenCalled());
  fireEvent.change(screen.getByRole('combobox'),{target:{value:'experimental_low_memory'}});
  const apply=screen.getByText('Ses bellek modunu uygula') as HTMLButtonElement;
  expect(apply.disabled).toBe(true);
  fireEvent.click(screen.getByRole('checkbox'));expect(apply.disabled).toBe(false);
  mock.invoke.mockResolvedValue({...normal,mode:'experimental_low_memory'});
  fireEvent.click(apply);
  await waitFor(()=>expect(mock.invoke).toHaveBeenCalledWith('voice_memory',{mode:'experimental_low_memory'}));
  expect(mock.invoke.mock.calls.every(c=>c[0]==='voice_memory')).toBe(true);
 });
 it('cleanup busy mode değişimini kapatır, ordinary pause ile karışmaz',async()=>{
  mock.invoke.mockResolvedValue({...normal,mode:'experimental_low_memory',busy:true,cleanup_active:true});
  render(<VoiceMemoryPanel connected/>);await screen.findByText(/Ses modeli temizleniyor; dinleme bekliyor/);
  expect((screen.getByRole('combobox') as HTMLSelectElement).disabled).toBe(true);
 });
 it('kaynak hatası görünür, mod değişimi ve otomatik retry yok',async()=>{
  mock.invoke.mockResolvedValue({...normal,mode:'experimental_low_memory',error_code:'VOICE_RECYCLE_FAILED'});
  render(<VoiceMemoryPanel connected/>);await screen.findByRole('alert');
  expect((screen.getByText('Ses bellek modunu uygula') as HTMLButtonElement).disabled).toBe(true);
  expect(mock.invoke.mock.calls.every(c=>c.length===1)).toBe(true);
 });
});
