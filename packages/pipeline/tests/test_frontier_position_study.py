"""Synthetic transcript cases for extraction and exploratory scoring."""
import json

from scripts.eval.frontier_extract_units import extract_units
from scripts.eval.frontier_position_study import chat_positions, run_study, spearman


def _write(tmp_path, rows):
    path = tmp_path / "transcript.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    return path


def test_lettering_evidence_and_latest_complete(tmp_path):
    first = '{"chapter":{"number":1},"panels":[{"id":1,"dialogue":["old"]}]}'
    second = ('Deliverable A\nEvidence: “The moon shines.”\nDeliverable B\nJSON\n'
              '{"chapter":{"number":1},"scenes":[{"panels":[{"panel_id":2,'
              '"lines":[{"speaker":"Mira","text":"Hello."},"Go."],'
              '"captions":["Night."],"thoughts":["Hmm."]}]}]}')
    path = _write(tmp_path, [{"role": "assistant", "ch": "1", "text": first},
                             {"role": "assistant", "ch": "1", "text": second}])
    result = extract_units(path, "1")
    assert not result["truncated"]
    assert [(u["kind"], u["text"]) for u in result["units"]] == [
        ("dialogue", "Hello."), ("dialogue", "Go."), ("narration", "Night."),
        ("thought", "Hmm."), ("evidence_quote", "The moon shines.")]
    assert result["units"][0]["speaker"] == "Mira"
    assert result["units"][0]["panel_id"] == 2


def test_partial_and_split_and_empty(tmp_path):
    path = _write(tmp_path, [{"role": "assistant", "ch": "1", "text":
        '{"chapter":{"number":1},"panels":[{"id":1,"dialogue":["Safe"]}, {"id":2,"dialogue":["unfinished'},
        {"role": "assistant", "ch": "2", "text": "No JSON here"}])
    result = extract_units(path, "1")
    assert result["truncated"] and result["units"][0]["text"] == "Safe"
    assert not extract_units(path, "2")["json_found"]
    path = _write(tmp_path, [{"role": "assistant", "ch": "1", "text":
        '{"chapter":{"number":1},"panels":[{"id":1,"dialogue":["Safe"]},'},
        {"role": "assistant", "ch": "1", "text": '{"id":2,"dialogue":["More"]}]}'}])
    result = extract_units(path, "1")
    assert not result["truncated"]
    assert [u["text"] for u in result["units"]] == ["Safe", "More"]
    assert [u["source_turn_index"] for u in result["units"]] == [0, 1]


def test_positions_and_study(tmp_path, monkeypatch):
    rows = [{"role": "user", "ch": "setup1", "url": "a"},
            {"role": "user", "ch": "1", "url": "a"},
            {"role": "assistant", "ch": "1", "text":
             '{"chapter":{"number":1},"panels":[{"dialogue":[{"speaker":"Mira","text":"Hello."}]}]}'},
            {"role": "user", "ch": "2", "url": "a"},
            {"role": "assistant", "ch": "2", "text": "Nothing"},
            {"role": "user", "ch": "1", "url": "b"},
            {"role": "assistant", "ch": "1", "text":
             '{"chapter":{"number":1},"panels":[{"dialogue":["Wrong."]}]}'}]
    path = _write(tmp_path, rows)
    assert [(p["chat_index"], p["position"]) for p in chat_positions(rows)] == [(1, 1), (1, 2), (2, 1)]
    monkeypatch.setattr("scripts.eval.frontier_position_study.build_chapter_index", lambda *args: {
        "source_sha256": "synthetic", "blocks": [{"index": 0, "text": '“Hello.”'}]})
    result = run_study([("TEST", str(path), "unused")], inventory=["Mira"])
    assert [c["dialogue"]["exact_precision"] for c in result["chapters"]] == [1, None, 0]
    assert result["aggregates"]["exact_precision"]["1"] == {"n": 2, "mean": 0.5}
    assert spearman([1, 2, 3], [3, 2, 1]) == -1


def test_structured_evidence(tmp_path):
    path = _write(tmp_path, [{"role": "assistant", "ch": "1", "text":
        'Deliverable A\n{"characters":[{"name":"Mira","evidence_quote":"The moon shines."}]}'
        '\nDeliverable B\nNo JSON.'}])
    assert [u["text"] for u in extract_units(path, "1")["units"]] == ["The moon shines."]
