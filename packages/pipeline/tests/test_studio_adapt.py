from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from echotales.core.models import Job
from echotales.core.store import Store
from echotales.pipeline import jobs, paths, webview_server


@pytest.mark.parametrize('backend', ['stub', 'klein'])
def test_adapt_job_isolated_and_offline(tmp_path, monkeypatch, backend):
    calls = []
    monkeypatch.setattr(jobs.subprocess, 'run', lambda command, **kwargs: calls.append((command, kwargs)) or SimpleNamespace(returncode=0))
    store = Store(tmp_path / 'test.db')
    job = Job(job_id='job', novel_id='synthetic', kind='adapt', created_at=time.time())
    store.add_job(job)
    jobs.run_job(store, job, {'chapter': 1, 'quality': 'preview', 'backend': backend, 'format': 'both', 'resume': True,
                              'corrections_path': str(tmp_path / 'review.jsonl')})
    command, kwargs = calls[0]
    assert ('systemd-run' in command) == (backend != 'stub')
    assert '--resume' in command and '--storyboard' not in command
    assert command[command.index('--corrections') + 1] == str(tmp_path / 'review.jsonl')
    assert kwargs['env']['HF_HUB_OFFLINE'] == '1'
    assert store.get_job('job').status.value == 'SUCCEEDED'
    store.close()


@pytest.mark.parametrize("relative_root", [False, True])
def test_adaptation_output_lists_only_rendered_exports(tmp_path, monkeypatch, relative_root):
    monkeypatch.chdir(tmp_path)
    novel_root = Path("data/synthetic") if relative_root else tmp_path / "data/synthetic"
    monkeypatch.setattr(paths, "novel_root", lambda novel_id: novel_root)
    version = novel_root / "adaptations/ch1/v1"
    comic = version / "comic"
    webtoon = version / "webtoon"
    comic.mkdir(parents=True)
    webtoon.mkdir()
    png = comic / "0001.png"
    cbz = comic / "comic.cbz"
    webtoon_png = webtoon / "0001.png"
    unlisted = comic / "0002.png"
    for file in (png, cbz, webtoon_png, unlisted):
        file.write_bytes(b"synthetic")
    outside = novel_root / "private.png"
    outside.write_bytes(b"private")
    (comic / "linked.png").symlink_to(outside.resolve())
    manifest = {
        "status": "complete",
        "source_verification": "verified",
        "visual_verification": "unverified",
        "factual_visual_audit_status": "checked",
        "factual_visual_audit": {"status": "checked", "rows": [
            {"panel_id": "p1", "status": "checklist_pass"},
            {"panel_id": "p2", "status": "checklist_mismatch"},
            {"panel_id": "p3", "status": "abstained"},
        ]},
        "exports": {"formats": {
            "comic": {"paths": [str(png), str(cbz), str(comic / "linked.png"), str(outside)]},
            "webtoon": {"paths": [str(webtoon_png)]},
        }},
    }
    (version / "manifest.json").write_text(json.dumps(manifest))
    unfinished = novel_root / "adaptations/ch1/v2"
    (unfinished / "comic").mkdir(parents=True)
    pending = unfinished / "comic/0001.png"
    pending.write_bytes(b"pending")
    (unfinished / "manifest.json").write_text(json.dumps({
        "status": "rendering", "exports": {"formats": {"comic": {"paths": [str(pending)]}}},
    }))
    entries = webview_server._list_output("synthetic")["kinds"]["adaptations"]
    assert {entry["path"] for entry in entries} == {
        "adaptations/ch1/v1/comic/0001.png", "adaptations/ch1/v1/comic/comic.cbz",
        "adaptations/ch1/v1/webtoon/0001.png",
    }
    assert all(entry["source_verification"] == "verified" for entry in entries)
    assert all(entry["factual_visual_audit_status"] == "checked" for entry in entries)
    assert all(entry["factual_visual_check_count"] == 3 for entry in entries)
    assert all(entry["factual_visual_mismatch_count"] == 1 for entry in entries)
    assert all(entry["factual_visual_abstention_count"] == 1 for entry in entries)
    for entry in entries:
        assert webview_server._resolve_output_path("synthetic", entry["path"]).is_file()
    for file in (unlisted, pending, version / "manifest.json", comic / "linked.png"):
        with pytest.raises(ValueError):
            webview_server._resolve_output_path("synthetic", str(file.relative_to(novel_root)))
