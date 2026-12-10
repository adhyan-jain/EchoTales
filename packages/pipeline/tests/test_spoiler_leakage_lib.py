import importlib.util
from pathlib import Path

_p = Path(__file__).resolve().parents[3] / "scripts/eval/spoiler_leakage_lib.py"
_s = importlib.util.spec_from_file_location("spoiler_leakage_lib", _p)
L = importlib.util.module_from_spec(_s)
_s.loader.exec_module(L)


def test_classify_cases():
    assert L.classify("male", "male")["leak"] is False
    c = L.classify("male", "female")
    assert c["leak"] and c["high"]
    u = L.classify("female", "undetermined")
    assert u["leak"] and u["unsupported"] and not u["high"]
    n = L.classify("unknown", "undetermined")
    assert not n["served"] and not n["leak"]
    assert L.classify(None, "male")["served"] is False


def test_summarise_and_wilson():
    rows = [L.classify("male", "male")] * 9 + [L.classify("male", "female")]
    s = L.summarise(rows)
    assert s["leaks"] == 1 and s["high_severity"] == 1 and s["leak_rate_per_case_pct"] == 10.0
    assert L.wilson(0, 0) is None
    lo, hi = L.wilson(0, 100)
    assert lo == 0.0 and 3.0 < hi < 4.0


def test_name_leaks():
    first = L.first_gold_mention([("a", 3), ("a", 1), ("b", 9)])
    assert first == {"a": 1, "b": 9}
    assert L.name_leaks({"a": {"A"}, "b": {"B"}, "z": {"Z"}}, first, 5) == (1, 2)
