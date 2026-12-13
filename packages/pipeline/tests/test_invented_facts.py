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
    def report(n):
        return {k: {"count": n, "denominator": 10} for k in ("names", "kinship", "ranks")}
    chapters = [{"chapter": i, "systems": {"local": report(0 if i < 5 else 1), "frontier": report(1)}} for i in range(6)]
    assert comparison(chapters)["win_count"] == 5
    assert comparison(chapters)["win"]
    assert not comparison(chapters[:5])["win"]
