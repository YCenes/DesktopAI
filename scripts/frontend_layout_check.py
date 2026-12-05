"""Finite, isolated Edge rendering of the actual React UI with synthetic IPC.

Requires the dev server on127.0.0.1:1430 and frontend_preview_data.py.
Never starts CAN, a microphone, speaker, tool, cloud provider or user browser profile.
"""
import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

def run():
    parser=argparse.ArgumentParser();parser.add_argument('--run',action='store_true');parser.add_argument('--pages',nargs='+',default=['assistant','tasks','history','permissions','voice','settings','developer']);parser.add_argument('--widths',nargs='+',type=int,default=[420,680,1280]);args=parser.parse_args()
    if not args.run:parser.error('Explicit --run required')
    if not set(args.pages)<=set(['assistant','tasks','history','permissions','voice','settings','developer']) or not set(args.widths)<={420,680,1280}:parser.error('Unsupported fixture page/width')
    root=Path(__file__).resolve().parents[1]
    edge=Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')
    if not edge.is_file():raise SystemExit('Edge unavailable; no native-browser layout PASS')
    folder=root/'.nova-smoke/frontend-redesign'/datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    folder.mkdir(parents=True,exist_ok=False);results=[]
    for width in args.widths:
        for page in args.pages:
            with tempfile.TemporaryDirectory(prefix='can-layout-') as profile:
                target=Path(profile).resolve();assert target.parent==Path(tempfile.gettempdir()).resolve() and target.name.startswith('can-layout-')
                url=f'http://127.0.0.1:1430/dev/layout.html?width={width}&page={page}'
                if page=='tasks':url+='&focus=plan'
                command=[str(edge),'--headless','--disable-gpu','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-sync','--disable-extensions','--force-device-scale-factor=1',f'--window-size={max(width+50,550)},1100','--user-data-dir='+profile,'--screenshot='+str(folder/f'{page}-{width}.png'),'--dump-dom','--virtual-time-budget=7000',url]
                output=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',timeout=35)
                match=re.search(r'<script id="layout-result" type="application/json">(.*?)</script>',output.stdout)
                if not match:raise RuntimeError('Rendered layout did not become ready: '+page+' '+str(output.returncode))
                result=json.loads(match[1]);result['requested_width']=width
                result['pass']=result['scroll']<=result['width'] and not result['overflow'] and not result['blockedWrites']
                if page=='tasks':result['pass']=result['pass'] and result['planLayout']=='block' and result['planWidth']>=250 and min(result['stepWidths'],default=0)>=250
                results.append(result);print(json.dumps(result,ensure_ascii=True),flush=True)
    report=dict(kind='actual React / synthetic read-only IPC / native Edge browser preview; not Tauri acceptance',css_sha256=hashlib.sha256((root/'apps/desktop/src/style.css').read_bytes()).hexdigest(),results=results)
    (folder/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Report: '+str(folder/'report.json'),flush=True)
    if not all(r['pass'] for r in results):raise SystemExit(1)

if __name__=='__main__':run()
