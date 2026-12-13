from echotales.core.design_brief import (
    build_design_brief,
    check_design_against_brief,
    distinctness_conflicts,
    render_llm_request,
)
from echotales.core.enums import OBSERVER_READER, TargetKind
from echotales.core.interval import FuzzyInterval
from echotales.core.models import Attribute, DiscoursePosition


def fact(key, value, start, row, learned=None):
    return Attribute(
        target_kind=TargetKind.PERSONA,
        target_id="a",
        key=key,
        value=value,
        interval=FuzzyInterval.open_ended(start),
        learned_at_pos=DiscoursePosition(chapter=learned or start),
        observer_id=OBSERVER_READER,
        source_row_id=row,
    ).model_dump(mode="json")


def test_epochs_and_gaps():
    facts = [
        fact("age_band", "child", 1, 1),
        fact("outfit", "coat", 1, 2),
        fact("age_band", "adult", 3, 3),
        fact("outfit", "jacket", 3, 4),
        fact("hair", "black hair", 1, 5, learned=4),
    ]
    early = build_design_brief(facts, "a", 1)
    later = build_design_brief(facts, "a", 4)
    assert early.traits["age_band"].value == "child"
    assert early.traits["outfit"].source_fact_id == 2
    assert "hair" not in early.traits
    assert later.traits["age_band"].value == "adult"
    assert later.traits["outfit"].value == "jacket"
    assert later.traits["hair"].source_fact_id == 5
    assert early.gaps == ["silhouette", "palette", "signature_item", "posture"]
    request = render_llm_request(early, None)
    assert "Hard constraints" in request and "child" in request and "genre" not in request.lower()


def test_checks():
    brief = build_design_brief(
        [
            fact("hair", "black hair", 1, 1),
            fact("age_band", "child", 1, 2),
            fact("outfit", "coat", 1, 3),
        ],
        "a",
        1,
    )
    assert check_design_against_brief(brief, {"description": "red hair, adult in a dress"})
    assert not check_design_against_brief(brief, {"description": "black hair, child in a coat"})
    other = build_design_brief([], "b", 1)
    brief.design = {"silhouette": "tall narrow", "palette": ["red", "blue", "gold"]}
    other.design = {"silhouette": "tall narrow", "palette": ["gold", "blue", "red"]}
    assert distinctness_conflicts([brief, other]) == [("a", "b")]


def test_distinctness_slots_and_avoid_request():
    from echotales.core.design_brief import distinctness_report

    briefs = [build_design_brief([], name, 1) for name in ('a', 'b', 'c')]
    for brief in briefs:
        brief.design = {'palette': ['deep burgundy', 'muted gold', 'charcoal grey'],
                        'silhouette': 'long, with a stoop', 'signature_item': 'silver brooch'}
    report = distinctness_report(briefs)
    assert len(report) == 3
    assert all(set(item['slots']) == {'palette', 'silhouette', 'signature_item'} for item in report)
    request = render_llm_request(briefs[0], None, [{'character_id': 'b', **briefs[1].design}])
    assert 'Must differ from these' in request and 'silver brooch' in request
