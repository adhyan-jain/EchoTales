"""Learned speaker model: feature extraction, inference, cross-fit wrapper, linker flag (invented names only)."""

from __future__ import annotations

import json
import re

import pytest
from echotales.pipeline.anaphora import speaker_model as sm
from echotales.pipeline.anaphora.discourse import DiscourseConfig, link_pronouns_discourse
from test_discourse_pronouns import _store, _targets

SPEECH = re.compile(r"\b(?:said|asked)\b")


class P:
    def __init__(self, lo: int, hi: int, target_id: str) -> None:
        self.lo, self.hi, self.target_id = lo, hi, target_id


TEXT = 'Ann turned. "Hello there," said Bo. "Who are you?" asked Ann.'


def _rows() -> dict:
    ann1 = TEXT.index("Ann")
    bo = TEXT.index("Bo")
    ann2 = TEXT.rindex("Ann")
    persons = [P(ann1, ann1 + 3, "ann"), P(bo, bo + 2, "bo"), P(ann2, ann2 + 3, "ann")]
    quotes = [(m.start(), m.end()) for m in re.finditer(r'".*?"', TEXT)]
    return sm.candidate_rows(TEXT, quotes, persons, {0: "bo"}, {}, {("s", 0): "verb_adjacent"}, {("s", 0): 0}, SPEECH)


def test_candidates_and_features_capture_attribution_cues() -> None:
    rows = _rows()
    c0 = dict(rows[0])
    assert set(c0) == {"ann", "bo"}
    assert c0["bo"]["trail_subj_after_verb"] == 1.0 and c0["ann"]["trail_subj_after_verb"] == 0.0
    assert c0["bo"]["heur_pick"] == 1.0 and c0["bo"]["pick_route_verb_adjacent"] == 1.0
    c1 = dict(rows[1])
    assert c1["bo"]["prev_speaker_consec"] == 1.0  # the second quote follows the first within the gap
    assert c1["ann"]["trail_subj_after_verb"] == 1.0


def _model(**coef: float) -> sm.SpeakerModel:
    names = sorted(coef)
    return sm.SpeakerModel(names, [0.0] * len(names), [1.0] * len(names), [coef[n] for n in names], 0.0)


def test_choose_prefers_the_feature_the_weights_reward_and_reports_margin() -> None:
    m = _model(trail_subj_after_verb=4.0)
    t, p, margin = m.choose(_rows()[0])
    assert t == "bo" and p > 0.9 and margin > 0.4
    assert m.choose([]) is None


def test_weights_json_round_trip(tmp_path) -> None:
    m = _model(trail_subj_after_verb=2.0, in_quote=-1.0)
    f = tmp_path / "w.json"
    f.write_text(json.dumps(m.to_json()))
    m2 = sm.SpeakerModel.load(f)
    feats = {"trail_subj_after_verb": 1.0}
    assert m2.prob(feats) == pytest.approx(m.prob(feats))


def test_crossfit_uses_the_model_fitted_on_the_other_parity() -> None:
    odd, even = _model(in_quote=1.0), _model(in_quote=2.0)
    cf = sm.CrossFitModel(odd_trained=odd, even_trained=even)
    assert cf.for_chapter(2.0) is odd and cf.for_chapter(3.0) is even


def test_linker_flag_off_by_default_and_a_model_can_flip_the_first_person_speaker() -> None:
    assert DiscourseConfig().learned_speaker is False
    st, _ = _store()
    link_pronouns_discourse(st, "n")
    assert _targets(st)["I"] == "n:self:bennet"
    # A model that rewards "is the heuristic addressee" picks the other party; disagreement overrides the rule.
    st2, _ = _store()
    cfg = DiscourseConfig(learned_speaker=True, speaker_model=_model(is_heur_addressee=6.0, heur_pick=-6.0))
    link_pronouns_discourse(st2, "n", config=cfg)
    assert _targets(st2)["I"] == "n:self:mrs"
