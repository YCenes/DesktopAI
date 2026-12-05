import {it,expect} from 'vitest';
import {renderToStaticMarkup} from 'react-dom/server';
import {existsSync,mkdtempSync,readFileSync,writeFileSync,rmSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {PlanStep} from '../src/PlanStep';
const edge='C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
it.skipIf(!existsSync(edge))('real Edge keeps the complete plan vertical at 420/680/1280 including expanded child details',()=>{
 const root=resolve(process.cwd(),'../..');
 const data=JSON.parse(execFileSync(join(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python'),[join(root,'apps/backend/tests/plan_contract_fixture.py')],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:131072}));
 const plan=data.plans[0];
 const markup=renderToStaticMarkup(<main className="app-content"><section id="plan-panel"><h2>Plan oluştur</h2><p>Adımları inceleyin. Önizleme ölçüm başlatmaz.</p><form><label>Plan hedefi<input value={plan.spec.goal} readOnly/></label><button>Planı önizle</button></form><article aria-label="Seçili plan"><h3>{plan.spec.goal}</h3><ol className="plan-steps">{plan.spec.steps.map((s,i)=><PlanStep key={s.step_id} spec={s} step={plan.steps[i]} index={i}/>)}</ol></article></section></main>);
 const css=readFileSync(join(process.cwd(),'src/style.css'),'utf8');const dir=mkdtempSync(join(tmpdir(),'can-plan-layout-'));
 try{
  const html=`<!doctype html><meta charset="utf-8"><pre id="results"></pre><script>
  Promise.all([420,680,1280].map(width=>new Promise(resolve=>{
   const frame=document.createElement('iframe');frame.style.cssText='width:'+width+'px;height:1000px;border:0';
   frame.onload=()=>{const doc=frame.contentDocument;doc.querySelectorAll('details').forEach(d=>d.open=true);const win=frame.contentWindow,v=doc.documentElement.clientWidth;
    resolve({width,v,scroll:doc.documentElement.scrollWidth,display:win.getComputedStyle(doc.querySelector('#plan-panel')).display,steps:[...doc.querySelectorAll('.plan-step')].map(el=>el.getBoundingClientRect().width),clip:[...doc.querySelectorAll('section,article')].some(el=>/hidden|clip/.test(win.getComputedStyle(el).overflowX))});};
   frame.srcdoc='<!doctype html><meta charset="utf-8"><style>'+${JSON.stringify(css).replaceAll('<','\\u003c')}+'</style>'+${JSON.stringify(markup).replaceAll('<','\\u003c')};document.body.append(frame);
  }))).then(rows=>document.getElementById('results').textContent=JSON.stringify(rows));</script>`;
  const file=join(dir,'plan.html');writeFileSync(file,html);
  const dom=execFileSync(edge,['--headless','--disable-gpu','--no-first-run','--disable-background-networking','--disable-sync','--user-data-dir='+join(dir,'profile'),'--dump-dom','--virtual-time-budget=1500',pathToFileURL(file).href],{encoding:'utf8',timeout:30000,windowsHide:true,maxBuffer:4*1024*1024,stdio:['ignore','pipe','pipe']});
  const rows=JSON.parse(new DOMParser().parseFromString(dom,'text/html').querySelector('#results').textContent);
  expect(rows).toHaveLength(3);for(const r of rows){expect(r.display).toBe('block');expect(r.scroll,JSON.stringify(r)).toBeLessThanOrEqual(r.v);expect(r.steps).toHaveLength(4);expect(Math.min(...r.steps)).toBeGreaterThan(250);expect(r.clip).toBe(false);}
 }finally{const target=resolve(dir),base=resolve(tmpdir());if(!target.startsWith(base)||!target.substring(base.length+1).startsWith('can-plan-layout-'))throw Error('Unexpected temporary fixture path');rmSync(target,{recursive:true,force:true,maxRetries:10,retryDelay:100});}
},45000);
