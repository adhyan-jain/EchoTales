import json
from types import SimpleNamespace

import cv2
import numpy as np

from scripts.diagnostic import step4


def _fake_sequence(tmp_path, name):
    paths = []
    for i in range(10):
        p = tmp_path / f"{name}_{i}.png"
        cv2.imwrite(str(p), np.full((90, 160, 3), 20 * i + 10, np.uint8))
        paths.append(p)
    return lambda: (paths, {})


def test_blind_sheet_writes_image_key_and_score_sheet_with_both_arms_once_each(tmp_path, monkeypatch):
    monkeypatch.setattr(step4, "OUT", tmp_path)
    monkeypatch.setattr(step4, "S4", tmp_path / "s4")
    monkeypatch.setattr(step4, "SEQUENCES", {"a": _fake_sequence(tmp_path, "a"), "b": _fake_sequence(tmp_path, "b")})
    monkeypatch.setattr(step4.cm, "match_scene", lambda paths, strength, match_std=True: [cv2.imread(str(p)) for p in paths])
    step4.cmd_blind(SimpleNamespace(strength=0.5))
    key = json.loads((tmp_path / "Seq_blind_key.json").read_text())
    assert set(key) == {"seq1", "seq2"}
    assert all({v["X"], v["Y"]} == {"A", "B"} for v in key.values())
    img = cv2.imread(str(tmp_path / "Seq_blind_sheet.png"))
    assert img is not None and img.shape[0] > 4 * 100
    md = (tmp_path / "Seq_owner_score_sheet.md").read_text()
    assert "matched" not in md.lower() and "arm" not in md.lower()  # the sheet the owner reads must not leak which strip is which
