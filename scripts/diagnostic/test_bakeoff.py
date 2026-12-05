from scripts.diagnostic import bakeoff as b
from scripts.diagnostic import part_d as d


def test_chunk_ids_windows_and_empty():
    assert [len(c) for c in b.chunk_ids(list(range(160)))] == [75, 75, 10]
    assert b.chunk_ids([]) == [[]]


def test_auto_pass_needs_faces_in_range_and_identity():
    sid = "s01_accuser1"  # exactly one face expected
    assert b.auto_pass(sid, {"faces": 1, "ident_applicable": True, "ident": "PASS"})
    assert not b.auto_pass(sid, {"faces": 2, "ident_applicable": True, "ident": "PASS"})
    assert not b.auto_pass(sid, {"faces": 1, "ident_applicable": True, "ident": "FAIL"})
    assert b.auto_pass(sid, {"faces": 1, "ident_applicable": False})


def test_seeds_are_the_part_d_candidates():
    assert [d.cand_seed("s01_accuser1", k) for k in b.SEEDS] == [7001, 7102, 7203]
