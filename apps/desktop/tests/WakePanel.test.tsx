import {fireEvent,render,screen,waitFor,cleanup} from '@testing-library/react';
import {afterEach,beforeEach,describe,it,expect,vi} from 'vitest';
import {WakePanel} from '../src/WakePanel';
const mock=vi.hoisted(()=>({invoke:vi.fn()}));
vi.mock('@tauri-apps/api/core',()=>({invoke:mock.invoke}));
const off={enabled:false,state:'DISABLED',phrase:'Hey Jarvis',error_code:null,event_id:null,cleanup:null,metrics:{}};
beforeEach(()=>{mock.invoke.mockReset();mock.invoke.mockResolvedValue(off);});
afterEach(cleanup);
describe('Wake opt-in',()=>{
 it('ACK ve forced sonucu başarısızlığı gizlemez; tanılama okuması dinlemeyi açmaz',async()=>{
  mock.invoke.mockResolvedValue({...off,state:'ERROR',error_code:'WAKE_WORKER_CLEANUP',cleanup:{exit_code:1,successful:false,forced:true,shutdown_ack:false}});
  render(<WakePanel connected/>);
  await screen.findByText(/Shutdown ACK: alınmadı; zorla sonlandırma: evet/);
  expect(screen.getByText(/temiz kapanış: BAŞARISIZ/)).toBeTruthy();
  fireEvent.click(screen.getByText('Kalibrasyonu yenile'));
  await waitFor(()=>expect(mock.invoke).toHaveBeenCalledWith('wake_status',{refresh:true}));
  expect(mock.invoke.mock.calls.every(c=>c[0]==='wake_status')).toBe(true);
 });
 it('wake OFF iken başlık görünür ve yalnız açık tıklama tanılamayı yeniler',async()=>{
  render(<WakePanel connected/>);
  expect(screen.getByText('Bellek kalibrasyonu — salt okunur')).toBeTruthy();
  await screen.findByText(/Kalibrasyon verisi henüz alınmadı/);
  expect(mock.invoke.mock.calls.every(c=>c.length===1&&c[0]==='wake_status')).toBe(true);
  mock.invoke.mockImplementation(async(command,args)=>args?.refresh?{...off,calibration:{version:1,dropped:0,failures:0,events:[]}}:off);
  fireEvent.click(screen.getByText('Kalibrasyonu yenile'));
  await screen.findByRole('textbox',{name:'Kalibrasyon JSON'});
  expect(mock.invoke).toHaveBeenCalledWith('wake_status',{refresh:true});
  expect(mock.invoke.mock.calls.every(c=>c[0]==='wake_status')).toBe(true);
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
 });
 it('kalibrasyon okuma hatası görünür; otomatik retry veya enable yok',async()=>{
  render(<WakePanel connected/>);await screen.findByText(/Kapalı · Hey Jarvis/);
  mock.invoke.mockRejectedValue(new Error('synthetic'));
  fireEvent.click(screen.getByText('Kalibrasyonu yenile'));
  await screen.findByText(/Kalibrasyon verisi alınamadı/);
  expect(mock.invoke.mock.calls.filter(c=>c[1]?.refresh)).toHaveLength(1);
  expect(mock.invoke.mock.calls.every(c=>c[0]==='wake_status')).toBe(true);
 });
 it('kalibrasyon JSON salt okunur; açılması yalnız status okur',async()=>{
  mock.invoke.mockResolvedValue({...off,calibration:{version:1,dropped:2,failures:0,events:[]}});
  render(<WakePanel connected/>);
  const field=await screen.findByRole('textbox',{name:'Kalibrasyon JSON'}) as HTMLTextAreaElement;
  expect(field.readOnly).toBe(true);expect(field.value).toContain('"dropped": 2');
  expect(field.value).not.toContain('transcript');
  expect(mock.invoke.mock.calls.every(c=>c[0]==='wake_status')).toBe(true);
 });
 it('mount ve status sorgusu mikrofonu açmaz',async()=>{
  render(<WakePanel connected/>);await screen.findByText(/Kapalı · Hey Jarvis/);
  expect(mock.invoke.mock.calls.every(c=>c[0]==='wake_status')).toBe(true);
  expect((screen.getByText('Dinlemeyi başlat') as HTMLButtonElement).disabled).toBe(true);
 });
 it('gösterge ve session-only consent sonrası açık kullanıcı eylemi gerekir',async()=>{
  render(<WakePanel connected/>);await screen.findByText(/Kapalı · Hey Jarvis/);
  fireEvent.click(screen.getByRole('checkbox'));
  expect(mock.invoke.mock.calls.some(c=>c[0]==='wake_configure')).toBe(false);
  fireEvent.click(screen.getByText('Dinlemeyi başlat'));
  await waitFor(()=>expect(mock.invoke).toHaveBeenCalledWith('wake_configure',{enabled:true}));
 });
 it('listening ve stop görünür, disable açık eylemdir',async()=>{
  mock.invoke.mockResolvedValue({...off,enabled:true,state:'LISTENING_FOR_WAKE_WORD'});
  render(<WakePanel connected/>);await screen.findByText(/Mikrofon açık/);
  fireEvent.click(screen.getByText('Dinlemeyi durdur'));
  await waitFor(()=>expect(mock.invoke).toHaveBeenCalledWith('wake_configure',{enabled:false}));
 });
 it('launcher dar readonly status; enable/disable izni yok',async()=>{
  render(<WakePanel connected compact/>);await screen.findByText(/Kapalı · Hey Jarvis/);
  expect(screen.queryByRole('checkbox')).toBeNull();expect(screen.queryByText('Dinlemeyi başlat')).toBeNull();
 });
 it('nonzero cleanup ve hata gizlenmez',async()=>{
  mock.invoke.mockResolvedValue({...off,state:'ERROR',error_code:'WAKE_WORKER_CLEANUP',cleanup:{exit_code:3221225477,successful:false}});
  render(<WakePanel connected/>);await screen.findByText(/BAŞARISIZ/);
  expect(screen.getByRole('alert').textContent).toContain('WAKE_WORKER_CLEANUP');
 });
 it('bellek tanılaması global RAM olarak görünür; metin salt okunur ve retry otomatik değil',async()=>{
  mock.invoke.mockResolvedValue({...off,state:'ERROR',error_code:'WAKE_MEMORY_PRESSURE',memory_pressure:{utc_ms:1,available_mib:180,threshold_mib:192,trigger:'enabled_tick',voice_state:'processing',microphone_owner_before:'none',microphone_owner_after:'none',automatic_retry:false,resources_before:{whisper:'loaded',piper:'loaded',tree_rss_mib:1200,scope:'desktop_tree'}}});
  render(<WakePanel connected/>);
  await screen.findByText(/Windows kullanılabilir RAM: 180.0 MiB/);
  const field=screen.getByRole('textbox',{name:'Bellek tanılama JSON'}) as HTMLTextAreaElement;
  expect(field.readOnly).toBe(true);expect(field.value).toContain('"automatic_retry": false');
  expect(field.value).not.toContain('transcript');
  expect(mock.invoke.mock.calls.every(c=>c[0]==='wake_status')).toBe(true);
 });
 it('odak reddi deneme ve güvenli recovery gösterir; yakalama otomatik denenmez',async()=>{
  mock.invoke.mockResolvedValue({...off,state:'ERROR',error_code:'WAKE_FOCUS_PROTECTED',focus_diagnostic:{attempt:2,stage:'pre_open',reason:'review_pending',event_valid:true,capture_requested:false,capture_accepted:null,windows:[]}});
  render(<WakePanel connected/>);await screen.findByText(/Deneme 2: pre_open/);
  expect(screen.getByText(/Bekleyen transkripsiyonu/)).toBeTruthy();
  const field=screen.getByRole('textbox',{name:'Odak tanılama JSON'}) as HTMLTextAreaElement;
  expect(field.readOnly).toBe(true);expect(field.value).not.toContain('event_id');
  expect(mock.invoke.mock.calls.every(c=>c[0]==='wake_status')).toBe(true);
 });
});
