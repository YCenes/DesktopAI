import {afterEach,expect,it,vi} from 'vitest';
import {cleanup,render,screen} from '@testing-library/react';
import {existsSync,mkdtempSync,readFileSync,writeFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {execFileSync} from 'node:child_process';
vi.mock('../src/applicationPermissions',async original=>({...await original(),applicationPermissions:vi.fn(async()=>({app_id:'windows.notepad',name:'Not Defteri',source:'managed',source_path:'C:/synthetic/'+'LongDirectory'.repeat(12)+'/application-permissions.sqlite3',read_only:false,revision:1,enabled:true,stored_sha256:'a'.repeat(64),identity_status:'verified',verification:{path:'C:/Windows/System32/notepad.exe',sha256:'a'.repeat(64),identity:'b'.repeat(64),publisher:'Microsoft Corporation'},error_code:null,task_approval_required:true}))}));
import {ApplicationPermissionPanel} from '../src/ApplicationPermissionPanel';
const edge=join(process.env['ProgramFiles(x86)']??'C:/Program Files (x86)','Microsoft/Edge/Application/msedge.exe');
afterEach(cleanup);
it.skipIf(process.platform!=='win32'||!existsSync(edge))('sentetik izin kartı gerçek Edge 320/540/900px yerleşiminde taşmaz',async()=>{
  const rendered=render(<ApplicationPermissionPanel connected onPolicyChanged={()=>{}}/>);
  await screen.findByText('Microsoft Corporation');
  const markup='<main>'+rendered.container.innerHTML+'</main>';
  const css=readFileSync(join(process.cwd(),'src/style.css'),'utf8');
  const dir=mkdtempSync(join(tmpdir(),'can-permission-layout-'));
  try{
    const html=`<!doctype html><meta charset="utf-8"><pre id="result"></pre><script>
    const markup=${JSON.stringify(markup).replaceAll('<','\\u003c')},css=${JSON.stringify(css).replaceAll('<','\\u003c')};
    Promise.all([320,540,900].map(width=>new Promise(resolve=>{
      const f=document.createElement('iframe');f.style.cssText='width:'+width+'px;height:1000px;border:0';
      f.onload=()=>{const d=f.contentDocument,v=d.documentElement.clientWidth;
        const overflow=[...d.querySelectorAll('main *')].filter(el=>{const r=el.getBoundingClientRect();return r.width>0&&(r.right>v+1||r.left<0);}).map(el=>el.tagName+':'+el.className);
        resolve({width,viewport:v,scroll:d.documentElement.scrollWidth,overflow,clipped:[...d.querySelectorAll('main,section,article')].some(el=>/hidden|clip/.test(f.contentWindow.getComputedStyle(el).overflowX))});};
      f.srcdoc='<!doctype html><meta charset="utf-8"><style>'+css+'</style>'+markup;document.body.append(f);
    }))).then(v=>document.getElementById('result').textContent=JSON.stringify(v));</script>`;
    const file=join(dir,'layout.html');writeFileSync(file,html);
    const dom=execFileSync(edge,['--headless','--disable-gpu','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--user-data-dir='+join(dir,'profile'),'--dump-dom','--virtual-time-budget=1500',pathToFileURL(file).href],{encoding:'utf8',timeout:30000,windowsHide:true,stdio:['ignore','pipe','pipe'],maxBuffer:4*1024*1024});
    const results=JSON.parse(new DOMParser().parseFromString(dom,'text/html').querySelector('#result').textContent);
    expect(results).toHaveLength(3);
    for(const r of results){expect(r.overflow,JSON.stringify(r)).toEqual([]);expect(r.scroll).toBeLessThanOrEqual(r.viewport);expect(r.clipped).toBe(false);}
  }finally{
    const target=resolve(dir),base=resolve(tmpdir())+(process.platform==='win32'?'\\':'/');
    if(!target.startsWith(base)||!target.substring(base.length).startsWith('can-permission-layout-'))throw new Error('Unexpected fixture path');
    rmSync(target,{recursive:true,force:true,maxRetries:10,retryDelay:100});
  }
},45000);
