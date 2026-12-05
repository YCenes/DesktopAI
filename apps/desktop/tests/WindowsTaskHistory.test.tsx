import { StrictMode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
vi.mock('../src/windows', () => ({ submitWindowsCommand: vi.fn(), createWindowsTask: vi.fn(), listWindowsTasks: vi.fn(), decideWindowsApproval: vi.fn(), cancelWindowsTask: vi.fn() }));
import { listWindowsTasks, submitWindowsCommand, decideWindowsApproval, cancelWindowsTask, createWindowsTask } from '../src/windows';
import { WindowsTaskHistory } from '../src/WindowsTaskHistory';
import { WindowsPanel } from '../src/WindowsPanel';
import { task } from './taskFixtures';
import { taskLabels, type TaskStatus, type TaskView } from '../src/tasks';

function real(index = 1, status: TaskStatus = 'succeeded'): TaskView {
  const t = task(status === 'awaiting_approval');
  const action = { ...t.action, task_id: `00000000-0000-0000-0000-${String(index).padStart(12, '0')}`, tool_id: 'windows.open_app' as const, arguments: { app_id: 'windows.notepad' as const }, scope: 'windows.apps' as const };
  return { ...t, action, simulated: false, status,
    approval: t.approval ? { ...t.approval, action } : null,
    result: status === 'succeeded' ? { status: 'succeeded', simulated: false, message: `İşlem sonucu ${index}` } : null,
    error_code: status === 'failed' ? 'PERMISSION_DENIED' : null,
    events: [{ sequence: 1, kind: 'task_created', status: 'queued', created_at: 1 }, { sequence: 2, kind: 'execution_result', status, created_at: 2 }] };
}
function props(tasks: TaskView[] = []) {
  return { tasks, connected: true, loading: false, loaded: true, stale: false, error: '', busy: false, onRefresh: vi.fn(), onApproval: vi.fn() };
}
function history() { return screen.getByRole('region', { name: 'Gerçek görev geçmişi' }); }
function list() { return within(history()).getByRole('list', { name: 'Son gerçek görevler' }); }
function select(index = 0) { fireEvent.click(within(list()).getAllByRole('button')[index]); }
function deferred<T>() { let resolve!: (value: T) => void; const promise = new Promise<T>(done => { resolve = done; }); return { promise, resolve }; }

beforeEach(() => { vi.mocked(listWindowsTasks).mockResolvedValue([]); });
afterEach(() => { cleanup(); vi.resetAllMocks(); });

it('gerçek listeyi son20 ile sınırlar ve simülasyonu ayrı tutar', () => {
  render(<WindowsTaskHistory {...props([task(), ...Array.from({ length: 23 }, (_, i) => real(i + 1))])}/>);
  expect(within(list()).getAllByRole('button')).toHaveLength(20);
  expect(screen.queryByText('demo.editor')).toBeNull();
});

it.each(Object.keys(taskLabels) as TaskStatus[])('%s kanonik durumunu filtreler', status => {
  render(<WindowsTaskHistory {...props((Object.keys(taskLabels) as TaskStatus[]).map((s, i) => real(i + 1, s)))}/>);
  fireEvent.change(screen.getByLabelText('Görev durumu'), { target: { value: status } });
  expect(within(list()).getAllByRole('button')).toHaveLength(1);
  expect(within(list()).getByText(taskLabels[status])).toBeTruthy();
});

it('seçilen detay, hedef, kapsam, hata ve kronolojik olayları güvenli metin olarak gösterir', () => {
  const t = real(1, 'failed'); t.events[1].kind = '<img src=x onerror=alert(1)>';
  render(<WindowsTaskHistory {...props([t])}/>); select();
  const detail = screen.getByRole('article', { name: 'Seçili görev ayrıntısı' });
  expect(within(detail).getByText('windows.apps')).toBeTruthy();
  expect(within(detail).getByText('PERMISSION_DENIED')).toBeTruthy();
  expect(detail.querySelector('img')).toBeNull();
  const events = within(detail).getAllByRole('listitem');
  expect(events[0].textContent).toContain('task_created');
  expect(events[1].textContent).toContain('<img');
});

it('seçim, filtre dışında kaldığında korunur; güncelleme aynı görevi yeniler', () => {
  const p = props([real(1), real(2, 'failed')]);
  const view = render(<WindowsTaskHistory {...p}/>); select();
  fireEvent.change(screen.getByLabelText('Görev durumu'), { target: { value: 'failed' } });
  expect(screen.getByText(/mevcut filtrenin dışında/)).toBeTruthy();
  const updated = real(1, 'unknown');
  view.rerender(<WindowsTaskHistory {...p} tasks={[real(2, 'failed'), updated]}/>);
  expect(screen.getByText(/dış etki gerçekleşmiş olabilir/)).toBeTruthy();
  expect((screen.getByLabelText('Görev durumu') as HTMLSelectElement).value).toBe('failed');
  view.rerender(<WindowsTaskHistory {...p} tasks={[real(2, 'failed')]}/>);
  expect(screen.queryByRole('article')).toBeNull();
});

it('loading, empty, filtrede boş ve disconnected stale durumlarını ayırır', () => {
  const p = props(); const view = render(<WindowsTaskHistory {...p} loading loaded={false}/>);
  expect(screen.getByText('Görev geçmişi yükleniyor…')).toBeTruthy();
  expect(screen.queryByText('Henüz gerçek görev yok.')).toBeNull();
  view.rerender(<WindowsTaskHistory {...p}/>);
  expect(screen.getByText('Henüz gerçek görev yok.')).toBeTruthy();
  view.rerender(<WindowsTaskHistory {...p} tasks={[real()]} connected={false} stale/>);
  expect(screen.getByText(/Backend bağlantısı yok/)).toBeTruthy();
  expect((screen.getByRole('button', { name: 'Windows görevlerini yenile' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText('Görev durumu'), { target: { value: 'unknown' } });
  expect(screen.getByText('Bu durumda görev bulunamadı.')).toBeTruthy();
});

it('ilk yükleme tek readonly istek; seçim/filtre/unknown görünümü hiçbir eylem göndermez', async () => {
  vi.mocked(listWindowsTasks).mockResolvedValue([real(1, 'unknown')]);
  render(<StrictMode><WindowsPanel connected/></StrictMode>);
  await waitFor(() => expect(within(list()).getAllByRole('button')).toHaveLength(1));
  select(); fireEvent.change(screen.getByLabelText('Görev durumu'), { target: { value: 'unknown' } });
  expect(listWindowsTasks).toHaveBeenCalledOnce();
  for (const fn of [submitWindowsCommand, decideWindowsApproval, cancelWindowsTask, createWindowsTask]) expect(fn).not.toHaveBeenCalled();
  expect(within(history()).queryByText(/tekrar dene/i)).toBeNull();
});

it('sonuç ve metadata anlamını pencere hazır gibi göstermeden sunar', () => {
  const t = real(); t.result!.details = { completion: 'process_started', process_id: 100, files: [], truncated: false };
  render(<WindowsTaskHistory {...props([t])}/>); select();
  expect(screen.getByText('İşlem sonucu 1')).toBeTruthy();
  expect(screen.getByText('Process başlatıldı; pencerenin hazır olduğu doğrulanmadı.')).toBeTruthy();
});

it('mevcut onay alanına yalnız yönlendirir, kapalı disclosure açılır, onay göndermez', async () => {
  vi.mocked(listWindowsTasks).mockResolvedValue([real(1, 'awaiting_approval')]);
  render(<WindowsPanel connected/>);
  await waitFor(() => expect(within(list()).getAllByRole('button')).toHaveLength(1));
  select();
  const target = screen.getByLabelText('Windows işlemi onayı');
  target.closest('details')!.open = false;
  fireEvent.click(screen.getByRole('button', { name: 'Mevcut Windows onay alanına git' }));
  expect(target.closest('details')!.open).toBe(true);
  expect(document.activeElement).toBe(target);
  expect(decideWindowsApproval).not.toHaveBeenCalled();
});

it('başarısız yenileme eski seçimi korur; stale onaya yönlendirme kapanır', async () => {
  vi.mocked(listWindowsTasks).mockResolvedValueOnce([real(1, 'awaiting_approval')]).mockRejectedValueOnce(new Error('private'));
  render(<WindowsPanel connected/>);
  await waitFor(() => expect(within(list()).getAllByRole('button')).toHaveLength(1)); select();
  fireEvent.click(screen.getByRole('button', { name: 'Windows görevlerini yenile' }));
  await screen.findByText(/Görev geçmişi yenilenemedi/);
  expect(screen.getByRole('article')).toBeTruthy();
  expect((screen.getByRole('button', { name: 'Mevcut Windows onay alanına git' }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.queryByText('private')).toBeNull();
});

it('geç refresh yanıtı yeni mutation sonucunu ezmez ve ikinci liste isteği yaratmaz', async () => {
  const slow = deferred<TaskView[]>();
  vi.mocked(listWindowsTasks).mockReturnValueOnce(slow.promise);
  vi.mocked(submitWindowsCommand).mockResolvedValue(real(2, 'awaiting_approval'));
  render(<WindowsPanel connected draft="Not Defteri'ni aç"/>);
  await waitFor(() => expect(listWindowsTasks).toHaveBeenCalledOnce());
  fireEvent.submit(screen.getByRole('form', { name: 'Windows komutu' }));
  await waitFor(() => expect(within(list()).getAllByRole('button')).toHaveLength(1));
  await act(async () => { slow.resolve([real(1)]); });
  select(); expect(screen.getByRole('article').textContent).toContain(real(2).action.task_id);
  expect(submitWindowsCommand).toHaveBeenCalledOnce(); expect(listWindowsTasks).toHaveBeenCalledOnce();
});

it('bağlantı değişiminden sonra eski response yeni listeyi ezmez', async () => {
  const slow = deferred<TaskView[]>();
  vi.mocked(listWindowsTasks).mockReturnValueOnce(slow.promise).mockResolvedValueOnce([real(2)]);
  const view = render(<WindowsPanel connected/>);
  await waitFor(() => expect(listWindowsTasks).toHaveBeenCalledOnce());
  view.rerender(<WindowsPanel connected={false}/>);
  expect(screen.getByText(/Backend bağlantısı yok/)).toBeTruthy();
  view.rerender(<WindowsPanel connected/>);
  await waitFor(() => expect(listWindowsTasks).toHaveBeenCalledTimes(2));
  await act(async () => { slow.resolve([real(1)]); });
  select(); expect(screen.getByRole('article').textContent).toContain(real(2).action.task_id);
});

it('unmount edilen istek yeni panelin state’ini veya eylemlerini etkilemez', async () => {
  const slow = deferred<TaskView[]>(); vi.mocked(listWindowsTasks).mockReturnValueOnce(slow.promise);
  const first = render(<WindowsPanel connected/>);
  await waitFor(() => expect(listWindowsTasks).toHaveBeenCalledOnce()); first.unmount();
  vi.mocked(listWindowsTasks).mockResolvedValueOnce([real(2)]);
  render(<WindowsPanel connected/>);
  await waitFor(() => expect(within(list()).getAllByRole('button')).toHaveLength(1));
  await act(async () => { slow.resolve([real(1)]); });
  select(); expect(screen.getByRole('article').textContent).toContain(real(2).action.task_id);
  expect(submitWindowsCommand).not.toHaveBeenCalled();
});

it('başlangıç hatası boş geçmiş başarısı diye gösterilmez ve tek açık yenilemeyle toparlanır', async () => {
  vi.mocked(listWindowsTasks).mockRejectedValueOnce(new Error('private')).mockResolvedValueOnce([real()]);
  render(<WindowsPanel connected/>);
  await screen.findByText(/Görev geçmişi yenilenemedi/);
  expect(screen.queryByText('Henüz gerçek görev yok.')).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'Windows görevlerini yenile'}));
  await waitFor(()=>expect(within(list()).getAllByRole('button')).toHaveLength(1));
  expect(screen.queryByText(/Gösterilen görevler güncel olmayabilir/)).toBeNull();
  expect(listWindowsTasks).toHaveBeenCalledTimes(2);
});

it('eski bağlantının mutation sonucu yeni bağlantıda yayınlanmaz', async () => {
  const slow=deferred<TaskView[]>();
  const mutation=deferred<TaskView>();
  vi.mocked(listWindowsTasks).mockResolvedValueOnce([real(1)]).mockReturnValueOnce(slow.promise);
  vi.mocked(submitWindowsCommand).mockReturnValueOnce(mutation.promise);
  const view=render(<WindowsPanel connected draft="Not Defteri'ni aç"/>);
  await waitFor(()=>expect(within(list()).getAllByRole('button')).toHaveLength(1));
  fireEvent.submit(screen.getByRole('form',{name:'Windows komutu'}));
  view.rerender(<WindowsPanel connected={false}/>);
  view.rerender(<WindowsPanel connected/>);
  await act(async()=>{slow.resolve([real(3)]);mutation.resolve(real(2));});
  select();expect(screen.getByRole('article').textContent).toContain(real(3).action.task_id);
  expect(submitWindowsCommand).toHaveBeenCalledOnce();
});

it('klavye odağı için liste seçimi ve filtre gerçek button/select semantiği taşır',()=>{
  render(<WindowsTaskHistory {...props([real()])}/>);
  const button=within(list()).getByRole('button');button.focus();
  expect(document.activeElement).toBe(button);
  fireEvent.click(button);
  expect(button.getAttribute('aria-pressed')).toBe('true');
  screen.getByLabelText('Görev durumu').focus();
  expect(document.activeElement).toBe(screen.getByRole('combobox'));
});

it('süresi dolan onayı görüntülemek veya odaklamak yürütme yetkisi vermez',async()=>{
  const expired=real(1,'awaiting_approval');expired.approval!.expires_at=1;
  vi.mocked(listWindowsTasks).mockResolvedValueOnce([expired]);
  render(<WindowsPanel connected/>);
  await waitFor(()=>expect(within(list()).getAllByRole('button')).toHaveLength(1));select();
  fireEvent.click(screen.getByRole('button',{name:'Mevcut Windows onay alanına git'}));
  const approve=screen.getByRole('button',{name:'Windows işlemini onayla'}) as HTMLButtonElement;
  expect(approve.disabled).toBe(true);fireEvent.click(approve);
  expect(decideWindowsApproval).not.toHaveBeenCalled();
});

it('belirsiz mutation hatasında otomatik tekrar olmadan geçmiş stale kalır',async()=>{
  vi.mocked(listWindowsTasks).mockResolvedValueOnce([real()]);
  vi.mocked(submitWindowsCommand).mockRejectedValueOnce(new Error('private'));
  render(<WindowsPanel connected draft="Not Defteri'ni aç"/>);
  await waitFor(()=>expect(within(list()).getAllByRole('button')).toHaveLength(1));
  fireEvent.submit(screen.getByRole('form',{name:'Windows komutu'}));
  await screen.findByText(/Gösterilen görevler güncel olmayabilir/);
  expect(submitWindowsCommand).toHaveBeenCalledOnce();expect(listWindowsTasks).toHaveBeenCalledOnce();
  expect(screen.queryByText('private')).toBeNull();
});

it('izin hatasından ayarlara navigation izin veya task oluşturmaz',()=>{
  const denied=real(1,'failed');denied.error_code='APP_DISABLED';const navigate=vi.fn();
  render(<WindowsTaskHistory {...props([denied])} onPermissions={navigate}/>);select();
  fireEvent.click(screen.getByRole('button',{name:'Uygulama izinlerini aç'}));
  expect(navigate).toHaveBeenCalledOnce();
  for(const action of [submitWindowsCommand,decideWindowsApproval,cancelWindowsTask,createWindowsTask])expect(action).not.toHaveBeenCalled();
});

it('izin değişiminden önceki history yanıtı stale approval durumunu geri getiremez',async()=>{
  const slow=deferred<TaskView[]>();const updated=real(1,'failed');updated.error_code='APPROVAL_POLICY_CHANGED';
  vi.mocked(listWindowsTasks).mockReturnValueOnce(slow.promise).mockResolvedValueOnce([updated]);
  const view=render(<WindowsPanel connected policyRevision={0}/>);
  await waitFor(()=>expect(listWindowsTasks).toHaveBeenCalledOnce());
  view.rerender(<WindowsPanel connected policyRevision={1}/>);
  await waitFor(()=>expect(listWindowsTasks).toHaveBeenCalledTimes(2));
  await act(async()=>slow.resolve([real(1,'awaiting_approval')]));
  select();expect(screen.getByRole('article').textContent).toContain('APPROVAL_POLICY_CHANGED');
  expect(screen.queryByRole('button',{name:'Windows işlemini onayla'})).toBeNull();
  expect(decideWindowsApproval).not.toHaveBeenCalled();
});
