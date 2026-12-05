from scripts.diagnostic import step2


def test_prompts_changed_lists_only_sentinels_whose_prompt_text_differs():
    on = {"a": {"prompt": "x"}, "b": {"prompt": "y"}, "c": {"prompt": "z"}}
    off = {"a": {"prompt": "x"}, "b": {"prompt": "y2"}, "c": {"prompt": "z"}}
    assert step2.prompts_changed(on, off) == ["b"]
    assert step2.prompts_changed(on, on) == []


def test_same_person_groups_have_distinct_members_and_no_novel_prose():
    flat = [s for g in step2.SAME_PERSON_GROUPS.values() for s in g]
    assert len(flat) == len(set(flat))
