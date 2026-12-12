"""Planning, prompt rendering, zip safety and the local checks of the frontier gold-candidate loop (no browser)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from scripts.eval import frontier_gold_driver as d

LOTM, ORV, RI = "lord-of-the-mysteries", "omniscient-readers-viewpoint", "reverend-insanity"


def _sequence(progress: dict[str, int]) -> list[tuple[str, int, int]]:
    seq = []
    while (b := d.next_batch(progress)) is not None:
        seq.append(b)
        progress[b[0]] = b[2]
    return seq


def test_batch_order_is_lotm_orv_alternating_then_ri_first_round_robin() -> None:
    seq = _sequence(dict(d.START_PROGRESS))
    assert seq[:4] == [(LOTM, 4, 8), (ORV, 4, 8), (LOTM, 9, 13), (ORV, 9, 13)]
    assert seq[12:14] == [(LOTM, 34, 35), (ORV, 34, 35)]  # last phase-1 batch stops at 35, not 38
    assert seq[14:18] == [(RI, 36, 40), (LOTM, 36, 40), (ORV, 36, 40), (RI, 41, 45)]
    assert seq[-3:] == [(RI, 96, 100), (LOTM, 96, 100), (ORV, 96, 100)]
    assert all(b - a < 5 for _, a, b in seq)
    assert d.next_batch({RI: 100, LOTM: 100, ORV: 100}) is None


def test_next_batch_resumes_from_a_model_that_drafted_a_partial_prefix() -> None:
    # LotM 4-8 came back clean only to chapter 6: the next LotM batch starts at 7, and ORV (3) goes before it.
    assert d.next_batch({RI: 35, LOTM: 6, ORV: 3}) == (ORV, 4, 8)
    assert d.next_batch({RI: 35, LOTM: 6, ORV: 8}) == (LOTM, 7, 11)


@pytest.mark.parametrize("section", ["PROMPT", "FIX", "MORE", "CONTINUE"])
def test_prompt_sections_fill_every_placeholder(section: str) -> None:
    text = d.batch_text(section, (LOTM, 4, 8), d.START_PROGRESS, "EchoTales_cumulative_RI_ch035.zip", ERRORS="- boom")
    assert "<<" not in text and "EchoTales_cumulative_RI035_LOTM008_ORV003.zip" in text
    if section == "PROMPT":
        assert "chapters 4 to 8" in text and "machine_candidate" in text and "RI chapter 36, LOTM chapter 4, ORV chapter 4" in text


def test_prompt_file_holds_no_novel_text() -> None:
    assert len(d.PROMPT_FILE.read_text()) < 6000  # a template, not data


def test_safe_extract_refuses_traversal_and_oversize(tmp_path: Path) -> None:
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../evil.txt", "x")
    with pytest.raises(ValueError, match="unsafe"):
        d.safe_extract(bad, tmp_path / "o1")
    big = tmp_path / "big.zip"
    with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("data/a.jsonl", "0" * 5000)
    with pytest.raises(ValueError, match="too large"):
        d.safe_extract(big, tmp_path / "o2", max_bytes=1000)
    ok = d.safe_extract(big, tmp_path / "o3")
    assert (ok / "data" / "a.jsonl").exists()


def test_rows_preserved_flags_a_rewritten_earlier_row(tmp_path: Path) -> None:
    for name, rows in (("prev", ['{"a":1}', '{"a":2}']), ("same", ['{"a":1}', '{"a":2}', '{"a":3}']), ("edited", ['{"a":1}', '{"a":9}'])):
        (tmp_path / name / "data").mkdir(parents=True)
        (tmp_path / name / "data" / f"{LOTM}-contextual.jsonl").write_text("\n".join(rows) + "\n")
    assert d.rows_preserved(tmp_path / "prev", tmp_path / "same") == []
    assert d.rows_preserved(tmp_path / "prev", tmp_path / "edited") == [LOTM]


def test_check_zip_rejects_a_zip_without_a_data_dir(tmp_path: Path) -> None:
    z = tmp_path / "x.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("README.md", "hi")
    res = d.check_zip(z, d.PINNED, None, None, tmp_path / "ex")
    assert not res["ok"] and "no data/" in res["errors"][0]


@pytest.mark.skipif(not (d.START_ZIP.exists() and d.PINNED.exists()), reason="owner zip not on this machine")
def test_check_zip_passes_the_owner_zip_and_catches_missing_progress(tmp_path: Path) -> None:
    ok = d.check_zip(d.START_ZIP, d.PINNED, None, None, tmp_path / "ex")
    assert ok["ok"], ok["errors"]
    assert ok["progress"] == d.START_PROGRESS
    # the same zip offered as "LotM 4-8" has no new chapters: that is a failure, not a silent success
    stale = d.check_zip(d.START_ZIP, d.PINNED, (LOTM, 4, 8), dict(d.START_PROGRESS), tmp_path / "ex2")
    assert not stale["ok"] and any("no new chapters" in e for e in stale["errors"])


def test_studio_db_ingests_a_longer_copy_without_touching_the_shared_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shared = d.REPO / "data" / "db" / f"{LOTM}.db"
    if not (shared.exists() and (d.REPO / "data" / "raw" / "Clown - LotM Vol. 1.epub").exists()):
        pytest.skip("LotM sources not on this machine")
    before = shared.stat().st_mtime_ns
    monkeypatch.setattr(d, "STUDIO_DIR", tmp_path)
    assert d.studio_db(LOTM, 3) == shared  # covered by the shared DB: reuse it
    own = d.studio_db(LOTM, 45)
    assert own == tmp_path / "db" / f"{LOTM}.db" and d.max_chapter(own, LOTM) >= 45
    assert shared.stat().st_mtime_ns == before


def test_decide_continue_fresh_halt() -> None:
    assert d.decide("no_zip") == "fresh"
    assert d.decide("no_zip", fresh_tried=True) == "halt"
    assert d.decide("more", 0) == "continue"
    assert d.decide("more", 1) == "continue"
    assert d.decide("more", 2) == "fresh"
    with pytest.raises(ValueError):
        d.decide("bogus")
