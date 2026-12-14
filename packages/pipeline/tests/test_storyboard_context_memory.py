from types import SimpleNamespace

from echotales.pipeline.storyboard.context_memory import retrieve_context
from echotales.pipeline.storyboard.director import _Know, _plan_range
from echotales.pipeline.storyboard.inputs import ChapterInput, Line, Scene
from echotales.pipeline.storyboard.plan_schema import LWindow
from echotales.pipeline.storyboard.validators import Report


class Source:
    def chapter_numbers(self, novel_id):
        return [1, 2, 3, 5]

    def get_chapter(self, novel_id, number):
        return SimpleNamespace(blocks=[SimpleNamespace(index=0, text=f"earlier chapter {number}")])


def test_memory_uses_only_prior_sources_and_audits_abstentions():
    inp = ChapterInput("synthetic", 3, {0: "earlier beat", 1: "current beat", 2: "future secret"}, [], [], [])
    text, records = retrieve_context(Source(), inp, 1, 1)
    assert "earlier chapter 2" in text and "earlier chapter 1" in text
    assert "earlier beat" in text and "future secret" not in text
    assert {r["scope"] for r in records} >= {"arc", "prior_chapter", "current_prefix", "supporting_evidence"}
    assert all("question" in r and "source" in r and "abstention" in r for r in records)


def test_production_prompt_never_includes_next_or_future_brief(monkeypatch):
    inp = ChapterInput("synthetic", 3, {0: "current text", 1: "future secret"}, [Line("s0", 0, "narration", "current text")], [], [])
    prompts = []
    systems = []
    def fake_ask(client, inp, prompt, schema, system, report):
        prompts.append(prompt)
        systems.append(system)
        return LWindow(panels=[])
    monkeypatch.setattr("echotales.pipeline.storyboard.director._ask", fake_ask)
    report = Report()
    _plan_range(None, inp, Scene(0, 1), (0, 0), "", True, False, report, _Know({}, {"secret": "future brief"}, True, Source()))
    assert "future secret" not in prompts[0]
    assert "future brief" not in prompts[0]
    assert "NEXT (" not in prompts[0]
    assert "DISCLOSURE CONTROL" in prompts[0]
    assert "You know only the supplied passage" in systems[0]
    assert "You know the whole novel" not in systems[0]
    assert any(row["rule"] == "context_retrieval" for row in report.log)


def test_disclosure_safe_context_is_protected_from_prompt_budget_drops():
    from echotales.pipeline.storyboard import prompts

    inp = ChapterInput("synthetic", 3, {0: "current text"}, [], [], [])
    prompt = prompts.build_prompt(
        inp, [], [], [], [], chapter_start=True, fixed_presence=True, carry="",
        context_memory="PRIOR SOURCE CONTEXT: protected fact", budget_tokens=1,
    )
    assert "protected fact" in prompt
    assert "context-memory" not in prompts.last_assembly["dropped"]
    assert prompts.last_assembly["tokens"] > 1  # caller must reject an impossible protected prompt


def test_unfit_protected_prompt_bisects_before_source_preserving_fallback(monkeypatch):
    from echotales.pipeline.storyboard import director

    monkeypatch.setattr(director, "CONTEXT_TOKENS", director.ANSWER_RESERVE)
    inp = ChapterInput(
        "synthetic", 3, {i: f"line {i}" for i in range(8)},
        [Line(f"s{i}", i, "narration", f"line {i}") for i in range(8)], [], [],
    )
    asked = []
    monkeypatch.setattr(director, "_ask", lambda *args, **kwargs: asked.append(args))
    report = Report()
    know = _Know({}, None, True, Source())
    plan = director._plan_range(None, inp, Scene(0, 7), (0, 7), "", True, False, report, know)
    assert not asked
    assert len(plan.panels) == 2
    assert report.llm_calls == report.llm_failures == 0
    assert sum(row["rule"] == "prompt_budget_fallback" for row in report.log) == 2


def test_scoped_evidence_filters_observer_and_ambiguous_persona(monkeypatch):
    from echotales.core.enums import OBSERVER_READER
    from echotales.core.interval import Certainty
    from echotales.core.models import DiscoursePosition
    from echotales.pipeline.storyboard.inputs import RosterEntry

    cutoff = DiscoursePosition(chapter=3, offset=0)
    interval = SimpleNamespace(contains=lambda _: Certainty.CERTAIN)
    binding = SimpleNamespace(persona_id="body-a", observer_id="READER", learned_at_pos=cutoff, interval=interval)
    class EvidenceSource(Source):
        def get_self_persona_bindings(self, self_id):
            return [binding]
    class Resolver:
        def __init__(self, store, novel_id):
            pass
        def state_of(self, sid, **kwargs):
            assert kwargs["observer_id"] == OBSERVER_READER
            return SimpleNamespace(persona_ids=["body-a"] if sid == "a" else ["b1", "b2"])
        def resolve_admissible_attributes(self, pid, **kwargs):
            assert kwargs["knowledge_pos"] == cutoff
            def attr(value, observer, source, learned=cutoff):
                return SimpleNamespace(key="hair_color", value=value, observer_id=observer,
                                       source_row_id=source, learned_at_pos=learned, interval=interval)
            return [attr("blue", "READER", 12), attr("secret", "someone", 13),
                    attr("future", "READER", 14, DiscoursePosition(chapter=3, offset=1))]
    monkeypatch.setattr("echotales.pipeline.storyboard.context_memory.StateResolver", Resolver)
    monkeypatch.setattr("echotales.pipeline.storyboard.context_memory.current_bindings", lambda b: b)
    inp = ChapterInput("synthetic", 3, {0: "Ada and Ben enter."}, [],
                       [RosterEntry("a", "Ada"), RosterEntry("b", "Ben")], [])
    scene = Scene(0, 0, present_ids=["a", "b"])
    text, records = retrieve_context(EvidenceSource(), inp, 0, 0, scene)
    assert '"value": "blue"' in text and '"source": "12"' in text
    assert "secret" not in text and "future" not in text
    assert any(r["abstention"] == "ambiguous or absent active persona" for r in records)
    assert any(r.get("query", {}).get("persona_id") == "body-a" for r in records)


def test_nonpresent_layer_never_resolves():
    from echotales.pipeline.storyboard.schema import Layer
    inp = ChapterInput("synthetic", 3, {0: "Ada"}, [], [], [])
    text, records = retrieve_context(Source(), inp, 0, 0, Scene(0, 0, layer=Layer.IMAGINED))
    assert "GUARDED EVIDENCE" not in text
    assert any(r["abstention"] == "scene is absent or not present time" for r in records)
