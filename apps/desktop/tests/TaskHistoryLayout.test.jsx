import { expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { WindowsTaskHistory, TaskDetails } from '../src/WindowsTaskHistory';

const edge=join(process.env['ProgramFiles(x86)']??'C:/Program Files (x86)','Microsoft/Edge/Application/msedge.exe');
// Static synthetic fixtures only: no CAN host, IPC, microphone, speaker or provider.
it.skipIf(process.platform!=='win32'||!existsSync(edge))('gerçek Edge yerleşiminde dar görünümde ayrıntılar taşmaz veya gizlenmez',()=>{
  const task={api_version:'1',simulated:false,external_calls:0,
    action:{task_id:'00000000-0000-0000-0000-000000000001',action_id:'00000000-0000-0000-0000-000000000002',tool_id:'windows.web_search',arguments:{query:'TeknikTerim'.repeat(20)},scope:'windows.web'},
    status:'unknown',error_code:'OUTCOME_UNKNOWN',result:null,approval:null,
    events:[{sequence:1,kind:'task_created',status:'queued',created_at:1}]};
  const markup=renderToStaticMarkup(<main>
    <WindowsTaskHistory tasks={[task]} connected loaded loading={false} stale={false} busy={false} error="" onRefresh={()=>{}} onApproval={()=>{}}/>
    <TaskDetails task={task} canNavigate={false} onApproval={()=>{}}/>
  </main>);
  const css=readFileSync(join(process.cwd(),'src/style.css'),'utf8');
  const dir=mkdtempSync(join(tmpdir(),'can-task-layout-'));
  try{
    const html=`<!doctype html><meta charset="utf-8"><pre id="result"></pre><script>
    const markup=${JSON.stringify(markup).replaceAll('<','\\u003c')};
    const css=${JSON.stringify(css).replaceAll('<','\\u003c')};
    Promise.all([320,540,900].map(width=>new Promise(resolve=>{
      const frame=document.createElement('iframe');frame.style.cssText='width:'+width+'px;height:1000px;border:0';
      frame.onload=()=>{
        const doc=frame.contentDocument,v=doc.documentElement.clientWidth;
        const overflow=[...doc.querySelectorAll('main *')].filter(el=>{const r=el.getBoundingClientRect();return r.width>0&&(r.right>v+1||r.left<0);}).map(el=>el.tagName+':'+el.className);
        const clipped=[...doc.querySelectorAll('main,section,article')].some(el=>/hidden|clip/.test(frame.contentWindow.getComputedStyle(el).overflowX));
        resolve({width,viewport:v,scroll:doc.documentElement.scrollWidth,overflow,clipped,detail:doc.querySelector('article').getBoundingClientRect().width});
      };
      frame.srcdoc='<!doctype html><meta charset="utf-8"><style>'+css+'</style>'+markup;document.body.append(frame);
    }))).then(results=>document.getElementById('result').textContent=JSON.stringify(results));</script>`;
    const file=join(dir,'layout.html');writeFileSync(file,html);
    const dom=execFileSync(edge,['--headless','--disable-gpu','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--user-data-dir='+join(dir,'profile'),'--dump-dom','--virtual-time-budget=1500',pathToFileURL(file).href],{encoding:'utf8',timeout:30000,windowsHide:true,stdio:['ignore','pipe','pipe'],maxBuffer:4*1024*1024});
    const results=JSON.parse(new DOMParser().parseFromString(dom,'text/html').querySelector('#result').textContent);
    expect(results).toHaveLength(3);
    for(const result of results){
      expect(result.overflow,JSON.stringify(result)).toEqual([]);
      expect(result.scroll).toBeLessThanOrEqual(result.viewport);
      expect(result.clipped).toBe(false);expect(result.detail).toBeGreaterThan(0);
    }
  }finally{
    const target=resolve(dir),base=resolve(tmpdir())+ (process.platform==='win32'?'\\':'/');
    if(!target.startsWith(base)||!target.substring(base.length).startsWith('can-task-layout-'))throw new Error('Unexpected fixture path');
    rmSync(target,{recursive:true,force:true,maxRetries:10,retryDelay:100});
  }
},45000);
