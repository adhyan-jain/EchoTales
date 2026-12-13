"""Synthetic examples for the chapter scoreboard."""
from scripts.eval.invented_facts import comparison, evaluate, identity_consistency


def test_counts_and_identity():
    index = {"blocks": [{"index": 0, "text": 'Mira said “Hello there.”'}]}
    inventory = {"entities": [{"name": "Mira", "aliases": ["Mi"]}],
                 "kinship": [{"term": "sister", "subject": "Mira", "object": "Sol"}],
                 "ranks": [{"term": "captain", "subject": "Mira"}]}
    units = [{"text": "Hello there.", "names": ["Mira", "Mi", "Ghost"],
              "kinship": ["sister", "father"], "ranks": ["captain", "king"]}, {"text": "Missing words.", "names": []}]
    result = evaluate(index, units, inventory)
    assert [result[k]["count"] for k in ("names", "kinship", "ranks", "unmatched")] == [1, 1, 1, 1]
    assert result["names"]["quotes"][0]["quote"] == "Ghost"
    cast = [{"self_id": "m", "label": "Mira"}]
    rows = [{"cast": cast, "prompt": "adult woman, black hair"},
            {"cast": cast, "prompt": "child man, white hair"}]
    assert set(identity_consistency(rows)["m"]["conflicts"]) == {"age_band", "gender", "hair"}


def test_empty_and_win_rule():
    result = evaluate({"blocks": []}, [], {})
    assert all(v["rate"] is None for v in result.values())
    assert identity_consistency([]) == {}
    index = {"blocks": [{"index": 0, "text": "Mira said “Hello.”"}]}
    clean = evaluate(index, [{"text": "Hello.", "names": []}], {})
    worse = evaluate(index, [{"text": "Wrong.", "names": ["Zorvak"],
                              "kinship": ["sister"], "ranks": ["king"]}], {})
    assert all(clean[k]["rate"] == 0 for k in ("names", "kinship", "ranks", "unmatched", "any"))
    chapters = [{"chapter": i, "systems": {"local": clean if i < 5 else worse,
                                             "frontier": worse}} for i in range(6)]
    scores = comparison(chapters)["metrics"]
    assert all(v == {"win_count": 5, "win": True} for v in scores.values())
    assert not comparison(chapters[:5])["metrics"]["any"]["win"]
    chapters[4]["systems"]["local"] = worse
    assert not comparison(chapters)["metrics"]["any"]["win"]



def test_automatic_names_use_common_words_and_source():
    index = {"blocks": [{"index": 0, "text": "A quiet garden."}]}
    units = ["Stop. Your plan, Zorvak, will fail.", "You've arrived. Can't stop.",
             "Blood. Evening. Whether. Three. Since."]
    names = evaluate(index, units, {})["names"]
    assert names["quotes"] == [{"unit": 0, "quote": "Zorvak"}]
    assert names["denominator"] == 3
    assert names["rate"] == 1 / 3


def test_multiword_and_initial_names():
    index = {"blocks": [{"index": 0, "text": "A quiet garden."}]}
    assert evaluate(index, ["Aldric Vane arrived."], {})["names"]["quotes"] == [
        {"unit": 0, "quote": "Aldric Vane"}]
    index["blocks"][0]["text"] = "aldric vane walked."
    assert evaluate(index, ["Aldric Vane arrived."], {})["names"]["count"] == 0
    assert evaluate(index, ['"Zorvak’s here."'], {})["names"]["count"] == 1
