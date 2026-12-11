"""The 2026-12-11 e2e baseline tooling (scripts/eval/e2e_dump.py, e2e_check.py) on a stub DB; no GPU, no LLM."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from echotales.core.enums import Prominence
from echotales.core.models import DiscoursePosition, Self
from echotales.core.store import Store

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts" / "eval"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_dump_writes_sections_and_leaves_the_source_untouched(tmp_path) -> None:
    db = tmp_path / "n.db"
    store = Store(db)
    store.add_novel("n", "N", "x", "epub")
    store.add_self(Self(id="n:self:a", novel_id="n", canonical_label="Alice", prominence=Prominence.RECURRING,
                        first_attested_pos=DiscoursePosition(chapter=1, offset=0)))
    store.conn.commit()
    store.conn.close()
    before = db.read_bytes()
    path = _load("e2e_dump").dump(db, "n", 1, tmp_path / "out")
    doc = json.loads(path.read_text())
    assert doc["entities"][0]["label"] == "Alice"
    assert "n:self:a" in doc["state_of"]
    for key in ("aliases", "attributes", "claims", "scene_graph", "stage_run"):
        assert key in doc
    assert db.read_bytes() == before
    assert not (tmp_path / "out" / ".dump_copy.db").exists()


def test_check_reports_missing_then_ok(tmp_path) -> None:
    chk = _load("e2e_check")
    vdir = tmp_path / "data" / "novels" / "RI" / "panels" / "ch1" / "v1"
    vdir.mkdir(parents=True)
    res = chk.check("RI", 1, vdir, tmp_path)
    assert not any(res.values())
    (vdir / "run_stats.json").write_text("{}")
    assert chk.check("RI", 1, vdir, tmp_path)["version/run_stats.json"]
