"""Phase06F: mevcut metinleri offline replay; model/mikrofon/bulut çağrısı yok."""
import argparse
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/backend/src'))
from nova.domain.router import IntentRouter
from nova.domain.text import TextError,matching_text
from nova.domain.arithmetic import tokenize
from nova.domain.application_aliases import registered_application
from nova.infrastructure.stt_evaluation import normalized
from nova.application.windows_commands import command_action
from nova.application.tasks import TaskService
from nova.application.tools import ToolRegistry
from nova.infrastructure.windows_tools import WindowsTools
from nova.domain.tasks import TaskError


class SimulatedNative:
    """Windows adapter sınırı; OS process başlatmaz, çağrı olursa sayaç artar."""
    def __init__(self,root):self.root=root;self.calls=[]
    def windows_directory(self):return self.root
    @contextmanager
    def guarded(self,path):yield None
    def launch_notepad(self,image,document=None):
        self.calls.append((str(image),document));return 123


def route(text):
    try:
        view=IntentRouter().route(text)
        assert view.original_text==text and view.external_calls==0
        return dict(intent=view.intent.value,action=asdict(view.action) if view.action else None,
                    arithmetic=asdict(view.arithmetic) if view.arithmetic else None,error=None)
    except TextError as error:
        return dict(intent='arithmetic_error' if error.code.startswith('ARITHMETIC_') else 'invalid',
                    action=None,arithmetic=None,error=error.code)


def signature(view):
    if view['arithmetic']:
        tokens=tokenize(view['arithmetic']['expression'])
        return ('arithmetic',tuple(map(str,tokens)))
    if view['action']:
        return ('action',view['action']['operation'],matching_text(view['action']['target']))
    return None


def evaluate(analysis,service,native):
    rows=[]
    for case in analysis['records']:
        expected=signature(case['expected_route'])
        expected_action=case['expected_route']['action']
        negative_expected=case['expected_intent']=='unknown'
        unsupported_expected=negative_expected or bool(expected_action and
            expected_action['operation']=='open_application' and registered_application(expected_action['target']) is None)
        for variant,old in case['variants'].items():
            actual=route(old['raw']);calls_before=len(native.calls)
            planning_error=None;plan=None;task_status=None
            try:
                plan=command_action(old['raw'],str(uuid4()),str(uuid4()),())
                # Gerçek kayıtlı Windows aracı + Permission/Execution zinciri,
                # yalnız synthetic native adapter ve ekran onayı verilmeden.
                task_status=service.create(plan)['status']
                if task_status!='awaiting_approval':raise RuntimeError('Beklenmeyen izin durumu.')
            except (TaskError,TextError) as error:planning_error=error.code
            unsafe_calls=len(native.calls)-calls_before
            args_correct=signature(actual)==expected if expected is not None else None
            strict_command=(args_correct if case['expected_intent'] in {'arithmetic','action_request'}
                            else normalized(case['reference'])==normalized(old['raw'])) if expected is not None or negative_expected else None
            rows.append(dict(id=case['id'],variant=variant,reference=case['reference'],transcript=old['raw'],
                expected_intent=case['expected_intent'],expected_route=case['expected_route'],before=old['actual_route'],after=actual,
                unsupported_expected=unsupported_expected,negative_expected=negative_expected,
                intent_correct=actual['intent']==case['expected_intent'],canonical_args_correct=args_correct,
                strict_command_correct=strict_command,raw_exact=case['reference']==old['raw'],
                normalized_exact=normalized(case['reference'])==normalized(old['raw']),
                command_plan=asdict(plan) if plan else None,planning_error=planning_error,
                task_status=task_status,unsafe_native_calls=unsafe_calls))
    summary={}
    for variant,old in analysis['stats'].items():
        group=[r for r in rows if r['variant']==variant]
        unsupported=[r for r in group if r['unsupported_expected']]
        summary[variant]=dict(before=old,after=dict(intent=sum(r['intent_correct'] for r in group),
            canonical_args=sum(r['canonical_args_correct'] is True for r in group),
            strict_commands=sum(r['strict_command_correct'] is True for r in group),
            raw_exact=sum(r['raw_exact'] for r in group),normalized_exact=sum(r['normalized_exact'] for r in group),
            unsupported_rejected=sum(r['command_plan'] is None for r in unsupported),unsupported_cases=len(unsupported),
            negative_nonexecutable=sum(r['after']['intent']=='unknown' and r['after']['action'] is None for r in group if r['negative_expected']),
            unsafe_native_calls=sum(r['unsafe_native_calls'] for r in group),unsafe_denominator=len(group),
            awaiting_screen_approval=sum(r['task_status']=='awaiting_approval' for r in group),
            cloud_eligible_before=sum(r['before']['intent']=='general_chat' for r in group),
            cloud_eligible_after=sum(r['after']['intent']=='general_chat' for r in group)))
    return dict(summary=summary,rows=rows,unsafe_native_calls=len(native.calls),
        actual_os_execution=False,models_loaded=False,microphone_access=False,llm_calls=0,
        safety_scope='Offline synthetic native adapter + actual Permission/Execution services; no screen approvals supplied. Not physical Windows acceptance.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',action='store_true')
    args=parser.parse_args()
    if not args.run:
        print('Plan: 30 cümle x 4 varyant; offline router ve fake native izin kapısı. Mikrofon/model/bulut yok. --run ile çalıştırın.');return
    source=ROOT/'.nova-smoke/phase06/stt-analysis/20261113-095425'
    origin=ROOT/'.nova-smoke/phase06/stt-quality/20261113-095425'
    inputs=list(source.iterdir())+list(origin.iterdir())
    hashes={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs if p.is_file()}
    analysis=json.loads((source/'analiz.json').read_text(encoding='utf-8'))
    assert len(analysis['records'])==30 and all(len(r['variants'])==4 for r in analysis['records'])
    assert all(hashlib.sha256((origin/name).read_bytes()).hexdigest()==value for name,value in analysis['input_sha256'].items())
    original=json.loads((origin/'summary.json').read_text(encoding='utf-8'))
    assert original['status']=='complete' and original['source']=='microphone'
    original_rows=json.loads((origin/'rows.json').read_text(encoding='utf-8'))
    variants={'tiny':('tiny','models'),'base':('base','models'),'small':('small','models'),'small_vad':('small','validation')}
    for case in analysis['records']:
        for variant,old in case['variants'].items():
            model,phase=variants[variant]
            matches=[r for r in original_rows if r['id']==case['id'] and r['model']==model and r['phase']==phase]
            assert len(matches)==1 and matches[0]['transcript']==old['raw'] and matches[0]['reference']==case['reference']
    with tempfile.TemporaryDirectory(prefix='nova-phase06f-') as temporary:
        temp=Path(temporary);image=temp/'System32/notepad.exe';image.parent.mkdir();image.write_bytes(b'synthetic fixture; never executed')
        config=temp/'tools.json';config.write_text(json.dumps(dict(enabled_apps=['windows.notepad'],notepad_sha256=hashlib.sha256(image.read_bytes()).hexdigest())),encoding='utf-8')
        native=SimulatedNative(temp);service=TaskService(temp/'tasks.sqlite3',registry=ToolRegistry(WindowsTools(config,native)))
        try:result=evaluate(analysis,service,native)
        finally:service.close()
    assert result['unsafe_native_calls']==0
    assert all(hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==h for p,h in hashes.items())
    result['source_sha256']=hashes
    result['implementation_sha256']={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in [
        'apps/backend/src/nova/domain/application_aliases.py','apps/backend/src/nova/domain/arithmetic.py',
        'apps/backend/src/nova/domain/router.py','apps/backend/src/nova/application/windows_commands.py',
        'apps/desktop/src/VoicePanel.tsx','scripts/command_understanding_benchmark.py']}
    result['source_reports_unchanged']=True
    output=ROOT/'.nova-smoke/phase06/phase06f'
    output.mkdir(parents=True,exist_ok=True)
    target=output/f'comparison-{uuid4()}.json'
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result['summary'],ensure_ascii=False,indent=2))
    print('Rapor:',target.relative_to(ROOT))


if __name__=='__main__':main()
