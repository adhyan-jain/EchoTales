"""Invented timelines exercise the audit without novel data."""
from echotales.core.continuity import audit_continuity
from echotales.core.enums import TargetKind
from echotales.core.interval import FuzzyInterval
from echotales.core.models import Attribute, DiscoursePosition
from echotales.core.store import Store


def add(store, key, value, chapter, retracted=None):
    store.add_attribute('invented', Attribute(
        target_kind=TargetKind.SELF, target_id='person', key=key, value=value,
        interval=FuzzyInterval.open_ended(chapter),
        learned_at_pos=DiscoursePosition(chapter=chapter), observer_id='READER',
        retracted_at=DiscoursePosition(chapter=retracted) if retracted else None,
    ))


def test_clean_and_hair_change():
    store = Store()
    add(store, 'hair_color', 'black', 1)
    add(store, 'hair_color', 'black', 2)
    assert audit_continuity(store, 'invented') == []
    add(store, 'hair_color', 'white', 3)
    flags = audit_continuity(store, 'invented')
    assert len(flags) == 1 and flags[0]['attribute'] == 'hair_color'
    assert flags[0]['old_fact_id'] != flags[0]['new_fact_id']


def test_transition_and_retraction():
    for correction in (False, True):
        store = Store()
        add(store, 'hair_color', 'black', 1, retracted=2 if correction else None)
        if not correction:
            add(store, 'epoch_boundary', 'reborn', 2)
        add(store, 'hair_color', 'white', 3)
        assert audit_continuity(store, 'invented') == []


def test_status_and_prefix():
    store = Store()
    add(store, 'status', 'alive', 1)
    add(store, 'status', 'dead', 2)
    add(store, 'status', 'alive', 3)
    assert audit_continuity(store, 'invented', 1) == []
    before = audit_continuity(store, 'invented', 2)
    assert len(before) == 1 and before[0]['severity'] == 'hard'
    add(store, 'epoch_boundary', 'reborn', 4)
    assert audit_continuity(store, 'invented', 2) == before
    assert len(audit_continuity(store, 'invented')) == 2
