import {useEffect,useRef,useState} from 'react';
import {fsCall,fsLabels,fsPermissionLabels,fsCategories,fsFailure,isFs,type FsState,type FsSelection,type FsPreview,type FsDetails,type Staged} from './filesystem';
import {decodeTask,taskLabels,type TaskView} from './tasks';
import {decideWindowsApproval,cancelWindowsTask} from './windows';
import {TextProcessingError} from './text';
const message=(e:unknown)=>e instanceof TextProcessingError?`${e.error_code}: ${e.message}`:'Dosya isteği tamamlanamadı; otomatik tekrar yapılmadı.';

export function FilesystemPermissions({connected}:{connected:boolean}){
 const [state,setState]=useState<FsState|null>(null),[path,setPath]=useState(''),[preview,setPreview]=useState<{ticket:string;path:string}|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const gate=useRef(false);
 async function work(fn:()=>Promise<void>){if(gate.current||!connected)return;gate.current=true;setBusy(true);setError('');try{await fn();}catch(e){setError(message(e));}finally{gate.current=false;setBusy(false);}}
 useEffect(()=>{if(connected)void work(async()=>setState(await fsCall('state')));},[connected]);
 return <section id="filesystem-permissions" className="panel" tabIndex={-1}><h2>Dosya erişimi</h2><p>Yalnız açıkça kabul ettiğiniz yerel NTFS kökleri. Oturum izinleri yeniden başlatmada kapanır. Değişiklikler ayrıca işlem onayı gerektirir.</p>
 <label>İzin verilecek mevcut klasör yolu <input value={path} onChange={e=>{setPath(e.target.value);setPreview(null);}} placeholder="Dar bir sentetik çalışma klasörü"/></label>
 <button disabled={busy||!connected||!path} onClick={()=>void work(async()=>setPreview(await fsCall('root_preview',{path,known_folder:null})))}>Kökü incele</button>
 {(['desktop','documents'] as const).map(k=><button key={k} disabled={busy||!connected} onClick={()=>void work(async()=>setPreview(await fsCall('root_preview',{path:null,known_folder:k})))}>{k==='desktop'?'Masaüstünü':'Belgeleri'} incele</button>)}
 {preview&&<div><p>Yeni izin kökü: {preview.path}. Henüz izin verilmedi.</p><button disabled={busy} onClick={()=>void work(async()=>{setState(await fsCall('root_admit',{ticket:preview.ticket}));setPreview(null);})}>Bu kökü açıkça kabul et</button></div>}
 {state?.roots.map(r=><fieldset key={r.root_id} disabled={busy||!connected}><legend>{r.path}</legend><p>Kök revizyonu: {r.grant_revision}</p>{fsCategories.map(c=><label key={c}><input type="checkbox" checked={r.permissions.includes(c)} onChange={e=>void work(async()=>{setState(await fsCall('permissions',{root_id:r.root_id,revision:state.revision,permissions:e.target.checked?[...r.permissions,c]:r.permissions.filter(v=>v!==c),remove:false}));})}/>{fsPermissionLabels[c]}</label>)}<button onClick={()=>void work(async()=>setState(await fsCall('permissions',{root_id:r.root_id,revision:state.revision,permissions:[],remove:true})))}>Kök iznini kaldır</button></fieldset>)}
 <button disabled={busy||!connected} onClick={()=>void work(async()=>setState(await fsCall('state')))}>Dosya izinlerini yenile</button>{error&&<p role="alert">{error}</p>}
 </section>;
}

export function FilesystemResult({task}:{task:TaskView}){
 const [text,setText]=useState<string|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [auditPaths,setAuditPaths]=useState<string[]>([]);
 const [storedDetail,setStoredDetail]=useState<FsDetails|null>(null);
 const generation=useRef(0);
 useEffect(()=>{++generation.current;setText(null);setError('');setStoredDetail(null);setAuditPaths([]);const timer=setTimeout(()=>{++generation.current;setText(null);},120000);return()=>{++generation.current;clearTimeout(timer);};},[task.action.task_id]);
 const d=storedDetail??task.result?.details;
 if(!d||!('completion' in d)||!String(d.completion).startsWith('filesystem_'))return task.status==='unknown'&&isFs(task.action.tool_id)?<div><p role="alert">Dosya etkisi bilinmiyor. Zaman aşımı işlemin durduğunu kanıtlamaz; otomatik tekrar veya temizlik yapılmadı.</p><button disabled={busy} onClick={()=>{setBusy(true);void fsCall<{paths:string[]}>('task_paths',{task_id:task.action.task_id}).then(v=>setAuditPaths(v.paths)).catch(e=>setError(message(e))).finally(()=>setBusy(false));}}>Kayıtlı onay yollarını göster</button><ul>{auditPaths.map(p=><li key={p}>{p}</li>)}</ul>{error&&<p role="alert">{error}</p>}</div>:null;
 const detail=d as FsDetails;
 return <section aria-label="Yerel dosya sonucu"><p>{detail.kind&&`${detail.kind==='directory'?'Klasör':'Dosya'} · `}{detail.size!==null&&`${detail.size} byte`} {detail.error_code}</p>
 <ul>{detail.paths.map((p,i)=><li key={i}>{p}</li>)}</ul>
 {detail.completion==='filesystem_mutation'&&<p role={detail.effect==='partial'||detail.effect==='unknown'?'alert':'status'}>Etki: {({none:'doğrulanmış değişiklik yok',complete:'tamamlandı',partial:'kısmi; yeni hedef otomatik silinmedi',unknown:'bilinmiyor; yeniden denemeyin'})[detail.effect]} · Yazılan: {detail.bytes_written} byte</p>}
 {detail.completion==='filesystem_directory'&&<><p>{detail.entries.length} kayıt. {detail.complete?'Liste tamamlandı.':`Liste eksik/sınırlı (${detail.reason}); alt klasörler okunmadı.`}</p><ul>{detail.entries.map(e=><li key={e.name}>{e.kind==='directory'?'Klasör':'Dosya'}: {e.name} · {e.size} byte</li>)}</ul></>}
 {detail.completion==='filesystem_directory'&&detail.reason==='result_bytes'&&detail.entries.length===0&&!storedDetail&&<button disabled={busy} onClick={()=>{const g=generation.current;setBusy(true);void fsCall('task',{task_id:task.action.task_id}).then(v=>{const t=decodeTask(v);if(g===generation.current&&t.result?.details&&'operation' in t.result.details)setStoredDetail(t.result.details as FsDetails);}).catch(e=>setError(message(e))).finally(()=>setBusy(false));}}>Kayıtlı dizin ayrıntısını göster (yeniden okuma yok)</button>}
 {detail.content_ticket&&<><p>Ham içerik geçmişe yazılmadı. Geçici metin 120 saniye içinde, izin geçerliyken görüntülenebilir.</p><button disabled={busy||text!==null} onClick={()=>{const g=generation.current;setBusy(true);void fsCall<{text:string}>('content',{ticket:detail.content_ticket}).then(v=>{if(g===generation.current)setText(v.text);}).catch(e=>{if(g===generation.current)setError(message(e));}).finally(()=>setBusy(false));}}>Geçici metni göster</button></>}{text!==null&&<pre>{text}</pre>}{error&&<p role="alert">{error}</p>}
 </section>;
}

export function FilesystemTask({connected,goal=''}:{connected:boolean;goal?:string}){
 const [text,setText]=useState(goal),[state,setState]=useState<FsState|null>(null),[root,setRoot]=useState(''),[relative,setRelative]=useState(''),[sourcePath,setSourcePath]=useState(''),[targetRoot,setTargetRoot]=useState(''),[targetPath,setTargetPath]=useState('');
 const [directory,setDirectory]=useState<FsSelection|null>(null),[selection,setSelection]=useState<FsSelection|null>(null),[destination,setDestination]=useState<FsSelection|null>(null),[body,setBody]=useState(''),[preview,setPreview]=useState<FsPreview|null>(null),[task,setTask]=useState<TaskView|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [submittedPaths,setSubmittedPaths]=useState<string[]>([]);
 const active=useRef(false),revision=useRef(0);
 function invalidate(){++revision.current;setPreview(null);}
 async function work(fn:(r:number)=>Promise<void>){if(active.current||!connected)return;active.current=true;setBusy(true);setError('');const r=revision.current;try{await fn(r);}catch(e){if(r===revision.current){setPreview(null);setError(message(e));}}finally{active.current=false;setBusy(false);}}
 useEffect(()=>{setText(goal);invalidate();setTask(null);},[goal]);
 useEffect(()=>{if(task&&['succeeded','failed','cancelled','unknown'].includes(task.status))setBody('');},[task]);
 useEffect(()=>{if(task)window.dispatchEvent(new Event('can-task-changed'));},[task]);
 useEffect(()=>{if(connected)void work(async()=>setState(await fsCall('state')));},[connected]);
 function select(which:'directory'|'source'|'destination'){return work(async r=>{const v=await fsCall<FsSelection>('select',{root_id:which==='destination'?targetRoot:root,relative_path:which==='directory'?relative:which==='source'?sourcePath:targetPath});if(r!==revision.current)return;if(which!=='source'&&v.kind!=='directory')throw new TextProcessingError('FS_DIRECTORY_REQUIRED','Bir dizin seçin.');invalidate();if(which==='directory')setDirectory(v);else if(which==='source')setSelection(v);else setDestination(v);});}
 const mutatePending=task?.status==='awaiting_approval';
 return <section className="panel" aria-label="Yerel dosya isteği"><h3>Yerel dosyalar</h3><p>İzinli kökten açık seçim yapın. İçerik buluta gönderilmez; skill gerekmez.</p><a href="#filesystem-permissions">Dosya izinlerini aç</a>
 <label>İstek <input value={text} disabled={busy||!!mutatePending} onChange={e=>{setText(e.target.value);invalidate();setTask(null);}} placeholder="Seçtiğim metin dosyasını oku."/></label>
 <button disabled={busy||!connected} onClick={()=>void work(async()=>{setState(await fsCall('state'));invalidate();setSelection(null);setDirectory(null);setDestination(null);})}>Kökleri yenile</button>
 <fieldset disabled={busy||!!mutatePending}><legend>İzinli kökten seçim</legend><label>Kök <select value={root} onChange={e=>{setRoot(e.target.value);setDirectory(null);setSelection(null);invalidate();}}><option value="">Kök seçin</option>{state?.roots.map(r=><option key={r.root_id} value={r.root_id}>{r.path}</option>)}</select></label>
 <label>Kök içindeki mevcut klasör (kök için boş) <input value={relative} onChange={e=>{setRelative(e.target.value);setDirectory(null);invalidate();}}/></label><button disabled={!root} onClick={()=>void select('directory')}>Klasörü seç</button>{directory&&<p>Seçili klasör: {directory.path}</p>}
 <label>Kök içindeki dosya/dizin yolu <input value={sourcePath} onChange={e=>{setSourcePath(e.target.value);setSelection(null);invalidate();}}/></label><button disabled={!root||!sourcePath} onClick={()=>void select('source')}>Dosya/dizini seç</button>{selection&&<p>Seçili nesne: {selection.path}</p>}
 </fieldset>
 <details><summary>Kopyalama/taşıma için seçili hedef</summary><fieldset disabled={busy||!!mutatePending}><label>Hedef kök <select value={targetRoot} onChange={e=>{setTargetRoot(e.target.value);setDestination(null);invalidate();}}><option value="">Hedef kök seçin</option>{state?.roots.map(r=><option key={r.root_id} value={r.root_id}>{r.path}</option>)}</select></label><label>Mevcut hedef klasörün göreli yolu <input value={targetPath} onChange={e=>{setTargetPath(e.target.value);setDestination(null);invalidate();}}/></label><button disabled={!targetRoot} onClick={()=>void select('destination')}>Hedef klasörü seç</button>{destination&&<p>{destination.path}</p>}</fieldset></details>
 <details><summary>Yeni metin dosyası içeriği</summary><label>Oluşturulacak UTF-8 metin (en fazla 12 KiB)<textarea autoComplete="off" value={body} disabled={busy||!!mutatePending} onChange={e=>{setBody(e.target.value);invalidate();}}/></label><p>Metin yalnız bu işlem için 120 saniyelik yerel tamponda tutulur; otomatik kaydedilmez.</p></details>
 <button disabled={!connected||busy||!text||!!mutatePending} onClick={()=>void work(async r=>{let content:Staged|null=null;if(/metin dosyası oluştur/i.test(text))content=await fsCall('content_stage',{text:body});const v=await fsCall<FsPreview>('goal',{text,selection:selection?.reference??null,directory:directory?.reference??null,destination:destination?.reference??null,content});if(r===revision.current){setPreview(v);setTask(null);}})}>İsteği önizle</button>
 {preview&&<div><h4>{fsLabels[preview.action.tool_id]}</h4><p>{preview.mutation?'Dosya değişikliği: gönderimden sonra ayrıca ekran onayı gerekir.':'Salt okunur yerel işlem.'} Henüz araç çalışmadı.</p><ul>{preview.paths.map((p,i)=><li key={i}>{i===0&&preview.paths.length===2?'Kaynak: ':preview.mutation?'Hedef: ':''}{p}</li>)}</ul>{preview.action.tool_id==='windows.create_text_file'&&<pre>{body}</pre>}<button disabled={busy} onClick={()=>void work(async r=>{const p=preview;setSubmittedPaths(p.paths);setPreview(null);const v=decodeTask(await fsCall('submit',{ticket:p.ticket,request_id:crypto.randomUUID()}));if(r===revision.current)setTask(v);})}>Açıkça gönder</button></div>}
 {task&&<div><h4>{taskLabels[task.status]}</h4><ul>{submittedPaths.map((p,i)=><li key={i}>{p}</li>)}</ul><p>{task.result?.message??fsFailure(task.error_code)??task.error_code}</p>{task.approval&&<><p>{task.approval.expected_effect}</p><button disabled={busy} onClick={()=>void work(async()=>setTask(await decideWindowsApproval(task.action.task_id,task.approval!.approval_id,true)))}>Bu dosya değişikliğini onayla</button><button disabled={busy} onClick={()=>void work(async()=>setTask(await decideWindowsApproval(task.action.task_id,task.approval!.approval_id,false)))}>Reddet</button></>}<FilesystemResult task={task}/>{!['succeeded','failed','cancelled','unknown'].includes(task.status)&&<button disabled={busy} onClick={()=>void work(async()=>setTask(await cancelWindowsTask(task.action.task_id)))}>Görevi iptal et</button>}</div>}
 {error&&<p role="alert">{error}</p>}
 </section>;
}
