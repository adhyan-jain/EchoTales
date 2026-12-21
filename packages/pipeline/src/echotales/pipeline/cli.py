"""Command-line entry point.

Subcommands are wired up as each pipeline phase lands. Kept importable with no
optional dependencies installed so `--help` works on a bare checkout.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from echotales.pipeline.engines import registry as engine_registry

#: `--image-engine` / `--engine` choices for the image commands, from the engine registry (it was five hand-kept copies).
_IMAGE_ENGINES = list(engine_registry.names("image", surface="render-image"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="echotales",
        description="Bitemporal narrative knowledge graphs for web-novel adaptation.",
    )
    parser.add_argument(
        "--db", default=None,
        help="path to the SQLite graph (default: data/db/<novel>.db, see pipeline/paths.py)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="print each stage's report")
    parser.add_argument(
        "--seed",
        dest="global_seed",
        type=int,
        default=20260923,
        help=(
            "seed for every sampling decision that is not a render seed: "
            "bootstrap resampling in `eval`, task shuffling in `annotate`. "
            "Named `global_seed` internally so it never collides with "
            "`render --seed`, which is an image seed and a different thing."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_bible = sub.add_parser("bible", help="manage approved novel bible data")
    bible_sub = p_bible.add_subparsers(dest="bible_command", required=True)
    p_style = bible_sub.add_parser("style", help="manage the approved style lead")
    p_style.add_argument("--novel", required=True)
    style_action = p_style.add_mutually_exclusive_group(required=True)
    style_action.add_argument("--set", dest="style_text")
    style_action.add_argument("--file", dest="style_file")
    style_action.add_argument("--show", action="store_true")
    style_action.add_argument("--clear", action="store_true")
    p_style.add_argument("--approved-by")

    p_adapt = sub.add_parser("adapt", help="adapt verified storyboards into comic and webtoon pages")
    p_adapt.add_argument("--novel", required=True)
    p_adapt.add_argument("--chapters", required=True)
    p_adapt.add_argument("--quality", choices=("preview", "standard", "high"), default="standard")
    p_adapt.add_argument("--format", choices=("both", "comic", "webtoon"), default="both")
    p_adapt.add_argument("--backend", choices=("stub", "zimage", "klein"), default="stub")
    p_adapt.add_argument("--resume", action="store_true")
    p_adapt.add_argument("--plan-only", action="store_true")
    p_adapt.add_argument("--data-root", default="data")
    p_adapt.add_argument("--storyboard", default=None)
    p_adapt.add_argument("--corrections", default=None, help="default: data/corrections/<db name>.jsonl")
    p_adapt.add_argument("--deterministic-storyboard", action="store_true", help="use extractive source panels when no storyboard exists")
    p_models = sub.add_parser("models", help="inspect or lock local model integrity")
    p_models.add_argument("action", choices=("verify", "lock"))
    p_models.add_argument("--lock-file", default=None, help="path to config.models.lock.json")
    p_models.add_argument("--verify-disk", action="store_true", help="also verify local model files on disk")
    p_inspect = sub.add_parser("inspect-run", help="inspect an adaptation manifest")
    p_inspect.add_argument("path", help="manifest file or run directory")

    # The verb most people want: every phase, in dependency order.
    p_run = sub.add_parser("run", help="run the whole pipeline end to end")
    p_run.add_argument("--novel", required=True)
    p_run.add_argument("--chapters", default=None, help="range, e.g. 1-199 (default: sources.toml)")
    p_run.add_argument("--sources", default="data/sources.toml")
    p_run.add_argument(
        "--no-llm",
        action="store_true",
        help="force the deterministic path even when a model backend is configured",
    )
    p_run.add_argument(
        "--ner",
        choices=("fast", "hybrid", "llm", "heuristic"),
        default=None,
        help="mention detector for this run, beating `mentions.detector` in config.json. Default: from "
        "ECHOTALES_COMPUTE (local-low fast, local-high/cloud hybrid; stub runs stay on the legacy llm path). "
        "fast = GLiNER only, same precision, ~4 points lower recall, ~8x less compute, no LLM; hybrid = best "
        "quality (showcases); llm = the legacy Qwen vocabulary pass",
    )
    p_run.add_argument(
        "--skip-appearance",
        action="store_true",
        help="skip Phase 7b appearance extraction (one model call per prominent "
        "entity); CI and deterministic runs want this",
    )
    p_run.add_argument(
        "--skip-reader",
        action="store_true",
        help="skip the 6b chapter reader pass (speakers, appearance, ages, new names; ~15-60 s of local model "
        "time per chapter)",
    )
    p_run.add_argument(
        "--recover-pronoun-speakers",
        action="store_true",
        help=(
            "let Phase 5 attribute 'he said' lines through pronoun antecedents. "
            "Off by default: measured right 2 times in 15 on RI (EVOLUTION 4.88)"
        ),
    )
    p_run.add_argument(
        "--llm-attribution-chapters",
        type=float,
        default=3.0,
        help=(
            "run tier-4 LLM speaker attribution on chapters up to and including this "
            "number, where the deterministic tiers have no established context yet "
            "(default: 3; 0 disables tier 4 entirely)"
        ),
    )
    p_run.add_argument(
        "--force-rewipe",
        action="store_true",
        help="see `resolve --force-rewipe` -- required to re-run the whole "
        "pipeline (which re-resolves) against a canonical DB that already "
        "has resolution state.",
    )

    p_review = sub.add_parser("review", help="human-readable review of what the run produced")
    p_review.add_argument("--novel", required=True)
    p_review.add_argument("--top", type=int, default=30, help="entities to show in the console")
    p_review.add_argument("--samples", type=int, default=3, help="evidence citations per entity")
    p_review.add_argument("--out", default="data/exports/review", help="directory for HTML and JSONL")
    p_review.add_argument("--no-files", action="store_true", help="console output only")
    p_review.add_argument(
        "--script",
        default=None,
        help="chapter range for the line-by-line speaker/reference view, e.g. 1-5",
    )

    p_ingest = sub.add_parser("ingest", help="Phase 0: parse a source into chapters and blocks")
    p_ingest.add_argument("--novel", required=True)
    p_ingest.add_argument("--chapters", default=None, help="range, e.g. 1-199")
    p_ingest.add_argument("--sources", default="data/sources.toml")
    p_ingest.add_argument(
        "--text",
        default=None,
        help="plain-text file to ingest instead of an EPUB, or '-' to read stdin",
    )
    p_ingest.add_argument(
        "--title",
        default=None,
        help="novel title when using --text (default: the --novel id)",
    )
    p_ingest.add_argument(
        "--chapter",
        type=float,
        default=None,
        help="chapter number when --text has no chapter headings (default: 1)",
    )

    p_resolve = sub.add_parser("resolve", help="Phases 1-6: spans, mentions, identity resolution")
    p_resolve.add_argument("--novel", required=True)
    p_resolve.add_argument("--chapters", default=None)
    p_resolve.add_argument(
        "--title-holders-only",
        action="store_true",
        help=(
            "Skip full re-resolution; only link title mentions (\"the clan head\") "
            "to the holder the volume names, including in chapters before the "
            "name is given. Safe to run on an existing database."
        ),
    )
    p_resolve.add_argument(
        "--kinds-only",
        action="store_true",
        help=(
            "Skip full re-resolution; only backfill self_entity.kind for entities "
            "still unset, from the on-disk NER cache (EVOLUTION 4.54). Use this "
            "against an existing database instead of a full resolve rerun -- "
            "resolve_novel deletes and rebuilds self_entity from scratch, which "
            "would lose mentions.entity_label evidence that no longer exists for "
            "a novel whose mentions stage predates it."
        ),
    )
    p_resolve.add_argument(
        "--strict-kind-check",
        action="store_true",
        help=(
            "Raise instead of warn when >30%% of entities have no positive kind "
            "classification after the backfill (Section 2.2 startup assertion). "
            "Off by default because the real production RI database sits at 78%% "
            "and is HANDOFF-documented as spot-checked mostly-correct; use this "
            "on a fresh novel to catch a missing NER-cache/entity_label pipeline "
            "gap before it silently reaches voice/panel casting."
        ),
    )
    p_resolve.add_argument(
        "--capture-evidence",
        action="store_true",
        help=(
            "Write every scored (mention, candidate) evidence vector to the "
            "scoring_evidence table, so `echotales ablate` can re-score them "
            "instead of re-resolving the volume per condition. Off by default: "
            "RI alone captures tens of thousands of rows."
        ),
    )
    p_resolve.add_argument(
        "--evidence-run-tag",
        default="",
        help="label this capture so several can coexist in one database",
    )
    p_resolve.add_argument(
        "--force-rewipe",
        action="store_true",
        help=(
            "Required to resolve against a canonical DB (registered in "
            "data/canonical_dbs.json, e.g. data/db/*.db) that "
            "already has resolution state -- resolve_novel refuses to run "
            "without it (Core Pipeline Hardening #6) since it deletes and "
            "rebuilds self_entity from scratch and a canonical DB is the run "
            "of record. Not needed against a scratch/experimental --db."
        ),
    )

    p_query = sub.add_parser("query", help="query the graph")
    q_sub = p_query.add_subparsers(dest="query_command", required=True)
    q_state = q_sub.add_parser("state-of", help="resolve an entity's state at a position")
    q_state.add_argument("--novel", required=True)
    q_state.add_argument("--target", required=True)
    q_state.add_argument("--chapter", type=float, required=True)
    q_state.add_argument("--observer", default="READER")
    q_state.add_argument("--timeline", default="MAIN_TIMELINE")
    q_state.add_argument("--kind", default="SELF", choices=["SELF", "PERSONA"])
    q_attrs = q_sub.add_parser("attributes", help="list stored attributes for an entity")
    q_attrs.add_argument("--novel", required=True)
    q_attrs.add_argument("--entity", required=True, help="entity id, bare or fully qualified")
    q_attrs.add_argument("--kind", default="PERSONA", choices=["SELF", "PERSONA"])

    p_eval = sub.add_parser("eval", help="run the evaluation harness")
    p_eval.add_argument("--novel", required=True)
    p_eval.add_argument("--report", action="store_true")
    p_eval.add_argument(
        "--gold",
        default=None,
        help=(
            "annotation file (default: data/gold/<novel>.jsonl). `cmd_eval` has "
            "read this via getattr() since it was written, but no flag ever set "
            "it, so the corpus's one alias-type-diverse file "
            "(reverend-insanity-hardcases.jsonl -- the only source of "
            "TRANSFERABLE_TITLE / EPITHET / RELATIONAL_DEICTIC records) was "
            "unreachable from the CLI, and every printed recall@k breakdown was "
            "100%% RIGID_NAME by construction."
        ),
    )
    p_eval.add_argument(
        "--validate-gold",
        action="store_true",
        help=(
            "structurally validate the annotation file (colliding keys, malformed "
            "spans, impossible targets, prefix collisions) and exit without scoring"
        ),
    )

    p_engines = sub.add_parser(
        "engines", help="list every engine with its licence, memory need and measured speed (engines/registry.py)"
    )
    p_engines.add_argument("--kind", default=None, choices=list(engine_registry.KINDS), help="only this kind of engine")
    p_engines.add_argument(
        "--commercial-safe", action="store_true",
        help="only engines whose licence was checked and allows commercial use (unchecked ones are left out)",
    )

    p_bench = sub.add_parser(
        "benchmark",
        help="public benchmark: status | lines | score | check (arguments after it go to eval/public/cli.py)",
    )
    p_bench.add_argument("--sources-dir", default="data/raw", help="where your own copies of the public-domain texts are")
    p_bench.add_argument("--bench-dir", default="data/eval/benchmark", help="where the reference files live")
    p_bench.add_argument("rest", nargs=argparse.REMAINDER, help="e.g. check --reference data/eval/benchmark/speaker__x.json")

    p_audit = sub.add_parser(
        "audit",
        help="check that each early stage conserved its input text (read-only; exit 1 if a check fails)",
    )
    p_audit.add_argument("--novel", required=True)
    p_audit.add_argument("--stage", default=None, choices=["ingest", "segment", "spans", "mentions", "speakers", "resolve", "director"], help="one stage only")
    p_audit.add_argument("--json", action="store_true", help="print one JSON document instead of text")
    p_audit.add_argument("--source", default=None, help="the source EPUB (default: the path stored with the novel)")
    p_audit.add_argument(
        "--sources-path", default=None, help="a sources.toml to take the EPUB, adapter and chapter range from"
    )
    p_audit.add_argument(
        "--corrections", default=None, help="a corrections .jsonl to check applied human edits against (resolve.corrections_present)"
    )

    p_faith = sub.add_parser(
        "faithfulness",
        help="check that what a reader at chapter k is shown depends only on chapters <= k (exit 1 if not)",
    )
    p_faith.add_argument("--novel", required=True)
    p_faith.add_argument(
        "--cuts",
        default=None,
        help="comma-separated chapters to cut after (default: a tenth, a quarter and half of the book)",
    )
    p_faith.add_argument(
        "--whole-volume-personas",
        action="store_true",
        help=(
            "check the legacy whole-volume persona build instead of the prefix-causal one "
            "(persona.prefix_causal); it is expected to fail, which is what the default fixes"
        ),
    )
    p_faith.add_argument("--work-dir", default=None, help="where the throwaway copies go (default: data/scratch/faithfulness/<novel>)")
    p_faith.add_argument("--out", default=None, help="also write the result as JSON here")

    p_ablate = sub.add_parser(
        "ablate",
        help="re-score the cached evidence under each ablation condition",
    )
    p_ablate.add_argument("--novel", required=True)
    p_ablate.add_argument(
        "--run-tag",
        default="",
        help="which capture to read (matches `resolve --evidence-run-tag`)",
    )
    p_ablate.add_argument(
        "--condition",
        action="append",
        default=None,
        help=(
            "run only this condition (repeatable). Default: every condition. "
            "See eval/ablate.py::CONDITIONS, and REQUIRES_RERESOLVE for the "
            "conditions that cannot honestly be answered from the cache."
        ),
    )
    p_ablate.add_argument("--link-threshold", type=float, default=0.8)
    p_ablate.add_argument(
        "--out",
        default=None,
        help=(
            "also write the rows as JSON here. Stdout-only output left the "
            "report's ablation figure citing a CSV that never existed."
        ),
    )

    p_blind = sub.add_parser(
        "annotate",
        help="write/read a BLIND annotation file (the reviewer never sees the system's answer)",
    )
    p_blind.add_argument("--novel", required=True)
    p_blind.add_argument(
        "--tasks", required=True, help="JSONL path: written by --emit, read back otherwise"
    )
    p_blind.add_argument(
        "--emit", action="store_true", help="write tasks instead of reading answers"
    )
    p_blind.add_argument("--chapters", default=None, help="range, e.g. 1-5")
    p_blind.add_argument(
        "--sample",
        type=int,
        default=0,
        help=(
            "cap the task count. Applied AFTER shuffling, so a subset is a "
            "random sample of the volume rather than its first N mentions -- "
            "early chapters are the easy case and annotating only those would "
            "overstate agreement."
        ),
    )
    p_blind.add_argument("--seed", type=int, default=20260923)
    p_blind.add_argument(
        "--confirmed-by",
        default="",
        help="required when reading answers back: the person who adjudicated",
    )
    p_blind.add_argument("--out", default=None, help="gold JSONL to write when reading back")

    p_obs = sub.add_parser(
        "observations",
        help="record who witnessed each reveal, populating the observer axis",
    )
    p_obs.add_argument("--novel", required=True)
    p_obs.add_argument(
        "--include-revealed-self",
        action="store_true",
        help=(
            "also record the revealed character as having learned their own "
            "identity at the reveal. Off by default: they already knew, and "
            "dating their self-knowledge to when someone *else* found out is "
            "the Self-vs-Persona confusion non-negotiable #3 exists to prevent."
        ),
    )

    p_voice = sub.add_parser(
        "voice", help="Phase 8: cast voices and render the script to audio"
    )
    p_voice.add_argument("--novel", required=True)
    p_voice.add_argument(
        "--bank",
        default="data/voice",
        help="extracted voice-bank root (default: data/voice)",
    )
    p_voice.add_argument(
        "--bank-kind",
        default="audiobook",
        choices=["audiobook", "vctk", "cremad", "ears", "libritts_r", "hifitts"],
        help=(
            "vctk is read speech (110 speakers, clean, lifeless); cremad is "
            "91 actors performing six emotions, which lets a shouted line be "
            "prompted with an actually angry recording; hifitts (10) and libritts_r (2,400+) "
            "are LibriVox audiobook narrators, CC BY 4.0, one neutral reading style each"
        ),
    )
    p_voice.add_argument("--out", default=None, help="default: data/novels/<CODE>/audio")
    p_voice.add_argument("--chapters", help="range, e.g. 1-5; default: all")
    p_voice.add_argument(
        "--m4b", action="store_true",
        help="also write <out>/<novel>.m4b: every chapter track, loudness-normalised, with chapter markers",
    )
    p_voice.add_argument(
        "--engine",
        default="chatterbox",
        choices=list(engine_registry.names("tts")),
        help="chatterbox (default) needs a GPU; pocket runs on CPU; stub writes silent WAVs for tests and previews",
    )
    p_voice.add_argument(
        "--voice",
        default="alba",
        help="preset voice name for --engine pocket (default: alba)",
    )
    p_voice.add_argument(
        "--voice-sample",
        type=Path,
        default=None,
        help="reference WAV clip for self-voice cloning with --engine pocket (requires --consent-self)",
    )
    p_voice.add_argument(
        "--consent-self",
        action="store_true",
        help="confirm the --voice-sample recording is your own voice or one you have explicit permission to clone",
    )
    p_voice.add_argument(
        "--allow-unlocked", action="store_true",
        help="voice with a real engine although the canon is unlocked or stale (the Studio refuses this)",
    )
    p_voice.add_argument(
        "--allow-stub-m4b", action="store_true",
        help="let --m4b package the silent stub output (it otherwise refuses: the result is an empty audiobook)",
    )
    p_voice.add_argument(
        "--allow-noncommercial", action="store_true",
        help="let --m4b package voices from a non-commercial bank (EARS, CC BY-NC 4.0)",
    )
    p_voice.add_argument(
        "--dry-run",
        action="store_true",
        help="write the manifest and casting decisions without synthesising",
    )
    p_voice.add_argument("--seed", type=int, default=20260812)
    p_voice.add_argument(
        "--min-character-confidence", type=float, default=0.7,
        help="attribution confidence below which a line is not voiced as the named character "
             "(0 restores the old behaviour)",
    )

    p_aud = sub.add_parser(
        "voice-audition",
        help="shortlist narrator candidates from the voice banks by a crude acoustic filter; with --synthesize, "
        "voice three passages per candidate into data/scratch/audition/<timestamp>/ with an index.html to listen",
    )
    p_aud.add_argument("--bank", default="data/voice", help="voice-bank root (default: data/voice)")
    p_aud.add_argument(
        "--bank-kind", action="append", choices=["audiobook", "vctk", "cremad", "ears", "libritts_r", "hifitts"],
        help="bank to draw candidates from; repeat for several (default: hifitts and libritts_r)",
    )
    p_aud.add_argument("--n", type=int, default=12, help="maximum candidates to shortlist (default 12)")
    p_aud.add_argument("--out", default=None, help="default: data/scratch/audition/<timestamp>")
    p_aud.add_argument("--synthesize", action="store_true", help="voice the passages (needs the GPU engine)")
    p_aud.add_argument("--engine", default="chatterbox", choices=list(engine_registry.names("tts")))

    p_qa = sub.add_parser(
        "audio-qa",
        help="measure voiced chapters from the files alone (coverage, silence, pace, loudness, speech round trip, cast, pauses); no GPU",
    )
    p_qa.add_argument("--novel", required=True)
    p_qa.add_argument("--audio-dir", default=None, help="default: data/novels/<CODE>/audio")
    p_qa.add_argument("--chapters", help="range, e.g. 7 or 1-5; default: every chapter in the manifest")
    p_qa.add_argument("--report", default=None, help="write the full JSON report here (default: <audio-dir>/qa.json)")
    p_qa.add_argument("--asr", default="openai/whisper-base.en", help="speech-recogniser model id, or 'none' to skip the round trip")
    p_qa.add_argument("--bank", default="data/voice", help="voice-bank root, for each voice's recorded gender and age")
    p_qa.add_argument("--bank-kind", default="audiobook", choices=["audiobook", "vctk", "cremad", "ears", "libritts_r", "hifitts"])
    p_qa.add_argument("--json", action="store_true", help="print the report as JSON instead of the summary")

    p_render = sub.add_parser(
        "render",
        help="Phase 9: render panel images, build the motion-clip library, "
        "and composite per-chapter videos",
    )
    p_render.add_argument("--novel", required=True)
    p_render.add_argument("--chapters", help="range, e.g. 1-5; default: all")
    p_render.add_argument("--panel-dir", default=None, help="default: data/novels/<CODE>/panels")
    p_render.add_argument("--motion-dir", default=None, help="default: data/novels/<CODE>/motion")
    p_render.add_argument(
        "--voice-dir", default=None,
        help="must already hold `echotales voice`'s output (default: data/novels/<CODE>/audio)"
    )
    p_render.add_argument("--out", default=None, help="default: data/novels/<CODE>/video")
    p_render.add_argument(
        "--image-engine", default=None, choices=_IMAGE_ENGINES,
        help="stub writes solid-colour placeholder panels; sdxl and manga need "
        "a GPU. manga is the one that produces the intended look: an "
        "anime/manga checkpoint plus IP-Adapter reference conditioning so a "
        "character keeps their face between panels",
    )
    p_render.add_argument(
        "--motion-engine", default="stub", choices=list(engine_registry.names("video", surface="motion-clip")),
        help="stub writes placeholder frame sequences; svd needs a GPU",
    )
    p_render.add_argument(
        "--compose-engine", default="stub", choices=["stub", "ffmpeg"],
        help="stub concatenates real audio only (no video, no ffmpeg needed); "
        "ffmpeg produces the actual mp4s",
    )
    # **Portrait by default, at 2:3.** The output format is a 9:16 phone
    # reel, and a square panel in that frame is a small box with bars above
    # and below it. 2:3 rather than 9:16 on the *panel* is deliberate: the
    # source is then slightly wider than the frame, which is what gives a
    # horizontal pan room to travel instead of panning across empty space.
    p_render.add_argument("--width", type=int, default=832)
    p_render.add_argument("--height", type=int, default=1248)
    p_render.add_argument(
        "--video-width", type=int, default=1080,
        help="composed video frame (default 1080x1920, phone-native vertical)",
    )
    p_render.add_argument("--video-height", type=int, default=1920)
    p_render.add_argument(
        "--palette", default="colour", choices=["colour", "ink", "accent"],
        help="colour restraint, applied after generation where it cannot "
        "fail (a checkpoint ignores a prompt asking for a discipline it "
        "does not have). ink = greyscale with a contrast curve; accent = "
        "ink except where the hue is near --accent-hue, which is the "
        "single-red-robe-against-grey look most of the reference art uses",
    )
    p_render.add_argument(
        "--accent-hue", type=float, default=0.0,
        help="hue kept under --palette accent, in degrees: 0 cinnabar red "
        "(xianxia's signature), 45 gold, 140 jade green",
    )
    p_render.add_argument(
        "--no-captions", action="store_true",
        help="do not burn the spoken line on screen. The on-screen prose is "
        "the point of this format, so this is an escape hatch, not a toggle "
        "you want by default",
    )
    p_render.add_argument(
        "--prune-visual-narration", action="store_true",
        help="video only, off by default: drop narration lines the panel already shows (regex heuristic, "
        "render/narration_pruning.py) from the video's audio and captions, and list every cut line in "
        "pruned_narration.txt next to the videos. The audiobook is never pruned",
    )
    p_render.add_argument(
        "--speed", type=float, default=1.0,
        help="uniform playback speed on the finished video (default 1.0x). "
        "Natural narration pace produces a 15+ minute video per chapter, "
        "far longer than the reels this format is modelled on; 1.0 disables "
        "it. Applied to picture and audio together, after captions are "
        "burned, so sync is exact at any speed",
    )
    p_render.add_argument("--seed", type=int, default=20260812)
    p_render.add_argument(
        "--observer",
        default="READER",
        help=(
            "whose knowledge the panels depict. READER (default) is the "
            "omniscient-to-the-page view every render before 2026-09-23 "
            "produced; a character's entity id renders the scene as that "
            "character believes it, so a concealed identity they never "
            "witnessed is not drawn under its true name. Populate the axis "
            "first with `echotales observations --novel <id>`."
        ),
    )
    p_render.add_argument(
        "--clips-per-chapter", type=int, default=2,
        help="hard cap on motion-clip cutaways per chapter (default: 2). "
        "A chapter gets this many or zero, never a clip inserted for its own sake",
    )
    p_render.add_argument(
        "--version-suffix", default="",
        help="short descriptive name appended to the version directory (v4 -> v4_<suffix>). The convention is to name "
        "every version; `next_version` cannot, so this is how a CLI render gets one",
    )
    p_render.add_argument(
        "--max-panels", type=int, default=None,
        help="scenes per chapter, each drawn with one to three images (10 scenes made 33 images on LotM ch1). "
        "Default: the tier's -- 70 for a full chapter (HANDOFF 4.37 item 6) and 3 for a preview, which is what "
        "ECHOTALES_COMPUTE=local-low renders unless told otherwise. 5x the scenes is roughly 5x the wall-clock",
    )
    p_render.add_argument(
        "--density", choices=["beat", "dense"], default="beat",
        help="beat (default): one picture per moment, about four paragraphs; dense: one picture per paragraph. "
        "Dense is roughly four times the images for the same number of scenes, so pair it with --max-panels",
    )
    p_render.add_argument(
        "--look", choices=["colour", "bw"], default=None,
        help="colour (the default) or bw, black-and-white manga panels: ink line art, screentone, solid blacks, no colour in the "
        "prompt. Default follows render.look in config.json. Pair bw with `pages --look bw` (right-to-left manga pages)",
    )
    p_render.add_argument(
        "--tier", choices=["preview", "full"], default=None,
        help="preview (a handful of panels) or full (the whole chapter); default follows ECHOTALES_COMPUTE",
    )
    p_render.add_argument(
        "--ignore-resource-guard", action="store_true",
        help="render even if the memory, GPU or credentials check refuses (ECHOTALES_COMPUTE, pipeline/compute.py)",
    )
    p_render.add_argument(
        "--no-director",
        action="store_true",
        help="skip the LLM art-director pass and assemble prompts mechanically",
    )
    p_render.add_argument(
        "--block-range", default=None, metavar="LO-HI",
        help="restrict panel generation to blocks LO-HI (inclusive) of every "
        "requested chapter, e.g. '0-45' for roughly the first half. Panel "
        "cost is set by --max-panels, not chapter length, so testing a "
        "whole chapter to tune a few panels wastes GPU time; use this to "
        "iterate on one portion (an opening, a confrontation) without first "
        "classifying where a 'scene' begins and ends",
    )
    p_render.add_argument("--skip-panels", action="store_true")
    p_render.add_argument("--skip-motion", action="store_true")
    p_render.add_argument("--skip-compose", action="store_true")

    p_anime = sub.add_parser(
        "anime",
        help="compose a chapter video from a panel plan or storyboard and the voiced audio, animating the shots the plan "
        "asks for with a local video model (stills: held pictures only)",
    )
    p_anime.add_argument("--storyboard", default=None, help="path to storyboard JSON to assemble directly into video")
    p_anime.add_argument("--novel", default=None, required=False)
    p_anime.add_argument("--chapter", type=float, default=None, required=False)
    p_anime.add_argument(
        "--panels-version", default=None,
        help="a panel version directory name, e.g. v54_crowd-solo-scenestate-fix; default: the latest "
        "that has a panel_plan.jsonl",
    )
    p_anime.add_argument(
        "--engine", default="stills", choices=list(engine_registry.names("video", surface="anime-video")),
        help="stills holds every panel; ltx-local generates clips on the GPU with LTX-Video 2B (needs "
        "ECHOTALES_VIDEO_PYTHON, see scripts/setup_video.sh)",
    )
    p_anime.add_argument("--max-generated-seconds", type=float, default=None, help="default: 120")
    p_anime.add_argument("--max-clips", type=int, default=None, help="default: 30")
    p_anime.add_argument("--seed", type=int, default=0)
    p_anime.add_argument("--no-captions", action="store_true")
    p_anime.add_argument(
        "--no-loop", action="store_true",
        help="hold the last frame after a clip instead of ping-pong looping subtle clips over the whole shot",
    )
    p_anime.add_argument("--json", action="store_true", help="print the summary and per-shot outcomes as JSON")
    p_anime.add_argument("--panel-dir", default=None, help="default: data/novels/<CODE>/panels")
    p_anime.add_argument("--audio-dir", default=None, help="default: data/novels/<CODE>/audio")
    p_anime.add_argument("--out", default=None, help="default: data/novels/<CODE>/video")

    p_episode = sub.add_parser(
        "episode",
        help="one chapter as an episode: previously card from the graph, cold open, title card, acts, next-episode card "
        "(roadmap M3); needs rendered panels and voiced audio",
    )
    p_episode.add_argument("--novel", required=True)
    p_episode.add_argument("--chapter", type=float, required=True)
    p_episode.add_argument(
        "--timing", default="voice", choices=["voice", "fixed"],
        help="voice cuts where the voiced lines end; fixed cuts every few seconds whatever is said (the A/B baseline)",
    )
    p_episode.add_argument(
        "--motion", default="stills", choices=list(engine_registry.names("video", surface="anime-video")),
        help="stills: camera moves chosen from each line's delivery; ltx-local: generated clips from the anime composer",
    )
    p_episode.add_argument("--panels-version", default=None, help="default: the latest with a panel_plan.jsonl")
    p_episode.add_argument("--suffix", default=None, help="version directory suffix, e.g. v3_<suffix>")
    p_episode.add_argument("--seed", type=int, default=0)
    p_episode.add_argument("--panel-dir", default=None, help="default: data/novels/<CODE>/panels")
    p_episode.add_argument("--audio-dir", default=None, help="default: data/novels/<CODE>/audio")
    p_episode.add_argument("--out", default=None, help="default: data/novels/<CODE>/video")
    p_episode.add_argument("--json", action="store_true", help="print the summary as JSON")

    p_pages = sub.add_parser(
        "pages",
        help="lay a chapter's latest rendered panels out as manga, comic or webtoon pages with lettering, "
        "and export PNG, PDF and CBZ (CPU only; no model)",
    )
    p_pages.add_argument("--novel", default=None, required=False)
    p_pages.add_argument("--chapters", help="range, e.g. 1-3; default: every chapter that has rendered panels")
    p_pages.add_argument(
        "--format", default=None, choices=["manga", "comic", "webtoon"],
        help="default follows --look: webtoon for colour, right-to-left manga for bw",
    )
    p_pages.add_argument(
        "--look", default="colour", choices=["colour", "bw"],
        help="bw turns the rendered panels into black-and-white manga (greyscale, dot screentone, solid blacks); lettering stays "
        "black on white. For panels rendered in colour; a `render --look bw` render looks better. Default colour",
    )
    p_pages.add_argument("--export", default="png", help="comma-separated: png,pdf,cbz (default: png)")
    p_pages.add_argument("--suffix", default=None, help="version suffix, e.g. v1_<suffix>; default: the format")
    p_pages.add_argument("--panel-dir", default=None, help="default: data/novels/<CODE>/panels")
    p_pages.add_argument("--out", default=None, help="default: data/novels/<CODE>/pages")
    p_pages.add_argument("--condense-lettering", action="store_true", help="Q1 deterministic caption/balloon condensation (default off)")
    p_pages.add_argument(
        "--storyboard", default=None,
        help="render this Storyboard JSON as a grammar webtoon (panel shapes, layer gutters, lettering kinds; "
        "docs/results/WEBTOON_GRAMMAR.md) instead of the latest panel version; needs --images",
    )
    p_pages.add_argument("--images", default=None, help="with --storyboard: folder of <panel_id>.png pictures (missing ones get a placeholder)")
    p_pages.add_argument("--style", default=None, help="with --storyboard: StyleTable JSON for this work (default: built-in table)")
    p_pages.add_argument(
        "--draw", default=None, choices=["zimage", "stub"],
        help="with --storyboard: draw the pictures first with the drama compiler (render/drama.py B2) on Z-Image Turbo, or `stub` for "
        "solid-colour test pictures; needs no --images. Never NoobAI")
    p_pages.add_argument("--looks", default=None, help="with --draw: JSON {look_id or entity_id: CharacterBrief fields} for the cast")
    p_pages.add_argument("--no-drama-fx", action="store_true", help="with --storyboard: leave out the speed lines, bursts, grades and screentone")
    p_pages.add_argument(
        "--sentinels",
        default=None,
        help="with --storyboard --draw: sentinel YAML path (or 'auto') to render ONLY matched sentinel panels",
    )

    p_comic = sub.add_parser(
        "comic",
        help="comic, manga or webtoon pages into the story graph and a voiced motion-comic video (roadmap M2)",
    )
    c_sub = p_comic.add_subparsers(dest="comic_command", required=True)
    c_fetch = c_sub.add_parser(
        "fetch",
        help="get a chapter's page images from a link, a browser-saved page (.html) or a folder of images into "
        "data/raw/comics/<id>/ (you are responsible for having the right to use what you download)",
    )
    c_fetch.add_argument(
        "url", metavar="source",
        help="the chapter page's address (http or https), a saved page (.html, with its _files folder) or a folder of "
        "images; a saved page or folder is read from disk with no network",
    )
    c_fetch.add_argument("--id", default=None, help="folder name under data/raw/comics/ (default: from the link)")
    c_fetch.add_argument("--out", default=None, help="folder to write the pages to (default: data/raw/comics/<id>)")
    c_fetch.add_argument("--render", action="store_true",
                         help="load the page in a headless browser first and scroll it (needs the optional playwright)")
    c_fetch.add_argument("--delay", type=float, default=0.4, help="seconds to wait before each image request")
    c_fetch.add_argument("--i-own-rights", action="store_true",
                         help="record in source.json that you confirm you have the right to use this content")
    c_ingest = c_sub.add_parser("ingest", help="pages from a folder, .cbz or .pdf, in natural order")
    c_ingest.add_argument("--novel", required=True)
    c_ingest.add_argument("--input", required=True, help="folder of images, .cbz or .pdf")
    c_ingest.add_argument("--webtoon", action="store_true", help="slice tall strips at blank gutters")
    c_understand = c_sub.add_parser("understand", help="panels, bubbles, text and speaker clusters")
    c_understand.add_argument("--novel", required=True)
    c_understand.add_argument("--ocr", default="rapidocr", choices=list(engine_registry.names("ocr")))
    c_understand.add_argument("--rtl", action="store_true", help="manga reading order (right to left)")
    c_build = c_sub.add_parser("build", help="graph, voice and a motion-comic video; ingests and understands first with --input")
    c_build.add_argument("--novel", required=True)
    c_build.add_argument("--input", default=None, help="run ingest and understand on this first")
    c_build.add_argument("--webtoon", action="store_true")
    c_build.add_argument("--rtl", action="store_true")
    c_build.add_argument("--ocr", default="rapidocr", choices=list(engine_registry.names("ocr")))
    c_build.add_argument("--title", default=None)
    c_build.add_argument("--chapter", type=float, default=1.0)
    c_build.add_argument("--credit", default=None, help="end-card credit text; use \\n for a new line")
    c_build.add_argument("--engine", default="stub", help="voice engine (stub writes silent audio)")
    c_build.add_argument("--bank", default="data/voice")
    c_build.add_argument("--bank-kind", default=None)
    c_build.add_argument("--inpaint", default="auto", choices=["auto", *engine_registry.names("inpaint"), "none"], help="clean plate: auto = LaMa when its weights and a GPU are there, else OpenCV")
    c_build.add_argument("--depth", action="store_true",
                         help="depth parallax with Depth Anything V2 Small (GPU; run under the GPU lock)")
    c_build.add_argument("--suffix", default="motion-comic", help="version suffix, e.g. v1_<suffix>")
    c_build.add_argument("--note", default="", help="the one-line verdict recorded in VERSIONS.md")
    c_build.add_argument("--trust-speakers", action="store_true",
                         help="write speaker clusters at PROXIMAL confidence so characters get their own voice")
    c_build.add_argument("--fps", type=int, default=24)
    c_build.add_argument("--video-root", default=None, help="default: data/novels/<CODE>/video")

    p_appearance = sub.add_parser(
        "appearance",
        help="extract physical appearance per character into PERSONA attributes "
        "(prerequisite for reference sheets and panel generation)",
    )
    p_appearance.add_argument("--novel", required=True)
    p_appearance.add_argument("--chapters", help="range, e.g. 1-5; default: all")
    p_appearance.add_argument(
        "--max-chapters", type=int, default=25,
        help="how many chapters of evidence to sample per entity (default: 25)",
    )

    p_reader = sub.add_parser(
        "reader",
        help="chapter reader pass: a model shown the cast names the speaker of every quoted line "
        "(decisions D11); run after speakers, before personas",
    )
    p_reader.add_argument("--novel", required=True)
    p_reader.add_argument("--chapters", help="range, e.g. 1-5; default: all")
    p_reader.add_argument(
        "--passes", default=None,
        help="comma-separated subset of speakers,facts,delivery (default: all three); delivery alone labels line "
        "emotions on a book already read without re-running speaker attribution",
    )

    p_storyboard = sub.add_parser(
        "storyboard",
        help="storyboard director: the panel list a manhwa adapter would draw for a chapter (cold open, cuts, inserts, "
        "referenced insets, crowd faces, SFX), cached by input hash; one local model call per scene window",
    )
    p_storyboard.add_argument("--novel", required=True)
    p_storyboard.add_argument("--chapters", help="range, e.g. 1-3; default: all")
    p_storyboard.add_argument("--model", default=None, help="ollama model for this run (default: the task profile / ECHOTALES_STORYBOARD_MODEL)")
    p_storyboard.add_argument("--force", action="store_true", help="ignore the cache and re-plan")
    p_storyboard.add_argument("--hand-presence", default=None, help="JSON hand list of who is present per block range, to score presence against")
    p_storyboard.add_argument("--gold", default=None, help="gold scene JSON (data/gold/segment/*.json): print the named gold checks after the run; "
                              "machine-readable parts come from the sibling <stem>.checks.json")
    p_storyboard.add_argument("--check-only", default=None, metavar="STORYBOARD_JSON",
                              help="with --gold: score an existing storyboard file against the gold, no model, no run")
    p_storyboard.add_argument("--data-root", default=None, help="where storyboards are written (default: data/)")

    p_know = sub.add_parser("knowledge", help="per-novel knowledge base: character dossiers, world glossary, chapter briefs")
    k_sub = p_know.add_subparsers(dest="knowledge_command", required=True)
    k_build = k_sub.add_parser("build", help="build (resumable; chapters already done for this model are skipped)")
    k_build.add_argument("--novel", required=True)
    k_build.add_argument("--chapters", help="range for the dossier map, e.g. 1-5 or 1,4,7-9; default: all")
    k_build.add_argument("--only-entities", nargs="+", help="entity ids or label fragments; limits the dossier map to them")
    k_build.add_argument("--stages", default="dossier,glossary,brief", help="comma-separated subset of dossier,glossary,brief,link (link is opt-in: exact-name links for unbound mentions)")
    k_build.add_argument("--brief-chapters", help="range for briefs (default: --chapters)")
    k_build.add_argument("--contrast-db", nargs="*", default=[], help="other novels' databases: a term rare there is world-specific")
    k_locs = k_sub.add_parser("locations", help="extract all major & minor locations across chapters (resumable)")
    k_locs.add_argument("--novel", required=True)
    k_locs.add_argument("--chapters", help="range, e.g. 1-199; default: all")
    k_locs.add_argument("--force", action="store_true")

    p_assets = sub.add_parser("assets", help="generate master character & location design assets")
    a_sub = p_assets.add_subparsers(dest="assets_command", required=True)
    a_locs = a_sub.add_parser("locations", help="generate master location plates for all extracted LOCATION entities")
    a_locs.add_argument("--novel", required=True)
    a_locs.add_argument("--engine", default="z-image-turbo", help="z-image-turbo or stub")
    a_locs.add_argument("--out", default=None, help="default: data/novels/<CODE>/locations")

    p_vol = sub.add_parser("volume", help="incremental multi-volume ingestion and processing")
    v_sub = p_vol.add_subparsers(dest="volume_command", required=True)
    v_list = v_sub.add_parser("list", help="show ingested chapters, characters, locations, and design counts")
    v_list.add_argument("--novel", required=True)
    v_add = v_sub.add_parser("add", help="append a new chapter range / volume without wiping earlier volumes")
    v_add.add_argument("--novel", required=True)
    v_add.add_argument("--chapters", required=True, help="chapter range to append, e.g. 200-405")
    v_add.add_argument("--source", default=None, help="optional path to EPUB file (defaults to sources.toml)")
    v_add.add_argument("--adapter", default=None, help="optional adapter name (defaults to sources.toml)")
    v_add.add_argument("--no-knowledge", action="store_true", help="skip dossier & location extraction on new chapters")

    p_persona = sub.add_parser("persona", help="persona-level operations")
    pe_sub = p_persona.add_subparsers(dest="persona_command", required=True)
    pe_gender = pe_sub.add_parser(
        "gender",
        help="decide the gender of characters the pronoun rule left unknown (title cue, else a name-anchored model "
        "reading with a verbatim evidence quote); voice casting needs it",
    )
    pe_gender.add_argument("--novel", required=True)
    pe_gender.add_argument("--min-mentions", type=int, default=3, help="skip characters named fewer times (unless they speak)")
    pe_ref = pe_sub.add_parser(
        "reference", help="generate one cached reference sheet per prominent character"
    )
    pe_ref.add_argument("--novel", required=True)
    pe_ref.add_argument("--out", default=None, help="default: data/novels/<CODE>/references")
    pe_ref.add_argument(
        "--top", type=int, default=None,
        help="limit to the N most-mentioned eligible characters",
    )
    pe_ref.add_argument(
        "--engine", default=None, choices=list(_IMAGE_ENGINES),
        help="default: the configured engine (NoobAI locally); stub writes flat placeholders and is for tests only",
    )
    pe_ref.add_argument("--principals-only", action="store_true")
    pe_ref.add_argument("--seed", type=int, default=20260812)
    pe_ref.add_argument(
        "--reference-transition-mode", default="txt2img", choices=["txt2img", "img2img"],
        help="experimental, opt-in only (default: txt2img, unchanged behaviour). "
        "img2img generates a split character's second-and-later body as an "
        "img2img transform of the previous body's own reference image, "
        "instead of an independent txt2img draw -- see "
        "persona/reference_gen.py::generate_references docstring",
    )

    pe_wiki = pe_sub.add_parser(
        "wiki-canon",
        help="import character appearance from the novel's fandom wiki",
    )
    pe_wiki.add_argument("--novel", required=True)
    pe_wiki.add_argument(
        "--top", type=int, default=40,
        help="limit to the N most-mentioned characters (default: 40)",
    )
    pe_wiki.add_argument(
        "--data-root", default="data",
        help="where the cached wiki canon is written",
    )
    pe_wiki.add_argument(
        "--dry-run", action="store_true",
        help="print what would be imported without writing the cache",
    )

    # refimg: opt-in reference-image candidate search/review. Backend-only --
    # see persona/refimg.py module docstring. Nothing here auto-conditions
    # generation; "select"/"register" only update the candidate table and
    # its selection log.
    pe_search = pe_sub.add_parser(
        "refimg-search",
        help="search for reference-image candidates for prominent characters "
        "(does not select or apply anything -- review queue only)",
    )
    pe_search.add_argument("--novel", required=True)
    pe_search.add_argument("--title", help="novel title used in the search query; "
        "defaults to the novel row's stored title")
    pe_search.add_argument("--character", action="append", dest="characters",
        help="self id to search (repeatable); default: every PRINCIPAL/RECURRING character")
    pe_search.add_argument("--max-results", type=int, default=5)

    pe_list = pe_sub.add_parser(
        "refimg-list", help="list stored reference-image candidates for a character"
    )
    pe_list.add_argument("--novel", required=True)
    pe_list.add_argument("--character", required=True, help="self id")

    pe_select = pe_sub.add_parser(
        "refimg-select",
        help="mark one already-found candidate as selected (user override, "
        "logged; does not touch generation)",
    )
    pe_select.add_argument("--novel", required=True)
    pe_select.add_argument("--character", required=True, help="self id")
    pe_select.add_argument("--candidate", required=True, help="candidate id from refimg-list")
    pe_select.add_argument("--actor", default="user")
    pe_select.add_argument("--note", default="")

    pe_register = pe_sub.add_parser(
        "refimg-register",
        help="register a user-supplied local image as the reference for a "
        "character (selected immediately; does not touch generation)",
    )
    pe_register.add_argument("--novel", required=True)
    pe_register.add_argument("--character", required=True, help="self id")
    pe_register.add_argument("--path", required=True, help="local image path")
    pe_register.add_argument("--actor", default="user")
    pe_register.add_argument("--note", default="")

    pe_cast = pe_sub.add_parser(
        "refimg-register-cast", help="publish an owner-approved, disclosure-scoped cast portrait for face anchoring",
    )
    pe_cast.add_argument("--novel", required=True)
    pe_cast.add_argument("--record", required=True, help="VisualAssetRecord JSON with exact identity, scope, facts and image SHA-256")
    pe_cast.add_argument("--selection", required=True, help="record of the reviewed cast pick")
    pe_cast.add_argument("--approval-ref", required=True, help="owner decision approving these portrait pixels")

    pe_sheets = pe_sub.add_parser(
        "refimg-sheets",
        help="list reference sheets for a character or the entire novel with approval status",
    )
    pe_sheets.add_argument("--novel", required=True)
    pe_sheets.add_argument("--character", help="optional self id")
    pe_sheets.add_argument("--persona", help="optional persona id")

    pe_approve = pe_sub.add_parser(
        "refimg-approve",
        help="approve a reference sheet candidate to condition generation",
    )
    pe_approve.add_argument("--novel", required=True)
    pe_approve.add_argument("--character", required=True, help="self id")
    pe_approve.add_argument("--candidate", required=True, help="candidate id from refimg-sheets")
    pe_approve.add_argument("--actor", default="user")
    pe_approve.add_argument("--note", default="")

    pe_reject = pe_sub.add_parser(
        "refimg-reject",
        help="reject (revoke approval of) a reference sheet candidate",
    )
    pe_reject.add_argument("--novel", required=True)
    pe_reject.add_argument("--character", required=True, help="self id")
    pe_reject.add_argument("--candidate", required=True, help="candidate id from refimg-sheets")
    pe_reject.add_argument("--actor", default="user")
    pe_reject.add_argument("--note", default="")

    p_rel = sub.add_parser(
        "relevance", help="score rendered panels against the blocks they play under"
    )
    p_rel.add_argument("--novel", required=True)
    p_rel.add_argument("--manifest", default=None, help="default: data/novels/<CODE>/panels/manifest.jsonl")
    p_rel.add_argument("--worst", type=int, default=10)

    p_graph = sub.add_parser(
        "graph", help="render the knowledge graph as one self-contained HTML page"
    )
    p_graph.add_argument("--novel", required=True)
    p_graph.add_argument("--out", default="data/exports/webview/graph.html")
    p_graph.add_argument("--top", type=int, default=60)

    p_pack = sub.add_parser(
        "pack", help="adaptation packs (.etpack): share cast, descriptions, voices, direction and corrections, never the book"
    )
    pk_sub = p_pack.add_subparsers(dest="pack_command", required=True)
    pk_export = pk_sub.add_parser("export", help="write a pack; refused if any text shares 8 words with the book")
    pk_export.add_argument("--novel", required=True)
    pk_export.add_argument("--out", default=None, help="default: data/novels/<CODE>/packs/<novel>.etpack")
    pk_export.add_argument("--corrections", default=None, help="default: data/corrections/<db name>.jsonl")
    pk_import = pk_sub.add_parser("import", help="apply a pack to a database holding the same book; reports what did not match")
    pk_import.add_argument("--novel", required=True)
    pk_import.add_argument("pack", help="path to the .etpack file")
    pk_import.add_argument("--corrections", default=None, help="default: data/corrections/<db name>.jsonl")

    p_est = sub.add_parser(
        "estimate",
        help="time and cost of a run before starting it, from this database's measured stage timings "
        "(stages never run here use labelled default estimates)",
    )
    p_est.add_argument("--novel", required=True)
    p_est.add_argument("--chapters", help="range, e.g. 1-10; default: every chapter")
    p_est.add_argument("--stages", help="comma-separated stage names; default: every build and render stage")
    p_est.add_argument("--gpu-hourly-usd", type=float, default=0.0, help="rented-GPU rate; default 0 (a local run)")
    p_est.add_argument("--json", action="store_true")

    p_export = sub.add_parser("export", help="emit the annotation dataset, or `export companion` (a spoiler-safe site)")
    p_export.add_argument(
        "what", nargs="?", choices=["companion"], default=None,
        help="companion: a static, offline site of characters, relationships, timeline and glossary through chapter N",
    )
    p_export.add_argument("--novel", required=True)
    p_export.add_argument("--through", type=float, default=None, help="companion: the last chapter the reader has finished")
    p_export.add_argument("--out", default=None, help="default: data/gold, or data/exports/companion/<novel>/through-N")
    p_export.add_argument("--samples", type=int, default=3)

    p_webview = sub.add_parser(
        "webview", help="build the browsable coref/attribution viewer across novels"
    )
    p_webview.add_argument(
        "--source",
        action="append",
        required=True,
        metavar="DB_PATH:NOVEL_ID[:LABEL]",
        help="one novel's data; repeat for each novel shown in the viewer",
    )
    p_webview.add_argument("--out", default="data/exports/webview")
    p_webview.add_argument(
        "--format",
        choices=["static", "react"],
        default="static",
        help="static: standalone HTML, open with file:// directly. "
        "react: JSON only, for webview/public/data (needs `npm start` or a served build)",
    )

    p_webserver = sub.add_parser(
        "webview-server",
        help="backend for the interactive (React) viewer -- corrections, live payload",
    )
    p_webserver.add_argument(
        "--source",
        action="append",
        # Optional: a fresh install has no books yet, and projects created or uploaded in the app are discovered
        # from `data/projects/`. It used to be required, so the app could not be started until a book had been
        # built from the command line.
        required=False,
        metavar="DB_PATH:NOVEL_ID[:LABEL]",
        help="one novel's data; repeat for each novel the backend serves",
    )
    p_webserver.add_argument("--host", default="127.0.0.1")
    p_webserver.add_argument("--port", type=int, default=8787)
    p_webserver.add_argument(
        "--static-dir",
        default=None,
        help="also serve a built frontend (webview/build) from this server, with SPA fallback",
    )
    p_webserver.add_argument(
        "--corrections-dir",
        default="data/corrections",
        help="where correction logs are written; point at a scratch dir for QA runs",
    )

    p_sentinel = sub.add_parser(
        "sentinel-eval",
        help="image-level sentinel evaluation + A/B side-by-side contact sheet (Stage A3)",
    )
    p_sentinel.add_argument("--spec", required=True, help="path to sentinel gold YAML (data/gold/sentinels/*.yaml)")
    p_sentinel.add_argument("--run-dir", required=True, help="rendered panel run directory")
    p_sentinel.add_argument("--storyboard", default=None, help="explicit storyboard JSON path for the evaluated run")
    p_sentinel.add_argument("--v66-dir", default=None, help="v66 baseline panel directory for A/B comparison")
    p_sentinel.add_argument("--v66-storyboard", default=None, help="explicit v66 storyboard JSON path")
    p_sentinel.add_argument("--out", required=True, help="output dir for sentinel_report.json and sentinel_sheet.png")
    p_sentinel.add_argument("--run-label", default="v68_baseline")
    p_sentinel.add_argument("--novel", default=None)
    p_sentinel.add_argument("--no-vlm", action="store_true", help="skip Ollama VLM coarse checks and mark VLM fields unverified")
    p_sentinel.add_argument("--json", action="store_true", help="print full JSON report")

    return parser


#: `(command, attribute) -> asset kind` for outputs that belong to one novel.
_PER_NOVEL_OUTPUTS = {
    ("voice", "out"): "audio",
    ("audio-qa", "audio_dir"): "audio",
    ("render", "panel_dir"): "panels",
    ("render", "motion_dir"): "motion",
    ("render", "voice_dir"): "audio",
    ("render", "out"): "video",
    ("persona", "out"): "references",
    ("anime", "panel_dir"): "panels",
    ("anime", "audio_dir"): "audio",
    ("anime", "out"): "video",
    ("episode", "panel_dir"): "panels",
    ("episode", "audio_dir"): "audio",
    ("episode", "out"): "video",
    ("pages", "panel_dir"): "panels",
    ("pages", "out"): "pages",
}


def _fill_path_defaults(args: argparse.Namespace) -> None:
    """Resolve path defaults from the novel, via `pipeline/paths.py`.

    Defaults used to be literals, several hard-coded to `data/RI/...`, so
    `echotales voice --novel lord-of-the-mysteries` wrote into Reverend
    Insanity's audio folder unless `--out` was given (docs/EVOLUTION.md 4.94).
    """
    from echotales.pipeline import paths

    novel = getattr(args, "novel", None)
    if args.db is None:
        args.db = str(paths.db_path(novel))
    for (command, attr), kind in _PER_NOVEL_OUTPUTS.items():
        if args.command == command and getattr(args, attr, "") is None and novel:
            setattr(args, attr, str(paths.asset_dir(novel, kind)))
    if args.command == "relevance" and args.manifest is None:
        args.manifest = str(paths.asset_dir(novel, "panels") / "manifest.jsonl")


def main(argv: Sequence[str] | None = None) -> int:
    # Lower scheduling priority so a long pipeline run (mention detection,
    # CPU-offloaded SDXL passes -- render/panels.py's SDXLEngine deliberately
    # shuttles most of the model to CPU because the 8GB card OOMs otherwise)
    # yields to whatever else is running on the same machine, rather than
    # competing with it. os.nice() only ever raises niceness here (lowers
    # priority), which needs no privileges and never fails for a positive
    # delta. GPU work itself is unaffected -- this only affects CPU
    # scheduling, and Ollama/diffusers already put what they can on the GPU.
    with contextlib.suppress(OSError):
        os.nice(10)

    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "bible" and (args.style_text is not None or args.style_file is not None) and not args.approved_by:
        parser.error("--set and --file require --approved-by")
    _fill_path_defaults(args)

    from echotales.pipeline.commands import dispatch

    return dispatch(args)


if __name__ == "__main__":
    sys.exit(main())
