import base64
import io
import json

import pytest
from echotales.pipeline.render.spatial import plan_spatial
from echotales.pipeline.storyboard.schema import CastMember, Layer, Panel, Purpose, Storyboard
from PIL import Image


def panel(visual, *, withheld=False, names=('Ada', 'Bo')):
    return Panel(panel_id='p', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                 visual=visual, withheld=withheld,
                 cast=[CastMember(entity_id=n.lower(), name=n) for n in names])


def plan(p, **kwargs):
    return plan_spatial(Storyboard(novel_id='synthetic', chapter=1), p, {'shot': 'wide'},
                        width=256, height=384, backend=kwargs.pop('backend', 'zimage'), **kwargs)


def test_explicit_positions_and_opt_in_map():
    p = panel('Ada stands on the left and Bo stands on the right.')
    plain = plan(p)
    assert plain['conditioning'] == {}
    assert [a['position'] for a in plain['blocking']['actors']] == ['left', 'right']
    assert list(plain['protected'].values()) == ['Ada stands on the left', 'Bo stands on the right']
    controlled = plan(p, enable_control=True)
    image = Image.open(io.BytesIO(base64.b64decode(controlled['conditioning']['control_image_b64'])))
    assert image.size == (256, 384)
    assert image.getextrema()[0] != image.getextrema()[1]
    json.dumps(controlled)


def test_unknown_positions_keep_all_actors_and_no_control():
    result = plan(panel('Ada meets Bo.', names=('Ada', 'Bo', 'Cy')), enable_control=True)
    assert len(result['blocking']['actors']) == 3
    assert all(a['position'] is None for a in result['blocking']['actors'])
    assert not result['protected'] and not result['conditioning'] and result['warnings']


def test_withheld_and_unsupported_control():
    p = panel('Ada stands on the left.', withheld=True, names=('Ada',))
    result = plan(p, enable_control=True)
    assert result['blocking']['actors'] == []
    assert not result['protected'] and not result['conditioning']
    with pytest.raises(ValueError, match='does not support'):
        plan(p, enable_control=True, backend='klein')


def test_conflicting_slots_do_not_make_map():
    result = plan(panel('Ada stands on the left and Bo stands on the left.'), enable_control=True)
    assert not result['conditioning']
    assert result['warnings']
