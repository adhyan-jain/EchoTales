import os
import subprocess
import sys
from pathlib import Path

from scripts.ceiling.klein_probe import TABLE, TABLE_SHA256, validate


def test_frozen_table():
    rows = validate(TABLE)
    assert len(rows) == 16 and len(TABLE_SHA256) == 64
    assert [r['seed'] for r in rows] == list(range(42101, 42109)) + list(range(42201, 42209))


def test_dry_run_and_missing_weights(tmp_path):
    script = Path(__file__).with_name('klein_probe.py')
    env = {**os.environ, 'ECHOTALES_KLEIN_DIR': str(tmp_path / 'missing')}
    assert subprocess.run([sys.executable, str(script), '--dry-run'], env=env, check=False).returncode == 0
    result = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True, check=False)
    assert result.returncode != 0 and str(tmp_path / 'missing') in result.stderr


def test_encode_releases_before_cache_clear():
    import gc
    import weakref

    from scripts.ceiling.klein_probe import encode_then_unload

    events = []

    class Parameter:
        pass

    class Encoder:
        def __init__(self):
            self.parameter = Parameter()

        def parameters(self):
            return [self.parameter]

    class Embedding:
        def detach(self):
            return self

        def cpu(self):
            events.append('cpu')
            return self

    encoder = Encoder()
    ref = weakref.ref(encoder.parameter)
    holder = [encoder]
    del encoder

    def encode(model, tokenizer, prompt):
        events.append(prompt)
        return Embedding()

    def clear():
        gc.collect()
        assert ref() is None
        events.append('clear')

    result = encode_then_unload([{'prompt': 'first'}, {'prompt': 'second'}], holder.pop(), None, encode, clear)
    assert len(result) == 2
    assert events == ['first', 'cpu', 'second', 'cpu', 'clear']


def test_picks_sorted_and_missing(tmp_path):
    import json

    import pytest

    from scripts.ceiling.klein_probe import picks_for_probe

    with pytest.raises(FileNotFoundError, match='missing'):
        picks_for_probe(tmp_path / 'missing')
    (tmp_path / 'picks.json').write_text(json.dumps({'z': 'z.png', 'a': 'a.png', 'b': 'b.png'}))
    assert [p.name for p in picks_for_probe(tmp_path)] == ['a.png', 'b.png', 'z.png']


def test_guard_aborts_and_writes_on_threshold():
    from scripts.ceiling.klein_probe import ResourceGuard

    samples = iter([{'vram_mib': 10, 'swap_kib': 0, 'process_swap_kib': 0},
                    {'vram_mib': 7681, 'swap_kib': 0, 'process_swap_kib': 0}])
    manifest = {}
    writes = []
    guard = ResourceGuard(manifest, lambda: writes.append(manifest.copy()), sampler=lambda: next(samples))
    assert guard.check()
    assert not guard.check()
    assert writes[-1]['status'] == 'aborted'
    assert '7680' in writes[-1]['reason']


def test_process_tree_swap_and_guard(tmp_path):
    from scripts.ceiling.klein_probe import ResourceGuard, process_swap_kib

    def process(pid, swap, children=''):
        task = tmp_path / str(pid) / 'task' / str(pid)
        task.mkdir(parents=True, exist_ok=True)
        (task.parent.parent / 'status').write_text(f'Name:\ttest\nVmSwap:\t{swap} kB\n')
        (task / 'children').write_text(children)

    process(1, 100, '2')
    process(2, 200, '3 999')
    process(3, 300)
    assert process_swap_kib(tmp_path, 1) == 600
    samples = iter([
        {'vram_mib': 10, 'swap_kib': 1000, 'process_swap_kib': process_swap_kib(tmp_path, 1)},
        {'vram_mib': 10, 'swap_kib': 999999, 'process_swap_kib': 600 + 256 * 1024},
        {'vram_mib': 10, 'swap_kib': 0, 'process_swap_kib': 601 + 256 * 1024},
    ])
    manifest = {}
    writes = []
    guard = ResourceGuard(manifest, lambda: writes.append(manifest.copy()), sampler=lambda: next(samples))
    assert guard.check() and guard.check()
    assert manifest['resources']['swap_kib'] == 999999
    assert not guard.check()
    assert manifest['process_swap_baseline_kib'] == 600
    assert '256 MiB' in writes[-1]['reason']


def test_no_forbidden_offload_calls():
    content = Path(__file__).with_name('klein_probe.py').read_text()
    for forbidden in ('enable_model_cpu_offload', 'enable_sequential_cpu_offload', 'device_map'):
        assert forbidden not in content


def test_explicit_recipe(monkeypatch):
    import torch

    from scripts.ceiling.klein_probe import render_klein

    class Generator:
        def manual_seed(self, seed):
            return seed

    class Embedding:
        def to(self, device):
            return self

    class Pipe:
        def __call__(self, **kwargs):
            assert kwargs['num_inference_steps'] == 4
            assert kwargs['guidance_scale'] == 1.0
            assert kwargs['image'] == ['ref']
            return type('Result', (), {'images': ['result']})()

    monkeypatch.setattr(torch, 'Generator', lambda device: Generator())
    assert render_klein(Pipe(), Embedding(), ['ref'], {'seed': 1}, 1024, 1024) == 'result'


def test_encoder_source_requires_explicit_fallback(tmp_path):
    import pytest

    from scripts.ceiling.klein_probe import encoder_source

    with pytest.raises(FileNotFoundError, match='allow-onthefly-quant'):
        encoder_source(tmp_path, 'bnb4')
    assert encoder_source(tmp_path, 'bnb4', True) == 'onthefly'
    (tmp_path / 'encoder_bnb4').mkdir()
    assert encoder_source(tmp_path, 'bnb4', True) == 'prequantized'
    assert encoder_source(tmp_path, 'qwen3-4b-gguf') == 'qwen3-4b-gguf'


def test_manifest_records_selected_encoder(tmp_path, monkeypatch):
    import json

    import pytest

    from scripts.ceiling import klein_probe

    (tmp_path / 'encoder_bnb4').mkdir()
    monkeypatch.setenv('ECHOTALES_KLEIN_DIR', str(tmp_path))
    monkeypatch.setattr(klein_probe, 'picks_for_probe', lambda _: [Path('a'), Path('b'), Path('c')])
    monkeypatch.setattr(sys, 'argv', ['klein_probe', '--smoke', '--out', str(tmp_path / 'out')])

    class StopGuard:
        def __init__(self, *args):
            raise RuntimeError('stop before GPU work')

    monkeypatch.setattr(klein_probe, 'ResourceGuard', StopGuard)
    with pytest.raises(RuntimeError, match='stop before GPU work'):
        klein_probe.main()
    manifest = json.loads((tmp_path / 'out/manifest.json').read_text())
    assert manifest['encoder_source'] == 'prequantized'
    assert manifest['probe_id'] == 'Q2b'


def test_bnb_loader_uses_selected_checkpoint(tmp_path, monkeypatch):
    import types

    from scripts.ceiling import klein_probe

    calls = []

    class Encoder:
        def eval(self):
            return self

    class Loader:
        @classmethod
        def from_pretrained(cls, path, **kwargs):
            calls.append((path, kwargs))
            return Encoder()

    class Tokenizer:
        @classmethod
        def from_pretrained(cls, path, **kwargs):
            return object()

    transformers = types.ModuleType('transformers')
    transformers.AutoTokenizer = Tokenizer
    transformers.BitsAndBytesConfig = lambda **kwargs: kwargs
    transformers.Qwen3ForCausalLM = Loader
    diffusers = types.ModuleType('diffusers')
    diffusers.Flux2KleinPipeline = object
    monkeypatch.setitem(sys.modules, 'transformers', transformers)
    monkeypatch.setitem(sys.modules, 'diffusers', diffusers)
    monkeypatch.setattr(klein_probe, 'encode_then_unload', lambda *args: [])
    klein_probe.encode_prompts([], tmp_path, 'bnb4', 'prequantized')
    klein_probe.encode_prompts([], tmp_path, 'bnb4', 'onthefly')
    assert calls[0][0] == str(tmp_path / 'encoder_bnb4')
    assert 'quantization_config' not in calls[0][1]
    assert calls[1][0] == str(tmp_path / 'base/text_encoder')
    assert calls[1][1]['quantization_config']['bnb_4bit_quant_type'] == 'nf4'
