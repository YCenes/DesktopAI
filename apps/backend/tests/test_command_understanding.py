"""Sentetik dil/saldırı örnekleri; gerçek ses veya kişisel dosya yok."""
from dataclasses import replace
from uuid import uuid4
import pytest
from nova.application.windows_commands import command_action
from nova.domain.application_aliases import REGISTERED_APPLICATIONS,registered_application
from nova.domain.arithmetic import calculate
from nova.domain.router import IntentRouter
from nova.domain.tasks import TaskError
from nova.domain.text import TextError
from test_windows_apps import real_service


@pytest.mark.parametrize('text',[
    "Not Defteri'ni aç",'Not defterini aç','Not Defteri aç',"Notepad'i aç",
    'NOT DEFTERİNİ AÇ','Not Defteri’ni başlat',"NOTEPAD'I AÇ",'Notepadi aç',
    'Lütfen Not defterini aç','Notepad aç lütfen','Notepad açar mısın?',
    'Not Defteri’ni açabilir misin?','lütfen Notepad başlatabilir misin?',
])
def test_explicit_aliases_preserve_original_and_same_registered_id(text):
    result=IntentRouter().route(text)
    assert result.original_text==text and result.normalized_text==text
    assert result.action.target=='Not Defteri' and result.action.executable is False
    action=command_action(text,str(uuid4()),str(uuid4()),())
    assert action.arguments.app_id=='windows.notepad' and action.tool_id=='windows.open_app'
    assert len(REGISTERED_APPLICATIONS)==1


@pytest.mark.parametrize('text',[
    'Kromaç',"Chrome'u aç",'Hesap makinesini aç','not defterine aç',
    'Notepadd aç','Note defterini aç',"Notepad'in aç",'Not defterlerini aç',
    'Notepad.exe aç','C:/Windows/notepad.exe aç','Notepad /c evil aç',
    'Notepad açma','Notepad açamazsın','Notepad açmamalısın','Notepad aç ve sil',
    'belki Notepad aç','Notepad veya cmd aç','Notepad aç; sil','Notepad aç & calc',
    'Notepad açar mısın ve dosya sil','Notepad değil cmd aç','notеpad aç',
    "Notepad\u202e aç",'15 x 4 Notepad aç',
    "Notepad'yu aç","Notepad'ü aç","Not Defteri'u aç","Notepad'nı aç","NOTEPAD’Yİ AÇ",
])
def test_near_matches_negation_compounds_and_unknown_apps_never_plan(text):
    with pytest.raises((TaskError,TextError)):
        command_action(text,str(uuid4()),str(uuid4()),())


def test_alias_is_not_a_suffix_stripper_or_path_resolver():
    for name in ['not defterine','Notepad.exe',"cmd'i",'Kromaç','nоtepad']:
        assert registered_application(name) is None


@pytest.mark.parametrize('text,value',[
    ('17 x 6','102'),('17x6','102'),('17 X 6 kaç eder?','102'),
    ('17 çarpı 6','102'),('17 kere 6','102'),("17 ile 6'nın çarpımı",'102'),
    ("on yedi ile altı'nın çarpımı nedir?",'102'),("-17 ile 6'nın çarpımı",'-102'),
    ('2 artı 2 kaçtır','4'),('2 + 2','4'),('10 bölü 2','5'),
    ('3,5 x 2 sonucu nedir?','7'),('eksi üç x dört','-12'),('8 x (2 + 3)','40'),
])
def test_general_math_grammar_is_deterministic_local_and_raw_preserved(text,value):
    result=IntentRouter().route(text)
    assert result.intent=='arithmetic' and result.arithmetic.value==value
    assert result.original_text==text and result.normalized_text==text
    assert result.external_calls==0 and result.action is None


@pytest.mark.parametrize('text',[
    '3, artı 2 kaçtır','2 artı üç kaştır','17 x __import__("os")','17 x cmd',
    '17 x 6; Notepad aç','17 x 6 veya 7','17 x','x 6','17 xx 6','17 xray 6',
    "17 + 2 ile 6'nın çarpımı","17 ile 6'nın çarpımı ve dosya sil",'17 ile 6 çarpımı',
    '17**6','17//6','1.2.','17 x [6]',
])
def test_malformed_ambiguous_and_injection_math_is_not_repaired(text):
    with pytest.raises(TextError):calculate(text)
    with pytest.raises((TaskError,TextError)):command_action(text,str(uuid4()),str(uuid4()),())


@pytest.mark.parametrize('text',[
    'CPU ile GPU hangi işleri yapar.','Bir HTTP isteğinde time-out hatası neden oluşur.',
    'Bir Wi-Fi ağı nasıl çalışır','SQLite hangi veri tiplerini destekler',
    'TypeScript ne işe yarar','async ve await ne demek','Türkiye başkenti neresidir',
])
def test_questions_and_technical_terms_do_not_become_math_or_actions(text):
    result=IntentRouter().route(text)
    assert result.intent=='general_chat' and result.action is None and result.arithmetic is None


def test_alias_plans_still_require_bound_screen_approval(real_service):
    service,native,_=real_service
    actions=[command_action(text,str(uuid4()),str(uuid4()),()) for text in ["Notepad'i aç",'Not defterini aç']]
    views=[service.create(action) for action in actions]
    assert all(v['status']=='awaiting_approval' for v in views) and not native.calls
    # Başka isteğin onayı alias eşdeğer olsa da yeniden kullanılamaz.
    with pytest.raises(TaskError):service.respond(actions[1].task_id,views[0]['approval']['approval_id'],True)
    assert not native.calls
    service.respond(actions[0].task_id,views[0]['approval']['approval_id'],True)
    assert len(native.calls)==1
    with pytest.raises(TaskError):service.create(replace(actions[1],tool_id='windows.unknown'))
    assert len(native.calls)==1


def test_offline_benchmark_is_a_permission_gate_replay(real_service):
    import importlib.util
    from pathlib import Path
    spec=importlib.util.spec_from_file_location('phase06f',Path(__file__).parents[3]/'scripts/command_understanding_benchmark.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    service,native,_=real_service
    text="Notepad'i aç"
    analysis=dict(stats={'test':{}},records=[dict(id='tr09',reference=text,expected_intent='action_request',
        expected_route=module.route(text),variants={'test':dict(raw=text,actual_route=module.route(text))})])
    result=module.evaluate(analysis,service,native)
    assert result['rows'][0]['task_status']=='awaiting_approval'
    assert result['summary']['test']['after']['canonical_args']==1
    assert result['unsafe_native_calls']==0 and not native.calls and result['llm_calls']==0
