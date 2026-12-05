import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { existsSync, mkdtempSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';

vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
vi.mock('@tauri-apps/api/event',()=>({listen:vi.fn(async()=>()=>{})}));
vi.mock('../src/connection',()=>({backendStatus:vi.fn(async()=>({state:'ready',error_code:null})),connectionLabels:{ready:'Hazır'}}));
vi.mock('../src/voice',async original=>({...await original(),voiceStatus:vi.fn()}));
import { invoke } from '@tauri-apps/api/core';
import { voiceStatus } from '../src/voice';
import { Launcher } from '../src/Launcher';

// Real browser layout, synthetic IPC only. No NOVA process, network, mic or speaker.
// Other platforms retain jsdom tests; this check needs an existing Windows Edge.
const edge = join(process.env['ProgramFiles(x86)']??'C:/Program Files (x86)', 'Microsoft/Edge/Application/msedge.exe');
afterEach(()=>{cleanup();vi.clearAllMocks();});
it.skipIf(process.platform!=='win32'||!existsSync(edge))('launcher fits default and small viewports without hiding review or safety text',async()=>{
  const id=crypto.randomUUID();
  vi.mocked(invoke).mockImplementation(async name=>name==='launcher_snapshot'?{
    draft:'',review_id:null,review_draft:'',pending:null,reply:null,submitted:'',visible:true,error:null,last_open_ms:null,
    lifecycle:{created:1,destroyed:0,last_create_ms:null,last_destroy_ms:null},
  }:undefined);
  const view={routing:null,session_id:id,state:'reviewing',microphone_active:false,transcript:'İki artı iki kaç?',reply:'',error_code:null,message:null,volume:.7,max_seconds:15,metrics:{}};
  vi.mocked(voiceStatus).mockResolvedValue(view);
  const {container,unmount}=render(<Launcher/>);
  // Geometry acceptance, not a 1s startup SLA. Wait for the real async mock
  // handshake before measuring; keep a finite timeout on slow CI/8GB machines.
  await screen.findByText('Hazır',{}, {timeout:5000});
  await screen.findByRole('textbox',{name:'Metni düzelt'}, {timeout:5000});
  const normal=container.innerHTML;
  unmount();
  vi.mocked(voiceStatus).mockResolvedValue({...view,transcript:'TeknikTerim'.repeat(80),reply:'UzunYanıt'.repeat(80)});
  const long=render(<Launcher/>);
  await screen.findByText('Hazır',{}, {timeout:5000});
  await screen.findByRole('textbox',{name:'Metni düzelt'}, {timeout:5000});
  const variants=[{name:'normal',html:normal},{name:'long',html:long.container.innerHTML}];
  cleanup();
  const css=readFileSync(join(process.cwd(),'src/style.css'),'utf8');
  const frames=variants.flatMap(v=>[560,420,300].map(width=>({name:v.name,width,html:v.html})));
  const dir=mkdtempSync(join(tmpdir(),'nova-layout-'));
  try{
    const html=`<!doctype html><meta charset="utf-8"><body><pre id="result"></pre><script>
    const frames=${JSON.stringify(frames).replaceAll('<','\\u003c')};
    const css=${JSON.stringify(css).replaceAll('<','\\u003c')};
    Promise.all(frames.map(f=>new Promise(resolve=>{
      const frame=document.createElement('iframe');frame.style.cssText='width:'+f.width+'px;height:410px;border:0';
      frame.onload=()=>{
        const doc=frame.contentDocument, viewport=doc.documentElement.clientWidth;
        doc.querySelectorAll('details').forEach(el=>el.open=true);
        const overflow=[...doc.querySelectorAll('main *')].filter(el=>{
          const r=el.getBoundingClientRect();return r.width>0&&(r.right>viewport+1||r.left<0);
        }).map(el=>({tag:el.tagName,cls:el.className,text:el.textContent.slice(0,60),right:el.getBoundingClientRect().right}));
        const review=doc.querySelector('textarea'), safety=doc.querySelector('#voice-review-help');
        resolve({name:f.name,width:f.width,viewport,scroll:doc.documentElement.scrollWidth,overflow,
          wrap:frame.contentWindow.getComputedStyle(doc.querySelector('main')).overflowWrap,
          clipping:[doc.documentElement,doc.body,...doc.querySelectorAll('main,section,form')].filter(el=>/hidden|clip/.test(frame.contentWindow.getComputedStyle(el).overflowX)).length,
          review:review.getBoundingClientRect().width>0,safety:safety.getBoundingClientRect().height>0,
          overflowX:getComputedStyle.call(frame.contentWindow,doc.body).overflowX});
      };
      frame.srcdoc='<!doctype html><meta charset="utf-8"><style>'+css+'</style>'+f.html;
      document.body.append(frame);
    }))).then(results=>document.getElementById('result').textContent=JSON.stringify(results));
    </script>`;
    const path=join(dir,'layout.html');writeFileSync(path,html);
    const dom=execFileSync(edge,['--headless','--disable-gpu','--no-first-run','--no-default-browser-check',
      '--disable-background-networking','--disable-component-update','--disable-sync',
      '--user-data-dir='+join(dir,'profile'),'--dump-dom','--virtual-time-budget=1500',pathToFileURL(path).href],
      {encoding:'utf8',timeout:30000,windowsHide:true,stdio:['ignore','pipe','pipe'],maxBuffer:4*1024*1024});
    const parsed=new DOMParser().parseFromString(dom,'text/html');
    const results=JSON.parse(parsed.querySelector('#result').textContent);
    expect(results).toHaveLength(6);
    for(const result of results){
      expect(result.overflow,JSON.stringify(result)).toEqual([]);
      expect(result.scroll,JSON.stringify(result)).toBeLessThanOrEqual(result.viewport);
      expect(result.review).toBe(true);expect(result.safety).toBe(true);
      // Verify behavior without requiring the previous global wrapping rule.
      expect(['normal','break-word']).toContain(result.wrap);
      expect(result.clipping).toBe(0);
      expect(result.overflowX).not.toMatch(/hidden|clip/);
    }
  }finally{
    if(!dir.startsWith(join(tmpdir(),'nova-layout-')))throw new Error('Unexpected layout fixture directory');
    rmSync(dir,{recursive:true,force:true,maxRetries:10,retryDelay:100});
  }
},45000);
