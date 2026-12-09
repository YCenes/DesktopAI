import {useEffect,useRef,useState} from 'react';
import type {McpRoute} from './routing';
import {githubState,githubPreview,githubSubmit,type GithubState,type GithubPreview} from './githubMcp';
import {mcpState,mcpPreview,mcpSubmit,type McpState,type McpPreview} from './mcp';
import {GithubResult} from './GithubPanel';
import {McpResult} from './McpPanel';
import type {TaskView} from './tasks';
import {TextProcessingError} from './text';

export function mcpReadiness(route:McpRoute,state:GithubState|McpState):string|null {
 const remote=route.tool_id.startsWith('mcp.github.');
 if(remote&&'credential_ready' in state&&!state.credential_ready)return 'GitHub credential kurulumu gerekli. Token değerini sohbet içinde paylaşmayın.';
 if(!state.server_admitted)return 'İlgili bağlantı profilini Ayarlar → Bağlantılar bölümünde açıkça kabul edin.';
 if(!state.connected)return remote?'GitHub bağlantısını açıkça kurun; başka bağlantı açıksa önce kapatın.':'Yerel CAN destek bağlantısını açıkça kurun; başka bağlantı açıksa önce kapatın.';
 if(!state.discovered)return 'Bağlantı uyumluluğunu doğrulayıp araçları açıkça keşfedin.';
 const tool=state.tools.find(t=>t.tool_id===route.tool_id);
 if(!tool?.discovered)return 'Bu araç keşfedilmedi. Bağlantılar bölümünü kontrol edin.';
 if(!tool.admitted)return 'Bu aracı açıkça kabul edin.';
 if(!tool.enabled)return 'Bu aracı açıkça etkinleştirin.';
 if(!state.permission_enabled)return remote?'GitHub salt okunur dış veri aktarımı oturum iznini açıkça verin.':'Yerel destek oturum iznini açıkça verin.';
 if(remote&&'repositories' in state&&!state.repositories.includes(`${route.parameters.owner}/${route.parameters.repo}`))return 'Repository artık izinli listede değil. Yeni hedef seçimi gerekli.';
 return null;
}
export function AssistantMcp({connected,route}:{connected:boolean;route:McpRoute}) {
 const remote=route.tool_id.startsWith('mcp.github.');
 const [readiness,setReadiness]=useState<string|null>('Bağlantı durumu kontrol ediliyor…'),[preview,setPreview]=useState<GithubPreview|McpPreview|null>(null),[result,setResult]=useState<TaskView|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const active=useRef(false),generation=useRef(0);
 const [attempted,setAttempted]=useState(false);
 const identity=JSON.stringify(route);
 useEffect(()=>{setAttempted(false);setResult(null);setError('');},[identity]);
 const inspect=async()=>mcpReadiness(route,remote?await githubState():await mcpState());
 useEffect(()=>{const g=++generation.current;setBusy(false);setPreview(null);setReadiness('Bağlantı durumu kontrol ediliyor…');if(connected)void inspect().then(v=>{if(g===generation.current)setReadiness(v);}).catch(()=>{if(g===generation.current)setReadiness('Bağlantı durumu okunamadı. Bağlantıları kontrol edip durumu yenileyin.');});return()=>{++generation.current;};},[connected,identity]);
 async function work(action:(g:number)=>Promise<void>){if(active.current||!connected)return;active.current=true;setBusy(true);setError('');const g=generation.current;try{await action(g);}catch(e){if(g===generation.current){setPreview(null);setError(e instanceof TextProcessingError?`${e.error_code}: ${e.message}`:'İstek tamamlanamadı. Otomatik tekrar yapılmadı.');}}finally{active.current=false;if(g===generation.current)setBusy(false);}}
 const title=route.tool_id.endsWith('list_issues')?'GitHub issue listesini getir':route.tool_id.endsWith('list_pull_requests')?'GitHub pull request listesini getir':route.tool_id.endsWith('get_topic')?'Yerel destek bilgisini getir':'Yerel destek konularını listele';
 return <section className="routing-proposal" aria-label="Asistan bağlantı isteği"><h3>{title}</h3>
 <p>Salt okunur · {remote?`${route.parameters.owner}/${route.parameters.repo} → GitHub`:'CAN örnek destek kataloğu · gerçek sistem ölçümü değildir.'}</p>
 <p>{remote?`Durum: ${String(route.parameters.state)} · İlk sayfa, en fazla ${String(route.parameters.perPage)} kayıt. GitHub oturum izni gerekir; sonuç yerel geçmişte saklanır.`:`Konu: ${String(route.parameters.topic_id??route.parameters.category)}. Yerel destek oturum izni gerekir.`}</p>
 {route.tool_id.endsWith('list_pull_requests')&&<p>Pull request listeleme native kabulü henüz doğrulanmadı.</p>}
 {readiness&&<p role="status">{readiness}</p>}<a href="#connections">Bağlantıları ve izinleri aç</a>{' '}
 <button disabled={!connected||busy} onClick={()=>void work(async g=>{const next=await inspect();if(g===generation.current){setPreview(null);setReadiness(next);}})}>Bağlantı durumunu yenile</button>
 <details><summary>İstek ayrıntıları</summary><p>{route.tool_id}</p><pre>{JSON.stringify(route.parameters,null,2)}</pre><p>{remote?'https://api.githubcopilot.com/mcp/readonly · mcp.github.read':'Yerel stdio · mcp.can_help.read'}</p></details>
 <button disabled={!connected||busy||readiness!==null||!!preview||attempted} onClick={()=>void work(async g=>{const next=await inspect();if(g!==generation.current)return;setReadiness(next);if(next)return;const p=remote?await githubPreview(route.tool_id.endsWith('list_issues')?'list_issues':'list_pull_requests',route.parameters):await mcpPreview(route.tool_id.endsWith('get_topic')?'get_topic':'search_topics',route.parameters);if(g===generation.current)setPreview(p);})}>İsteği önizle</button>
 {preview&&<div><p>Henüz araç çalışmadı. Önizleme 120 saniye geçerli; izin ve bağlantı gönderimde tekrar kontrol edilir. Bulut modele veri gönderilmez.</p><pre>{JSON.stringify(preview.arguments.parameters,null,2)}</pre><button disabled={!connected||busy||attempted} onClick={()=>void work(async g=>{const p=preview;setPreview(null);setAttempted(true);const task=remote?await githubSubmit(p.ticket,crypto.randomUUID()):await mcpSubmit(p.ticket,crypto.randomUUID());if(g===generation.current)setResult(task);})}>Açıkça gönder ve sonucu getir</button></div>}
 {attempted&&!result&&!busy&&error&&<p>Gönderim tekrar edilmedi. Sonuç belirsiz olabileceğinden yeni istekten önce görev geçmişini kontrol edin.</p>}
 {error&&<p role="alert">{error}</p>}{result&&(remote?<GithubResult task={result}/>:<McpResult task={result}/>)}
 </section>;
}
