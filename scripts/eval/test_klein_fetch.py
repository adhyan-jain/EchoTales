import json
import sys
import types

from scripts.eval import klein_fetch


def test_fetch_pins_and_manifest(tmp_path, monkeypatch):
    names = klein_fetch.BASE_FILES | {'tokenizer/tokenizer.json', 'text_encoder/model-00001.safetensors',
                                     'text_encoder/model-00002.safetensors',
                                     'text_encoder/model.safetensors.index.json'}
    calls = []

    class Api:
        def list_repo_files(self, repo, revision):
            assert (repo, revision) == (klein_fetch.BASE, klein_fetch.BASE_REV)
            return list(names)

    def download(repo_id, filename, revision, local_dir):
        calls.append((repo_id, filename, revision))
        path = local_dir / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'test')
        return str(path)

    monkeypatch.setitem(sys.modules, 'huggingface_hub', types.SimpleNamespace(HfApi=Api, hf_hub_download=download))
    monkeypatch.setattr(klein_fetch.shutil, 'disk_usage', lambda _: types.SimpleNamespace(free=20_000_000_000))
    records = klein_fetch.fetch(tmp_path)
    assert len(records) == len(names) + 2
    assert all(r['size'] == 4 and len(r['sha256']) == 64 for r in records)
    assert json.loads((tmp_path / 'manifest.json').read_text())['files'] == records
    assert (klein_fetch.GGUF, klein_fetch.GGUF_FILE, klein_fetch.GGUF_REV) in calls
