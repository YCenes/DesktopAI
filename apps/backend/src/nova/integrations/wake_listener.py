"""Sabit child transport'u. Audio backend RAM'inden dışarı çıkmaz; sadece durum/event IPC."""
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

from nova.integrations.wake_poc import ROOT
from nova.infrastructure.resource_journal import note
import time


def available_memory_mib():
    import psutil
    return psutil.virtual_memory().available/1048576


class WakeListener:
    def __init__(self, generation, device, identity=None, check_only=False, journal=None,native_diagnostic=None):
        self.journal = journal
        note(journal, 'wake', 'create_begin', operation='wake')
        self.events=queue.Queue(maxsize=32)
        self.tail=bytearray()
        self.ack=False
        self.error=False
        self.closed=False
        self.stage='starting'
        env={k:os.environ[k] for k in ('SystemRoot','WINDIR','TEMP','TMP') if k in os.environ}
        env.update(PATH=str(Path(env.get('SystemRoot',r'C:\Windows'))/'System32') if sys.platform=='win32' else '/usr/bin:/bin',
                   OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',HF_HUB_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
        script='wake_listener_worker.py'
        if native_diagnostic is not None:
            from nova.integrations.kws_native_diagnostic import validate_plan,safe_directory
            if not validate_plan(native_diagnostic):raise ValueError('Diagnostic planı geçersiz.')
            try:safe_directory(native_diagnostic['run_id'],create=True)
            except MemoryError:raise
            except Exception:
                native_diagnostic=None
                note(journal,'wake','stage',operation='wake',error_code='KWS_NATIVE_DIAGNOSTIC_EXPORT_FAILED')
            else:
                env['NOVA_KWS_NATIVE_DIAGNOSTIC_CHILD']='1';script='wake_native_diagnostic_worker.py'
        self.process=subprocess.Popen([getattr(sys,'_base_executable',sys.executable),'-I','-S','-u',str(ROOT/'scripts'/script)],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=ROOT,env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
        note(journal, 'wake', 'created', pid=self.process.pid, operation='wake')
        def read():
            try:
                while line:=self.process.stdout.readline(4097):
                    if len(line)>4096 or not line.endswith(b'\n'): raise ValueError()
                    item=json.loads(line)
                    if item.get('generation')!=generation: raise ValueError()
                    if item.get('event')=='native_diagnostic':
                        from nova.integrations.kws_native_diagnostic import valid_metadata
                        if native_diagnostic is None or not valid_metadata(item,generation):raise ValueError()
                        self.native_diagnostic_summary=item
                        code={'active':'KWS_NATIVE_DIAGNOSTIC_ACTIVE','exported':'KWS_NATIVE_DIAGNOSTIC_EXPORTED','failed':'KWS_NATIVE_DIAGNOSTIC_EXPORT_FAILED'}[item['status']]
                        note(journal,'wake','stage',pid=self.process.pid,operation='wake',error_code=code)
                        continue
                    if item.get('event')=='audio_diagnostic':
                        from nova.domain.kws_audio import valid_sample
                        if set(item)!={'event','generation','audio'} or not valid_sample(item['audio']):raise ValueError()
                        note(journal,'wake','stage',pid=self.process.pid,operation='wake',audio=item['audio'])
                        continue  # Diagnostic,32-event handoff queue'suna girmez.
                    if item.get('event') in ('ready','listening','detected'):
                        self.stage=item['event']
                        note(journal, 'wake', item['event'], pid=self.process.pid, operation='wake')
                    if item['event']=='shutdown_ready': self.ack=True
                    elif item['event']=='error':
                        from nova.integrations.wake_listener_worker import ERROR_CODES
                        code=item.get('code')
                        note(journal,'wake','stage',pid=self.process.pid,operation='wake',
                             error_code=code if code in ERROR_CODES else 'KWS_CHILD_ERROR_UNKNOWN')
                        self.error=True;self.events.put_nowait(item)
                    elif item['event'] not in ('released',): self.events.put_nowait(item)
            except Exception:
                self.error=True
                note(journal,'wake','stage',pid=self.process.pid,operation='wake',error_code='KWS_EVENT_READER_FAILED')
        def errors():
            try:
                while chunk:=self.process.stderr.read(1024):
                    self.tail.extend(chunk)
                    if len(self.tail)>16384: del self.tail[:-16384]
            except (OSError,ValueError):
                self.error=True
                note(journal,'wake','stage',pid=self.process.pid,operation='wake',error_code='KWS_STDERR_READER_FAILED')
        self.readers=[threading.Thread(target=f,daemon=True) for f in (read,errors)]
        for t in self.readers:t.start()
        config=dict(generation=generation,device=device,identity=identity,check_only=check_only)
        if native_diagnostic is not None:config['diagnostic']=native_diagnostic
        self._write(json.dumps(config).encode()+b'\n')

    def _write(self, data):
        self.process.stdin.write(data);self.process.stdin.flush()

    def ping(self):
        if not self.exited(): self._write(b'ping\n')

    def poll(self):
        result=[]
        while not self.events.empty():result.append(self.events.get_nowait())
        if self.error and not any(e.get('event')=='error' for e in result):
            raise RuntimeError('Wake worker hatası')
        return result

    def exited(self): return self.process.poll() is not None

    def close(self):
        if self.closed:return self.outcome
        started = time.monotonic()
        stage=getattr(self,'stage','unknown')
        self._mark({'starting':'KWS_CLOSE_BEFORE_READY','ready':'KWS_CLOSE_AFTER_READY',
                    'listening':'KWS_CLOSE_WHILE_LISTENING','detected':'KWS_CLOSE_AFTER_DETECTION'}.get(stage,'KWS_CLOSE_STAGE_UNKNOWN'))
        note(getattr(self,'journal',None), 'wake', 'exit_begin', pid=getattr(self.process,'pid',None), operation='wake')
        forced=False
        try:
            try:self._write(b'stop\n')
            except (OSError,ValueError):self._mark('KWS_STOP_WRITE_FAILED')
            try:self.process.stdin.close()  # EOF before wait: buffered stdin teardown yarışını önler.
            except (OSError,ValueError):self.error=True;self._mark('KWS_EOF_FAILED')
            try:self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                forced=True
                self._mark('KWS_CLOSE_TIMEOUT')
                try:self.process.kill();self.process.wait(timeout=2)
                except (OSError,subprocess.TimeoutExpired):self.error=True
        finally:
            for t in self.readers:t.join(1)
            if all(not t.is_alive() for t in self.readers):
                for pipe in (self.process.stdout,self.process.stderr):pipe.close()
        code=self.process.returncode
        self._mark('KWS_READERS_STOPPED' if all(not t.is_alive() for t in self.readers) else 'KWS_READERS_STILL_ACTIVE',exited=code is not None)
        self.outcome=dict(exit_code=code,forced=forced,shutdown_ack=self.ack,
                          successful=code==0 and self.ack and not forced and not self.error and all(not t.is_alive() for t in self.readers))
        self.closed=True
        note(getattr(self,'journal',None), 'wake', 'exit', pid=getattr(self.process,'pid',None), operation='wake', exit_code=code,
             forced=forced, ack=self.ack, duration_ms=(time.monotonic()-started)*1000,exited=code is not None)
        return self.outcome

    def _mark(self,code,exited=False):
        note(getattr(self,'journal',None),'wake','stage',pid=getattr(self.process,'pid',None),
             operation='wake',error_code=code,exited=exited)
