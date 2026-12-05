"""En çok 24 yerel/sentetik transkripsiyon; varsayılan yalnızca plan, indirme ayrı."""
import argparse
import json
from pathlib import Path
import re
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'apps/backend/src'))
from nova.infrastructure.voice_assets import STT_CANDIDATES, verify
from nova.integrations.local_speech import LocalSpeech
from nova.domain.voice import VoiceError

PHRASES = ['İki artı iki kaç?', 'Üç artı iki kaç?', 'Dört eksi bir kaç?',
           'On beş çarpı dört kaç?', 'Yirmi iki bölü iki kaç?', 'Sıfır artı bir kaç?']


def numbers(text):
    # Yalnızca puanlama normalizasyonu; STT sonucu veya engine girdisi değiştirilmez.
    vocabulary = dict(sıfır=0, bir=1, iki=2, üç=3, dört=4, beş=5, altı=6, yedi=7, sekiz=8, dokuz=9, on=10, yirmi=20)
    tokens = re.findall(r'\w+', text.replace('İ', 'i').replace('I', 'ı').lower())
    result = []; index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.isdigit(): result.append(int(token))
        elif token in vocabulary:
            value = vocabulary[token]
            if value >= 10 and index + 1 < len(tokens) and 0 < vocabulary.get(tokens[index + 1], 99) < 10:
                index += 1; value += vocabulary[tokens[index]]
            result.append(value)
        index += 1
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--models', nargs='+', choices=list(STT_CANDIDATES), default=['tiny', 'base', 'small'])
    parser.add_argument('--beams', nargs='+', type=int, choices=[3, 5], default=[5])
    parser.add_argument('--run', action='store_true')
    args = parser.parse_args()
    if len(set(args.models)) != len(args.models) or len(set(args.beams)) != len(args.beams) or len(args.models)*len(args.beams)*len(PHRASES) > 24:
        parser.error('En fazla 24 vaka; tekrar eden model/beam yok.')
    plan = {'models':{name:{'bytes':STT_CANDIDATES[name][2], 'revision':STT_CANDIDATES[name][0]} for name in args.models},
            'cases':len(args.models)*len(args.beams)*len(PHRASES), 'beams':args.beams,
            'cpu_threads':2, 'compute_type':'int8', 'language':'tr', 'temperature':0, 'max_audio_seconds':15,
            'downloads':False, 'human_audio':False, 'default_model_changed':False}
    print(json.dumps(plan, indent=2), flush=True)
    if not args.run: return
    for name in args.models: verify('stt', name)
    import numpy as np
    import psutil
    from voice_benchmark import wer
    fixture_engine = LocalSpeech()
    event = threading.Event(); fixtures = []
    try:
        for phrase in PHRASES:
            pcm, rate = fixture_engine.synthesize(phrase, event)
            samples = np.frombuffer(pcm, dtype='<i2')
            converted = np.interp(np.arange(0, len(samples), rate/16000), np.arange(len(samples)), samples).astype('<i2')
            fixtures.append(converted.tobytes())
    finally: fixture_engine.close()
    report = dict(plan=plan, fixture_license='Piper dfki source CC BY-NC-SA 4.0; RAM only', cases=[])
    for name in args.models:
        for beam in args.beams:
            engine = LocalSpeech(stt_model=name, beam_size=beam)
            try:
                for reference, pcm in zip(PHRASES, fixtures):
                    row = dict(model=name, beam=beam, reference=reference)
                    started = time.perf_counter()
                    try:
                        actual = engine.recognize(bytearray(pcm), event)
                        row.update(transcript=actual, raw_wer=wer(reference,actual),
                                   reference_numbers=numbers(reference), recognized_numbers=numbers(actual),
                                   numbers_correct=numbers(reference)==numbers(actual))
                    except VoiceError as error: row['error_code'] = error.code
                    family = [psutil.Process()] + psutil.Process().children(recursive=True)
                    row.update(seconds=round(time.perf_counter()-started,4),
                               rss_mib=round(sum(p.memory_info().rss for p in family if p.is_running())/1048576,2))
                    report['cases'].append(row); print(json.dumps(row,ensure_ascii=True),flush=True)
            finally: engine.close()
    output = Path(__file__).resolve().parents[1] / '.nova-smoke/phase06/stt-compare.json'
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Rapor: .nova-smoke/phase06/stt-compare.json')


if __name__ == '__main__': main()
