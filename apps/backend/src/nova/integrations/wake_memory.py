"""Sadece sayısal, kendi uygulama ağacına sınırlı memory-pressure snapshot'ı."""
from pathlib import Path
import time
from nova.integrations.wake_poc import ROOT


def memory_resources(speech, wake_worker):
    import psutil
    result=dict(sampled_utc_ms=time.time_ns()//1000000,scope='unavailable',tree_rss_mib=None,
                backend_rss_mib=None,speech_rss_mib=None,wake_rss_mib=None,processes=0,partial_processes=0,
                whisper='unknown',piper='unknown',speech_worker_alive=None)
    status=getattr(speech,'model_status',lambda:{})()
    for key in ('whisper','piper'):
        value=status.get(key,'unknown')
        result[key]=value if value in ('not_loaded','loading','loaded','unknown') else 'unknown'
    result['speech_worker_alive']=status.get('speech_worker_alive')
    def rss(process):
        if process is None:return 0.
        try:
            if process.poll() is not None:return 0.
            return psutil.Process(process.pid).memory_info().rss/1048576
        except (psutil.Error,AttributeError):return None
    result['speech_rss_mib']=rss(getattr(speech,'process',None) or getattr(speech,'status_process',None))
    result['wake_rss_mib']=rss(getattr(wake_worker,'process',None))
    try:
        backend=psutil.Process()
        result['backend_rss_mib']=backend.memory_info().rss/1048576
        root=backend
        result['scope']='backend_tree'
        try:
            parent=backend.parent()
            hosts=[ROOT/'apps/desktop/src-tauri/target'/mode/'nova-desktop.exe' for mode in ('debug','release')]
            if parent and Path(parent.exe()).resolve() in [p.resolve() for p in hosts]:
                root=parent;result['scope']='desktop_tree'
        except psutil.Error:result['partial_processes']+=1
        try:family=[root,*root.children(recursive=True)]
        except psutil.Error:family=[root];result['partial_processes']+=1
        total=0
        deadline=time.monotonic()+.05
        for i,process in enumerate(family):
            if i>=64 or time.monotonic()>deadline:
                result['partial_processes']+=len(family)-i;break
            try:total+=process.memory_info().rss;result['processes']+=1
            except psutil.Error:result['partial_processes']+=1
        result['tree_rss_mib']=total/1048576
    except psutil.Error:result['partial_processes']+=1
    return result
