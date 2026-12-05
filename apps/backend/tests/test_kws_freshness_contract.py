"""Dev sözleşme aracının güvenlik/raporlama testleri; native kalite kabulü değildir."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pytest


@pytest.fixture
def harness():
    path = Path(__file__).resolve().parents[3] / 'scripts/kws_freshness_contract.py'
    spec = importlib.util.spec_from_file_location('contract_harness', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Engine:
    def __init__(self, detection_frame=None):
        self.frames = 0
        self.blocks = []
        self.resets = 0
        self.native_resets = 0
        self.detection_frame = detection_frame
        self.kws = SimpleNamespace(reset_stream=self.native_reset)
        self.stream = object()

    def reset(self):
        self.resets += 1

    def native_reset(self, stream):
        assert stream is self.stream
        self.native_resets += 1

    def feed(self, samples):
        self.blocks.append(samples.copy())
        previous = self.frames
        self.frames += len(samples)
        if self.detection_frame is not None and previous < self.detection_frame <= self.frames:
            return [dict(keyword='NOT_EXPORTED', token_timestamps=[.12, .24])]
        return []


def test_cli_default_never_initializes_models_or_synthetic_audio(harness, monkeypatch, capsys):
    monkeypatch.setattr('sys.argv', ['contract'])
    monkeypatch.setattr(harness, 'run', lambda: pytest.fail('model'))
    monkeypatch.setattr(harness, 'synth_child', lambda: pytest.fail('synthesis'))
    harness.main()
    assert '--run' in capsys.readouterr().out


def test_fixture_order_and_every_sample_are_preserved(harness):
    clip = np.arange(641, dtype=np.float32)
    engine = Engine()
    row = harness.trace_case(engine, clip, .02)
    expected = np.concatenate((np.zeros(320, np.float32), clip, np.zeros(16000, np.float32)))
    assert np.array_equal(np.concatenate(engine.blocks), expected)
    assert row['input_frames'] == len(expected)
    assert max(map(len, engine.blocks)) <= 320
    assert engine.resets == 1 and engine.native_resets == 0


def test_explicit_native_reset_is_not_misreported_as_stream_recreation(harness):
    engine = Engine()
    row = harness.trace_case(engine, np.zeros(320, np.float32), .02, reset=True)
    assert engine.resets == 1 and engine.native_resets == 1
    assert row['explicit_native_reset'] is True


@pytest.mark.parametrize('boundary,expected', [(640, False), (960, True)])
def test_replay_label_tracks_detection_call_not_keyword_origin(harness, boundary, expected):
    # Bu etiket kaynak-token freshness kanıtı olarak kullanılmamalı.
    engine = Engine(detection_frame=960)
    row = harness.trace_case(engine, np.zeros(320, np.float32), .02, split=boundary)
    assert row['detections'][0]['replay'] is expected
    assert row['detections'][0]['token_timestamps_s'] == [.12, .24]
    assert 'NOT_EXPORTED' not in json.dumps(row)


def test_report_preserves_raw_relative_time_without_silent_offset_correction(harness):
    first = harness.trace_case(Engine(960), np.zeros(320, np.float32), .02)
    later = harness.trace_case(Engine(16000), np.zeros(320, np.float32), 1.)
    assert first['detections'][0]['token_timestamps_s'] == later['detections'][0]['token_timestamps_s']
    assert first['source_fixture_start_s'] != later['source_fixture_start_s']


def test_result_retention_is_bounded(harness):
    class Flood(Engine):
        def feed(self, samples):
            return [dict(keyword='NOT_EXPORTED', token_timestamps=[.1])]
    with pytest.raises(ValueError, match='RESULT_LIMIT'):
        harness.trace_case(Flood(), np.zeros(320, np.float32), .02)


def test_hardware_guard_rejects_audio_sdk_imports(harness):
    from nova.integrations.kws_offline_profile import HardwareImportBlocker
    guard = HardwareImportBlocker()
    for name in ('sounddevice', 'pyaudio', 'soundcard'):
        with pytest.raises(RuntimeError, match='HARDWARE_IMPORT_FORBIDDEN'):
            guard.find_spec(name)
