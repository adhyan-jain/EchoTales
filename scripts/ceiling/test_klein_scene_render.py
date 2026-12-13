import json
import subprocess
import sys

from scripts.ceiling.klein_scene_render import plan


def fixtures(tmp_path):
    chars = {}
    for name in ('Ann', 'Ann Lee', 'Bob', 'Cara'):
        path = tmp_path / (name + '.png')
        path.write_bytes(name.encode())
        chars[name] = str(path)
    characters = tmp_path / 'chars.json'
    characters.write_text(json.dumps(chars))
    prompts = tmp_path / 'prompts.jsonl'
    prompts.write_text('\n'.join(json.dumps(row) for row in [
        {'panel_id': 'one', 'prompt': 'ANN LEE greets Bob and Cara.'},
        {'panel_id': 'two', 'prompt': 'A landscape.'},
        {'panel_id': 'three', 'prompt': 'Ann watches.'},
    ]))
    return prompts, characters


def test_matching_limit_and_seeds(tmp_path):
    prompts, characters = fixtures(tmp_path)
    jobs = plan(prompts, characters)
    row, paths = jobs[0]
    assert [p.name for p in paths] == ['Ann Lee.png', 'Cara.png']
    assert len(row['references']) == 2
    assert len(row['dropped_references']) == 1
    assert len(jobs[1][1]) == 0
    assert jobs[1][0]['references'] == []
    assert [r['seed'] for r, _ in jobs] == [r['seed'] for r, _ in plan(prompts, characters)]
    assert jobs[0][0]['seed'] != plan(prompts, characters, seed_base=7001)[0][0]['seed']
    assert len(plan(prompts, characters, max_panels=2)) == 2


def test_dry_run_without_torch(tmp_path):
    prompts, characters = fixtures(tmp_path)
    out = tmp_path / 'out'
    code = ("import sys; from scripts.ceiling.klein_scene_render import main; "
            "main(sys.argv[1:]); assert 'torch' not in sys.modules")
    subprocess.run([sys.executable, '-c', code, '--prompts', str(prompts), '--characters',
                    str(characters), '--out', str(out), '--dry-run', '--max-panels', '2'], check=True)
    manifest = json.loads((out / 'manifest.json').read_text())
    assert manifest['status'] == 'planned'
    assert len(manifest['panels']) == 2


def test_render_sequence_with_mocked_helpers(tmp_path, monkeypatch):
    import types

    from scripts.ceiling import klein_scene_render as renderer

    prompts, characters = fixtures(tmp_path)
    calls = []
    fake_torch = types.SimpleNamespace(cuda=types.SimpleNamespace(synchronize=lambda: None))
    monkeypatch.setitem(sys.modules, 'torch', fake_torch)

    class FakeImage:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def convert(self, mode):
            return self

        def resize(self, size, resampling):
            return self

        def save(self, path):
            path.write_bytes(b'invented')

    image = types.SimpleNamespace(open=lambda path: FakeImage(),
                                  Resampling=types.SimpleNamespace(LANCZOS=1))
    monkeypatch.setitem(sys.modules, 'PIL', types.SimpleNamespace(Image=image))
    monkeypatch.setattr(renderer.klein_probe, 'encoder_source', lambda *args: 'prequantized')
    monkeypatch.setattr(renderer.klein_probe, 'encode_prompts',
                        lambda rows, *args: calls.append('encode') or [None] * len(rows))
    monkeypatch.setattr(renderer.klein_probe, 'load_klein', lambda root: calls.append('load'))
    monkeypatch.setattr(renderer.klein_probe, 'render_klein',
                        lambda *args: calls.append('render') or FakeImage())
    monkeypatch.setattr(renderer.klein_probe, 'sample_resources', lambda: {'vram_mib': 100})

    class Guard:
        def __init__(self, manifest, write, sampler):
            self.sampler = sampler

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def check(self):
            self.sampler()
            return True

    monkeypatch.setattr(renderer.klein_probe, 'ResourceGuard', Guard)
    out = tmp_path / 'rendered'
    renderer.main(['--prompts', str(prompts), '--characters', str(characters),
                   '--out', str(out), '--max-panels', '1'])
    assert calls == ['encode', 'load', 'render']
    manifest = json.loads((out / 'manifest.json').read_text())
    assert manifest['status'] == 'complete'
    assert manifest['panels'][0]['peak_vram_mib'] == 100
    assert (out / 'one.png').read_bytes() == b'invented'
