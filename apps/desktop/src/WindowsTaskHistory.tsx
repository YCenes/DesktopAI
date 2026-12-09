import {FilesystemResult} from './FilesystemPanel';
import {isFs,fsLabels,fsFailure} from './filesystem';
import {GithubResult} from './GithubPanel';
import {githubTaskFailure} from './githubMcp';
import {McpResult} from './McpPanel';
import { useEffect, useId, useState } from 'react';
import { taskLabels, type TaskStatus, type TaskView } from './tasks';
import { permissionError,applicationNames } from './applicationPermissions';
import {isSystemTool,systemLabels} from './systemTools';
import {SystemResult} from './SystemResult';

export function taskGoal(task: TaskView): string {
  const action = task.action;
  if(isFs(action.tool_id))return fsLabels[action.tool_id];
  if(action.tool_id.startsWith('mcp.github.'))return 'GitHub: '+action.tool_id.split('.')[2];
  if(isSystemTool(action.tool_id))return systemLabels[action.tool_id];
  switch (action.tool_id) {
    case 'mcp.can_help.search_topics': return 'Destek konularını bul';
    case 'mcp.can_help.get_topic': return 'Destek konusunu oku';
    case 'windows.open_app': return `${applicationNames[action.arguments.app_id]} uygulamasını aç`;
    case 'windows.search_files': return `Dosya ara: ${action.arguments.query}`;
    case 'windows.open_file': return `Dosya aç: ${action.arguments.relative_path}`;
    case 'windows.web_search': return `Web’de ara: ${action.arguments.query}`;
    default: return 'Desteklenmeyen görev';
  }
}

function eventDate(seconds?: number) {
  if (seconds === undefined || !Number.isFinite(seconds)) return 'Tarih bilinmiyor';
  const date = new Date(seconds * 1000);
  return Number.isNaN(date.getTime()) ? 'Tarih bilinmiyor' : date.toLocaleString('tr-TR');
}

const errorDetails: Record<string, string> = {
  SYSTEM_PERMISSION_DENIED:'İlgili oturumluk sistem izni kapalı veya değişiklik bekliyor. Yerel sistem izinlerini kontrol edin.',
  SYSTEM_BUSY:'Önceki native işlem sürüyor; işlem yeniden yürütülmedi.',
  AUDIO_ENDPOINT_CHANGED:'Varsayılan ses çıkışı değişti; eski aygıt onayıyla işlem yapılamaz. Yeni görev ve ekran onayı gerekir.',
  AUDIO_UNAVAILABLE:'Sistem çıkış aygıtı kullanılamıyor veya güvenle doğrulanamadı.',
  CPU_SAMPLE_INVALID:'İşlemci sayaçları geçersiz; bir kullanım değeri uydurulmadı.',
  DRIVE_UNSUPPORTED:'Yalnız mevcut yerel sabit volume harfi desteklenir; UNC/path/SUBST veya çıkarılabilir disk kullanılmaz.',
  PERMISSION_DENIED: 'İzinli kapsam veya hedef doğrulanamadı.',
  OUTCOME_UNKNOWN: 'İşlemin sonucu doğrulanamadı; otomatik tekrar yapılmaz.',
  SESSION_EXPIRED: 'Görevin önceki oturumdaki onayı geçersiz kılındı.',
  TASK_SESSION_INVALID: 'Önceki oturumun görevi yeniden yürütülemez.',
  RECOVERY_REQUIRED: 'Önceki oturumda tamamlanmayan görev durduruldu.',
  APPROVAL_EXPIRED: 'Ekran onayının süresi doldu.',
  APPROVAL_REJECTED: 'Kullanıcı ekran onayını reddetti.',
  APPROVAL_POLICY_CHANGED: 'Uygulama izin politikası değişti. Eski ekran onayı geçersiz; yeniden işlem için yeni görev gerekir.',
  TASK_CANCELLED: 'Görev iptal edildi.',
  WORKFLOW_TIMEOUT: 'Görev akışı süre sınırını aştı.',
  WORKFLOW_BUSY: 'Görev akışı başka bir işlem nedeniyle başlatılamadı.',
  TOOL_ERROR: 'Kayıtlı araç hata bildirdi.',
};

export function TaskDetails({ task, canNavigate, onApproval, onPermissions }: {
  task: TaskView; canNavigate: boolean; onApproval: (id: string) => void;onPermissions?:()=>void;
}) {
  return <article className="task-detail" aria-label="Seçili görev ayrıntısı">
    <h3>{taskGoal(task)}</h3><FilesystemResult task={task}/>
    <span className={`task-status status-${task.status}`}>{taskLabels[task.status]}</span>
    <details className="technical-details"><summary>Görev kimliği, kapsam ve argümanlar</summary><dl>
      <dt>Görev kimliği</dt><dd>{task.action.task_id}</dd>
      <dt>Kapsam</dt><dd>{task.action.scope}</dd>
      <dt>İşlem</dt><dd>{task.action.tool_id}</dd>
      <dt>Hedef ve argümanlar</dt><dd><pre>{JSON.stringify(task.action.arguments, null, 2)}</pre></dd>
      <dt>İlk kayıt</dt><dd>{eventDate(task.events[0]?.created_at)}</dd>
    </dl></details>
    {task.result && <div className="task-outcome"><h4>Yürütme sonucu</h4><p>{task.result.message}</p>
      {task.result.details?.completion==='mcp_remote_result'&&<GithubResult task={task}/>}
      {task.result.details?.completion==='mcp_result'&&<McpResult task={task}/>}
      {task.result.details?.completion==='system_snapshot'&&<SystemResult details={task.result.details}/>}
      {task.result.details && 'files' in task.result.details && <>
        <p>{({ process_started: 'Process başlatıldı; pencerenin hazır olduğu doğrulanmadı.', handoff_requested: 'Açma isteği iletildi; görüntüleme tamamlandı anlamına gelmez.', metadata_search: 'Sınırlı dosya metadata araması tamamlandı.', search_submitted: 'Web arama isteği iletildi; sonuç sayfası incelenmedi.' })[task.result.details.completion]}</p>
        {task.result.details.files.length > 0 && <ul>{task.result.details.files.map(f => <li key={`${f.root_id}/${f.relative_path}`}>{f.relative_path} · {f.size} byte · {f.root_id}</li>)}</ul>}
        {task.result.details.truncated && <p>Sonuç listesi sınırlandırıldı.</p>}
      </>}
    </div>}
    {task.error_code && <div className="task-error"><h4>Hata / durum ayrıntısı</h4><p>{task.error_code}</p>
      {isSystemTool(task.action.tool_id)&&<p>Oturumluk sistem iznini ve çıkış aygıtını kontrol edin. Sonuç belirsizse otomatik tekrar yapmayın. <a href="#system-permissions">Sistem izinlerine git</a></p>}
      <p>{(task.action.tool_id.startsWith('mcp.github.')?githubTaskFailure(task.error_code):isFs(task.action.tool_id)?fsFailure(task.error_code):null) ?? errorDetails[task.error_code] ?? (task.error_code.startsWith('APP_')?permissionError(task.error_code):'Görev bu durum koduyla kaydedildi; ayrıntılı neden doğrulanmadı.')}</p>
      {onPermissions&&['PERMISSION_DENIED','APP_DISABLED','APP_IDENTITY_CHANGED','APP_SIGNATURE_INVALID','APP_VERIFICATION_UNAVAILABLE','APP_STORE_UNAVAILABLE'].includes(task.error_code)&&<button onClick={onPermissions}>Uygulama izinlerini aç</button>}
    </div>}
    {task.status === 'unknown' && <p>Sonuç belirsiz. Otomatik tekrar yapılmaz; dış etki gerçekleşmiş olabilir.</p>}
    {task.status === 'cancelled' && <p>İptal durumu, gerçekleşmiş dış etkilerin geri alındığı garantisini vermez.</p>}
    {task.approval && <div className="task-review-link">
      <p>Onay bekleniyor. Geçerlilik ve oturum kontrolünü backend yapar; geçmiş kaydı yürütme yetkisi değildir.</p>
      <p>Onay sonu: {eventDate(task.approval.expires_at)}</p>
      <button disabled={!canNavigate} onClick={() => onApproval(task.action.task_id)}>Mevcut Windows onay alanına git</button>
    </div>}
    <h4>Görev olayları</h4>
    <ol className="task-timeline">{task.events.map(event => <li key={event.sequence}>
      <span>{event.sequence}. {event.kind} · {taskLabels[event.status]}</span>
      <small>{eventDate(event.created_at)}</small>
    </li>)}</ol>
  </article>;
}

interface Props {
  tasks: TaskView[]; connected: boolean; loading: boolean; loaded: boolean;limited?:boolean;older?:()=>Promise<void>;
  stale: boolean; error: string; busy: boolean;
  onRefresh: () => void; onApproval: (id: string) => void;
  onPermissions?:()=>void;
}

export function WindowsTaskHistory(props: Props) {
  const { tasks, connected, loading, loaded, stale, error, busy, onRefresh, onApproval } = props;
  const [filter, setFilter] = useState<TaskStatus | 'all'>('all');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const filterId = useId();
  const realTasks = tasks.filter(t => !t.simulated).slice(0, 20);
  const visible = realTasks.filter(t => filter === 'all' || t.status === filter);
  const selected = realTasks.find(t => t.action.task_id === selectedId);
  useEffect(() => {
    if (selectedId && !tasks.some(t => !t.simulated && t.action.task_id === selectedId)) setSelectedId(null);
  }, [tasks, selectedId]);

  return <section id="real-task-history" tabIndex={-1} className="task-history" aria-label="Gerçek görev geçmişi" aria-busy={loading}>
    <header className="task-history-header"><div><p className="eyebrow">CAN · Görev geçmişi</p><h2>Görevler</h2></div>
      <button disabled={!connected || loading || busy} onClick={onRefresh}>Windows görevlerini yenile</button>
    </header>
    <p className="task-history-note">Son 20 gerçek görev. Filtre yalnız bu listeye uygulanır; simülasyon ve sohbet geçmişi dahil değildir.</p>
    <p className="task-history-note">Geçmiş kaydı yürütme yetkisi vermez. Önceki oturumların onayları kullanılamaz.</p>
    <div className="task-history-toolbar"><label htmlFor={filterId}>Görev durumu</label>
      <select id={filterId} value={filter} onChange={e => setFilter(e.target.value as TaskStatus | 'all')}>
        <option value="all">Tüm durumlar</option>
        {Object.entries(taskLabels).map(([status, label]) => <option key={status} value={status}>{label}</option>)}
      </select><span>{visible.length} görev</span>
    </div>
    <div role="status" aria-live="polite">
      {loading && <p>Görev geçmişi yükleniyor…</p>}
      {!connected && <p>Backend bağlantısı yok. Görev geçmişi güncel değil.</p>}
      {connected && stale && <p>Gösterilen görevler güncel olmayabilir. Geçmişi yenileyin.</p>}
      {props.limited&&<p>Gösterim en fazla 20 görev / 48 KiB ile sınırlı; eski kayıtlar silinmedi.</p>}
      {props.limited&&props.older&&<button disabled={!connected||loading||busy||stale} onClick={()=>void props.older?.()}>Daha eski görevleri göster</button>}
      {connected && loaded && !loading && realTasks.length === 0 && <p>Henüz gerçek görev yok.</p>}
      {realTasks.length > 0 && visible.length === 0 && <p>Bu durumda görev bulunamadı.</p>}
    </div>
    {error && <p role="alert">{error}</p>}
    <div className="task-history-layout">
      <ol className="task-history-list" aria-label="Son gerçek görevler">{visible.map(task => <li key={task.action.task_id}>
        <button className="task-summary" aria-pressed={selectedId === task.action.task_id} onClick={() => setSelectedId(task.action.task_id)}>
          <strong>{taskGoal(task)}</strong><span className={`task-status status-${task.status}`}>{taskLabels[task.status]}</span>
          <small>{eventDate(task.events[0]?.created_at)}</small>
        </button>
      </li>)}</ol>
      <div className="task-detail-container">
        {selected ? <>
          {!visible.some(t => t.action.task_id === selectedId) && <p>Seçili görev mevcut filtrenin dışında; ayrıntısı korunuyor.</p>}
          <TaskDetails task={selected} canNavigate={connected && !stale && !loading && !busy} onApproval={onApproval} onPermissions={props.onPermissions}/>
        </> : <p className="task-selection-hint">Ayrıntısını görmek için bir görev seçin.</p>}
      </div>
    </div>
  </section>;
}
