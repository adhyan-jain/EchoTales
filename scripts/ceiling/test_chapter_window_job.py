"""The whole-chapter job reads every window breakdown in order and nothing else; the built-in jobs stay the default."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.ceiling.run_autonomous_suite import chapter_window_job, main


def test_chapter_window_job_takes_sorted_windows_only(tmp_path: Path) -> None:
    for n in ("w02", "w10", "w01"):
        (tmp_path / f"{n}.json").write_text("{}", encoding="utf-8")
    (tmp_path / "notes.json").write_text("{}", encoding="utf-8")
    job = chapter_window_job("reverend-insanity", Path("x.db"), 2, tmp_path, 5, {"a": "b"}, {"c": "d"})
    name, novel_id, _db, chapter, paths, max_panels, picks, spec_map, overrides = job
    assert (name, novel_id, chapter, max_panels, overrides) == ("ri_ch02_windows", "reverend-insanity", 2, 5, None)
    assert [p.name for p in paths] == ["w01.json", "w02.json", "w10.json"]
    assert picks == {"a": "b"} and spec_map == {"c": "d"}


def test_chapter_flag_needs_breakdowns_dir(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(["--chapter", "1", "--out", str(tmp_path / "out")])
