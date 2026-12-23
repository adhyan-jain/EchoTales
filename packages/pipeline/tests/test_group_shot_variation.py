from echotales.pipeline.render.performer_slots import GroupCast, PerformerSlot, group_shot


def _group(turn=0, n=4):
    members = tuple(PerformerSlot("", "elders", "elders", i, "", "older", f"look {i}") for i in range(n))
    return GroupCast("elders", members, "", "", "", turn)


def test_consecutive_group_panels_vary_angle_depth_or_focus():
    framings = [group_shot(_group(turn=i), "medium") for i in range(4)]
    assert len(set(framings)) == 4
    assert all(framings[i] != framings[i - 1] for i in range(1, 4))
    assert all("row" not in f.casefold() and "line-up" not in f.casefold() for f in framings)


def test_occurrence_argument_prevents_collision_across_gaps():
    g_a = _group(turn=0)
    g_b = _group(turn=4)
    assert group_shot(g_a, "close", occurrence=0) != group_shot(g_b, "close", occurrence=1)


def test_small_group_or_wide_shot_stays_unchanged():
    assert group_shot(_group(n=2), "close") == ""
    assert group_shot(_group(n=4), "wide") == ""
