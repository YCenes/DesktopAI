import {useEffect,useRef,useState} from 'react';
import {chooseSkillFile,admitSkill,changeImportedSkill,type ImportPreview} from './skillImports';
import type {Skill} from './skills';
export function SkillImportPanel({connected,disabled,onChanged}:{connected:boolean;disabled:boolean;onChanged:()=>void}){
 const [preview,setPreview]=useState<ImportPreview|null>(null),[busy,setBusy]=useState(false),[replace,setReplace]=useState(false),[error,setError]=useState('');
 const flight=useRef(false),alive=useRef(true),epoch=useRef(0);
 useEffect(()=>{alive.current=true;return()=>{alive.current=false;++epoch.current;}},[]);
 useEffect(()=>{++epoch.current;setPreview(null);setReplace(false);},[connected]);
 async function act(admit=false){if(!connected||disabled||flight.current)return;flight.current=true;setBusy(true);setError('');const e=++epoch.current;
  try{if(admit){await admitSkill(preview!,replace);if(alive.current&&e===epoch.current){setPreview(null);onChanged();}}else{const p=await chooseSkillFile();if(alive.current&&e===epoch.current){setPreview(p);setReplace(false);}}}
  catch(err){if(alive.current&&e===epoch.current)setError(err instanceof Error?err.message:'İçe aktarma tamamlanamadı.');}
  finally{flight.current=false;if(alive.current)setBusy(false);}
 }
 return <section aria-label="Beceri içe aktarma"><button disabled={!connected||disabled||busy} onClick={()=>void act()}>Beceri içe aktar</button>
 <p>Yalnız seçtiğiniz yerel UTF-8 JSON veya SKILL.md · en fazla 6 KiB. Dış tanım veri olarak doğrulanır; izin veya yürütme yetkisi değildir.</p>
 {preview&&<article className="panel" aria-label="İçe aktarma önizlemesi"><h3>{preview.skill.display_name}</h3><p>{preview.skill.description||'Açıklama yok.'}</p><p>{preview.skill.skill_id} · {preview.skill.version} · Salt okunur · Yerel sonuçlar</p>
 {preview.instructions&&<pre className="instruction-preview">{preview.instructions}</pre>}
 <p>Kaynak: {preview.source_name} · Önizleme 120 saniye geçerlidir.</p><p>Girdiler: {preview.skill.inputs.map(i=>i.name).join(', ')||'Yok'}</p>
 <p>Araçlar: {preview.skill.tools.map(t=>t.tool_id).join(', ')}</p><p>Gerekli izinler: {preview.skill.required_scopes.join(', ')} · Koşullu: {preview.skill.conditional_scopes.join(', ')||'Yok'}</p>
 <p>Uyumluluk: {preview.skill.available?'Uygun':'Kullanılamıyor'}. Kabul ve etkinleştirme araç çalıştırmaz.</p>
 <details className="technical-details"><summary>İçerik hash'leri</summary><p>Manifest snapshot</p><code>{preview.skill.manifest_sha256}</code><p>Seçilen dosya</p><code>{preview.source_sha256}</code></details>
 {preview.replaces_version&&<label><input type="checkbox" checked={replace} disabled={busy} onChange={e=>setReplace(e.target.checked)}/> {preview.replaces_version} sürümünün yerine bu yeni sürümün geçmesini açıkça onaylıyorum</label>}
 <button disabled={!connected||disabled||busy||!!preview.replaces_version&&!replace} onClick={()=>void act(true)}>İçe aktarmayı kabul et</button><button disabled={busy} onClick={()=>{++epoch.current;setPreview(null);}}>Önizlemeyi kapat</button>
 <p>Kabulden sonra beceri kapalı kalır. Etkinleştirme ve plan başlatma ayrıca seçilir.</p></article>}
 {busy&&<p role="status">İçe aktarma işlemi bekleniyor…</p>}{error&&<p role="alert">{error}</p>}
 </section>;
}
export function ImportedSkillControls({skill,connected,disabled,onChanged}:{skill:Skill;connected:boolean;disabled:boolean;onChanged:()=>void}){
 const [busy,setBusy]=useState(false),[error,setError]=useState('');const flight=useRef(false),alive=useRef(true);
 useEffect(()=>{alive.current=true;return()=>{alive.current=false;}},[]);
 async function act(archive:boolean){if(flight.current||!connected||disabled)return;flight.current=true;setBusy(true);setError('');try{await changeImportedSkill(skill,archive,!skill.enabled);if(alive.current)onChanged();}catch(err){if(alive.current)setError(err instanceof Error?err.message:'Beceri durumu değiştirilemedi.');}finally{flight.current=false;if(alive.current)setBusy(false);}}
 if(skill.origin==='builtin')return null;
 return <div><p>İçe aktarılan · {skill.archived?'Arşivlendi':skill.enabled?'Etkin':'Devre dışı'} · {skill.source_name}</p>
 <button disabled={!connected||disabled||busy||skill.archived} onClick={()=>void act(false)}>{skill.enabled?'Devre dışı bırak':'Etkinleştir'}</button>
 <button disabled={!connected||disabled||busy||skill.archived} onClick={()=>void act(true)}>Arşivle</button>
 {error&&<p role="alert">{error}</p>}</div>;
}
