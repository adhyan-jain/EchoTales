from pathlib import Path

from scripts.diagnostic import tts_bakeoff as tb


def test_lines_file_has_30_and_required_categories():
    lines = tb.load_lines()
    assert len(lines) == 30
    cats = {line.category for line in lines}
    for need in ("calm", "light_laugh", "maniacal_laugh", "rage", "fear", "grief", "whisper", "shout",
                 "sarcasm", "prayer", "nv_laugh", "nv_gasp", "nv_sob", "nv_scream", "nv_sigh"):
        assert need in cats
    assert all(len(line.text.split()) <= 25 for line in lines)


def test_wer():
    assert tb.word_error_rate("a b c d", "a b c d") == 0.0
    assert tb.word_error_rate("a b c d", "a x c") == 0.5
    assert tb.word_error_rate("", "x") is None


def test_prompt_for_drops_tag_when_unsupported():
    line = tb.TestLine(id="x", category="c", text="Hi", nonverbal_tag="[laugh]")
    assert tb.prompt_for(line, True) == "[laugh] Hi"
    assert tb.prompt_for(line, False) == "Hi"


def test_run_with_fake_engine(tmp_path: Path):
    lines = tb.load_lines()[:3]
    adapters = {"fake": tb.FakeEngine(fail_ids=frozenset({lines[1].id})), **{"ci": tb.make_adapters()["indextts2"]}}
    res = tb.run_bakeoff(adapters, lines, tmp_path)
    by = {(r.engine, r.line_id): r for r in res}
    assert by[("fake", lines[0].id)].status == "ok" and by[("fake", lines[0].id)].seconds > 0
    assert by[("fake", lines[1].id)].status == "error"
    assert by[("ci", lines[0].id)].status == "not_installed"
    summ = tb.summarize(res)
    assert summ["fake"]["ok"] == 2 and summ["fake"]["lines"] == 3
    assert summ["ci"]["ok"] == 0
    # missing metrics are counted as n=0 with a reason, not as a number
    ok = by[("fake", lines[0].id)]
    assert ok.speaker_sim is None and any("speaker_sim" in n for n in ok.notes)


def test_main_writes_results(tmp_path: Path):
    assert tb.main(["--engines", "fake", "--out", str(tmp_path)]) == 0
    assert (tmp_path / "results.json").is_file()
