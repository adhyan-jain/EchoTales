import json

import pytest
from echotales.pipeline.render.facts import plan_render_facts
from echotales.pipeline.storyboard.schema import CastMember, Layer, Panel, Purpose, Storyboard


def test_clothes_follow_actor_and_disclosure_boundary(tmp_path):
    def panel(block, actor='fang', concealed=False, scene='s'):
        return Panel(panel_id=str(block)+actor, segment_id=scene, layer=Layer.PRESENT, purpose=Purpose.BEAT,
                     source_blocks=[block], cast=[CastMember(entity_id=actor, name=actor)], withheld=concealed)

    board = Storyboard(novel_id='ri', chapter=1, panels=[panel(3,scene='earlier'),panel(4),panel(5),panel(6,'chief'),panel(7,concealed=True),panel(31)])
    path=tmp_path/'facts.json'
    data=dict(source_key='verified',reviewer='machine diagnostic',rules=[dict(name='robe',clause='Torn dark green robes',
        entity_id='fang',first_block=0,last_block=30,disclosed_from=5,evidence_blocks=[5])])
    path.write_text(json.dumps(data))
    result=plan_render_facts(board,path,'verified')
    assert result['panels']['5fang']=={'reviewed_robe':'Torn dark green robes'}
    # Block 4 opens the scene that block 5 describes, so he already wears them; block 3 is another scene.
    assert result['panels']['4fang']=={'reviewed_robe':'Torn dark green robes'}
    assert all(not clauses for key,clauses in result['panels'].items() if key not in ('4fang','5fang'))
    with pytest.raises(ValueError,match='source key'):
        plan_render_facts(board,path,'changed')
    data['rules'][0]['disclosed_from']=4
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError,match='evidence scope'):
        plan_render_facts(board,path,'verified')


def test_visible_cast_suppresses_offscreen_appearance(tmp_path):
    panel = Panel(panel_id='p', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                  source_blocks=[5], cast=[CastMember(entity_id='fang', name='Fang Yuan')])
    board = Storyboard(novel_id='ri', chapter=1, panels=[panel])
    path = tmp_path/'facts.json'
    path.write_text(json.dumps(dict(source_key='key', reviewer='test', rules=[dict(name='robe', clause='Green robe',
        entity_id='fang', first_block=5, last_block=30, disclosed_from=5, evidence_blocks=[5])])) )
    assert plan_render_facts(board,path,'key',{'p':[]})['panels']['p']=={}
