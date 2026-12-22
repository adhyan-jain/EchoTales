"""CLI dispatch — the layer that makes `echotales` a usable tool.

One entry point per verb, each returning a POSIX exit code. The `run` verb
executes the whole pipeline in order, because the phases have hard
dependencies: mentions need segments, attribution needs mentions, resolution
needs local groups. Running them out of order silently produces empty output
rather than failing, so the ordering lives here rather than in a README.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from echotales.core.enums import OBSERVER_READER, TargetKind
from echotales.core.models import StageStatus
from echotales.core.pipeline_run import (
    PartialStageFailure,
    digest_text,
    ensure_pipeline_run,
    source_digest_of,
)
from echotales.core.state import StateResolver
from echotales.core.store import Store
from echotales.pipeline.config import get_settings
from echotales.pipeline.engines import registry as engine_registry
from echotales.pipeline.version import PIPELINE_VERSION

log = logging.getLogger(__name__)


@dataclass(slots=True)
class StageTiming:
    name: str
    seconds: float
    detail: str = ""


@dataclass(slots=True)
class RunReport:
    novel_id: str
    stages: list[StageTiming] = field(default_factory=list)
    failed: str | None = None

    @property
    def total_seconds(self) -> float:
        return sum(s.seconds for s in self.stages)

    def render(self) -> str:
        lines = [f"\n=== pipeline run: {self.novel_id} ==="]
        for stage in self.stages:
            lines.append(f"  {stage.name:<24} {stage.seconds:7.1f}s   {stage.detail}")
        lines.append(f"  {'TOTAL':<24} {self.total_seconds:7.1f}s")
        if self.failed:
            lines.append(f"  FAILED at: {self.failed}")
        return "\n".join(lines)


def _open_store(args: argparse.Namespace) -> Store:
    return Store(getattr(args, "db", None) or get_settings().db_path)


def _build_client(store: Store, *, no_llm: bool = False, tasks=None):  # type: ignore[no-untyped-def]
    """Construct the run's `ModelClient`, or None for a deterministic run.

    Returns None rather than a stub client when the backend is `stub`, because
    stages branch on `client is None` to pick their deterministic path — a stub
    client would make them take the model path and get canned answers, which
    reads as a working LLM run in the report and is not one.
    """
    from echotales.pipeline.config import ModelBackend
    from echotales.pipeline.llm.client import ModelClient

    if no_llm:
        return None
    client = ModelClient(store=store)
    # A registered provider (research Track B) must not be swallowed by the stub -> None shortcut below.
    if client.backend is ModelBackend.STUB and client._override is None:
        print("note: ECHOTALES_MODEL_BACKEND=stub — running deterministic, no model calls.")
        return None
    if client._override is not None:
        print(f"model backend: provider override ({client._override.model}, track {client._override.track})")
        return client
    client.require_ready(tasks)
    print(f"model backend: {client.backend.value}")
    return client


def _chapter_range(spec: str | None):  # type: ignore[no-untyped-def]
    from echotales.pipeline.ingest.adapters import ChapterRange

    return ChapterRange.parse(spec) if spec else None


# ---------------------------------------------------------------------------
# run — the whole pipeline
# ---------------------------------------------------------------------------


def cmd_run(args: argparse.Namespace) -> int:
    """Execute every phase in dependency order."""
    from echotales.pipeline.anaphora import resolve_anaphora_for_novel as anaphora_resolve
    from echotales.pipeline.ingest import get_source, ingest_novel
    from echotales.pipeline.mentions import detect_mentions, load_or_seed
    from echotales.pipeline.persona import build_personas
    from echotales.pipeline.resolve import resolve_novel as global_resolve
    from echotales.pipeline.segment import segment_novel
    from echotales.pipeline.speakers import attribute_novel

    novel = args.novel
    store = _open_store(args)
    chapters = _chapter_range(args.chapters)

    try:
        config = get_source(novel, args.sources)
    except KeyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    lexicon = load_or_seed(config.lexicon)
    report = RunReport(novel_id=novel)

    # One client for the whole run, threaded into every stage that can use a
    # model. Preflight here rather than per stage: discovering a missing model
    # on chapter 140 of a 199-chapter run wastes the run, and the failure mode
    # is a silent quality drop, not a crash.
    client = _build_client(store, no_llm=getattr(args, "no_llm", False))

    # Core Pipeline Hardening #5: `RunReport`/`StageTiming` above are
    # in-memory only and lost on crash -- this is the actual persisted
    # record. `source_digest` keys off the EPUB's real bytes (not the novel
    # id alone), so a re-run against unchanged source text can eventually be
    # recognised as such; per-stage `input_digest` here is deliberately
    # coarse (source_digest + stage name + this pipeline_version) rather than
    # a full per-stage data-dependency hash -- genuine per-chapter incremental
    # resume is explicitly out of scope for this phase (see the approved
    # plan's Resumability strategy section), so this only ever answers "did
    # this stage run at all against this exact source, this run" rather than
    # "did any upstream input actually change".
    source_digest = source_digest_of(config.path)
    pipeline_run = ensure_pipeline_run(
        store, novel_id=novel, source_digest=source_digest, pipeline_version=PIPELINE_VERSION, is_build=True
    )

    def stage(name: str, fn):  # type: ignore[no-untyped-def]
        """Timing/report wrapper around `jobs.run_stage` -- the one code
        path this and `jobs.py::run_job` both go through for StageRun
        bookkeeping, rather than each keeping its own copy."""
        from echotales.pipeline.jobs import run_stage

        started = time.perf_counter()
        input_digest = digest_text(f"{source_digest}|{name}|v{PIPELINE_VERSION}")
        try:
            # `skip_if_succeeded=False`: `echotales run` has always executed
            # every phase unconditionally (its coarse digest doesn't depend
            # on upstream output, only source+stage-name+version); the new
            # skip-on-matching-digest behaviour is for HTTP-triggered jobs
            # (`jobs.py::_dispatch`'s finer per-stage digests), not a change
            # to this command's existing behaviour.
            result = run_stage(
                store, run_id=pipeline_run.run_id, stage_name=name,
                input_digest=input_digest, fn=fn, skip_if_succeeded=False,
            )
        except PartialStageFailure as exc:
            report.failed = name
            print(report.render())
            print(f"\npartial failure in {name}: {exc}", file=sys.stderr)
            raise
        except Exception as exc:
            report.failed = name
            print(report.render())
            print(f"\nerror in {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
            raise
        elapsed = time.perf_counter() - started
        detail = getattr(result, "summary", lambda: "")()
        first_line = detail.splitlines()[0] if detail else ""
        report.stages.append(StageTiming(name, elapsed, first_line))
        if args.verbose and detail:
            print(detail)
        return result

    try:
        stage("0 ingest", lambda: ingest_novel(novel, store, sources_path=args.sources, chapters=chapters))
        stage("2 segment", lambda: segment_novel(novel, store))
        # `--ner` beats config.json for this run only: a copy, so the process-wide settings are not mutated.
        ner = getattr(args, "ner", None)
        mention_settings = get_settings().model_copy(update={"mentions_detector": ner}) if ner else None
        stage("3 mentions", lambda: detect_mentions(
            novel, store, lexicon=lexicon, client=client, settings=mention_settings))
        stage(
            "4 speakers",
            lambda: attribute_novel(
                novel,
                store,
                client=client,
                llm_chapter_cutoff=getattr(args, "llm_attribution_chapters", 0.0),
            ),
        )
        stage(
            "5 anaphora",
            lambda: anaphora_resolve(
                novel,
                store,
                recover_pronoun_speakers=getattr(args, "recover_pronoun_speakers", False),
            ),
        )
        from echotales.pipeline.corrections import CorrectionLog

        # Keyed by the *database's* stem, not just the novel id. Entity ids are
        # now a stable function of (novel_id, first alias surface, first
        # discourse position) rather than an in-process counter (Core Pipeline
        # Hardening #9.1, resolve/runner.py::_stable_entity_id) -- a rerun over
        # *identical* upstream input reproduces the same ids. A scratch --db run
        # over different or partial chapter data can still legitimately mint
        # different first-attested positions than the canonical
        # data/db/<novel>.db for the same character, so this
        # per-DB-stem keying stays as a safety measure: auto-flags referencing
        # those ids must never land in that novel's real corrections log. A
        # canonical run's db stem already equals the novel id, so this is a
        # no-op there.
        corrections_log = CorrectionLog(Path("data/corrections") / f"{Path(store.path).stem}.jsonl")
        def _resolve_and_propose() -> Any:
            from echotales.pipeline.resolve.continuity import run_post_resolve

            out = global_resolve(
                novel,
                store,
                lexicon=lexicon,
                corrections_log=corrections_log,
                force_rewipe=getattr(args, "force_rewipe", False),
            )
            run_post_resolve(novel, store)
            return out

        stage("6 resolve", _resolve_and_propose)
        # 6b reader pass: a model shown the cast names every quoted line's speaker and reads appearance, ages and
        # new names, each with an evidence quote (decisions D11-D13). After resolve because it needs the cast;
        # before personas so a code name it links (Fool -> Klein) is an alias when personas are built.
        if client is not None and not getattr(args, "skip_reader", False):
            from echotales.pipeline.reader.runner import read_novel

            stage("6b reader", lambda: read_novel(novel, store, client))
        # Phase 7 runs last because it reads what every earlier phase produced:
        # resolved entities, their attributed dialogue, and the NER-derived kind
        # that says which of them are people at all.
        stage("7 personas", lambda: build_personas(novel, store, client=client, prefix_causal=get_settings().persona_prefix_causal))
        # 7a fills gender for characters the pronoun rule left unknown, before appearance and voice casting read it.
        from echotales.pipeline.persona.gender import infer_missing_genders

        stage("7a gender", lambda: infer_missing_genders(novel, store, client))
        # 7b reads the personas 7 just minted and needs a model: appearance is
        # never stated by an honorific the way age is, so there is no
        # deterministic path to fall back to (see appearance_extract's docstring).
        if client is not None and not getattr(args, "skip_appearance", False):
            from echotales.pipeline.resolve.appearance_extract import extract_appearance

            stage("7b appearance", lambda: extract_appearance(novel, store, client=client))
    except Exception:
        store.update_pipeline_run_status(pipeline_run.run_id, StageStatus.FAILED)
        store.close()
        raise

    store.update_pipeline_run_status(pipeline_run.run_id, StageStatus.SUCCEEDED)
    print(report.render())
    print(f"\ngraph written to: {store.path}")
    print(f"review it with:   uv run echotales review --novel {novel}")
    store.close()
    return 0


# ---------------------------------------------------------------------------
# review — human inspection
# ---------------------------------------------------------------------------


def cmd_review(args: argparse.Namespace) -> int:
    """Produce human-readable review artifacts."""
    from echotales.pipeline.review import build_review, write_html, write_jsonl

    store = _open_store(args)
    if store.chapter_count(args.novel) == 0:
        print(
            f"error: no chapters for {args.novel!r} in {store.path}.\n"
            f"Run first:  uv run echotales run --novel {args.novel}",
            file=sys.stderr,
        )
        return 2

    script_chapters = None
    if getattr(args, "script", None):
        script_range = _chapter_range(args.script)
        if script_range is not None:
            script_chapters = [
                c.number for c in store.iter_chapters(args.novel) if c.number in script_range
            ]

    review = build_review(
        store, args.novel, top_n=args.top, samples=args.samples, script_chapters=script_chapters
    )
    print(review.render_console(limit=args.top))

    out_dir = Path(args.out)
    if not args.no_files:
        html_path = write_html(review, out_dir / f"{args.novel}-review.html")
        jsonl_path = write_jsonl(review, out_dir / f"{args.novel}-entities.jsonl")
        print(f"\nHTML report : {html_path}")
        print(f"JSONL export: {jsonl_path}")
        print("\nOpen the HTML in a browser to review entities with their evidence.")
    store.close()
    return 0


# ---------------------------------------------------------------------------
# query — state_of
# ---------------------------------------------------------------------------


def cmd_query(args: argparse.Namespace) -> int:
    if args.query_command == "attributes":
        return _query_attributes(args)
    if args.query_command != "state-of":
        print(f"unknown query: {args.query_command}", file=sys.stderr)
        return 2

    store = _open_store(args)
    resolver = StateResolver(store, args.novel)

    target = args.target
    # Accept a human-readable label as well as an id, since ids are generated.
    if not store.get_self(target):
        matches = [
            e
            for e in store.all_selves(args.novel)
            if e.canonical_label.casefold() == target.casefold()
        ]
        if matches:
            target = matches[0].id
        else:
            print(f"error: no entity {args.target!r} in {args.novel}", file=sys.stderr)
            print("       list them with: uv run echotales review", file=sys.stderr)
            return 2

    result = resolver.state_of(
        target,
        target_kind=TargetKind(args.kind),
        timeline_id=args.timeline,
        position=args.chapter,
        observer_id=args.observer,
    )
    print(json.dumps(result.model_dump(), indent=2, default=str))
    store.close()
    return 0


# ---------------------------------------------------------------------------
# export / eval
# ---------------------------------------------------------------------------


def cmd_export_companion(args: argparse.Namespace) -> int:
    from echotales.pipeline import paths
    from echotales.pipeline.companion import build_companion, write_companion_site

    if args.through is None:
        print("refusing: export companion needs --through N, the last chapter the reader has finished", file=sys.stderr)
        return 2
    store = _open_store(args)
    try:
        data = build_companion(store, args.novel, args.through)
    finally:
        store.close()
    out = Path(args.out) if args.out else paths.EXPORTS_DIR / "companion" / args.novel / f"through-{args.through:g}"
    write_companion_site(data, out)
    print(f"companion through chapter {args.through:g}: {len(data['cards'])} characters, "
          f"{len(data['relationships'])} relationships, {len(data['glossary'])} glossary terms -> {out}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    if args.what == "companion":
        return cmd_export_companion(args)
    from echotales.pipeline.review import build_review, write_jsonl

    store = _open_store(args)
    review = build_review(store, args.novel, top_n=10**6, samples=args.samples)
    path = write_jsonl(review, Path(args.out or "data/gold") / f"{args.novel}-entities.jsonl")
    print(f"exported {len(review.entities):,} entities to {path}")
    store.close()
    return 0



if TYPE_CHECKING:  # `GoldSet` is imported lazily inside cmd_eval at runtime
    from echotales.pipeline.eval.gold import GoldSet


def _recall_at_k_report(
    store: Store, novel_id: str, tier_gold: GoldSet, args: object, *, tier: str
) -> dict[str, object]:
    """Retriever recall@k for one gold tier, broken down by alias type.

    Factored out of `cmd_eval` when the SILVER tier arrived, because the block
    it replaces sat inside `if confirmed.mentions:` and confirmed gold has been
    empty corpus-wide since EVOLUTION 4.74 -- so the only recall number this
    tool ever printed was the self-retrieval smoke test, which hardcodes
    RIGID_NAME and cannot exercise the TRANSFERABLE_TITLE gate at all.

    The retriever is rebuilt here from resolved mentions rather than reused
    from resolution, and it is given each mention's real surrounding text.
    Passing `""` as context -- as this code did until 2026-09-24 -- silently
    zeroes the 0.35 contextual half of `CandidateRetriever.retrieve`'s blend,
    so the reported number described a lexical-only retriever that no
    production path uses.
    """
    from echotales.pipeline.eval.retriever_eval import (
        DEFAULT_KS,
        EvalMode,
        build_gold_retrieval_cases,
        evaluate_recall,
        miss_report,
    )
    from echotales.pipeline.resolve.retrieve import CandidateRetriever

    # Context must be built exactly as production builds it, or the number
    # describes a retriever no path uses. Production (`resolve/runner.py`)
    # calls `_context_for(mention, chapter.story_text)` -- a fixed window
    # around the surface in the whole chapter. An earlier fix here passed the
    # mention's block text instead: better than the empty string it replaced,
    # but still not what resolution sees. Reusing the function is the only way
    # the two cannot drift again.
    from echotales.pipeline.resolve.runner import _context_for

    chapter_text: dict[float, str] = {}

    def _production_context(mention: object) -> str:
        chapter = mention.chapter  # type: ignore[attr-defined]
        if chapter not in chapter_text:
            chapter_obj = store.get_chapter(novel_id, chapter)
            chapter_text[chapter] = chapter_obj.story_text if chapter_obj else ""
        return _context_for(mention, chapter_text[chapter])  # type: ignore[arg-type]

    retriever = CandidateRetriever()
    for mention in store.get_mentions(novel_id, resolved_only=True):
        if not mention.target_id:
            continue
        retriever.observe(
            mention.target_id,
            mention.text,
            _production_context(mention),
            mention.chapter,
            label=mention.text,
        )
    cases, unmapped = build_gold_retrieval_cases(tier_gold, store, novel_id)
    print(
        f"\n  -- {tier} retriever recall@k "
        f"({len(cases):,} cases, {unmapped} identities unmapped) --"
    )
    if not cases:
        print("  no gold mention mapped to a system target_id -- recall@k untested.")
        return {"cases": 0, "unmapped": unmapped}
    result = evaluate_recall(retriever, cases, mode=EvalMode.GOLD)
    print("  " + result.summary().replace("\n", "\n  "))
    if getattr(args, "report", False):
        print("  " + miss_report(result).replace("\n", "\n  "))
    return {
        "cases": len(cases),
        "unmapped": unmapped,
        "overall": {str(k): result.recall_at(k) for k in DEFAULT_KS},
        "by_alias_type": {
            alias: {str(k): result.recall_at_by_type(alias, k) for k in DEFAULT_KS}
            for alias in sorted(result.by_alias_type_total)
        },
        "by_alias_type_n": dict(result.by_alias_type_total),
    }


def cmd_eval(args: argparse.Namespace) -> int:
    from echotales.pipeline.eval import (
        EvalMode,
        build_gold_retrieval_cases,
        build_self_retrieval_cases,
        evaluate_recall,
        miss_report,
    )
    from echotales.pipeline.eval.coref_score import score_all, score_b3
    from echotales.pipeline.eval.gold import SILVER_BANNER, read_gold
    from echotales.pipeline.resolve.retrieve import CandidateRetriever

    store = _open_store(args)
    retriever = CandidateRetriever()
    for mention in store.get_mentions(args.novel, resolved_only=True):
        if mention.target_id:
            retriever.observe(
                mention.target_id, mention.text, "", mention.chapter, label=mention.text
            )

    # Escalation rate, printed first because it describes the run being
    # scored rather than the scoring. Non-negotiable #7 calls this "a reported
    # metric, not a failure mode" and `docs/design/architecture.md` Section 7 calls it a
    # claimed contribution; until 2026-09-23 nothing called the function that
    # computed it (EVOLUTION 4.79).
    escalation = store.escalation_summary()
    print("=== LLM escalation (from the persisted llm_call table) ===")
    if not escalation["calls"]:
        print(
            "  no LLM calls recorded for this database -- a deterministic or "
            "stub-mode run, or a database whose calls predate llm_call logging."
        )
    else:
        print(
            f"  calls={escalation['calls']:,}  escalations={escalation['escalations']:,}"
            f"  rate={escalation['escalation_rate']:.1%}"
            f"  tokens={escalation['tokens']:,}"
            f"  avg latency={escalation['avg_latency_ms']:,.0f}ms"
        )
        for row in escalation["by_stage"]:
            calls = row.get("calls") or 0
            esc = row.get("escalations") or 0
            print(
                f"    {row.get('stage', '?'):<22} tier={row.get('tier', '?'):<10}"
                f" calls={calls:>6,} escalated={esc:>5,}"
                f" ({(esc / calls if calls else 0):.1%})"
            )

    metrics: dict[str, object] = {"escalation": escalation}

    cases = build_self_retrieval_cases(retriever)
    result = evaluate_recall(retriever, cases, mode=EvalMode.SELF_RETRIEVAL)
    print(result.summary())
    print(
        "\nNote: this is the self-retrieval smoke test, not a recall@k result. "
        "See the gold comparison below for that."
    )

    # Gold comparison: automatic whenever data/gold/<novel>.jsonl exists, so
    # every eval run against an annotated novel is a regression check against
    # the same fixed reference, not a one-off number. Reported in two tiers --
    # draft (provenance=model, includes every record) and confirmed-only
    # (`GoldSet.confirmed_only`) -- because a number computed from unconfirmed
    # drafts is not a "result" per gold.py's own contract, and silently
    # blending the two would make that distinction invisible in the printout.
    gold_path = Path(getattr(args, "gold", None) or f"data/gold/{args.novel}.jsonl")
    gold = read_gold(gold_path, novel_id=args.novel)

    # Structural validation before scoring, not after: a file with colliding
    # keys or spans that do not sit at their offsets produces a number that
    # looks fine and means nothing, and that number is what gets quoted.
    if getattr(args, "validate_gold", False):
        from echotales.pipeline.eval.validate_gold import validate_gold, write_report

        report = validate_gold(gold, str(gold_path), store)
        print("\n" + report.summary())
        out = write_report(report, Path("data/eval/validation") / f"{gold_path.stem}.json")
        print(f"\nvalidation report: {out}")
        store.close()
        return 0 if report.ok else 1

    print(f"\n=== gold comparison: {gold_path} ===")
    if not gold.mentions:
        print(f"  no gold file at {gold_path} -- skipping. See `echotales export`/eval/draft.py.")
    else:
        print(f"  {gold.coverage()}")
        draft_score = score_b3(store, args.novel, gold.entities_only)
        print("\n  -- all drafted annotations (not a result, see confirmed-only below) --")
        print("  " + draft_score.summary().replace("\n", "\n  "))
        # Standard metrics alongside the project's own B-cubed variant. They
        # answer the same question under the textbook definitions (an unlinked
        # mention is a singleton, not a penalty), which is the only form
        # comparable to BookNLP/LitBank/LINK-KG numbers. Printed together so
        # nobody has to guess which convention a reported figure used.
        print("\n  -- standard metrics, same mentions, textbook definitions --")
        for metric in score_all(store, args.novel, gold.entities_only):
            print("  " + metric.summary())
        # Recall@1 with a 95% bootstrap interval, so a difference between two
        # runs can be read as a difference rather than as noise. Computed over
        # the same mentions `score_all` used.
        from echotales.pipeline.eval.coref_score import _system_partition
        from echotales.pipeline.eval.stats import bootstrap_ci, rate

        # `_system_partition`, not a fresh lookup: a gold offset is
        # chapter-absolute and `mention.offset` is block-local, so keying on
        # the raw pair silently matches almost nothing. Writing that lookup a
        # third time is how `score_b3`'s documented "silently matches nothing
        # past the chapter's first block" bug happened; there is one
        # translation and this uses it.
        entities_only = gold.entities_only
        partition = _system_partition(store, args.novel, entities_only)
        linked = [bool(partition.get(m.key)) for m in entities_only.mentions]
        if linked:
            interval = bootstrap_ci(
                linked, rate, seed=getattr(args, "global_seed", 20260923)
            )
            print(
                f"\n  gold mentions the system linked at all: "
                f"{interval.summary()} (n={len(linked):,}, "
                f"{interval.resamples:,} resamples)"
            )
            metrics["linked_share"] = {
                "point": interval.point,
                "ci_low": interval.low,
                "ci_high": interval.high,
                "n": len(linked),
                "resamples": interval.resamples,
            }

        # Held-out conformal coverage: the (1-alpha) guarantee validated on a
        # LATER chapter range than it was calibrated on. `calibrate_from_gold`
        # fits and reports on the same samples, which is a fit statistic.
        from echotales.pipeline.eval.calibrate import held_out_coverage

        coverage = held_out_coverage(args.novel, store, gold.confirmed_only.entities_only)
        print("\n  -- held-out conformal coverage --")
        print("  " + coverage.summary().replace("\n", "\n  "))
        metrics["held_out_coverage"] = {
            "split_chapter": coverage.split_chapter,
            "calibration_size": coverage.calibration_size,
            "test_size": coverage.test_size,
            "empirical": coverage.empirical_coverage,
            "target": coverage.target_coverage,
            "false_links": coverage.false_links,
        }

        # SILVER tier. The honest middle ground between the draft tier (which
        # includes records the pipeline drafted from its own output, so it
        # cannot score that pipeline) and the confirmed tier (empty, and
        # staying empty until a person adjudicates record by record). These
        # were drafted by a different model family than the one under test,
        # reading chapter text rather than the `mention` table.
        #
        # This is the tier every number in docs/ is computed from as of
        # 2026-09-24, and the banner travels with the number precisely because
        # the retracted B-cubed result (EVOLUTION 4.74) was quoted for six
        # weeks by people reading a printout rather than the provenance note
        # beside it.
        silver = gold.silver_only.entities_only
        if silver.mentions:
            print(f"\n  -- SILVER tier ({len(silver.mentions):,} records) --")
            print(f"  {SILVER_BANNER}")
            silver_score = score_b3(store, args.novel, silver)
            print("  " + silver_score.summary().replace("\n", "\n  "))
            silver_metrics: dict[str, object] = {
                "banner": SILVER_BANNER,
                "records": len(silver.mentions),
                "b3_project_variant": {
                    "precision": silver_score.precision,
                    "recall": silver_score.recall,
                    "f1": silver_score.f1,
                },
            }
            for metric in score_all(store, args.novel, silver):
                print("  " + metric.summary())
                silver_metrics[metric.name.lower().replace("-", "_")] = {
                    "precision": metric.precision,
                    "recall": metric.recall,
                    "f1": metric.f1,
                }
            silver_metrics["recall_at_k"] = _recall_at_k_report(
                store, args.novel, silver, args, tier="SILVER"
            )
            metrics["silver"] = silver_metrics
        else:
            print("\n  -- SILVER tier: 0 records (every record here is circular) --")

        confirmed = gold.confirmed_only.entities_only
        if confirmed.mentions:
            confirmed_score = score_b3(store, args.novel, confirmed)
            print("\n  -- confirmed only (this is the reportable result) --")
            print("  " + confirmed_score.summary().replace("\n", "\n  "))
            for metric in score_all(store, args.novel, confirmed):
                print("  " + metric.summary())
            if args.report:
                print(confirmed_score.worst_report())

            # Real retriever recall@k (HANDOFF defect #4): confirmed gold
            # identities mapped to system target_ids, so the retriever gate
            # (recall@10 on TRANSFERABLE_TITLE) is measured against something
            # other than the self-retrieval smoke test above.
            from echotales.pipeline.resolve.retrieve import CandidateRetriever

            gold_retriever = CandidateRetriever()
            for mention in store.get_mentions(args.novel, resolved_only=True):
                if mention.target_id:
                    gold_retriever.observe(
                        mention.target_id, mention.text, "", mention.chapter,
                        label=mention.text,
                    )
            gold_cases, unmapped = build_gold_retrieval_cases(confirmed, store, args.novel)
            print(f"\n=== gold recall@k ({len(gold_cases):,} cases, {unmapped} identities unmapped) ===")
            if gold_cases:
                gold_result = evaluate_recall(gold_retriever, gold_cases, mode=EvalMode.GOLD)
                print("  " + gold_result.summary().replace("\n", "\n  "))
                if args.report:
                    print("  " + miss_report(gold_result).replace("\n", "\n  "))
            else:
                print("  no gold mention mapped to a system target_id -- recall@k untested.")
        else:
            print(
                "\n  0 confirmed records -- nothing here is a reportable result yet."
            )
        if args.report:
            print(draft_score.worst_report())

    # Persist so a reported number traces back to a database, a gold file, a
    # seed and a commit -- `pipeline_run.py` has had this machinery with zero
    # callers outside `cmd_run` since it was written.
    from echotales.pipeline.eval.persist import persist_eval

    try:
        out_dir = persist_eval(
            store,
            args.novel,
            metrics=metrics,
            gold_path=str(gold_path),
            seed=getattr(args, "global_seed", 20260923),
        )
        print(f"\nresults persisted: {out_dir}")
    except (OSError, ValueError) as exc:
        print(f"\nwarning: could not persist results: {exc}", file=sys.stderr)

    store.close()
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    from echotales.pipeline.ingest import ingest_novel, ingest_text

    store = _open_store(args)
    text_source = getattr(args, "text", None)
    if text_source is not None:
        if text_source == "-":
            raw_text = sys.stdin.read()
            source_path = "<stdin>"
        else:
            path = Path(text_source)
            raw_text = path.read_text(encoding="utf-8")
            source_path = str(path)
        title = getattr(args, "title", None) or args.novel
        report = ingest_text(
            store,
            args.novel,
            title,
            raw_text,
            chapter=getattr(args, "chapter", None),
            source_path=source_path,
        )
    else:
        # `--sources` was parsed but never passed on, so a book outside data/sources.toml could not be ingested.
        report = ingest_novel(args.novel, store, sources_path=args.sources, chapters=_chapter_range(args.chapters))
    print(report.summary())
    store.close()
    return 0


def cmd_resolve(args: argparse.Namespace) -> int:
    from echotales.pipeline.ingest import get_source
    from echotales.pipeline.mentions import load_or_seed
    from echotales.pipeline.resolve import resolve_novel

    store = _open_store(args)
    if getattr(args, "title_holders_only", False):
        from echotales.pipeline.resolve.title_holders import link_title_holders

        report = link_title_holders(store, args.novel)
        print(report.summary())
        store.conn.commit()
        store.close()
        return 0
    if getattr(args, "kinds_only", False):
        from pathlib import Path

        from echotales.pipeline.config import get_settings
        from echotales.pipeline.resolve.kind_backfill import backfill_kinds

        cfg = get_settings()
        cache_path = Path(cfg.lexicon_path) / f"{args.novel}-ner-cache.json"
        stats = backfill_kinds(store, args.novel, cache_path)
        from echotales.pipeline.resolve.class_nouns import type_class_nouns

        categories = type_class_nouns(store, args.novel)
        print(f"class nouns: {', '.join(categories) or 'none'}")
        print(
            f"kind backfill: checked={stats['checked']} "
            f"classified={stats['classified']} left_default={stats['left_default']}"
        )
        store.conn.commit()
        store.close()
        return 0
    lexicon = load_or_seed(get_source(args.novel).lexicon)
    print(
        resolve_novel(
            args.novel,
            store,
            lexicon=lexicon,
            strict_kind_check=getattr(args, "strict_kind_check", False),
            force_rewipe=getattr(args, "force_rewipe", False),
            capture_evidence=getattr(args, "capture_evidence", False),
            evidence_run_tag=getattr(args, "evidence_run_tag", ""),
            # B2: `--chapters` was accepted and ignored; it now selects the chapters to resolve.
            chapters=_chapter_range(getattr(args, "chapters", None)),
        ).summary()
    )
    store.close()
    return 0


def cmd_annotate(args: argparse.Namespace) -> int:
    from echotales.pipeline.eval.blind_review import (
        build_tasks,
        read_answers,
        write_tasks,
    )
    from echotales.pipeline.eval.gold import write_gold

    store = _open_store(args)
    try:
        if args.emit:
            tasks = build_tasks(
                store,
                args.novel,
                chapters=_chapter_range(args.chapters),
                sample=args.sample,
                seed=args.seed,
            )
            path = write_tasks(tasks, args.tasks)
            print(f"{len(tasks):,} blind tasks written to {path}")
            print(
                "Fill in `identity` (your own name for the referent) or set "
                "`not_an_entity` to true.\nLeave a task blank to skip it -- a "
                "blank is 'nobody looked', never agreement."
            )
            return 0

        if not args.confirmed_by:
            print(
                "error: --confirmed-by is required when reading answers back. A "
                "confirmation that names nobody is how 6,952 machine-drafted "
                "records became 'human' provenance (EVOLUTION 4.74).",
                file=sys.stderr,
            )
            return 2
        gold = read_answers(
            args.tasks, novel_id=args.novel, confirmed_by=args.confirmed_by, store=store
        )
        out = Path(args.out or f"data/gold/{args.novel}-blind.jsonl")
        write_gold(gold, out)
        print(f"{len(gold.mentions):,} confirmed records written to {out}")
        print(f"  {gold.coverage()}")
        return 0
    finally:
        store.close()


def cmd_observations(args: argparse.Namespace) -> int:
    from echotales.pipeline.resolve.detect_observations import detect_observations

    store = _open_store(args)
    report = detect_observations(
        store, args.novel, include_revealed_self=args.include_revealed_self
    )
    print(report.summary())
    if not report.observations_written and not store.count_observations():
        # Said plainly: an empty observer axis makes every character-observer
        # query return nothing, which looks identical to "this character knows
        # nothing" and is the state every shipped database was in before
        # EVOLUTION 4.80.
        print(
            "\nno observations recorded -- every `--observer <character>` query will\n"
            "return an empty result, which is not the same claim as 'they know less'."
        )
    store.close()
    return 0


def cmd_ablate(args: argparse.Namespace) -> int:
    from echotales.pipeline.eval.ablate import REQUIRES_RERESOLVE, run_ablations

    store = _open_store(args)
    tag = getattr(args, "run_tag", "")
    captured = store.count_scoring_evidence(args.novel, tag)
    if not captured:
        print(
            f"no cached evidence for {args.novel!r} (run tag {tag!r}).\n"
            "Capture it first:\n"
            f"  echotales --db <db> resolve --novel {args.novel} --capture-evidence",
            file=sys.stderr,
        )
        store.close()
        return 2

    print(f"=== ablations: {args.novel} ({captured:,} cached evidence vectors) ===")
    rows = run_ablations(
        store,
        args.novel,
        run_tag=tag,
        conditions=getattr(args, "condition", None),
        link_threshold=getattr(args, "link_threshold", 0.8),
    )
    for row in rows:
        print(row.summary())

    out = getattr(args, "out", None)
    if out:
        import dataclasses
        import json
        from pathlib import Path

        payload = {
            "novel_id": args.novel,
            "db": getattr(args, "db", None) or get_settings().db_path,
            "run_tag": tag,
            "cached_evidence_vectors": captured,
            "link_threshold": getattr(args, "link_threshold", 0.8),
            "rows": [dataclasses.asdict(r) for r in rows],
            "requires_reresolve": dict(REQUIRES_RERESOLVE),
        }
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(payload, indent=2) + "\n")
        print(f"\nablation rows written: {out}")

    # Printed every run, not buried in a docstring: a reader comparing
    # conditions needs to know which ones are missing and why, or the absence
    # reads as "this axis did not matter".
    print("\nNot answerable from the cache (would need a real re-resolve):")
    for name, why in REQUIRES_RERESOLVE.items():
        print(f"  {name}: {why}")
    store.close()
    return 0


def cmd_webview(args: argparse.Namespace) -> int:
    from echotales.pipeline.webview import NovelSource, write_webview, write_webview_json

    sources: list[NovelSource] = []
    for raw in args.source:
        parts = raw.split(":", 2)
        if len(parts) < 2:
            print(f"error: --source must be DB_PATH:NOVEL_ID[:LABEL], got {raw!r}", file=sys.stderr)
            return 2
        db_path, novel_id = parts[0], parts[1]
        label = parts[2] if len(parts) > 2 else ""
        if not Path(db_path).exists():
            print(f"error: no database at {db_path!r}", file=sys.stderr)
            return 2
        sources.append(NovelSource(db_path=db_path, novel_id=novel_id, label=label))

    if args.format == "react":
        path = write_webview_json(sources, args.out)
        print(f"data written: {path}")
        print("start the React app with: cd webview && npm start")
        return 0

    path = write_webview(sources, args.out)
    print(f"viewer written: {path}")
    print(f"open it directly in a browser (file://{path.resolve()}), no server needed")
    return 0


def cmd_webview_server(args: argparse.Namespace) -> int:
    from echotales.pipeline.webview import NovelSource
    from echotales.pipeline.webview_server import serve

    sources: list[NovelSource] = []
    for raw in args.source or []:
        parts = raw.split(":", 2)
        if len(parts) < 2:
            print(f"error: --source must be DB_PATH:NOVEL_ID[:LABEL], got {raw!r}", file=sys.stderr)
            return 2
        db_path, novel_id = parts[0], parts[1]
        label = parts[2] if len(parts) > 2 else ""
        if not Path(db_path).exists():
            print(f"error: no database at {db_path!r}", file=sys.stderr)
            return 2
        sources.append(NovelSource(db_path=db_path, novel_id=novel_id, label=label))

    static_dir = Path(args.static_dir) if getattr(args, "static_dir", None) else None
    if static_dir is not None and not (static_dir / "index.html").is_file():
        print(f"error: no index.html in --static-dir {str(static_dir)!r} (run `npm run build` first)", file=sys.stderr)
        return 2
    serve(
        sources,
        host=args.host,
        port=args.port,
        static_dir=static_dir,
        corrections_dir=Path(getattr(args, "corrections_dir", "data/corrections")),
    )
    return 0


def cmd_voice(args: argparse.Namespace) -> int:
    """Phase 8: cast voices and render the script."""
    from echotales.pipeline import paths
    from echotales.pipeline.voice import get_engine, render_novel
    from echotales.pipeline.voice.bank import DEFAULT_BANK_KIND, load_bank
    from echotales.pipeline.voice.qa import engine_reference_f0

    store = _open_store(args)
    kind = getattr(args, "bank_kind", DEFAULT_BANK_KIND)
    try:
        bank = load_bank(kind, args.bank)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        print(
            f"voice bank {kind!r} not found; download and extract it under "
            f"{args.bank!r} (see HANDOFF Section 7; data/voice/<kind>/README.md for the audiobook banks)",
            file=sys.stderr,
        )
        return 2

    print(bank.bucket_report())
    if not bank.voices:
        print("error: voice bank is empty", file=sys.stderr)
        return 2

    print(f"voice bank {bank.bank_id}: licence {bank.licence}")
    if kind == "ears":
        print("WARNING: EARS voice bank is CC BY-NC 4.0 (non-commercial); use --bank-kind hifitts (CC BY 4.0) for anything you distribute")
    from echotales.pipeline.voice.bank import noncommercial_refusal

    if reason := noncommercial_refusal(
        kind, m4b=getattr(args, "m4b", False), allowed=getattr(args, "allow_noncommercial", False)
    ):
        print(f"error: {reason}", file=sys.stderr)
        return 2

    # Filter the novel's real chapter numbers rather than generating a range:
    # `ChapterRange` is float-valued so split chapters (45.1) fall inside it
    # naturally, and enumerating integers would silently drop them.
    wanted = None
    if selected := _chapter_range(args.chapters):
        wanted = [n for n in store.chapter_numbers(args.novel) if n in selected]

    engine_name = args.engine
    if not get_settings().enable_tts and engine_name != "stub":
        print(
            f"note: ECHOTALES_ENABLE_TTS=false overrides --engine {engine_name!r} -> stub "
            "(iterating on image generation only; flip the flag back on when done)"
        )
        engine_name = "stub"

    if engine_name == "stub":
        # The stub was the CLI default and `--m4b` would package it without a word: a valid, silent audiobook
        # (audit B7). Say so on every run and refuse to bind it into an M4B unless asked.
        print("WARNING: stub engine -- every line is SILENT placeholder audio; use --engine chatterbox for speech")
        if getattr(args, "m4b", False) and not getattr(args, "allow_stub_m4b", False):
            print("error: --m4b would package silent audio; pass --allow-stub-m4b to do it anyway", file=sys.stderr)
            return 2
    else:
        from echotales.pipeline.corrections import CorrectionLog, apply_pending
        from echotales.pipeline.review_gate import voice_refusal

        # Review decisions sit in the corrections log until applied, and the voice stage reads the store, so an
        # unapplied reassignment was silently ignored (audit B2). Apply first, then check the lock.
        corrections_log = CorrectionLog(Path("data/corrections") / f"{Path(store.path).stem}.jsonl")
        applied = apply_pending(store, corrections_log)
        store.conn.commit()
        if applied["count"]:
            print(f"applied {applied['count']} pending review decision(s) before voicing")
        refusal = voice_refusal(store, args.novel, engine_name, corrections_log)
        if refusal and not getattr(args, "allow_unlocked", False):
            print(f"error: {refusal} (--allow-unlocked overrides)", file=sys.stderr)
            return 2
        if refusal:
            print(f"WARNING: voicing anyway (--allow-unlocked): {refusal}")
        # Chatterbox and ollama share the one 8 GB card; a resident model made the load OOM (see cmd_reference).
        if engine_name in engine_registry.names("tts", where="gpu"):
            unload_ollama_models(prefix="voice: ")

    engine_kwargs: dict[str, Any] = {}
    if engine_name == "pocket":
        voice_sample = getattr(args, "voice_sample", None)
        consent_self = bool(getattr(args, "consent_self", False))
        if voice_sample is not None and not consent_self:
            print(
                "error: --voice-sample requires --consent-self to confirm self-voice cloning",
                file=sys.stderr,
            )
            return 2
        engine_kwargs = {
            "voice": getattr(args, "voice", "alba"),
            "voice_sample": voice_sample,
            "consent_self": consent_self,
        }

    report = render_novel(
        args.novel,
        store,
        bank,
        out_dir=args.out,
        engine=get_engine(engine_name, **engine_kwargs),
        chapters=wanted,
        seed=args.seed,
        synthesize=not args.dry_run,
        min_character_confidence=getattr(args, "min_character_confidence", 0.7),
        reference_f0=engine_reference_f0(bank, engine_name),
    )
    print(report.summary())
    out_dir = Path(args.out) if args.out else paths.asset_dir(args.novel, "audio")
    print(f"\nmanifest: {out_dir / 'manifest.jsonl'}")
    if getattr(args, "m4b", False) and report.chapter_tracks:
        from echotales.pipeline.voice.export import book_tracks, export_m4b

        # The book's own chapter titles, and every chapter voiced so far in this directory (a `--chapters` run used
        # to bind only that run's chapters and call the result the audiobook).
        titles_by_number = {
            float(r["number"]): r["title"]
            for r in store.conn.execute("SELECT number, title FROM chapter WHERE novel_id=?", (args.novel,))
        }
        tracks, titles, numbers = book_tracks(out_dir, titles_by_number)
        total = len(store.chapter_numbers(args.novel))
        if len(numbers) < total:
            print(f"WARNING: audio exists for {len(numbers)} of {total} chapters; the M4B is a partial book")
        novel_row = store.get_novel(args.novel) or {}
        book = export_m4b(
            tracks,
            out_dir / f"{args.novel}.m4b",
            titles=titles,
            title=novel_row.get("title") or args.novel.replace("-", " ").title(),
        )
        print(f"audiobook: {book}")
    store.close()
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    """Phase 9: panel images, the motion-clip library, and per-chapter video.

    Three sub-stages run in dependency order, each individually skippable
    (`--skip-panels`/`--skip-motion`/`--skip-compose`) since they are
    independently expensive and a rerun should not have to redo all three
    just to pick up a change in one -- mirrors `render_panels`'s own
    on-disk caching for the same reason.
    """
    from echotales.pipeline.render import (
        build_motion_library,
        get_compose_engine,
        get_motion_engine,
        get_panel_engine,
        render_panels,
        render_videos,
    )

    store = _open_store(args)
    wanted = None
    if selected := _chapter_range(args.chapters):
        wanted = [n for n in store.chapter_numbers(args.novel) if n in selected]

    from echotales.pipeline.compute import policy as _compute_policy
    from echotales.pipeline.compute import resource_refusal as _resource_refusal

    pol = _compute_policy()
    # No `--image-engine`: the configured engine (NoobAI locally, or the hosted provider chosen in `.env`). A bare
    # render used to draw flat placeholder images; a flat image must not come out of a real run (owner, 2026-10-31).
    # The stub is still there, named explicitly with `--image-engine stub`.
    image_engine_name = args.image_engine or pol.default_engine
    max_panels = args.max_panels if args.max_panels is not None else pol.scenes_for(getattr(args, "tier", None))
    print(f"compute: {pol.mode}; images: {image_engine_name}; language: {pol.llm_provider}; scenes per chapter: {max_panels}")
    if not get_settings().enable_image_gen and image_engine_name != "stub":
        print(
            f"note: ECHOTALES_ENABLE_IMAGE_GEN=false overrides --image-engine "
            f"{image_engine_name!r} -> stub (iterating on voice/TTS only; flip "
            "the flag back on when done)"
        )
        image_engine_name = "stub"

    if not getattr(args, "ignore_resource_guard", False):
        refusal = _resource_refusal(image_engine_name, pol)
        if refusal:
            print(f"refusing to render: {refusal}\n(--ignore-resource-guard overrides this)", file=sys.stderr)
            store.close()
            return 2

    block_range = None
    if args.block_range:
        lo_s, _, hi_s = args.block_range.partition("-")
        try:
            block_range = (int(lo_s), int(hi_s))
        except ValueError:
            print(f"error: --block-range must be LO-HI, got {args.block_range!r}", file=sys.stderr)
            store.close()
            return 2

    # **Every render gets its own version directory.** Writing into the root
    # of `panels/` meant a run silently overwrote the previous one -- the
    # exact failure that destroyed the reference video an earlier review was
    # written against. `next_version` continues from the highest existing vN,
    # so deleting an old version never causes a new run to land on a
    # survivor. `--panel-dir` still wins if given explicitly.
    from echotales.pipeline.paths import next_version

    _version = None
    if not getattr(args, "no_versioned_output", False):
        _tag = f"ch{wanted[0]:g}" if wanted else "all"
        _version = next_version(Path(args.panel_dir) / _tag)
        _suffix = re.sub(r"[^A-Za-z0-9-]+", "-", getattr(args, "version_suffix", "") or "").strip("-")
        if _suffix:
            _version = f"{_version}_{_suffix}"
        args.out = str(Path(args.out) / _tag / _version)
        args.motion_dir = str(Path(args.motion_dir) / _tag / _version)
        print(f"output version: {_version}")

    if not args.skip_panels:
        image_engine = (
            get_panel_engine(image_engine_name, palette=args.palette, accent_hue=args.accent_hue)
            if image_engine_name == "manga"
            else get_panel_engine(image_engine_name)
        )
        from echotales.pipeline.llm.tasks import Task as _Task

        # Only the panel director runs here; checking every task's model refused a render over llama3:latest.
        director_client = _build_client(store, tasks={_Task.PANEL_DIRECTION}) if not args.no_director else None
        # `local-low` always runs the director to completion and unloads it before the image model loads, whatever
        # render.direction_first says: two models resident at once is what ran this machine out of memory.
        two_phase = director_client is not None and (get_settings().render_direction_first or pol.force_sequential)

        report = render_panels_directed(
            args.novel,
            store,
            image_engine=image_engine,
            director_client=director_client,
            two_phase=two_phase,
            out_dir=args.panel_dir,
            cache_path=(
                Path(args.panel_dir) / _tag / _version / "prompt_cache.json" if _version else Path(args.panel_dir) / "prompt_cache.json"
            ),
            render_fn=render_panels,
            engine_factory=get_panel_engine,
            image_engine_name=image_engine_name,
            chapters=wanted,
            seed=args.seed,
            width=args.width,
            height=args.height,
            max_panels=max_panels,
            density=getattr(args, "density", "beat"),
            look=getattr(args, "look", None),
            block_range=block_range,
            version=_version,
            observer_id=getattr(args, "observer", OBSERVER_READER),
        )
        print(report.summary())
        if report.status != "ok":
            # The motion and compose stages read the manifest, which still lists the panels with no file, so they would
            # fail on "image missing" anyway; stop here with the verdict. 1 = none drawn, 3 = some drawn (the job
            # runner's PARTIAL, EVOLUTION 4.181).
            print(f"render {report.status.upper()}: {report.failed} of {report.panels} panels have no picture", file=sys.stderr)
            store.close()
            return 1 if report.status == "failed" else 3

    if not args.skip_motion:
        report = build_motion_library(
            args.novel,
            out_dir=args.motion_dir,
            engine=get_motion_engine(args.motion_engine),
        )
        print(report.summary())

    if not args.skip_compose:
        report = render_videos(
            args.novel,
            store,
            panel_dir=args.panel_dir,
            motion_dir=args.motion_dir,
            voice_dir=args.voice_dir,
            out_dir=args.out,
            engine=get_compose_engine(
                args.compose_engine,
                width=args.video_width,
                height=args.video_height,
                speed=args.speed,
            ),
            captions=not args.no_captions,
            chapters=wanted,
            clips_per_chapter=args.clips_per_chapter,
            prune_visual_narration=getattr(args, "prune_visual_narration", False),
        )
        print(report.summary())
        if report.pruned_report:
            print(f"pruned lines listed in: {report.pruned_report}")
        print(f"\nvideos written under: {args.out}")

    store.close()
    return 0


def _query_attributes(args: argparse.Namespace) -> int:
    """List an entity's stored attributes.

    Accepts a bare id (`self1`), a fully-qualified one
    (`reverend-insanity:self1`) or a canonical label, because the id scheme
    is generated and nobody types it from memory.
    """
    store = _open_store(args)
    kind = TargetKind(args.kind)

    target = args.entity
    if not store.get_self(target):
        qualified = f"{args.novel}:{target}"
        if store.get_self(qualified):
            target = qualified
        else:
            matches = [
                e
                for e in store.all_selves(args.novel)
                if e.canonical_label.casefold() == target.casefold()
            ]
            if not matches:
                print(f"error: no entity {args.entity!r} in {args.novel}", file=sys.stderr)
                store.close()
                return 2
            target = matches[0].id

    entity = store.get_self(target)
    label = entity.canonical_label if entity else target

    if kind is not TargetKind.PERSONA:
        lookups = [target]
    else:
        # **Every body, not just the first.** A regressor or transmigrator
        # has more than one persona (Fang Yuan: body1, body2), and printing
        # only `f"{target}:body1"` silently hid every later body's
        # attributes from this command -- there was no way to see them
        # without querying the store directly.
        from echotales.pipeline.persona.split import bodies_of

        bodies = bodies_of(store, target)
        lookups = [persona_id for persona_id, _interval in bodies] or [f"{target}:body1"]

    for lookup in lookups:
        attrs = store.get_attributes(kind, lookup)
        print(f"{label}  ({target}, {kind.value} {lookup})")
        if not attrs:
            print("  no attributes stored")
            continue
        for attr in sorted(attrs, key=lambda a: (a.key, a.learned_at_pos.chapter)):
            standing = "" if attr.is_standing else "  [retracted]"
            print(
                f"  {attr.key:<28} {attr.value}"
                f"   ({attr.truth_status.value}, ch{attr.learned_at_pos.chapter:g}){standing}"
            )

    store.close()
    return 0


def cmd_anime(args: argparse.Namespace) -> int:
    """Compose one chapter from its panel plan and audio, animating what the shot plan asks for."""
    if getattr(args, "storyboard", None):
        from echotales.pipeline.render import storyboard_video

        try:
            res = storyboard_video.compose_storyboard_video(
                args.storyboard,
                out_dir=getattr(args, "out", None),
                audio_dir=getattr(args, "audio_dir", None),
                max_panels=getattr(args, "max_clips", None),
            )
        except Exception as exc:
            print(f"refusing: {exc}", file=sys.stderr)
            return 2
        if getattr(args, "json", False):
            print(json.dumps(res.to_dict(), indent=2))
        else:
            print(
                f"{res.output_video_path}\n  {res.num_shots} shots, {res.duration_s:.1f} s, "
                f"{res.width}x{res.height} @ {res.fps}fps"
            )
        return 0

    if not args.novel or args.chapter is None:
        print("refusing: --novel and --chapter are required when --storyboard is not specified", file=sys.stderr)
        return 2

    from echotales.pipeline.render import anime
    from echotales.pipeline.video.local import VideoEnvError

    try:
        result = anime.compose_chapter_video(
            args.novel, float(args.chapter), engine=args.engine,
            panel_dir=args.panel_dir, audio_dir=args.audio_dir, out_dir=args.out,
            panels_version=args.panels_version, max_generated_seconds=args.max_generated_seconds,
            max_clips=args.max_clips, seed=args.seed, captions=not args.no_captions, loop_subtle=not args.no_loop,
        )
    except (anime.AnimeRefusal, VideoEnvError) as exc:
        print(f"refusing: {exc}", file=sys.stderr)
        return 2
    if args.json:
        from dataclasses import asdict as _asdict

        print(json.dumps({"summary": result.summary, "shots": [_asdict(o) for o in result.outcomes]}, indent=2))
    else:
        s = result.summary
        print(f"{result.video}\n  {s['shots']} shots, final {s['final']}, {s['video_frames']} frames "
              f"for {s['audio_seconds']} s of audio")
    return 0


def cmd_episode(args: argparse.Namespace) -> int:
    """Compose one chapter as an episode (roadmap M3)."""
    from echotales.pipeline.render import anime, episode
    from echotales.pipeline.video.local import VideoEnvError

    store = _open_store(args)
    try:
        result = episode.compose_chapter_episode(
            store, args.novel, float(args.chapter), timing=args.timing, motion=args.motion, panel_dir=args.panel_dir,
            audio_dir=args.audio_dir, out_dir=args.out, panels_version=args.panels_version, suffix=args.suffix,
            seed=args.seed,
        )
    except (anime.AnimeRefusal, episode.EpisodeRefusal, VideoEnvError) as exc:
        print(f"refusing: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result.summary, indent=2))
    else:
        s = result.summary
        st = s["stats"]
        print(f"{result.video}\n  {s['duration']} s, {st['shots']} shots, {st['cuts_per_minute']} cuts/min, "
              f"{st['mid_line_cuts']} cuts inside a line; tile: {s['tile']}")
    return 0


def cmd_pack(args: argparse.Namespace) -> int:
    from echotales.pipeline import packs, paths
    from echotales.pipeline.corrections import CorrectionLog

    store = _open_store(args)
    log = CorrectionLog(Path(args.corrections or Path("data/corrections") / f"{Path(store.path).stem}.jsonl"))
    try:
        if args.pack_command == "export":
            out = Path(args.out) if args.out else paths.asset_dir(args.novel, "packs") / f"{args.novel}{packs.PACK_SUFFIX}"
            path = packs.export_pack(store, args.novel, out, corrections=log)
            print(f"pack written: {path}")
            return 0
        report = packs.import_pack(store, args.novel, args.pack, corrections_log=log)
    except packs.PackError as exc:
        print(f"refusing: {exc}", file=sys.stderr)
        return 2
    finally:
        store.close()
    print(f"applied: {report.applied or 'nothing'}")
    for s in report.skipped:
        print(f"  not applied ({s['kind']}, chapter {s['chapter']}): {s['reason']} [{s['what']}]")
    if report.direction_dir:
        print(f"panel direction for a local render: {report.direction_dir}")
    return 0


def cmd_estimate(args: argparse.Namespace) -> int:
    from echotales.pipeline import long_series

    store = _open_store(args)
    try:
        stages = tuple(s.strip() for s in args.stages.split(",")) if args.stages else long_series.DEFAULT_STAGES
        est = long_series.estimate_run(
            store, args.novel, args.chapters, stages=stages, gpu_hourly_usd=args.gpu_hourly_usd
        )
    finally:
        store.close()
    print(json.dumps(est, indent=2) if args.json else long_series.format_estimate(est))
    return 0


def _pages_from_storyboard(args: argparse.Namespace) -> int:
    """`pages --storyboard`: the director's Storyboard drawn with the webtoon grammar (pages/storyboard_render.py)."""
    from echotales.pipeline import paths
    from echotales.pipeline.pages.build import parse_exports
    from echotales.pipeline.pages.storyboard_render import (
        export_storyboard_webtoon,
        render_storyboard_webtoon,
        storyboard_dir_images,
    )
    from echotales.pipeline.pages.storyboard_style import DEFAULT_STYLE, StyleTable
    from echotales.pipeline.storyboard.schema import Storyboard

    try:
        sb = Storyboard.model_validate_json(Path(args.storyboard).read_text())
        from echotales.pipeline.config import get_settings

        condense_lettering = getattr(args, "condense_lettering", False) or get_settings().lettering_condense
        if condense_lettering:
            from echotales.pipeline.pages.condense import condense_storyboard

            sb = condense_storyboard(sb)
        style = StyleTable.from_dict(json.loads(Path(args.style).read_text())) if args.style else DEFAULT_STYLE
        images = storyboard_dir_images(sb, Path(args.images)) if args.images else {}
        out = Path(args.out or paths.asset_dir(sb.novel_id, "pages")) / f"ch{sb.chapter:g}_storyboard"
        if getattr(args, "draw", None):
            from echotales.pipeline.pages.storyboard_art import StubZImageWorker, draw_storyboard
            from echotales.pipeline.render.compiled_route import set_worker
            from echotales.pipeline.render.compiler import CharacterBrief

            ref_paths: dict[str, Path] = {}
            lora_paths: dict[str, Path] = {}
            if args.looks:
                looks = {k: CharacterBrief(**v) for k, v in json.loads(Path(args.looks).read_text()).items()}
            else:
                looks = _storyboard_looks_from_store(args, sb)
                _nid = getattr(args, "novel", None) or sb.novel_id
                if args.draw == "zimage":
                    from echotales.core.store import Store as _Store
                    from echotales.pipeline import paths as _paths
                    from echotales.pipeline.assets.character_ref import (
                        ensure_storyboard_character_refs,
                    )

                    _db = getattr(args, "db", None)
                    _db_file = Path(_db) if _db else (_paths.db_path(_nid) if _nid else None)
                    if _nid and _db_file and _db_file.exists():
                        _st = _Store(_db_file)
                        try:
                            ref_paths = ensure_storyboard_character_refs(
                                _st, _nid, sb, looks=looks, generate_images=True, extract_vision_dna=True
                            )
                        finally:
                            _st.close()
                        looks = _storyboard_looks_from_store(args, sb)
                from echotales.pipeline.config import get_settings as _get_settings

                if _nid and _get_settings().render_use_untrusted_loras:
                    from echotales.pipeline import paths as _paths

                    lora_dir = _paths.asset_dir(_nid, "loras")
                    if lora_dir.is_dir():
                        for lf in lora_dir.glob("*.safetensors"):
                            lora_paths[lf.stem] = lf
                        if (style_lf := lora_dir / "series_style.safetensors").exists():
                            lora_paths["__style__"] = style_lf
            panel_filter: set[str] | None = None
            sentinel_spec = getattr(args, "sentinels", None)
            if sentinel_spec:
                from echotales.pipeline.eval.sentinel_eval import (
                    default_sentinel_path,
                    load_sentinel_spec,
                    match_sentinel_panels,
                )

                spec_path = (
                    default_sentinel_path(sb.novel_id, sb.chapter)
                    if sentinel_spec == "auto"
                    else Path(sentinel_spec)
                )
                if not spec_path or not Path(spec_path).exists():
                    raise FileNotFoundError(f"Sentinel YAML not found for --sentinels {sentinel_spec!r}")
                matched_s = match_sentinel_panels(load_sentinel_spec(spec_path), sb)
                panel_filter = {p.panel_id for p in matched_s.values() if p is not None}
                # Also include time_place cards so card validation has rendered/placed cards
                for p in sb.panels:
                    if p.purpose.value == "time_place_card" or any(lt.kind.value in ("time_place", "name_card") for lt in p.letters):
                        panel_filter.add(p.panel_id)
                print(f"sentinel-only draw: matched {len(panel_filter)} panel(s) from {spec_path}")
            if args.draw == "stub":
                set_worker("z-image-turbo", StubZImageWorker())
            images = {
                **images,
                **draw_storyboard(sb, out / "art", looks, ref_paths=ref_paths, lora_paths=lora_paths, panel_ids=panel_filter).images,
            }
        # Save exact storyboard copy inside version folder for deterministic sentinel-eval alignment
        (out / f"storyboard_ch{sb.chapter:g}.json").write_text(sb.model_dump_json(indent=1), encoding="utf-8")
        slices = render_storyboard_webtoon(
            sb, images, out, style, drama_fx=not getattr(args, "no_drama_fx", False),
            carry_overflow=condense_lettering,
        )
        files = [*slices, out / "contact.png"]
        exports = [e for e in parse_exports(args.export) if e != "png"]
        if exports:
            files += export_storyboard_webtoon(slices, out, f"ch{sb.chapter:g}", exports, series=sb.novel_id)
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(f"refusing: {exc}", file=sys.stderr)
        return 2
    print(f"chapter {sb.chapter:g}: {len(slices)} slices -> {out}")
    return 0


def _storyboard_looks_from_store(args: argparse.Namespace, sb: Any) -> dict[str, Any]:
    """Build epoch-aware `CharacterBrief`s for every cast member in `sb` from the novel's `Store`."""
    from echotales.core.store import Store
    from echotales.pipeline import paths
    from echotales.pipeline.persona.genre import use_store_genre
    from echotales.pipeline.render.compiler import character_brief

    novel_id = getattr(args, "novel", None) or sb.novel_id
    if not novel_id:
        return {}
    db = getattr(args, "db", None)
    db_file = Path(db) if db else paths.db_path(novel_id)
    if not db_file.exists():
        return {}
    store = Store(db_file)
    try:
        use_store_genre(store, novel_id)
        ch_obj = store.get_chapter(novel_id, float(sb.chapter))
        ch_blocks = {b.index: b.text for b in ch_obj.blocks} if ch_obj else {}
        out: dict[str, Any] = {}
        seg_by_id = {s.segment_id: s for s in sb.segments}
        reveal_b = min(
            (
                max(wp.source_blocks) + 1
                for wp in sb.panels
                if wp.source_blocks
                and (
                    getattr(wp, "withheld", False)
                    or "clear eyes" in (wp.visual or "").lower()
                    or "identity withheld" in (wp.visual or "").lower()
                )
            ),
            default=None,
        )
        max_ch_block = max(ch_blocks, default=0)
        for p in sb.panels:
            seg = seg_by_id.get(p.segment_id)
            block = p.source_blocks[0] if p.source_blocks else (seg.block_from if seg else 0)
            is_past = (getattr(p.layer, "value", p.layer) == "past") or (seg and getattr(seg.layer, "value", seg.layer) == "past")
            has_reveal_jump = bool(reveal_b is not None and not is_past and block >= reveal_b)
            pos = (
                float(sb.chapter) + (block / max(max_ch_block + 1, 1))
                if not is_past
                else float(sb.chapter)
            )
            if has_reveal_jump and reveal_b is not None:
                pos = max(pos, float(sb.chapter) + (reveal_b / max(max_ch_block + 1, 1)))
            from echotales.pipeline.persona.split import bodies_of as _bodies_of
            for m in p.cast:
                base_key = m.look_id or m.entity_id
                panel_key = f"{base_key}@{p.panel_id}"
                seg_key = f"{base_key}@{p.segment_id}{':post' if has_reveal_jump else ''}"
                if panel_key in out or m.entity_id.startswith(("crowd:", "extra:", "ref:", "unresolved:")):
                    continue
                ent = store.get_self(m.entity_id)
                if ent is None:
                    continue
                eff_pos = 9999.0 if getattr(p.purpose, "value", p.purpose) == "referenced_inset" else pos
                if has_reveal_jump or str(p.segment_id).endswith("_post"):
                    # Ensure post-reveal panels always cross any intra-chapter body split (`from_lb`) cleanly.
                    for _pid, _iv in _bodies_of(store, m.entity_id):
                        if float(sb.chapter) < _iv.from_lb < float(sb.chapter) + 1.0:
                            eff_pos = max(eff_pos, _iv.from_lb + 1e-4)
                try:
                    brief = character_brief(store, novel_id, m.entity_id, eff_pos)
                    if is_past and (seg is None or seg.block_from == 0) and brief.age_years:
                        from dataclasses import replace as _dc_r

                        brief = _dc_r(brief, age_band="adult", age_years=0)
                    out[panel_key] = brief
                    out[f"{m.entity_id}@{p.panel_id}"] = brief
                    out.setdefault(seg_key, brief)
                    out.setdefault(base_key, brief)
                except Exception:
                    continue
        return out
    finally:
        store.close()


def cmd_pages(args: argparse.Namespace) -> int:
    """Manga, comic or webtoon pages from each chapter's latest rendered panels."""
    from echotales.pipeline.pages.build import build_pages, parse_exports, resolve_format
    from echotales.pipeline.render.anime import AnimeRefusal

    if getattr(args, "storyboard", None):
        return _pages_from_storyboard(args)
    if not getattr(args, "novel", None):
        print("error: --novel is required unless --storyboard is specified", file=sys.stderr)
        return 2
    store = _open_store(args)
    try:
        look = getattr(args, "look", "colour")
        fmt = resolve_format(getattr(args, "format", None), look)
        exports = parse_exports(args.export)
        numbers = store.chapter_numbers(args.novel)
        if selected := _chapter_range(args.chapters):
            chapters = [n for n in numbers if n in selected]
        else:
            chapters = [n for n in numbers if (Path(args.panel_dir) / f"ch{n:g}").is_dir()]
        if not chapters:
            print(f"refusing: no chapters to page under {args.panel_dir}; render panels first "
                  f"(`echotales render --novel {args.novel}`)", file=sys.stderr)
            return 2
        built = build_pages(
            store, args.novel, chapters, fmt=fmt, exports=exports,
            panel_dir=args.panel_dir, out_root=args.out, suffix=args.suffix, look=look,
            condense=True if getattr(args, "condense_lettering", False) else None,
        )
    except (AnimeRefusal, ValueError, FileNotFoundError) as exc:
        print(f"refusing: {exc}", file=sys.stderr)
        return 2
    finally:
        store.close()
    for b in built:
        print(f"chapter {b.chapter:g}: {b.page_count} pages, {len(b.overflow)} lettering notes -> {b.out_dir}")
        for f in b.files:
            print(f"  {f}")
    return 0


def cmd_comic(args: argparse.Namespace) -> int:
    """`echotales comic ingest|understand|build`: the same functions the `comic` job runs."""
    from echotales.pipeline.comic import runner
    from echotales.pipeline.comic.ingest import ComicInputError
    from echotales.pipeline.comic.ocr import OcrUnavailable

    try:
        if args.comic_command == "fetch":
            return _comic_fetch(args)
        if args.comic_command == "ingest":
            n = runner.ingest_stage(args.input, args.novel, webtoon=args.webtoon)
            print(f"{n} pages -> {runner.comic_root(args.novel) / 'pages'}")
            return 0
        if args.comic_command == "understand":
            und = runner.understand_stage(args.novel, ocr=args.ocr, rtl=args.rtl)
            print(f"{len(und.pages)} pages, {len(und.bubbles())} bubbles, speakers: {', '.join(und.speakers) or 'none'}")
            return 0
        if args.input:
            runner.ingest_stage(args.input, args.novel, webtoon=args.webtoon)
            runner.understand_stage(args.novel, ocr=args.ocr, rtl=args.rtl)
        store = _open_store(args)
        try:
            built = runner.build_stage(
                store, args.novel, title=args.title or args.novel, chapter=args.chapter,
                credit=(args.credit or runner.DEFAULT_CREDIT).replace("\\n", "\n"), engine=args.engine,
                bank_kind=args.bank_kind, bank_root=args.bank, inpaint=args.inpaint, depth=args.depth, suffix=args.suffix,
                note=args.note, trust_speakers=args.trust_speakers, fps=args.fps,
                video_root=Path(args.video_root) if args.video_root else None,
            )
        finally:
            store.close()
        print(f"{built.version}: {built.video.shots} shots, {built.video.duration:.1f}s -> {built.video.video}")
        return 0
    except (ComicInputError, OcrUnavailable, FileNotFoundError, ValueError) as exc:  # a FetchError is a ValueError
        print(f"refusing: {exc}", file=sys.stderr)
        return 2


def _comic_fetch(args: argparse.Namespace) -> int:
    """`echotales comic fetch <url|saved page|folder>`: `fetch_chapter` (the Studio's `comic_fetch` job runs it too) for a
    link, `fetch_local` for a path."""
    from urllib.parse import urlparse

    from echotales.pipeline import paths
    from echotales.pipeline.comic import fetch

    print("Note: you are responsible for having the right to use the content you download.")
    if urlparse(args.url).scheme in ("http", "https"):
        comic_id = args.id or fetch.default_comic_id(args.url)
        out = Path(args.out) if args.out else paths.raw_comic_dir(comic_id)
        res = fetch.fetch_chapter(args.url, out, rights_confirmed=args.i_own_rights, render=args.render, delay=args.delay)
    else:
        if args.render:
            raise ValueError("--render needs a link; a saved page or folder is read from disk")
        comic_id = args.id or fetch.default_local_id(args.url)
        out = Path(args.out) if args.out else paths.raw_comic_dir(comic_id)
        res = fetch.fetch_local(args.url, out, rights_confirmed=args.i_own_rights)
    widths = sorted({w for w, _ in res.dims})
    sizes = f"{widths[0]}x{res.dims[0][1]}" if len(widths) == 1 else f"widths {widths[0]}-{widths[-1]}"
    print(f"{len(res.images)} images ({sizes}{', rendered in a browser' if res.rendered else ''}) -> {res.out_dir}")
    for s in res.skipped:
        print(f"  skipped {s['url']}: {s['reason']}")
    for note in res.notes:
        print(f"  note: {note}")
    if not args.i_own_rights:
        print("  (rights not confirmed in source.json; add --i-own-rights to record your confirmation)")
    strip = " --webtoon" if any(h >= 2.5 * w for w, h in res.dims) else ""
    print(f"next: echotales comic build --novel <novel-id> --input {res.out_dir}{strip}")
    return 0


def cmd_appearance(args: argparse.Namespace) -> int:
    """Phase 7b: extract physical appearance into PERSONA attributes."""
    from echotales.pipeline.resolve.appearance_extract import extract_appearance

    store = _open_store(args)
    client = _build_client(store)
    if client is None:
        print(
            "error: appearance extraction needs a model backend "
            "(set ECHOTALES_MODEL_BACKEND=ollama). There is no deterministic "
            "fallback -- no honorific states hair colour.",
            file=sys.stderr,
        )
        return 2

    wanted = None
    if selected := _chapter_range(getattr(args, "chapters", None)):
        wanted = [n for n in store.chapter_numbers(args.novel) if n in selected]

    report = extract_appearance(
        args.novel,
        store,
        client=client,
        chapters=wanted,
        max_chapters=args.max_chapters,
    )
    print(report.summary())
    store.close()
    return 0


def cmd_reader(args: argparse.Namespace) -> int:
    """Chapter reader pass: speaker attribution by a model that is shown the cast list."""
    from echotales.pipeline.reader.runner import PASSES, read_novel

    store = _open_store(args)
    client = _build_client(store)
    if client is None:
        print("error: the reader pass needs a model backend (set ECHOTALES_MODEL_BACKEND=ollama).", file=sys.stderr)
        return 2
    wanted = None
    if selected := _chapter_range(getattr(args, "chapters", None)):
        wanted = [n for n in store.chapter_numbers(args.novel) if n in selected]
    passes = tuple(p.strip() for p in (getattr(args, "passes", None) or ",".join(PASSES)).split(",") if p.strip())
    if unknown := [p for p in passes if p not in PASSES]:
        print(f"error: unknown reader pass {unknown}; choose from {', '.join(PASSES)}", file=sys.stderr)
        return 2
    report = read_novel(args.novel, store, client, chapters=wanted, passes=passes)
    print(report.summary())
    store.close()
    return 0


def cmd_storyboard(args: argparse.Namespace) -> int:
    """Storyboard director: one cached panel plan per chapter, with its scorecard."""
    from echotales.pipeline.llm.tasks import Task
    from echotales.pipeline.paths import DATA_ROOT
    from echotales.pipeline.storyboard import gold_check, scorecard
    from echotales.pipeline.storyboard.director import run_chapter, set_model

    gold, checks = gold_check.load_gold(args.gold) if getattr(args, "gold", None) else ({}, {})
    if getattr(args, "check_only", None):
        if not gold:
            print("error: --check-only needs --gold", file=sys.stderr)
            return 2
        from echotales.pipeline.storyboard.schema import Storyboard

        sb = Storyboard.model_validate_json(Path(args.check_only).read_text(encoding="utf-8"))
        print(gold_check.format_rows(gold_check.check_gold(sb, gold, checks)))
        return 0
    store = _open_store(args)
    client = _build_client(store, tasks={Task.STORYBOARD})
    if client is None:
        print("error: the storyboard director needs a model backend (set ECHOTALES_MODEL_BACKEND=ollama).", file=sys.stderr)
        return 2
    if getattr(args, "model", None):
        set_model(args.model)
    wanted = None
    if selected := _chapter_range(getattr(args, "chapters", None)):
        wanted = [n for n in store.chapter_numbers(args.novel) if n in selected]
    chapters = wanted if wanted is not None else store.chapter_numbers(args.novel)
    hand = scorecard.load_hand_list(args.hand_presence) if getattr(args, "hand_presence", None) else None
    root = getattr(args, "data_root", None) or DATA_ROOT
    for ch in chapters:
        print(f"=== storyboard {args.novel} chapter {ch:g} ===")
        sb, meta, cached = run_chapter(store, client, args.novel, ch, force=args.force, data_root=root)
        n_blocks = len({b for p in sb.panels for b in p.source_blocks}) or len(sb.panels)
        card = scorecard.score(sb, n_blocks=n_blocks, hand=hand)
        print(("(cached) " if cached else "") + f"{len(sb.panels)} panels, {len(sb.segments)} scenes, model {meta.get('model', '')}")
        print(scorecard.format_table(card))
        print(f"rule violations before repair: {sum(meta['before'].values())} {meta['before']}")
        print(f"rule violations after repair:  {sum(meta['after'].values())} {meta['after']}")
        if gold and float(gold.get("chapter", ch)) == ch:
            print(gold_check.format_rows(gold_check.check_gold(sb, gold, checks)))
    store.close()
    return 0


def cmd_knowledge(args: argparse.Namespace) -> int:
    """`knowledge build` / `knowledge locations`: dossiers, world glossary, chapter briefs, and locations."""
    from echotales.pipeline.knowledge.common import parse_range

    store = _open_store(args)
    sub = getattr(args, "knowledge_command", "build")
    if sub == "locations":
        client = _build_client(store)
        if client is None:
            print("error: location extraction needs a model backend (set ECHOTALES_MODEL_BACKEND=ollama).", file=sys.stderr)
            return 2
        from echotales.pipeline.knowledge import extract_volume_locations

        chapters = parse_range(getattr(args, "chapters", None), store.chapter_numbers(args.novel))
        rep = extract_volume_locations(store, client, args.novel, chapters, force=bool(getattr(args, "force", False)))
        print(f"locations: {rep.chapters} chapters ({rep.skipped} skipped), +{rep.new_locations} new locations "
              f"({rep.accepted} quotes accepted, {rep.rejected_quote} rejected); {rep.seconds:.0f}s")
        store.close()
        return 0

    stages = {s.strip() for s in args.stages.split(",") if s.strip()}
    chapters = parse_range(getattr(args, "chapters", None), store.chapter_numbers(args.novel))
    client = None
    if stages & {"dossier", "glossary", "locations"}:
        client = _build_client(store)
        if client is None:
            print("error: the knowledge build needs a model backend (set ECHOTALES_MODEL_BACKEND=ollama).", file=sys.stderr)
            return 2
    if "link" in stages:
        from echotales.pipeline.knowledge.link import link_name_mentions

        print(f"link: {link_name_mentions(store, args.novel)} unbound name mentions linked")
    if "dossier" in stages:
        from echotales.pipeline.knowledge import build_dossiers

        r = build_dossiers(store, client, args.novel, chapters, only_entities=args.only_entities)
        print(f"dossier: {r.chapters} chapters ({r.skipped} already done), {r.accepted} facts accepted of {r.proposed} proposed, "
              f"rejected {r.rejected_quote} quote, {r.rejected_subject} subject, {r.rejected_not_present} not present; {r.seconds:.0f}s")
    if "locations" in stages:
        from echotales.pipeline.knowledge import extract_volume_locations

        lr = extract_volume_locations(store, client, args.novel, chapters)
        print(f"locations: {lr.chapters} chapters ({lr.skipped} skipped), +{lr.new_locations} new locations")
    if "glossary" in stages:
        from echotales.pipeline.knowledge import build_glossary

        g = build_glossary(store, client, args.novel, args.contrast_db)
        print(f"glossary: {len(g['terms'])} terms")
    if "brief" in stages:
        from echotales.pipeline.knowledge import build_briefs

        wanted = parse_range(getattr(args, "brief_chapters", None) or getattr(args, "chapters", None), store.chapter_numbers(args.novel))
        build_briefs(store, args.novel, wanted)
    store.close()
    return 0


def cmd_assets(args: argparse.Namespace) -> int:
    """`assets locations`: generate and register master location plates."""
    from echotales.pipeline import paths
    from echotales.pipeline.assets.location import generate_novel_location_plates

    store = _open_store(args)
    try:
        unload_ollama_models()
        out_dir = Path(args.out) if getattr(args, "out", None) else paths.asset_dir(args.novel, "locations")
        plates = generate_novel_location_plates(store, args.novel, out_dir, engine=args.engine)
        print(f"assets locations: {len(plates)} master location plate(s) registered in {out_dir}")
        for pl in plates:
            print(f"  {pl.canonical_name:<32} -> {pl.master_plate_path}")
    finally:
        store.close()
    return 0


def cmd_volume(args: argparse.Namespace) -> int:
    """`volume list` / `volume add`: incremental multi-volume ingestion and processing."""
    from echotales.pipeline.ingest.volumes import add_volume, list_volumes

    store = _open_store(args)
    try:
        sub = getattr(args, "volume_command", "list")
        if sub == "list":
            info = list_volumes(store, args.novel)
            print(json.dumps(info, indent=2))
            return 0
        client = None if getattr(args, "no_knowledge", False) else _build_client(store)
        rep = add_volume(
            store,
            args.novel,
            args.chapters,
            source_path=getattr(args, "source", None),
            adapter_name=getattr(args, "adapter", None),
            client=client,
            run_knowledge=not getattr(args, "no_knowledge", False),
        )
        print(json.dumps(rep.to_dict(), indent=2))
        return 0
    finally:
        store.close()


def render_panels_directed(  # type: ignore[no-untyped-def]
    novel_id: str,
    store,
    *,
    image_engine,
    director_client,
    two_phase: bool,
    out_dir,
    cache_path,
    render_fn,
    engine_factory,
    image_engine_name: str = "",
    say=print,
    **render_kwargs,
):
    """`render_panels` with the panel director, in one pass or the two the compute policy asks for.

    The one place the CLI (`cmd_render`) and the Studio render job both go through. The Studio job used to call `render_panels`
    itself with no director client, so every panel of a Studio-queued P&P render read "no director client" and was drawn from the
    bare persona sentence (32 panels, 30 byte-identical; P&P e2e 2026-11-22).

    Two passes (`two_phase`): direction first, through a stub image engine into a scratch folder, then image generation reading
    the saved prompts with no director, so ollama and the diffusion model never share the GPU (render_panels's docstring and
    EVOLUTION section 9 on the measured OOM). The scratch folder is deliberate: a stub writes a real placeholder PNG, and
    phase 2's own `image_path.exists()` cache then skipped real generation for all 39 panels. Only `prompt_cache_path` persists
    between the phases.

    `render_fn` and `engine_factory` are the callers' own `render_panels` and `get_engine`, looked up where each caller looks
    them up (the CLI through the `render` package, the job through `render.panels`), so each keeps its own seam for tests."""
    import shutil
    import tempfile

    from echotales.pipeline.config import ModelBackend

    if not two_phase:
        return render_fn(novel_id, store, out_dir=out_dir, engine=image_engine, client=director_client, **render_kwargs)
    scratch = tempfile.mkdtemp(prefix="echotales-direction-")
    try:
        say(f"phase 1/2: directing panels via {director_client.backend.value} ...")
        direction_report = render_fn(
            novel_id,
            store,
            out_dir=scratch,
            engine=engine_factory("stub"),
            # The real engine's `quality_prefix` budget, not the stub's: this phase writes the prompt every phase-2 panel uses
            # verbatim, so reserving against the stub (which has none) would let phase 2's real prefix truncate it anyway.
            target_engine=image_engine,
            client=director_client,
            prompt_cache_path=cache_path,
            **render_kwargs,
        )
        say(direction_report.summary())
        if director_client.backend is ModelBackend.OLLAMA:
            unload_ollama_models(prefix="phase 1/2: ")
        say(f"phase 2/2: generating images ({image_engine_name or getattr(image_engine, 'name', '')}) ...")
        return render_fn(
            novel_id,
            store,
            out_dir=out_dir,
            engine=image_engine,
            client=None,
            prompt_cache_path=cache_path,
            **render_kwargs,
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def unload_ollama_models(*, prefix: str = "") -> None:
    """Evict ollama's resident models from VRAM before a local-GPU stage.

    ollama is a persistent server: finishing a stage's calls does not free
    the ~5 GB its model holds, so any diffusion stage that runs afterwards
    in the same session has to share an 8 GB card with it and OOMs.
    `keep_alive: 0` unloads the weights without killing the server, so the
    next ollama-backed command still works with no manual restart.

    **Every model the backend could use, not just the ones this process
    called.** A cached stage can make zero model calls and still find
    ollama holding weights from an *earlier command* -- which is exactly
    how the reference-sheet generator OOM'd immediately after an appearance
    run that had already exited. `models_required` is the fixed, correct
    set regardless of what ran.

    Best-effort by design: a failure here is a warning, not a stage abort.
    """
    import httpx as _httpx
    from echotales.pipeline.config import get_settings
    from echotales.pipeline.llm.tasks import models_required

    host = get_settings().llm_local_host
    for model_name in models_required("ollama"):
        try:
            _httpx.post(
                f"{host}/api/generate",
                json={"model": model_name, "keep_alive": 0},
                timeout=10.0,
            )
            print(f"{prefix}unloaded {model_name} from ollama to free VRAM")
        except Exception as exc:
            print(f"warning: failed to unload ollama model {model_name!r}: {exc}")


def cmd_persona(args: argparse.Namespace) -> int:
    """Persona-level operations: reference sheets, wiki canon import."""
    from echotales.pipeline.compute import default_image_engine
    from echotales.pipeline.persona.reference_gen import generate_references
    from echotales.pipeline.render.panels import get_engine

    sub = getattr(args, "persona_command", "")
    if sub == "refimg-register-cast":
        from echotales.core.visual_memory import VisualAssetRecord
        from echotales.pipeline.bible.references import register_cast_portrait
        from echotales.pipeline.paths import novel_root

        try:
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.novel) or args.novel in (".", ".."):
                raise ValueError("unsafe novel ID")
            record = VisualAssetRecord.load_manifest(args.record)
            manifest = register_cast_portrait(
                record, novel_root=novel_root(args.novel), selection=args.selection, approval_ref=args.approval_ref,
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(manifest)
        return 0
    if sub == "wiki-canon":
        return _cmd_wiki_canon(args)
    if sub == "gender":
        from echotales.pipeline.persona.gender import infer_missing_genders

        store = _open_store(args)
        report = infer_missing_genders(args.novel, store, _build_client(store), min_mentions=args.min_mentions)
        print(report.summary())
        for label, (gender, method, evidence) in sorted(report.decided.items()):
            print(f"  {label:<28} {gender:<7} {method:<6} {evidence[:90]}")
        store.close()
        return 0
    if sub in (
        "refimg-search", "refimg-list", "refimg-select", "refimg-register",
        "refimg-sheets", "refimg-approve", "refimg-reject",
    ):
        return _cmd_refimg(args, sub)

    store = _open_store(args)
    # The reference engine is a local diffusion pipeline; anything ollama
    # still holds from a previous command competes with it for the same
    # 8 GB. Verified: this OOM'd at 4.95 GiB resident straight after an
    # `appearance` run.
    unload_ollama_models()
    report = generate_references(
        args.novel,
        store,
        # `--engine` defaults to the configured real engine; reference sheets used to come out as placeholders.
        engine=get_engine(args.engine or default_image_engine()),
        out_dir=args.out,
        top=args.top,
        include_recurring=not args.principals_only,
        seed=args.seed,
        reference_transition_mode=getattr(args, "reference_transition_mode", "txt2img"),
    )
    print(report.summary())
    for label, path in sorted(report.paths.items()):
        print(f"  {label:<28} {path}")
    store.close()
    return 0


def _cmd_wiki_canon(args: argparse.Namespace) -> int:
    """Import appearance from a fandom wiki into the canon cache.

    Deliberately a separate command rather than a pipeline stage: it is the
    only part of the system that reaches the open internet, and a render
    must never depend on that succeeding. It writes a file; everything
    downstream only ever reads what it wrote.
    """
    from echotales.pipeline.persona.wiki_canon import build_wiki_canon, save_wiki_canon

    store = _open_store(args)
    # Ranked by mention count, the same ordering `reference_gen` uses to
    # decide who is worth GPU time -- one request per character, so the
    # cast has to be cut somewhere, and "who the novel talks about most"
    # is the same answer here as there.
    people = [e for e in store.all_selves(args.novel) if e.kind.is_person]
    labels = [
        entity.canonical_label
        for entity in sorted(
            people, key=lambda e: -store.mention_count_for(args.novel, e.id)
        )[: args.top]
    ]
    report = build_wiki_canon(args.novel, labels)
    print(report.summary())
    for label, traits in sorted(report.entries.items()):
        print(f"  {label:<28} " + ", ".join(f"{k}={v}" for k, v in sorted(traits.items())))
    if not args.dry_run and report.entries:
        print(f"  written to {save_wiki_canon(report, data_root=args.data_root)}")
    store.close()
    return 0


def _cmd_refimg(args: argparse.Namespace, sub: str) -> int:
    """Opt-in reference-image candidate search and review-queue CLI.

    This is the second part of the system that reaches the open internet
    (`_cmd_wiki_canon` was the first) -- same reasoning applies: it is a
    standalone command, never a pipeline stage a render depends on, and a
    failed/empty search degrades to "no candidates" rather than aborting
    anything. Nothing this command does is wired into image generation;
    see `persona/refimg.py` module docstring and HANDOFF 4.47.
    """
    from echotales.pipeline.persona import refimg

    store = _open_store(args)
    try:
        if sub == "refimg-search":
            novel_row = store.conn.execute(
                "SELECT title FROM novel WHERE id=?", (args.novel,)
            ).fetchone()
            title = args.title or (novel_row["title"] if novel_row else args.novel)
            results = refimg.search_batch(
                store, args.novel, title,
                self_ids=args.characters, max_results=args.max_results,
            )
            for r in results:
                if r.error:
                    print(f"{r.character_label} ({r.self_id}): SEARCH FAILED: {r.error}")
                    continue
                print(f"{r.character_label} ({r.self_id}) -- query: {r.query!r}")
                if not r.candidates:
                    print("  no candidates found")
                for c in r.candidates:
                    print(f"  [{c.id}] {c.source_url}")
                    if c.title:
                        print(f"      title: {c.title}")
                    if c.source_page:
                        print(f"      page:  {c.source_page}")
            return 0

        if sub == "refimg-list":
            candidates = refimg.list_candidates(store, args.novel, args.character)
            if not candidates:
                print(f"no candidates stored for {args.character}")
                return 0
            for c in candidates:
                mark = "*" if c.selected else " "
                origin = "user-upload" if c.user_uploaded else c.backend
                print(f"[{mark}] {c.id}  ({origin})")
                print(f"      {c.source_url}")
                if c.title:
                    print(f"      title: {c.title}")
            return 0

        if sub == "refimg-select":
            candidate = refimg.select_candidate(
                store, args.novel, args.character, args.candidate,
                actor=args.actor, note=args.note,
            )
            print(f"selected {candidate.id} for {args.character}: {candidate.source_url}")
            return 0

        if sub == "refimg-register":
            candidate = refimg.register_user_image(
                store, args.novel, args.character, args.path,
                actor=args.actor, note=args.note,
            )
            print(f"registered and selected {candidate.id} for {args.character}: {candidate.source_url}")
            return 0

        if sub == "refimg-sheets":
            import hashlib
            from pathlib import Path

            if getattr(args, "character", None):
                candidates = refimg.list_sheets(
                    store, args.novel, args.character, persona_id=getattr(args, "persona", None)
                )
            else:
                cur = store.conn.execute(
                    "SELECT * FROM ref_image_candidate WHERE novel_id=? AND role='sheet'"
                    " ORDER BY character_label, found_at DESC",
                    (args.novel,),
                )
                from echotales.core.store import _refimg_from_row

                candidates = [_refimg_from_row(r) for r in cur]

            if not candidates:
                print(f"no reference sheets stored for {args.novel}")
                return 0

            for c in candidates:
                fpath = Path(c.source_url.removeprefix("file://")) if c.source_url.startswith("file://") else None
                file_exists = fpath.is_file() if fpath else False
                is_stale = False
                if file_exists and ":sheet:" in c.id and fpath:
                    expected_sha = c.id.rsplit(":sheet:", 1)[-1]
                    try:
                        actual_sha = hashlib.sha1(fpath.read_bytes()).hexdigest()[:10]
                        if actual_sha != expected_sha:
                            is_stale = True
                    except OSError:
                        is_stale = True

                if c.selected and not is_stale and file_exists:
                    status = "APPROVED (conditions panels)"
                    mark = "x"
                elif is_stale or (c.selected and not file_exists):
                    status = "STALE (file modified or missing; approval revoked)"
                    mark = "!"
                else:
                    status = "UNAPPROVED (inert)"
                    mark = " "

                print(f"[{mark}] {c.character_label} ({c.self_id}) | persona: {c.persona_id}")
                print(f"    id:     {c.id}")
                print(f"    status: {status}")
                print(f"    file:   {c.source_url}")
            return 0

        if sub == "refimg-approve":
            candidate = refimg.approve_sheet(
                store, args.novel, args.character, args.candidate,
                actor=args.actor, note=args.note,
            )
            print(f"approved sheet {candidate.id} for {args.character}: {candidate.source_url}")
            return 0

        if sub == "refimg-reject":
            candidate = refimg.reject_sheet(
                store, args.novel, args.character, args.candidate,
                actor=args.actor, note=args.note,
            )
            print(f"rejected sheet {candidate.id} for {args.character}")
            return 0

        raise ValueError(f"unknown refimg subcommand {sub!r}")
    finally:
        store.close()


def cmd_relevance(args: argparse.Namespace) -> int:
    """Rank rendered panels by how little of their prompt the source says."""
    from echotales.pipeline.render.relevance import audit

    store = _open_store(args)
    block_text: dict[tuple[float, int], str] = {}
    for number in store.chapter_numbers(args.novel):
        chapter = store.get_chapter(args.novel, number)
        if chapter is None:
            continue
        for block in chapter.blocks:
            block_text[(number, block.index)] = block.text

    report = audit(args.manifest, block_text, novel_id=args.novel, store=store)
    print(report.summary())
    print("\n  weakest panels (score, blocks, file, words shared with the passage):")
    for panel in report.worst(args.worst):
        print("  " + panel.line())

    cast_failures = [p for p in report.panels if p.cast_missing]
    if cast_failures:
        print(f"\n  panels that dropped an expected cast member ({len(cast_failures)}):")
        for panel in cast_failures[: args.worst]:
            print("  " + panel.line())

    condition_failures = [p for p in report.panels if p.condition_missing]
    if condition_failures:
        print(f"\n  panels that dropped a narrated condition ({len(condition_failures)}):")
        for panel in condition_failures[: args.worst]:
            print("  " + panel.line())

    store.close()
    return 0


def cmd_graph(args: argparse.Namespace) -> int:
    """Render the graph itself, browsable, with a position slider."""
    from echotales.pipeline.graphview import write_graphview

    store = _open_store(args)
    path = write_graphview(store, args.novel, args.out, top=args.top)
    print(f"knowledge graph written to {path}")
    store.close()
    return 0


def cmd_faithfulness(args: argparse.Namespace) -> int:
    """Exit 1 when anything a reader at a cut is served depends on chapters after it (eval/faithfulness.py)."""
    import json
    from pathlib import Path

    from echotales.pipeline import paths
    from echotales.pipeline.eval.faithfulness import check_reader_faithfulness

    db = getattr(args, "db", None) or get_settings().db_path
    if not Path(db).exists():
        print(f"no database at {db}", file=sys.stderr)
        return 2
    import sqlite3

    # Read-only: opening a `Store` writes schema metadata, and this command promises never to touch the source.
    con = sqlite3.connect(f"file:{Path(db).resolve()}?mode=ro", uri=True)
    try:
        (top,) = con.execute("SELECT MAX(number) FROM chapter WHERE novel_id=?", (args.novel,)).fetchone()
    finally:
        con.close()
    if top is None:
        print(f"{args.novel!r} has no chapters in {db}", file=sys.stderr)
        return 2
    last = int(top)
    if args.cuts:
        cuts = sorted({int(c) for c in args.cuts.split(",")})
    else:
        # A tenth, a quarter and half of the book: early cuts are where a whole-volume value differs most from what
        # the reader has seen (the audit's 23/289 divergent facts were concentrated at chapters 5-10).
        cuts = sorted({max(1, round(last * f)) for f in (0.1, 0.25, 0.5)} - {last})
    bad = [c for c in cuts if c < 1 or c >= last]
    if bad:
        print(f"cuts must be between 1 and {last - 1} (the book has {last} chapters): {bad}", file=sys.stderr)
        return 2
    prefix_causal = not args.whole_volume_personas and get_settings().persona_prefix_causal
    work_dir = Path(args.work_dir) if args.work_dir else paths.SCRATCH_DIR / "faithfulness" / args.novel
    print(f"=== reader faithfulness: {args.novel}, cuts {cuts}, prefix-causal personas {'on' if prefix_causal else 'off'} ===")
    report = check_reader_faithfulness(db, args.novel, cuts, work_dir=work_dir, prefix_causal=prefix_causal)
    for cut in report.cuts:
        print(cut.summary())
        for sid, key in cut.persona_divergent[:5]:
            print(f"    persona  {sid}  {key}")
        for eid, f in cut.cast_divergent[:5]:
            print(f"    cast     {eid}  {f}")
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps({
            "novel_id": report.novel_id, "prefix_causal": report.prefix_causal, "ok": report.ok,
            "cuts": [{"chapter": c.chapter, "people_compared": c.people_compared, "seconds": c.seconds,
                      "persona_divergent": c.persona_divergent, "cast_divergent": c.cast_divergent} for c in report.cuts],
        }, indent=1))
    print("faithful at every cut" if report.ok else "NOT faithful: a reader at some cut is served later chapters")
    return 0 if report.ok else 1


def cmd_audit(args: argparse.Namespace) -> int:
    from echotales.pipeline import flow

    try:
        store = flow.open_readonly(args.db)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        if store.get_novel(args.novel) is None:
            print(f"error: novel {args.novel!r} is not in {args.db}", file=sys.stderr)
            return 2
        stage = flow.Stage(args.stage) if args.stage else None
        results, source_info = flow.audit_novel(
            store, args.novel, stage=stage, source=args.source, sources_path=args.sources_path,
            corrections=args.corrections,
        )
    finally:
        store.close()
    print(flow.render_json(args.novel, results, source_info) if args.json else flow.render_text(args.novel, results))
    return 1 if any(r.status is flow.Status.FAIL for r in results) else 0


def cmd_audio_qa(args: argparse.Namespace) -> int:
    """Measure voiced chapters from the manifest and WAVs (exit 1 when coverage fails)."""
    import json as _json

    from echotales.pipeline.persona.build import load_trait_profiles
    from echotales.pipeline.voice import qa
    from echotales.pipeline.voice.bank import load_bank
    from echotales.pipeline.voice.runner import _AUDIBLE

    audio_dir = Path(args.audio_dir)
    manifest = audio_dir / "manifest.jsonl"
    if not manifest.exists():
        print(f"error: no manifest.jsonl in {audio_dir}; run `echotales voice` first", file=sys.stderr)
        return 2
    rows = [_json.loads(x) for x in manifest.read_text(encoding="utf-8").splitlines() if x.strip()]
    chapters = sorted({r["chapter"] for r in rows if r.get("audio_path")})
    if selected := _chapter_range(args.chapters):
        chapters = [c for c in chapters if c in selected]

    bank_meta: dict = {}
    try:
        bank = load_bank(args.bank_kind, args.bank)
        bank_meta = {v.speaker_id: {"gender": v.gender, "age": v.age} for v in bank.voices}
    except FileNotFoundError:
        print("note: voice bank not found, so recorded gender and age are not checked", file=sys.stderr)

    transcribe = None if args.asr == "none" else qa.whisper_transcriber(args.asr)
    store = _open_store(args)
    reports, failed = [], False
    try:
        graph_gender = {k: p.gender for k, p in load_trait_profiles(args.novel, store).items()}
        for chapter in chapters:
            expected = [s.id for s in store.get_spans(args.novel, chapter) if s.span_type in _AUDIBLE and re.search(r"\w", s.text)]
            rep = qa.audit_chapter(
                audio_dir, chapter, expected_span_ids=expected or None, transcribe=transcribe,
                bank_meta=bank_meta, graph_gender=graph_gender,
            )
            reports.append(rep)
            failed |= rep.checks["coverage"]["count"] > 0
            if not args.json:
                print(rep.summary())
    finally:
        store.close()
    out = Path(args.report) if args.report else audio_dir / "qa.json"
    out.write_text(_json.dumps([r.to_json() for r in reports], indent=1, ensure_ascii=False), encoding="utf-8")
    if args.json:
        print(out.read_text(encoding="utf-8"))
    else:
        print(f"report: {out}")
    return 1 if failed else 0


def cmd_voice_audition(args: argparse.Namespace) -> int:
    """Shortlist narrator candidates; optionally voice the audition passages for a listener."""
    import time

    from echotales.pipeline import paths
    from echotales.pipeline.voice import audition, get_engine
    from echotales.pipeline.voice.bank import load_bank

    banks = []
    for kind in args.bank_kind or ["hifitts", "libritts_r"]:
        try:
            banks.append(load_bank(kind, args.bank))
        except FileNotFoundError as exc:
            print(f"note: skipping bank {kind!r}: {exc}", file=sys.stderr)
    if not banks:
        print("error: no voice bank could be loaded", file=sys.stderr)
        return 2
    picked, measured = audition.audition(banks, args.n)
    out = Path(args.out) if args.out else paths.SCRATCH_DIR / "audition" / time.strftime("%Y%m%d-%H%M%S")
    audition.write_stats(out / "shortlist.json", picked, measured)
    print(f"{len(measured)} voices measured, {len(picked)} shortlisted: {out / 'shortlist.json'}")
    for s in picked:
        print(f"  {s.voice_id:<18} {s.gender:<6} F0 {s.f0_hz or 0:5.0f} Hz  SNR {s.snr_db:4.0f} dB  rate {s.rate_hz:.1f}/s  {s.licence}")
    if args.synthesize:
        page = audition.synthesize_audition(picked, banks, get_engine(args.engine), out)
        print(f"listen: {page}")
    return 0


def cmd_engines(args: argparse.Namespace) -> int:
    """Print the engine registry as a table. Unknown values print as `?`, never as a guess."""
    from echotales.pipeline.engines import registry

    rows = registry.select(kind=args.kind, commercial_safe=args.commercial_safe)
    safe = {True: "yes", False: "NO", None: "unchecked"}
    print(f"{'kind':8} {'name':24} {'role':9} {'tier':10} {'where':7} {'commercial':11} {'vram':>6} {'ram':>6}  licence")
    for e in rows:
        vram = f"{e.vram_mb}" if e.vram_mb is not None else "?"
        ram = f"{e.ram_mb}" if e.ram_mb is not None else "?"
        print(f"{e.kind:8} {e.name:24} {e.role:9} {e.tier:10} {e.where:7} {safe[e.commercial_safe]:11} "
              f"{vram:>6} {ram:>6}  {e.licence}")
        if e.speed_seconds is not None:
            print(f"{'':8} {'':24} speed: {e.speed_seconds:g} s per {e.speed_unit} ({e.speed_source})")
    if not rows:
        print("no engine matches")
    return 0


def cmd_benchmark(args: argparse.Namespace) -> int:
    """Hand the rest of the line to the public benchmark. `eval/` sits at the repository root, outside the installed
    packages, so the root is put on the path the same way `eval/run_benchmark.py` does it for itself."""
    try:
        from eval.public.cli import main as public_main
    except ModuleNotFoundError:
        import sys as _sys
        from pathlib import Path as _Path

        _sys.path.insert(0, str(_Path(__file__).resolve().parents[5]))
        from eval.public.cli import main as public_main
    return public_main(['--bench-dir', args.bench_dir, '--sources-dir', args.sources_dir, *args.rest])


def cmd_sentinel_eval(args: argparse.Namespace) -> int:
    """`echotales sentinel-eval`: image-level sentinel evaluation + A/B sheet."""
    from echotales.pipeline import paths
    from echotales.pipeline.eval.sentinel_eval import evaluate_sentinel_run, load_sentinel_spec

    spec = load_sentinel_spec(args.spec)
    novel_id = getattr(args, "novel", None) or spec.get("novel_id") or ""
    store = None
    refs_dir = None
    if novel_id:
        db_file = Path(args.db) if getattr(args, "db", None) else paths.db_path(novel_id)
        if db_file.exists():
            from echotales.core.store import Store

            store = Store(db_file)
        refs_cand = paths.asset_dir(novel_id, "references")
        if refs_cand.is_dir():
            refs_dir = refs_cand

    vlm = None
    if not getattr(args, "no_vlm", False):
        from echotales.pipeline.keyframes import qa

        model = qa.pick_vision_model(qa.OllamaVLM.installed(), "")
        vlm = qa.OllamaVLM(model) if model else None

    try:
        report = evaluate_sentinel_run(
            args.spec,
            run_dir=args.run_dir,
            storyboard_path=getattr(args, "storyboard", None),
            v66_dir=getattr(args, "v66_dir", None),
            v66_storyboard_path=getattr(args, "v66_storyboard", None),
            out_dir=args.out,
            run_label=args.run_label,
            store=store,
            refs_dir=refs_dir,
            vlm=vlm,
            local_only=True,
        )
    finally:
        if store is not None:
            store.close()

    if getattr(args, "json", False):
        print(json.dumps(report, indent=2))
    else:
        m = report["metrics"]
        print(
            f"sentinel-eval [{report['run_label']}]: gate={report['overall_gate_passed']} | "
            f"id={m['identity_passed']}/{m['identity_tested']} ({m['identity_status']}, unverified={m['identity_unverified']}) | "
            f"occ={m['occlusion_failed']}/{m['occlusion_tested']} ({m['occlusion_status']}) | "
            f"vlm={m['vlm_calibrated_passed']}/{m['vlm_calibrated_tested']} ({m['vlm_status']}, uncal={m['vlm_uncalibrated_fields']}) | "
            f"cards={m['cards_passed']}/{m['cards_total']} ({m['cards_status']})"
        )
        print(f"sheet -> {report['artifacts']['sentinel_sheet']}")
        print(f"json  -> {report['artifacts']['report_json']}")
    return 0 if report["overall_gate_passed"] else 1


def cmd_adapt(args: argparse.Namespace) -> int:
    from echotales.pipeline.adaptation import adapt_board
    from echotales.pipeline.paths import storyboard_path
    from echotales.pipeline.storyboard.schema import Storyboard
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.novel) or args.novel in (".", ".."):
        print("error: unsafe novel ID", file=sys.stderr)
        return 2
    store = None
    try:
        db = Path(args.db)
        selected = _chapter_range(args.chapters)
        if db.is_file():
            store = _open_store(args)
            chapters = [c for c in store.chapter_numbers(args.novel) if c in selected]
            if not chapters:
                raise ValueError("one or more requested chapters are missing")
            lower = selected.start if math.isfinite(selected.start) else min(chapters)
            upper = selected.end if math.isfinite(selected.end) else max(chapters)
            integer_count = max(0, math.floor(upper) - math.ceil(lower) + 1)
            actual_integers = sum(1 for chapter in chapters if float(chapter).is_integer())
            if (lower > upper or integer_count != actual_integers
                    or (math.isfinite(selected.start) and selected.start not in chapters)
                    or (math.isfinite(selected.end) and selected.end not in chapters)):
                raise ValueError("one or more requested chapters are missing")
        elif args.storyboard and (args.backend == 'stub' or args.plan_only):
            draft = Storyboard.model_validate_json(Path(args.storyboard).read_text(encoding='utf-8'))
            chapters = [draft.chapter] if draft.chapter in selected else []
            if not chapters:
                raise ValueError('storyboard chapter does not match request')
        else:
            raise ValueError(f"chapter database missing: {db}")
        if args.storyboard and len(chapters) != 1:
            raise ValueError("--storyboard requires exactly one chapter")
        for chapter in chapters:
            path = Path(args.storyboard) if args.storyboard else storyboard_path(args.novel, chapter, data_root=args.data_root)
            source_metadata = None
            board = None
            cache_failure = None
            if args.resume and not args.storyboard and store is not None:
                from echotales.pipeline import paths
                from echotales.pipeline.adaptation import (
                    _adaptation_digest,
                    _render_dependency_digest,
                    _version_candidates,
                    verify_source,
                )
                from echotales.pipeline.bible.world_profile import load_or_induce_world_profile

                base = paths.asset_dir(args.novel, 'adaptations', data_root=args.data_root) / f'ch{chapter:g}'
                versions = _version_candidates(base)
                profile = None
                override = store.get_style_override(args.novel)
                for candidate in versions:
                    try:
                        saved = Storyboard.model_validate_json((candidate / 'storyboard.json').read_text(encoding='utf-8'))
                        metadata = json.loads((candidate / 'storyboard.meta.json').read_text(encoding='utf-8'))
                        manifest = json.loads((candidate / 'manifest.json').read_text(encoding='utf-8'))
                        if saved.novel_id != args.novel or saved.chapter != chapter:
                            continue
                        source_key = verify_source(saved, store, args.data_root, metadata)
                        from echotales.pipeline.adaptation import automatic_cache_rejection
                        rejection = automatic_cache_rejection(saved, metadata)
                        if rejection:
                            cache_failure = rejection
                            continue
                        if not override:
                            profile = profile or load_or_induce_world_profile(store, args.novel, through_chapter=chapter)
                        digest, _, _ = _adaptation_digest(
                            saved, data_root=args.data_root, source_key=source_key, quality=args.quality,
                            backend=args.backend, source_metadata=metadata,
                            rendering_dependency=_render_dependency_digest(args.backend, manifest.get('renderer_integrity')),
                            world_profile_digest=profile.digest if profile else None,
                            style_override_hash=override["hash"] if override else None,
                            store=store, chapter=store.get_chapter(args.novel, chapter),
                        )
                        if manifest.get('digest') != digest:
                            continue
                        board, source_metadata = saved, metadata
                        break
                    except (ValueError, OSError, KeyError, TypeError):
                        continue
            if board is None and path.exists() and not args.storyboard:
                from echotales.pipeline.adaptation import verify_source
                try:
                    cached = Storyboard.model_validate_json(path.read_text(encoding="utf-8"))
                    if cached.novel_id != args.novel or cached.chapter != chapter:
                        raise ValueError('storyboard novel or chapter does not match request')
                    verify_source(cached, store, args.data_root)
                    from echotales.pipeline.adaptation import automatic_cache_rejection
                    cached_meta = json.loads(path.with_suffix('.meta.json').read_text(encoding='utf-8'))
                    rejection = automatic_cache_rejection(cached, cached_meta)
                    if rejection:
                        raise ValueError(rejection)
                    board = cached
                except (ValueError, OSError, KeyError, TypeError) as exc:
                    cache_failure = str(exc)
            if board is None and not args.storyboard:
                from echotales.pipeline.storyboard.production import generate_board
                board, source_metadata = generate_board(store, args.novel, chapter, deterministic=args.backend == 'stub' or getattr(args, 'deterministic_storyboard', False))
                if cache_failure is not None:
                    source_metadata['replaced_cache'] = {'reason': cache_failure}
            elif board is None:
                board = Storyboard.model_validate_json(path.read_text(encoding="utf-8"))
            if board.novel_id != args.novel or board.chapter != chapter:
                raise ValueError("storyboard novel or chapter does not match request")
            result = adapt_board(board, data_root=args.data_root, quality=args.quality, backend=args.backend, fmt=args.format, resume=args.resume, plan_only=args.plan_only, store=store, source_metadata=source_metadata, automatic=not bool(args.storyboard), corrections_path=args.corrections)
            sequence = result.get("plan")
            if sequence is None:
                sequence = json.loads((Path(result["out_dir"]) / "sequence.json").read_text(encoding="utf-8"))
            summary = {
                "novel": args.novel,
                "chapter": chapter,
                "out_dir": result["out_dir"],
                "manifest": result["manifest"],
                "status": result["status"],
                "panel_count": len(sequence["panels"]),
                "page_count": len(sequence["pages"]),
                "source_verification": result["source_verification"],
                "visual_verification": result["visual_verification"],
                "factual_visual_audit_status": result.get("factual_visual_audit_status", "not_run"),
                "backend": args.backend,
            }
            print(json.dumps(summary, ensure_ascii=False))
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        if store is not None:
            store.close()


def cmd_models(args: argparse.Namespace) -> int:
    from echotales.pipeline.runtime.admission import verify_models
    from echotales.pipeline.runtime.model_lock import verify_model_lock, write_model_lock

    lock_file = getattr(args, "lock_file", None)
    verify_disk = bool(getattr(args, "verify_disk", False))
    if getattr(args, "action", "verify") == "lock":
        target = Path(lock_file or "config.models.lock.json")
        try:
            lock = write_model_lock(target, include_disk_status=verify_disk)
        except (OSError, ValueError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
            return 1
        print(json.dumps({"ok": True, "lock_file": str(target), "lock_digest": lock["lock_digest"],
                          "release_inventory_complete": verify_model_lock(lock)["release_inventory_complete"],
                          "unavailable_artifact_roles": lock.get("unavailable_artifact_roles", {})}, indent=2))
        return 0
    if lock_file:
        report = verify_model_lock(Path(lock_file), verify_disk=verify_disk)
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1
    report = verify_models()
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


def cmd_inspect_run(args: argparse.Namespace) -> int:
    path = Path(args.path)
    if path.is_dir():
        path = path / 'manifest.json'
    try:
        print(json.dumps(json.loads(path.read_text(encoding='utf-8')), indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def cmd_bible(args: argparse.Namespace) -> int:
    try:
        with _open_store(args) as store:
            if args.clear:
                store.clear_style_override(args.novel)
            elif args.show:
                print(json.dumps(store.get_style_override(args.novel), ensure_ascii=False, indent=2))
            else:
                from echotales.pipeline.bible.world_style import split_approved_style

                text = Path(args.style_file).read_text(encoding="utf-8") if args.style_file else args.style_text
                if text.lstrip().startswith("{"):
                    split_approved_style(text, strict=True)
                print(json.dumps(store.set_style_override(args.novel, text, approved_by=args.approved_by),
                                 ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


_DISPATCH = {
    "bible": cmd_bible,
    "adapt": cmd_adapt,
    "models": cmd_models,
    "inspect-run": cmd_inspect_run,
    "benchmark": cmd_benchmark,
    "engines": cmd_engines,
    "voice-audition": cmd_voice_audition,
    "audio-qa": cmd_audio_qa,
    "audit": cmd_audit,
    "faithfulness": cmd_faithfulness,
    "graph": cmd_graph,
    "relevance": cmd_relevance,
    "run": cmd_run,
    "appearance": cmd_appearance,
    "reader": cmd_reader,
    "storyboard": cmd_storyboard,
    "knowledge": cmd_knowledge,
    "assets": cmd_assets,
    "volume": cmd_volume,
    "persona": cmd_persona,
    "voice": cmd_voice,
    "render": cmd_render,
    "anime": cmd_anime,
    "episode": cmd_episode,
    "pages": cmd_pages,
    "comic": cmd_comic,
    "estimate": cmd_estimate,
    "pack": cmd_pack,
    "review": cmd_review,
    "ingest": cmd_ingest,
    "resolve": cmd_resolve,
    "query": cmd_query,
    "eval": cmd_eval,
    "ablate": cmd_ablate,
    "observations": cmd_observations,
    "annotate": cmd_annotate,
    "export": cmd_export,
    "webview": cmd_webview,
    "webview-server": cmd_webview_server,
    "sentinel-eval": cmd_sentinel_eval,
}


def dispatch(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.INFO if getattr(args, "verbose", False) else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    handler = _DISPATCH.get(args.command)
    if handler is None:
        print(f"unknown command: {args.command}", file=sys.stderr)
        return 2
    return handler(args)
