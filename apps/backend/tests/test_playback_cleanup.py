"""Gerçek playback script/pipe/process; LocalAudio fake, fiziksel aygıt açılmaz."""
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from nova.domain.voice import VoiceError
from nova.infrastructure.resource_journal import ResourceJournal
from nova.integrations.local_playback import LocalPlayback
from nova.integrations.local_speech import LocalSpeech


@pytest.fixture
def playback_child(monkeypatch):
    real = subprocess.Popen
    children = []
    mode = ['ok']
    root = Path(__file__).resolve().parents[3]
    # Actual production one-shot script is run; only its audio port is fake.
    code = '''import sys,runpy,time
sys.path.insert(0,sys.argv[1]+'/apps/backend/src')
class DenyAudio:
    def find_spec(self,name,*args):
        if name in ('sounddevice','pyaudio','soundcard'):raise RuntimeError('NO_HARDWARE')
sys.meta_path.insert(0,DenyAudio())
import nova.integrations.local_audio as audio
mode=sys.argv[2]
class FakeAudio:
    def __init__(self,**kw):pass
    def play(self,pcm,rate,volume,cancel,on_started):
        on_started()
        if mode=='request_hang':
            while True:time.sleep(.05)
        return dict(completed=True,frames=len(pcm)//2+(1 if mode=='invalid' else 0),device_id=3)
    def inputs(self):return dict(devices=[],error_code=None)
    def outputs(self):return dict(devices=[],error_code=None)
audio.LocalAudio=FakeAudio
runpy.run_path(sys.argv[1]+'/scripts/playback_worker.py',run_name='__main__')
if mode=='eof_hang':
    while True:time.sleep(.05)
if mode=='nonzero':raise SystemExit(7)
'''
    def spawn(args,**kwargs):
        assert str(args[-1]).endswith('playback_worker.py')
        child=real([getattr(sys,'_base_executable',sys.executable),'-I','-S','-u','-c',code,str(root),mode[0]],**kwargs)
        children.append(child)
        return child
    monkeypatch.setattr(subprocess,'Popen',spawn)
    journal=ResourceJournal(system=lambda:dict(utc_ms=1),process=lambda pid:dict(valid=False))
    playback=LocalPlayback();playback.journal=journal
    yield playback,journal,children,mode
    for child in children:
        if child.poll() is None:child.kill();child.wait(timeout=3)


def play(playback):
    return playback.play(b'\0\x10'*100,22050,.7,threading.Event(),lambda:None,3,None)


def test_successful_production_script_request_exits_cleanly_after_eof(playback_child):
    playback,journal,children,_=playback_child
    assert play(playback)==dict(completed=True,frames=100,device_id=3)
    rows=journal.view()['events']
    assert any(e['event']=='request_end' and e['operation']=='playback' for e in rows)
    exit_event=[e for e in rows if e['event']=='exit'][-1]
    assert exit_event['exit_code']==0 and exit_event['forced'] is False
    assert exit_event['ack'] is None  # Actual playback protocol has no shutdown ACK.
    assert children[0].poll()==0
    codes=[e['error_code'] for e in rows]
    assert 'PLAYBACK_EOF_SENT' in codes and 'PLAYBACK_READERS_STOPPED' in codes


@pytest.mark.parametrize('mode',['eof_hang','nonzero'])
def test_completed_playback_does_not_hide_failed_cleanup(playback_child,mode):
    playback,journal,children,config=playback_child;config[0]=mode
    with pytest.raises(VoiceError) as error:
        play(playback)
    assert error.value.code=='OUTPUT_UNAVAILABLE'
    row=[e for e in journal.view()['events'] if e['event']=='exit'][-1]
    assert row['exit_code']!=0 and row['forced'] is (mode=='eof_hang')
    assert row['ack'] is None and children[0].poll() is not None
    assert row['error_code']=='PLAYBACK_CLOSE_FAILED'


def test_invalid_completed_payload_still_forces_stop(playback_child):
    playback,journal,children,mode=playback_child;mode[0]='invalid'
    with pytest.raises(VoiceError):play(playback)
    row=[e for e in journal.view()['events'] if e['event']=='exit'][-1]
    assert row['forced'] is True and children[0].poll() is not None


@pytest.mark.parametrize('cancelled',[False,True])
def test_request_timeout_and_cancel_remain_forced_not_graceful(playback_child,cancelled):
    _,journal,children,mode=playback_child;mode[0]='request_hang'
    # Cancel is triggered by a received event, not a 200ms process-start race.
    engine=LocalSpeech(timeout=5 if cancelled else .2,worker_kind='playback',journal=journal)
    cancel=threading.Event()
    def event(message):
        if cancelled:cancel.set()
    try:
        with pytest.raises(VoiceError) as error:
            engine._request('playback',dict(device_id=3,identity=None,pcm='ABAAEA==',rate=22050,volume=.7),cancel,on_event=event)
        assert error.value.code==('VOICE_CANCELLED' if cancelled else 'PLAYBACK_TIMEOUT')
        row=[e for e in journal.view()['events'] if e['event']=='exit'][-1]
        assert row['forced'] and row['ack'] is None and children[0].poll() is not None
    finally:engine.close()


def test_repeated_completed_playback_has_one_child_per_request_and_no_retry(playback_child):
    playback,journal,children,_=playback_child
    for _ in range(3):assert play(playback)['completed']
    assert len(children)==3 and all(c.poll()==0 for c in children)
    assert len([e for e in journal.view()['events'] if e['event']=='request_start'])==3


def test_eof_completion_is_not_available_for_cached_speech_worker():
    engine=LocalSpeech()
    with pytest.raises(ValueError):engine.close(graceful=True)
    assert engine.process is None
