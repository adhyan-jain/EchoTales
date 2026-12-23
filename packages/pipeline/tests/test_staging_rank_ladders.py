from types import SimpleNamespace

from echotales.pipeline.storyboard.schema import Storyboard
from echotales.pipeline.storyboard.staging import InsertAnswers, StagingAnswers, stage_board


class _RecordingLLM:
    def __init__(self):
        self.prompts = []

    def complete(self, task, prompt, schema, system="", **kwargs):
        self.prompts.append((schema.__name__, prompt))
        if schema is StagingAnswers:
            return SimpleNamespace(value=StagingAnswers(panels=[]))
        return SimpleNamespace(value=InsertAnswers(inserts=[]))


def _glossary():
    return {
        "novel_id": "invented",
        "terms": [],
        "ladders": [
            {
                "head": "tier",
                "kind": "number",
                "ranks": "power",
                "top": "9",
                "quote": "tier 9 sits above tier 1",
                "rungs": [
                    {"value": "1", "count": 5, "first_chapter": 1, "first_block": 1, "quote": "a tier 1 initiate"},
                    {"value": "3", "count": 4, "first_chapter": 1, "first_block": 5, "quote": "a tier 3 warden"},
                    {"value": "9", "count": 2, "first_chapter": 4, "quote": "a tier 9 sovereign"},
                ],
            },
            {
                "head": "badge",
                "kind": "number",
                "ranks": "label",
                "top": "",
                "quote": "badge 1 and badge 2",
                "rungs": [
                    {"value": "1", "count": 3, "first_chapter": 1, "quote": "badge 1"},
                    {"value": "2", "count": 3, "first_chapter": 1, "quote": "badge 2"},
                ],
            },
        ],
    }


def _board(chapter=1, blocks=(0, 2, 6)):
    return Storyboard.model_validate({
        "novel_id": "invented",
        "chapter": chapter,
        "segments": [{
            "segment_id": "s1",
            "chapter": chapter,
            "block_from": 0,
            "block_to": max(blocks),
            "layer": "present",
            "place": "guild court",
            "story_time": "morning",
        }],
        "panels": [
            {
                "panel_id": f"p{i}",
                "segment_id": "s1",
                "layer": "present",
                "purpose": "dialogue",
                "visual": "Mira speaks",
                "cast": [{"entity_id": "m", "name": "Mira"}],
                "source_blocks": [blk],
            }
            for i, blk in enumerate(blocks)
        ],
    })


def test_disclosed_ladders_respect_chapter_and_block_position():
    from echotales.pipeline.knowledge.glossary import disclosed_ladders

    g = _glossary()
    # Before block 1 in chapter 1: nothing disclosed yet.
    assert disclosed_ladders(g, chapter=1, block=0) == []
    # At block 2 in chapter 1: only tier 1 is disclosed; tier 3, tier 9, and label ladders are absent.
    early = disclosed_ladders(g, chapter=1, block=2)
    assert len(early) == 1
    assert early[0]["head"] == "tier"
    assert [r["value"] for r in early[0]["rungs"]] == ["1"]
    assert early[0]["top"] == ""
    # At block 5 in chapter 1: tier 1 and tier 3 are disclosed, still not tier 9.
    mid = disclosed_ladders(g, chapter=1, block=5)
    assert [r["value"] for r in mid[0]["rungs"]] == ["1", "3"]
    assert mid[0]["top"] == ""
    # By chapter 4: all three rungs and the proven top are disclosed.
    late = disclosed_ladders(g, chapter=4)
    assert [r["value"] for r in late[0]["rungs"]] == ["1", "3", "9"]
    assert late[0]["top"] == "9"


def test_staging_prompt_never_leaks_future_rank_ladder_terms():
    llm = _RecordingLLM()
    board = _board(chapter=1, blocks=(0, 2, 6))
    stage_board(
        board, llm,
        source_blocks={0: "Mira entered.", 2: "A tier 1 initiate bowed.", 6: "A tier 3 warden watched."},
        known_names={"Mira"},
        glossary=_glossary(),
    )
    staging_prompts = [p for name, p in llm.prompts if name == "StagingAnswers"]
    assert len(staging_prompts) == 1
    prompt = staging_prompts[0]
    p0_sec, rest = prompt.split("panel_id: p1")
    p1_sec, p2_sec = rest.split("panel_id: p2")

    assert "ranks:" not in p0_sec
    assert "tier 1" in p1_sec
    assert "tier 3" not in p1_sec
    assert "tier 9" not in p1_sec
    assert "tier 1" in p2_sec and "tier 3" in p2_sec
    assert "tier 9" not in p2_sec
    assert "badge" not in prompt
