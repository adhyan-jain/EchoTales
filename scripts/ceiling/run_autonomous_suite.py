"""End-to-end autonomous panel suite across RI Ch 1, random RI chapters, LotM Ch 1 (body-swap), and ORV Ch 1."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from scripts.ceiling import short_scene_prompt
from scripts.ceiling.auto_panel_engine import (
    OutfitLedger,
    apply_outfits,
    apply_prop_ledger,
    composition_key,
    extract_canon_cast_traits,
    extract_world_bible_from_data,
    induced_style_lead,
    mark_multi_epoch,
    merge_fact_cues,
    over_limit,
    plan_autonomous_panels,
    run_autonomous_scene_render,
    scene_window,
    scoped_prop_note,
)
from scripts.ceiling.run_sentinels import _vlm_check
from scripts.ceiling.world_director import DONGHUA_STYLE_LEAD, LOTM_PALETTE

# Evidence-validated K1 profiles whose visual claims become the style lead when a job gives none.
INDUCED_PROFILES: dict[str, Path] = {
    "reverend-insanity": Path("data/diagnostic/K1_genre_profile_ri.json"),
    "lord-of-the-mysteries": Path("data/diagnostic/K1_genre_profile_lotm.json"),
}


def _load_chapter_prose(db_path: Path, novel_id: str, chapter_num: int) -> str:
    if not db_path.exists():
        return ""
    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT blocks_json FROM chapter WHERE novel_id=? AND number=?",
            (novel_id, chapter_num),
        ).fetchone()
        if not row:
            return ""
        blocks = json.loads(row[0])
        return "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in blocks)
    finally:
        conn.close()


def _chapter_facts(db_path: Path, novel_id: str, chapter_num: int, out_dir: Path) -> list[Any]:
    """Block-by-block world facts for the chapter, cached so reruns do not re-read the whole chapter."""
    from scripts.ceiling.world_state import Fact, _load_chapter_blocks, extract_facts

    cache = out_dir / "world_facts.json"
    if cache.exists():
        return [Fact(**f) for f in json.loads(cache.read_text(encoding="utf-8"))]
    blocks = _load_chapter_blocks(db_path, novel_id, chapter_num)
    if not blocks:
        return []
    facts = extract_facts(blocks)
    out_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps([dataclasses.asdict(f) for f in facts], indent=1), encoding="utf-8")
    return facts


def _save_sheet(entries: list[tuple[str, Path]], out_path: Path, cols: int = 3) -> Path:
    if not entries:
        return out_path
    cell_w, cell_h, cap_h, pad = 420, 520, 28, 12
    rows = (len(entries) + cols - 1) // cols
    canvas = Image.new("RGB", (pad + cols * (cell_w + pad), pad + rows * (cell_h + cap_h + pad)), (18, 20, 24))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 14)
    except Exception:
        font = ImageFont.load_default()
    for idx, (label, img_p) in enumerate(entries):
        r, c = divmod(idx, cols)
        x0 = pad + c * (cell_w + pad)
        y0 = pad + r * (cell_h + cap_h + pad)
        draw.rectangle([x0, y0, x0 + cell_w, y0 + cap_h], fill=(40, 44, 52))
        draw.text((x0 + 8, y0 + 6), label[:48], fill=(235, 240, 245), font=font)
        tile = Image.new("RGB", (cell_w, cell_h), (26, 28, 32))
        if img_p.exists():
            with Image.open(img_p) as im:
                fit = ImageOps.contain(im.convert("RGB"), (cell_w, cell_h))
            tile.paste(fit, ((cell_w - fit.width) // 2, (cell_h - fit.height) // 2))
        canvas.paste(tile, (x0, y0 + cap_h))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def _save_webtoon_pdf(
    panel_records: list[dict[str, Any]],
    out_pdf: Path,
    *,
    title: str = "",
) -> Path:
    """Compile sequential panels + clean gutter captions into a readable vertical webtoon PDF."""
    import textwrap

    pages: list[Image.Image] = []
    page_w = 880
    pad_x = 40
    art_w = page_w - 2 * pad_x
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 18)
        font_hdr = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 20)
    except Exception:
        font = ImageFont.load_default()
        font_hdr = font

    for idx, rec in enumerate(panel_records, 1):
        img_p = Path(rec["path"])
        if not img_p.exists():
            continue
        with Image.open(img_p) as im:
            rgb = im.convert("RGB")
        scale_h = max(300, int(rgb.height * (art_w / rgb.width)))
        resized = rgb.resize((art_w, scale_h), Image.Resampling.LANCZOS)
        cap = str(rec.get("caption_summary") or "").strip()
        wrapped = textwrap.wrap(cap, width=68) if cap else []
        cap_h = 28 + len(wrapped) * 26 if wrapped else 16
        hdr_h = 44 if (idx == 1 and title) else 16
        page = Image.new("RGB", (page_w, hdr_h + scale_h + cap_h + 24), (16, 18, 22))
        draw = ImageDraw.Draw(page)
        if idx == 1 and title:
            draw.text((pad_x, 12), title, fill=(235, 240, 248), font=font_hdr)
        page.paste(resized, (pad_x, hdr_h))
        if wrapped:
            ty = hdr_h + scale_h + 14
            for line in wrapped:
                draw.text((pad_x + 8, ty), line, fill=(215, 220, 230), font=font)
                ty += 26
        pages.append(page)

    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    if pages:
        pages[0].save(out_pdf, save_all=True, append_images=pages[1:], resolution=150.0)
    return out_pdf


def short_scene_style_lead(world_setting_json: Path | None) -> str:
    """Genre-neutral anchor + era/material phrase induced from the novel's world_setting JSON (T1); anchor alone without one."""
    from scripts.ceiling import style_lock
    from scripts.ceiling.world_style import build_world_style_lead

    if world_setting_json is None or not Path(world_setting_json).exists():
        return style_lock.STYLE_LOCK_ANCHOR
    raw = json.loads(Path(world_setting_json).read_text(encoding="utf-8"))
    vis = raw.get("parts", {}).get("visual_style", {}).get("data") if "parts" in raw else None
    ws = raw["parts"]["world_setting"].get("data") or raw if ("parts" in raw and "world_setting" in raw["parts"]) else raw
    return build_world_style_lead(ws, style_anchor=style_lock.STYLE_LOCK_ANCHOR, visual_style=vis)


def attach_persona_rows(traits: dict[str, dict[str, Any]], db_path: Path, novel_id: str, chapter_num: int) -> None:
    """DB persona rows per cast member (T1). Multi-epoch characters keep window cues only: the rows are not epoch-scoped."""
    for eid, info in traits.items():
        if eid.startswith("GROUP:") or info.get("multi_epoch"):
            continue
        info["persona_rows"] = short_scene_prompt.persona_identity_rows(db_path, novel_id, str(info.get("label", "")), chapter_num)


def _window_prose(lines: list[str], bd: dict[str, Any]) -> str:
    """Only this scene's own blocks: passing the whole chapter made every window re-plan the opening (m12)."""
    ranges = [(b.get("block_from"), b.get("block_to")) for b in bd.get("beats", []) or []]
    ranges = [(a, z) for a, z in ranges if isinstance(a, int) and isinstance(z, int)]
    if not ranges:
        return ""
    from scripts.ceiling.world_state import is_aside

    a, z = min(r[0] for r in ranges), max(r[1] for r in ranges)
    return "\n".join(t for t in lines[a : z + 1] if not is_aside(t))


def _record_epoch_availability(item: dict[str, Any], traits: dict[str, dict[str, Any]], enabled: bool) -> None:
    if enabled and not any(info.get("age_band") or info.get("outfit") for info in traits.values()):
        item["epoch_traits"] = "unavailable"


def run_chapter_scenes(
    name: str,
    novel_id: str,
    db_path: Path,
    chapter_num: int,
    breakdown_paths: list[Path],
    out_dir: Path,
    *,
    max_panels_per_scene: int = 3,
    picks: dict[str, str] | None = None,
    spec_key_map: dict[str, str] | None = None,
    wb_overrides: dict[str, Any] | None = None,
    world_setting_json: Path | None = None,
    epoch_traits: bool = False,
) -> dict[str, Any]:
    breakdowns = [json.loads(p.read_text(encoding="utf-8")) for p in breakdown_paths]
    from scripts.ceiling.world_state import is_aside

    prose = "\n".join(b for b in _load_chapter_prose(db_path, novel_id, chapter_num).split("\n") if not is_aside(b))
    raw_lines = _load_chapter_prose(db_path, novel_id, chapter_num).split("\n")
    facts = _chapter_facts(db_path, novel_id, chapter_num, out_dir)
    # Structural clean-up of the extractor output: similes, wrong-kind and ownerless facts never reach the planner.
    from scripts.ceiling.world_state import clean_facts

    labels = Counter(n.get("label", "") for b in breakdowns for n in b.get("participants", {}).get("named", []) if not n.get("referenced_only"))
    facts = clean_facts(
        facts,
        [sp.get("span_text", "") for b in breakdowns for sp in b.get("figurative_spans", [])],
        labels.most_common(1)[0][0] if labels else "",
    )
    wb = extract_world_bible_from_data(novel_id, breakdowns, prose)
    if wb_overrides:
        wb = dataclasses.replace(wb, **wb_overrides)
    if not wb.style_lead and novel_id in INDUCED_PROFILES:
        # the compiler no longer falls back to a built-in lead (K3: 30/30 prompts carried the xianxia one)
        wb = dataclasses.replace(wb, style_lead=induced_style_lead(INDUCED_PROFILES[novel_id]))

    if short_scene_prompt.enabled():
        wb = dataclasses.replace(wb, style_lead=short_scene_style_lead(world_setting_json))

    # Prop ledger from the prose itself: first sighting per prop and the strongest interaction the text allows.
    # m15 drew the moon in every panel (revealed at block 26) and a brandished revolver (only ever looked at).
    from scripts.ceiling.prop_ledger import build_prop_ledger, first_perception_block

    prop_names = [str(o.get("name", "")) for bd in breakdowns for o in bd.get("object_states", [])]
    prop_names += [c.strip() for c in wb.world_prop_replacements.split(",")]
    ledger = build_prop_ledger(
        [n for n in prop_names if n], raw_lines, skip=frozenset(i for i, ln in enumerate(raw_lines) if is_aside(ln))
    )
    perception = first_perception_block(raw_lines)
    outfits = OutfitLedger()

    all_entries: list[tuple[str, Path]] = []
    panel_records: list[dict[str, Any]] = []
    shown: list[str] = []
    seen: Counter[Any] = Counter()
    for bd in breakdowns:
        sc_id = str(bd.get("scene_id", f"{novel_id}_ch{chapter_num}"))
        traits = merge_fact_cues(
            mark_multi_epoch(extract_canon_cast_traits(db_path, novel_id, None, bd, epoch_traits=epoch_traits), breakdowns), facts, window=scene_window(bd)
        )
        if short_scene_prompt.enabled():
            attach_persona_rows(traits, db_path, novel_id, chapter_num)
        prop_note = scoped_prop_note(ledger, scene_window(bd))
        panels = plan_autonomous_panels(
            bd, wb, traits, _window_prose(raw_lines, bd) or prose, max_panels=max_panels_per_scene, facts=facts,
            already_shown="\n".join(shown[-12:]), prop_note=prop_note,
        )
        panels = [dataclasses.replace(p, subject_ref=short_scene_prompt.resolve_subject_ref(p.subject_ref, traits)) for p in panels]
        panels = apply_prop_ledger(panels, bd, ledger, perception)
        # Same subject + props + framing more than twice is a failed plan: re-plan once naming the overused shots,
        # then drop whatever still repeats (a repeat adds no story, only another identical image).
        repeats = over_limit(panels, seen, list(ledger))
        if repeats:
            used = "; ".join(f"{k[0]} with {', '.join(k[1]) or 'no props'} in a {k[2]} shot" for k in {composition_key(p, list(ledger)) for p in repeats})
            panels = plan_autonomous_panels(
                bd, wb, traits, _window_prose(raw_lines, bd) or prose, max_panels=max_panels_per_scene, facts=facts,
                already_shown="\n".join([*shown[-12:], f"Compositions already used too often, choose different subjects, props or framings: {used}"]),
                prop_note=prop_note,
            )
            panels = [dataclasses.replace(p, subject_ref=short_scene_prompt.resolve_subject_ref(p.subject_ref, traits)) for p in panels]
            panels = apply_prop_ledger(panels, bd, ledger, perception)
            dropped = {p.panel_id for p in over_limit(panels, seen, list(ledger))}
            # never empty a beat: a beat with one panel keeps it, a missing beat is worse than a repeated shot
            per_beat = Counter(p.beat_index for p in panels)
            panels = [p for p in panels if p.panel_id not in dropped or per_beat[p.beat_index] == 1]
        panels = apply_outfits(panels, traits, outfits, bd, facts)
        seen.update(composition_key(p, list(ledger)) for p in panels)
        shown.extend(f"- {p.caption_summary}" for p in panels if p.caption_summary)
        res = run_autonomous_scene_render(
            bd,
            wb,
            traits,
            panels,
            out_dir / sc_id,
            picks=picks,
            spec_key_map=spec_key_map,
        )
        for item, pnl in zip(res, panels, strict=True):
            # beat_index/scene_id let a pages step map a panel back to its beat's blocks (storyboard lettering)
            _record_epoch_availability(item, traits, epoch_traits)
            item["scene_id"] = sc_id
            item["beat_index"] = pnl.beat_index
            p = Path(item["path"])
            qa = _vlm_check(p, f"{sc_id} ({wb.genre_label})", ["speech bubble", "text box", "giant monster"])
            item["vlm_qa"] = qa
            panel_records.append(item)
            all_entries.append((f"{item['panel_id']} (faces={item['faces']})", p))

    sheet_path = _save_sheet(all_entries, out_dir / f"{name}_sheet.png", cols=3)
    pdf_path = _save_webtoon_pdf(panel_records, out_dir / f"{name}.pdf", title=f"{novel_id} — Chapter {chapter_num}")
    return {
        "name": name,
        "novel_id": novel_id,
        "chapter": chapter_num,
        "world_bible": wb.genre_label,
        # Persisted so a wrong detail (e.g. an unsupported hat) can be traced to the bible rather than guessed at.
        "world_bible_full": dataclasses.asdict(wb),
        "sheet_path": str(sheet_path),
        "pdf_path": str(pdf_path),
        "panels": panel_records,
    }


def chapter_window_job(
    novel_id: str,
    db_path: Path,
    chapter: int,
    breakdowns_dir: Path,
    max_panels: int,
    picks: dict[str, str] | None,
    spec_map: dict[str, str] | None,
    name: str = "",
) -> tuple[Any, ...]:
    """One whole-chapter job from block-window breakdowns (scripts/maintenance/chapter_breakdowns.py), like `lotm_ch01_full`.

    Why: the built-in RI jobs render only the hand-gold scenes (ch1: 3 scenes, blocks 0-85) or one held-out breakdown, so no
    RI chapter was ever rendered end to end; windows cover every block.
    """
    paths = sorted(Path(breakdowns_dir).glob("w*.json"))
    return (name or f"ri_ch{chapter:02d}_windows", novel_id, Path(db_path), chapter, paths, max_panels, picks, spec_map, None)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run autonomous panel suite across RI Ch1, RI Ch20/150, LotM Ch1, ORV Ch1")
    ap.add_argument("--out", default="data/scratch/ceiling/auto_suite")
    ap.add_argument("--only", nargs="*", default=[], help="Optional subset of job names to run")
    ap.add_argument("--chapter", type=int, default=None, help="Run ONLY one whole RI chapter from --breakdowns-dir windows instead of the built-in jobs")
    ap.add_argument("--breakdowns-dir", default="", help="With --chapter: folder of w*.json window breakdowns")
    ap.add_argument("--db", default="data/db/reverend-insanity.db", help="With --chapter: database for prose, facts and cast cues")
    ap.add_argument("--max-panels", type=int, default=5, help="With --chapter: panels planned per window")
    ap.add_argument("--novel", default="reverend-insanity", help="With --chapter: novel id (RI anchors and spec keys are used only for reverend-insanity)")
    ap.add_argument("--world-setting-json", default="", help="With ECHOTALES_SHORT_SCENE_STATE=1: induced world_setting JSON for the style lead")
    ap.add_argument("--epoch-traits", action="store_true", help="Use temporal persona age and outfit facts")
    args = ap.parse_args(argv)
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)

    picks_p = Path("data/scratch/ceiling/cast_v2/picks.json")
    ri_picks = json.loads(picks_p.read_text(encoding="utf-8")) if picks_p.exists() else {}
    # Map entity_id (and epoch-qualified keys) to WORLD_CHARACTER_SPECS + picks.json anchors
    ri_spec_keys = {
        "fang_yuan__reborn_500_years_ago": "fy_body1",
        "fang_yuan__body1_adult": "fy_body1",
        "fang_yuan__past_life_adult": "fy_body1",
        "fang_yuan__body2_15yo": "fy_body2",
        "fang_yuan": "fy_body2",
        "gu_yue_bo": "clan_head",
    }
    ri_entity_picks = {k: ri_picks[v] for k, v in ri_spec_keys.items() if v in ri_picks}

    jobs = [
        (
            "ri_ch01_full",
            "reverend-insanity",
            Path("data/db/reverend-insanity.db"),
            1,
            [
                Path("data/gold/breakdowns/ri_ch01_s1.json"),
                Path("data/gold/breakdowns/ri_ch01_s2.json"),
                Path("data/gold/breakdowns/ri_ch01_s3.json"),
            ],
            3,
            ri_entity_picks,
            ri_spec_keys,
            None,
        ),
        (
            "ri_ch20",
            "reverend-insanity",
            Path("data/db/reverend-insanity.db"),
            20,
            [Path("data/scratch/breakdown_bakeoff_v2/heldout_ministral/ri_ch020_full.json")],
            8,
            ri_entity_picks,
            ri_spec_keys,
            None,
        ),
        (
            "ri_ch150",
            "reverend-insanity",
            Path("data/db/reverend-insanity.db"),
            150,
            [Path("data/scratch/breakdown_bakeoff_v2/heldout_ministral/ri_ch150_full.json")],
            8,
            ri_entity_picks,
            ri_spec_keys,
            None,
        ),
        (
            "lotm_ch01",
            "lord-of-the-mysteries",
            Path("data/db/lord-of-the-mysteries.db"),
            1,
            [Path("data/gold/breakdowns/lotm_ch01_s1.json")],
            8,
            None,
            None,
            {"style_lead": f"{DONGHUA_STYLE_LEAD} {LOTM_PALETTE}", "cinematic": True},
        ),
        (
            # Whole chapter: windows from scripts/maintenance/chapter_breakdowns.py, 5 panels each.
            "lotm_ch01_full",
            "lord-of-the-mysteries",
            Path("data/db/lord-of-the-mysteries.db"),
            1,
            sorted(Path("data/scratch/ceiling/chapter_bd/lotm_ch01").glob("w*.json")),
            5,
            None,
            None,
            {"style_lead": f"{DONGHUA_STYLE_LEAD} {LOTM_PALETTE}", "cinematic": True},
        ),
        (
            "orv_ch01",
            "omniscient-readers-viewpoint",
            Path("data/db/omniscient-readers-viewpoint.db"),
            1,
            [Path("data/scratch/breakdown_bakeoff_v2/heldout_ministral/orv_ch001_full.json")],
            8,
            None,
            None,
            {
                "style_lead": f"{DONGHUA_STYLE_LEAD} Cool fluorescent office-white and phone-screen blue light.",
                "cinematic": True,
                # Why: ch1 is an ordinary modern Seoul commute and bedroom; the LLM bible called it a
                # post-apocalyptic cult and m6 drew an olive military jacket, a lantern and a typewriter.
                "genre_label": "modern-day Seoul office worker slice of life",
                "attire_aesthetic": "plain modern civilian clothes, shirt and jacket, sneakers",
                "combat_aesthetic": "none",
                "forbidden_tropes": "ordinary contemporary Seoul interiors with fluorescent lights and phones",
                "world_forbidden_props": ("lantern", "typewriter", "military uniform", "camouflage", "candle", "oil lamp"),
                "world_prop_replacements": "small modern apartment with a laptop, smartphone and ceiling light",
            },
        ),
    ]

    if args.chapter is not None:
        if not args.breakdowns_dir:
            ap.error("--chapter needs --breakdowns-dir")
        is_ri = args.novel == "reverend-insanity"
        jobs = [chapter_window_job(
            args.novel, Path(args.db), args.chapter, Path(args.breakdowns_dir), args.max_panels,
            ri_entity_picks if is_ri else None, ri_spec_keys if is_ri else None,
            name=f"{'ri' if is_ri else args.novel.split('-')[0]}_ch{args.chapter:02d}_windows",
        )]

    summary: list[dict[str, Any]] = []
    for name, novel_id, db_p, ch_num, bd_paths, max_p, picks, spec_map, wb_ov in jobs:
        if args.only and name not in args.only:
            continue
        if not all(p.exists() for p in bd_paths):
            print(f"[auto_suite] SKIP {name}: missing breakdown")
            continue
        print(f"[auto_suite] Running {name} ({novel_id} ch {ch_num})...")
        res = run_chapter_scenes(
            name, novel_id, db_p, ch_num, bd_paths, out_root / name,
            max_panels_per_scene=max_p, picks=picks, spec_key_map=spec_map, wb_overrides=wb_ov,
            world_setting_json=Path(args.world_setting_json) if args.world_setting_json else None,
            epoch_traits=args.epoch_traits,
        )
        summary.append(res)
        print(f"[auto_suite] Done {name} -> {res['sheet_path']} ({len(res['panels'])} panels)")

    rep_p = out_root / "autonomous_suite_report.json"
    rep_p.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[auto_suite] COMPLETE -> {rep_p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
