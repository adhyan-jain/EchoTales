"""Part A glass box: dump every pipeline stage for RI ch1 and LotM ch1 into data/diagnostic/<novel>_ch1/.

Diagnostic only. Reads existing artifacts (sqlite opened read-only, breakdown JSON, suite reports, storyboard,
audio manifest). Never edits pipeline code, never calls a GPU model or ollama. A stage with no stored artifact
gets the exact line "NOT PRODUCED: <why>" instead of an invented one.

Run from the repo root:  python -m scripts.diagnostic.dump_stages --novel ri lotm
"""

from __future__ import annotations

import argparse
import json
import os
import re
import struct
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.diagnostic.common import (
    NOVELS,
    OUT,
    ROOT,
    connect,
    load_blocks,
    load_breakdowns,
    load_facts,
    load_json,
    load_manifest,
    load_storyboard,
    load_suite_entry,
    not_produced,
)

CLIP_LIMIT = 77  # CLIP window; Z-Image's Qwen3 encoder takes 512 (zimage_runner.MAX_TOKENS)
QWEN_LIMIT = 512

# Copied from run_autonomous_suite.main(): the entity-to-spec map the RI suite passes to compile_autonomous_prompt.
RI_SPEC_KEYS = {
    "fang_yuan__reborn_500_years_ago": "fy_body1",
    "fang_yuan__body1_adult": "fy_body1",
    "fang_yuan__past_life_adult": "fy_body1",
    "fang_yuan__body2_15yo": "fy_body2",
    "fang_yuan": "fy_body2",
    "gu_yue_bo": "clan_head",
}


def count_tokens(text: str) -> tuple[int, str]:
    """CLIP token count from the repo tokenizer when it loads offline, else a labelled word-count proxy."""
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    try:
        from echotales.pipeline.persona.prompt import count_tokens as ct
        from transformers import (
            CLIPTokenizer,  # noqa: F401  (count_tokens silently estimates without it)
        )

        return ct(text), "clip(repo count_tokens)"
    except Exception:
        words = text.replace(",", " , ").split()
        return int(len(words) * 1.3) + 2, "proxy: words*1.3+2 (repo count_tokens unavailable)"


def split_clauses(prompt: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<=[.])\s+|,\s+", prompt) if c.strip()]


def dropped_after(prompt: str, limit: int) -> tuple[str, list[str]]:
    """Clauses whose end lies beyond `limit` tokens, using the same counter as the totals."""
    kept, dropped, acc = [], [], ""
    for cl in split_clauses(prompt):
        cand = f"{acc} {cl}".strip()
        if not dropped and count_tokens(cand)[0] <= limit:
            kept.append(cl)
            acc = cand
        else:
            dropped.append(cl)
    return acc, dropped


def png_size(p: Path) -> tuple[int, int] | None:
    try:
        with p.open("rb") as f:
            h = f.read(24)
        return struct.unpack(">II", h[16:24])  # type: ignore[return-value]
    except Exception:
        return None


# ---------------------------------------------------------------- 00 / 01
def f00(key: str) -> str:
    blocks = load_blocks(key)
    if not blocks:
        return not_produced("chapter 1 has no blocks in the database")
    out = [f"# 00 source: {key} ch1 ({len(blocks)} blocks)\n", "Copyrighted text, gitignored. Block index | type | text.\n"]
    out += [f"[{b['index']}] ({b.get('block_type')}) {b['text']}" for b in blocks]
    return "\n".join(out) + "\n"


def f01(key: str) -> str:
    c = connect(NOVELS[key]["db"])
    try:
        ents = c.execute(
            "select id,canonical_label,kind,first_chapter,prominence from self_entity where first_chapter<=1 order by id"
        ).fetchall()
        spans = c.execute("select span_type,count(*) from span where chapter=1 group by 1").fetchall()
        sp = c.execute(
            "select block_index,span_type,speaker_self_id,attribution_method,substr(text,1,40) from span "
            "where chapter=1 and span_type='DIALOGUE' order by block_index,start"
        ).fetchall()
        attrs = c.execute(
            "select target_kind,target_id,key,substr(value,1,90),learned_chapter,truth_status from attribute "
            "where learned_chapter<=1 order by target_id,key"
        ).fetchall()
        personas = c.execute("select id,body_label,first_chapter from persona where first_chapter<=1").fetchall()
        labels = dict(c.execute("select id,canonical_label from self_entity").fetchall())
        aliases = c.execute(
            "select alias,alias_type,target_id,learned_chapter from alias_binding where learned_chapter<=1 order by target_id"
        ).fetchall()
    finally:
        c.close()
    o = [f"# 01 KB entities: {key} ch1 (db {NOVELS[key]['db'].name}, read-only)\n"]
    o.append(f"Entities first seen in ch1: {len(ents)}. Personas: {len(personas)}. Attributes learned <= ch1: {len(attrs)}. Aliases <= ch1: {len(aliases)}.\n")
    o.append("## Span types in ch1\n" + "\n".join(f"- {t}: {n}" for t, n in spans))
    o.append("\n## Entities\n| id | label | kind | first_ch | prominence |\n|---|---|---|---|---|")
    o += [f"| {i} | {lab} | {k} | {fc} | {p} |" for i, lab, k, fc, p in ents]
    o.append("\n## Personas (bodies)\n" + "\n".join(f"- {i} | {b} | ch{fc}" for i, b, fc in personas))
    o.append("\n## Attributes learned by ch1\n| target | key | value | truth |\n|---|---|---|---|")
    o += [f"| {labels.get(t, t)} | {k} | {v} | {ts} |" for _, t, k, v, _, ts in attrs]
    o.append("\n## Aliases learned by ch1\n" + "\n".join(f"- {a} ({ty}) -> {labels.get(t, t)}" for a, ty, t, _ in aliases))
    o.append("\n## Dialogue spans and who the KB says spoke\n| block | speaker | method | text (40 chars) |\n|---|---|---|---|")
    o += [f"| {b} | {labels.get(s, s) if s else 'NONE'} | {m} | {t} |" for b, _, s, m, t in sp]
    return "\n".join(o) + "\n"


# ---------------------------------------------------------------- 02
def f02(key: str) -> str:
    bds = load_breakdowns(key)
    if not bds:
        return not_produced("no breakdown JSON found")
    o = [f"# 02 scene breakdowns: {key} ch1\n", f"Origin: {NOVELS[key]['breakdown_origin']}\n"]
    for bd in bds:
        o.append(f"## {bd.get('scene_id')} blocks {bd.get('block_from')}..{bd.get('block_to')} layer={bd.get('narrative_layer')} model={bd.get('model_id')}")
        o.append(f"- time: {json.dumps(bd.get('time', {}).get('story_time'))} / {bd.get('time', {}).get('time_of_day')}")
        loc = bd.get("location", {})
        o.append(f"- location: {loc.get('name')} | {loc.get('lighting_weather')} | details {loc.get('visual_details')}")
        o.append("- beats:")
        o += [f"  - [{b.get('block_from')}..{b.get('block_to')}] {b.get('summary')}" for b in bd.get("beats", [])]
        o.append("- named participants:")
        for n in bd.get("participants", {}).get("named", []):
            o.append(f"  - {n.get('label')} epoch={n.get('epoch')} referenced_only={n.get('referenced_only')} cues={n.get('appearance_cues')}")
        o.append(f"- groups: {[g.get('label') for g in bd.get('participants', {}).get('groups', [])]}")
        o.append(f"- utterances: {len(bd.get('utterances', []))}")
        o.append("- object_states: " + "; ".join(f"{x.get('name')} ({x.get('state_description')})" for x in bd.get("object_states", [])))
        o.append("- figurative_spans: " + "; ".join(f"'{x.get('span_text')}' ({x.get('device')})" for x in bd.get("figurative_spans", [])))
        o.append("- must_not_show: " + "; ".join(f"{x.get('item')} (blocks {x.get('applies_to_blocks')})" for x in bd.get("must_not_show", [])))
        o.append(f"- review_flags: {bd.get('review_flags')}\n")
    return "\n".join(o)


# ---------------------------------------------------------------- 03
def f03(key: str) -> str:
    e = load_suite_entry(key)
    facts = load_facts(key)
    if not e:
        return not_produced(f"no suite report entry {NOVELS[key]['suite_name']} in {NOVELS[key]['suite']}")
    o = [f"# 03 world bible and world facts: {key} ch1\n", f"Source suite: {NOVELS[key]['suite'].relative_to(ROOT)}\n",
         "## World bible (extract_world_bible_from_data output, persisted in the suite report)\n```json",
         json.dumps(e.get("world_bible_full", {}), indent=1), "```\n",
         f"## world_facts.json: {len(facts)} raw facts (before clean_facts)\n| # | block | subject | kind | value | quote |\n|---|---|---|---|---|---|"]
    o += [f"| {i} | {f['block']} | {f['subject']} | {f['kind']} | {f['value']} | {f['quote'][:40]} |" for i, f in enumerate(facts)]
    return "\n".join(o) + "\n"


# ---------------------------------------------------------------- 04
def f04(key: str) -> str:
    sb = load_storyboard(key)
    if not sb:
        return not_produced("no data/novels/*/storyboard/ch1.json")
    o = [f"# 04 storyboard: {key} ch1 (model {sb.get('model_id')}, {len(sb['segments'])} segments, {len(sb['panels'])} panels)\n",
         f"Source: {NOVELS[key]['novel_dir'].relative_to(ROOT)}/storyboard/ch1.json\n", "## Segments"]
    for s in sb["segments"]:
        o.append(f"- {s['segment_id']} blocks {s['block_from']}..{s['block_to']} layer={s['layer']} place={s['place']} "
                 f"present={[c['name'] for c in s['present_cast']]} referenced={[c['name'] for c in s['referenced_cast']]}")
    o.append("\n## Panels\n| panel | seg | shot | blocks | cast | emotion | visual | letters |\n|---|---|---|---|---|---|---|---|")
    for p in sb["panels"]:
        letters = "; ".join(f"{x['kind']}:{x['text'][:40]}" for x in p.get("letters", []))
        o.append(f"| {p['panel_id'].split(':')[-1]} | {p['segment_id'].split(':')[-1]} | {p.get('shot')} | {p.get('source_blocks')} | "
                 f"{[c['name'] for c in p.get('cast', [])]} | {p.get('emotion')} | {p.get('visual')} | {letters} |")
    return "\n".join(o) + "\n"


# ---------------------------------------------------------------- 05
def reconstruct_ri_prompts() -> tuple[list[dict[str, Any]], str]:
    """Rebuild positive prompts offline with the repo's own compile path from stored (frozen) plans.

    Why reconstruction: no suite run persisted the compiled string (reports keep only caption_summary). The RI local
    director's plans were not saved either, so the only stored RI plans are exp_directors/sonnet (rendered through the
    current code as frozen_sonnet). ECHOTALES_PLAN_FROM makes plan_autonomous_panels read them, so no ollama call happens.
    """
    import dataclasses


    cfg = NOVELS["ri"]
    os.environ["ECHOTALES_PLAN_FROM"] = str(cfg["plans"])
    from scripts.ceiling import auto_panel_engine as eng
    from scripts.ceiling import run_autonomous_suite as suite
    from scripts.ceiling.prop_ledger import build_prop_ledger, first_perception_block
    from scripts.ceiling.world_director import WorldBible
    from scripts.ceiling.world_state import Fact, clean_facts, is_aside

    entry = load_json(cfg["plans_suite"] / "autonomous_suite_report.json")[0]
    wb = WorldBible(**entry["world_bible_full"])
    facts = [Fact(**f) for f in load_json(cfg["plans_suite"] / "ri_ch01_full/world_facts.json")]
    bds = load_breakdowns("ri")
    raw_lines = suite._load_chapter_prose(cfg["db"], cfg["novel_id"], 1).split("\n")
    prose = "\n".join(b for b in raw_lines if not is_aside(b))
    labels = Counter(n.get("label", "") for b in bds for n in b.get("participants", {}).get("named", []) if not n.get("referenced_only"))
    facts = clean_facts(facts, [sp.get("span_text", "") for b in bds for sp in b.get("figurative_spans", [])],
                        labels.most_common(1)[0][0] if labels else "")
    prop_names = [str(o.get("name", "")) for bd in bds for o in bd.get("object_states", [])]
    prop_names += [c.strip() for c in wb.world_prop_replacements.split(",")]
    ledger = build_prop_ledger([n for n in prop_names if n], raw_lines,
                               skip=frozenset(i for i, ln in enumerate(raw_lines) if is_aside(ln)))
    perception = first_perception_block(raw_lines)
    prop_note = "\n".join(f"- {e.name}: first noticed at block {e.first_block}; the text only has anyone {e.max_interaction.replace('_', ' ')} it"
                          for e in ledger.values())
    rows: list[dict[str, Any]] = []
    shown: list[str] = []
    seen: Counter[Any] = Counter()
    for bd in bds:
        sc = str(bd["scene_id"])
        traits = eng.merge_fact_cues(
            eng.mark_multi_epoch(eng.extract_canon_cast_traits(cfg["db"], cfg["novel_id"], None, bd), bds),
            facts, window=eng.scene_window(bd),
        )
        panels = eng.plan_autonomous_panels(bd, wb, traits, suite._window_prose(raw_lines, bd) or prose, max_panels=3, facts=facts,
                                          already_shown="\n".join(shown[-12:]), prop_note=prop_note)
        panels = eng.apply_prop_ledger(panels, bd, ledger, perception)
        seen.update(eng.composition_key(p, list(ledger)) for p in panels)
        shown.extend(f"- {p.caption_summary}" for p in panels if p.caption_summary)
        forb = tuple(str(m.get("item", "")).strip() for m in bd.get("must_not_show", []) if str(m.get("item", "")).strip())
        for idx, p in enumerate(panels, 1):
            prompt = eng.compile_autonomous_prompt(p, wb, traits, forbidden_items=forb, spec_key_map=RI_SPEC_KEYS)
            rows.append({"scene": sc, "idx": idx, "beat_index": p.beat_index, "panel_id": p.panel_id, "prompt": prompt, "spec": dataclasses.asdict(p), "must_not_show": list(forb),
                         "cues": traits.get(p.subject_ref, {}).get("cues", [])})
    return rows, str(cfg["plans"].relative_to(ROOT))


def f05(key: str) -> tuple[str, list[dict[str, Any]]]:
    if key != "ri":
        return not_produced(
            "no planner output for LotM ch1 is stored (auto_suite_m11-m13 reports keep only caption_summary; ECHOTALES_PLAN_DUMP "
            "was never set and there is no exp_directors plan for LotM). Regenerating needs the local director (ollama), which this "
            "run may not use."), []
    try:
        rows, plans = reconstruct_ri_prompts()
    except Exception as exc:
        return not_produced(f"offline reconstruction failed: {type(exc).__name__}: {exc}"), []
    _, method = count_tokens("probe")
    o = ["# 05 compiled prompts: ri ch1\n",
         "STATUS: RECONSTRUCTED, not read from the latest suite run. The m17 run (auto_suite_m17) did not persist the compiled strings and its "
         f"local-director plans were not saved. These strings come from `compile_autonomous_prompt` (repo code at HEAD) applied to the stored plans in `{plans}` "
         "(the Sonnet plans rendered as exp_directors/frozen_sonnet), world bible from that run's report, facts after `clean_facts`. "
         "They are the exact strings that code path produces for those plans, not necessarily the strings behind m17 images.\n",
         f"Token counter: {method}. The Z-Image path encodes with Qwen3 (limit {QWEN_LIMIT}), so the {CLIP_LIMIT}-token CLIP cut is shown only as a comparison "
         "against the repo's CLIP budget (persona/prompt.py::_USABLE_TOKENS = 75); the `fit_to_budget` function is not called on this path, "
         "so nothing is dropped by it: the 'beyond 75' column marks what WOULD fall off a CLIP-budgeted encoder.\n"]
    for r in rows:
        n, _ = count_tokens(r["prompt"])
        _, dropped = dropped_after(r["prompt"], 75)
        r["tokens"], r["words"], r["dropped_clip75"] = n, len(r["prompt"].split()), dropped
        o.append(f"## {r['panel_id']} (scene {r['scene']}, panel {r['idx']}): {n} tokens, {r['words']} words")
        o.append(f"```\n{r['prompt']}\n```")
        o.append(f"- beyond 75 CLIP tokens ({len(dropped)} clauses): " + (" || ".join(dropped) if dropped else "none"))
        o.append(f"- Qwen3 512 limit exceeded: {'YES' if n > QWEN_LIMIT else 'no'}")
        o.append(f"- must_not_show items of the scene (QA list, must not appear in the positive prompt): {r['must_not_show']}\n")
    return "\n".join(o), rows


# ---------------------------------------------------------------- 06
def f06(key: str, rows: list[dict[str, Any]]) -> str:
    e = load_suite_entry(key)
    if not e:
        return json.dumps({"NOT PRODUCED": "no suite report entry"})
    suite_dir = NOVELS[key]["suite"] / NOVELS[key]["suite_name"]
    log = NOVELS[key]["suite"] / ("ri.log" if key == "ri" else "lotm.log")
    panels = []
    for p in e["panels"]:
        pp = ROOT / p["path"]
        sc = pp.parents[1].name
        raw = pp.parents[1] / "raw" / pp.name
        panels.append({"panel_id": p["panel_id"], "scene_dir": sc, "detailed": p["path"],
                       "raw_size": png_size(raw), "detailed_size": png_size(pp), "faces": p.get("faces"),
                       "qa": p.get("qa"), "vlm_qa": p.get("vlm_qa"),
                       "controlnet_geometry_lock": (pp.parents[1] / "control").exists()})
    # Seeds follow auto_panel_engine.run_autonomous_scene_render: t2i 9100+idx*17, controlnet 9500+idx*19, detailer 9900+idx*23 (idx per scene).
    return json.dumps({
        "source": "derived from the suite report, panel PNG headers and constants read from scripts/ceiling (no per-job args file was persisted)",
        "suite_dir": str(suite_dir.relative_to(ROOT)),
        "renderer": {"transformer": "gguf/z-image-turbo-Q4_K_M.gguf", "text_encoder": "te/Qwen3-4B-Q4_K_M.gguf", "steps": 9, "guidance": 0.0,
                     "max_prompt_tokens": 512, "detailer_strength": 0.45, "detailer_anchor_blend": 0.48, "controlnet_scale": 0.38,
                     "seed_rule": {"t2i": "9100 + idx*17", "controlnet": "9500 + idx*19", "detailer": "9900 + idx*23", "anchor_portrait": "8100 + a_idx*13"},
                     "lora": "wired (mc_lora_path), None by default"},
        "log_present": log.exists(),
        "panels": panels,
        "note": "per-job prompt/seed lists are not stored; compiled prompts for RI are in 05_compiled_prompts.md (reconstructed)" if rows else
                "NOT PRODUCED: per-job prompt strings (see 05)",
    }, indent=1, default=str)


# ---------------------------------------------------------------- 07
def f07(key: str) -> str:
    rows = load_manifest(key)
    if not rows:
        return not_produced("no audio manifest rows for chapter 1")
    cast = NOVELS[key]["novel_dir"] / "audio/casting.txt"
    o = [f"# 07 audio script: {key} ch1 ({len(rows)} lines from {NOVELS[key]['novel_dir'].relative_to(ROOT)}/audio/manifest.jsonl)\n",
         "Voice stage output, read-only. text is shown as stored (quotes are source text, kept to 40 chars here).\n",
         "| block | span | type | speaker | voice | exag | cfg | rationale | text |\n|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        o.append(f"| {r.get('block_index')} | {r.get('span_id', '').split(':', 1)[-1]} | {r.get('span_type')} | {r.get('speaker_label')} | {r.get('voice')} | "
                 f"{r.get('exaggeration')} | {r.get('cfg_weight')} | {r.get('rationale')} | {str(r.get('text', ''))[:40]} |")
    voices = Counter((r.get("speaker_label"), r.get("voice")) for r in rows)
    o.append(f"\nDistinct (speaker, voice) pairs: {len(voices)}; distinct voices: {len({v for _, v in voices})}.")
    if cast.exists():
        o.append(f"\nCasting report: {cast.relative_to(ROOT)}")
    return "\n".join(o) + "\n"


# ---------------------------------------------------------------- 08 / 09
def link_media(key: str, d: Path) -> None:
    e = load_suite_entry(key)
    img = d / "08_images"
    aud = d / "09_audio"
    img.mkdir(exist_ok=True)
    aud.mkdir(exist_ok=True)
    lines = [f"# 08 images: {key} ch1\n"]
    if e:
        sd = NOVELS[key]["suite"] / NOVELS[key]["suite_name"]
        link = img / "latest_suite"
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(sd)
        lines.append(f"Symlink `latest_suite` -> {sd} (raw/, control/, detailed/ per scene; sheet and pdf at its root).\n")
        lines += [f"- {p['panel_id']}: {p['path']}" for p in e["panels"]]
    else:
        lines.append(not_produced("no suite entry"))
    (img / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    ad = NOVELS[key]["novel_dir"] / "audio/ch1"
    al = [f"# 09 audio: {key} ch1\n"]
    if ad.exists():
        link = aud / "ch1"
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(ad)
        al.append(f"Symlink `ch1` -> {ad} ({len(list(ad.glob('*.wav')))} wav files). Line index: ../07_audio_script.md")
    else:
        al.append(not_produced("no audio/ch1 directory"))
    (aud / "index.md").write_text("\n".join(al) + "\n", encoding="utf-8")


def run(key: str) -> dict[str, Any]:
    d = OUT / f"{key}_ch1"
    d.mkdir(parents=True, exist_ok=True)
    (d / "00_source.md").write_text(f00(key), encoding="utf-8")
    (d / "01_kb_entities.md").write_text(f01(key), encoding="utf-8")
    (d / "02_scene_breakdowns.md").write_text(f02(key), encoding="utf-8")
    (d / "03_world_bible.md").write_text(f03(key), encoding="utf-8")
    (d / "04_storyboard.md").write_text(f04(key), encoding="utf-8")
    md, rows = f05(key)
    (d / "05_compiled_prompts.md").write_text(md, encoding="utf-8")
    (d / "05_compiled_prompts.json").write_text(
        json.dumps([{k: v for k, v in r.items() if k != "spec"} for r in rows], indent=1, default=str) if rows
        else json.dumps({"NOT PRODUCED": "see 05_compiled_prompts.md"}), encoding="utf-8")
    (d / "06_render_args.json").write_text(f06(key, rows), encoding="utf-8")
    (d / "07_audio_script.md").write_text(f07(key), encoding="utf-8")
    link_media(key, d)
    return {"dir": str(d), "prompts": len(rows)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dump every pipeline stage for ch1 into data/diagnostic/<novel>_ch1/ (read-only, no GPU, no ollama).")
    ap.add_argument("--novel", nargs="+", choices=sorted(NOVELS), default=sorted(NOVELS))
    args = ap.parse_args(argv)
    for k in args.novel:
        print(k, run(k))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
