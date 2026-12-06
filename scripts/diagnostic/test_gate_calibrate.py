from types import SimpleNamespace

import numpy as np
import pytest

from scripts.diagnostic import gate_calibrate as gc
from scripts.diagnostic import gate_sheets as gs


def test_parse_label_form_handles_ok_not_ok_blanks_and_notes():
    md = "\n".join([
        "# Header",
        "1. Instruction",
        "",
        "| frame id | identity OK? | people count OK? | costume colour OK? | notes |",
        "|---|---|---|---|---|",
        "| G01 | OK | not ok | NA | slight blur |",
        "| G02 | | yes | n | |",
        "| G03 | ok | OK | OK | clean |",
    ])
    parsed = gc.parse_label_form(md)
    assert set(parsed) == {"G01", "G02", "G03"}
    assert parsed["G01"] == gc.OwnerLabel("G01", True, False, None, "slight blur")
    assert parsed["G02"] == gc.OwnerLabel("G02", None, True, False, "")
    assert parsed["G03"] == gc.OwnerLabel("G03", True, True, True, "clean")


def test_parse_label_form_rejects_unknown_token():
    md = "\n".join([
        "| frame id | identity OK? | people count OK? | costume colour OK? | notes |",
        "|---|---|---|---|---|",
        "| G01 | maybe | OK | OK | |",
    ])
    with pytest.raises(ValueError, match="G01"):
        gc.parse_label_form(md)


def test_compute_frr_and_two_percent_rule():
    # 1 false reject out of 50 owner-OK frames = 2.0% -> passes
    pairs_pass = [(True, True)] * 49 + [(True, False), (False, False), (True, None)]
    stat_pass = gc.compute_frr(pairs_pass)
    assert stat_pass == {"num": 1, "den": 50, "frr": 0.02, "passes": True}

    # 2 false rejects out of 50 = 4.0% -> fails
    pairs_fail = [(True, True)] * 48 + [(True, False)] * 2
    stat_fail = gc.compute_frr(pairs_fail)
    assert stat_fail == {"num": 2, "den": 50, "frr": 0.04, "passes": False}

    # Empty / unlabelled -> pending
    assert gc.compute_frr([(None, True), (False, False)]) == {"num": 0, "den": 0, "frr": None, "passes": None}


def test_check_people_count_and_costume_colour_synthetic():
    assert gc.check_people_count("s01_accuser1", 1) is True
    assert gc.check_people_count("s01_accuser1", 2) is False
    assert gc.check_people_count("l03_crimson_moon", 0) is True
    assert gc.check_people_count("l03_crimson_moon", 1) is False

    swatches = gc.build_costume_swatches()
    green_img = np.full((300, 240, 3), (42, 92, 34), dtype=np.uint8)
    face = SimpleNamespace(raw_box=(90, 20, 150, 80))
    assert gc.check_costume_colour(green_img, [face], "green", None, swatches) is True
    assert gc.check_costume_colour(green_img, [face], "not_green", "green", swatches) is False
    assert gc.check_costume_colour(green_img, [face], "any", None, swatches) is None


def test_stratified_selection_covers_all_sentinels_and_arms():
    ri_specs, lotm_specs = gs._load_sentinels()
    selected = gs.select_stratified_frames(ri_specs, lotm_specs)
    assert len(selected) == 90
    arms = {x["arm"] for x in selected}
    assert arms == {"AD", "D", "step0_ri", "step0_lotm_new", "step0_lotm_old"}
    ri_sids = {x["sid"] for x in selected if x["novel"] == "ri"}
    lotm_sids = {x["sid"] for x in selected if x["novel"] == "lotm"}
    assert len(ri_sids) == 14
    assert len(lotm_sids) == 6
