"""Part C4: our compiler vs Sonnet-direct image prompts on the 14 RI sentinels, frozen renderer.

Diagnostic only, no pipeline edits. The renderer, seeds (candidate 0 of Part D1), sizes, anchor face detailer and ControlNet hall
lock are imported from part_d unchanged, so the only thing that differs between arms is the positive prompt string.

  arm A "compiled": Sonnet plan panels -> `compile_autonomous_prompt` (our compiler path, offline, same code as dump_stages f05)
  arm B "direct"  : prompts a Sonnet sub-agent wrote straight from the chapter breakdown, no compiler
Subcommands: prompts | render | score | sheets | report.   Run: python -m scripts.diagnostic.part_c4 <subcommand>
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.diagnostic.common import NOVELS, OUT, load_breakdowns
from scripts.diagnostic.dump_stages import RI_SPEC_KEYS, count_tokens
from scripts.diagnostic.part_d import (
    D1_PLAN,
    FACE_RANGE,
    SCR,
    SID_ORDER,
    V3_DIR,
    auto_score,
    cand_seed,
    detail_prompt,
    eval_image,
    gpu_step,
    grid,
    load_refs,
    load_yaml,
)

C4 = SCR / "C4"
EXTRA = C4 / "extra_panels.json"
DIRECT = C4 / "direct_prompts.json"
PROMPTS_OUT = OUT / "C4_prompts.json"
SCORES_OUT = OUT / "C4_scores.json"
JUDGE = OUT / "C4_judgments.json"
ARMS = ("compiled", "direct")

# Sentinel -> Sonnet plan panel (exp_directors/sonnet). Matched by beat and entity; the other five sentinels have no plan panel
# (the planner emits 9 panels, 3 per scene) and get an extra panel written by a Sonnet sub-agent in the planner schema.
PANEL_MAP: dict[str, str] = {
    "s03_fy_cliff_calm": "ri_ch01_s1_p1",  # encirclement, calm, blood pool
    "s04_fy_laughing": "ri_ch01_s1_p2",  # turns to the sun and laughs
    "s06_energy_surge_boom": "ri_ch01_s1_p3",  # burst, warriors thrown back
    "s07_clan_head_prayer": "ri_ch01_s2_p1",  # clan head prays (the same panel also stages the kowtow; s08 gets its own)
    "s09_corridor_elder": "ri_ch01_s2_p2",
    "s11_clan_head_window": "ri_ch01_s2_p3",
    "s12_reborn_eyes_match_cut": "ri_ch01_s3_p1",
    "s14_reborn_window": "ri_ch01_s3_p2",  # boy at the window looking at his palm
    "s13_young_palms_fist": "ri_ch01_s3_p3",  # hand clenching into a fist
}
EXTRA_SCENE = {"s01_accuser1": "ri_ch01_s1", "s02_accuser4_female": "ri_ch01_s1", "s05_crowd_reaction_laugh": "ri_ch01_s1",
               "s08_elders_kowtow": "ri_ch01_s2", "s10_bai_ning_bing_inset": "ri_ch01_s2"}


def compile_set(with_extra: bool) -> dict[str, dict[str, Any]]:
    """sid -> {panel_id, prompt, mapping, spec}. Mirrors dump_stages.reconstruct_ri_prompts (same plans, facts, ledger), but
    with max_panels lifted so the five extra panels are not truncated away, and keeps only the panels the sentinels use."""
    extra = json.loads(EXTRA.read_text())
    cfg = NOVELS["ri"]
    plans_dir = C4 / ("plans_extra" if with_extra else "plans_base")
    plans_dir.mkdir(parents=True, exist_ok=True)
    for sc in ("ri_ch01_s1", "ri_ch01_s2", "ri_ch01_s3"):
        base = json.loads((cfg["plans"] / f"{sc}.json").read_text())
        for sid, scene in EXTRA_SCENE.items():
            if with_extra and scene == sc:
                base["panels"].append(extra[sid])
        (plans_dir / f"{sc}.json").write_text(json.dumps(base, indent=1))
    os.environ["ECHOTALES_PLAN_FROM"] = str(plans_dir)
    from scripts.ceiling import auto_panel_engine as eng
    from scripts.ceiling import run_autonomous_suite as suite
    from scripts.ceiling.prop_ledger import build_prop_ledger, first_perception_block
    from scripts.ceiling.world_director import WorldBible
    from scripts.ceiling.world_state import Fact, clean_facts, is_aside

    entry = json.loads((cfg["plans_suite"] / "autonomous_suite_report.json").read_text())[0]
    wb = WorldBible(**entry["world_bible_full"])
    facts = [Fact(**f) for f in json.loads((cfg["plans_suite"] / "ri_ch01_full/world_facts.json").read_text())]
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
    by_panel: dict[str, dict[str, Any]] = {}
    for bd in bds:
        traits = eng.merge_fact_cues(
            eng.mark_multi_epoch(eng.extract_canon_cast_traits(cfg["db"], cfg["novel_id"], None, bd), bds),
            facts, window=eng.scene_window(bd),
        )
        panels = eng.plan_autonomous_panels(bd, wb, traits, suite._window_prose(raw_lines, bd) or prose, max_panels=20, facts=facts,
                                            prop_note=prop_note)
        panels = eng.apply_prop_ledger(panels, bd, ledger, perception)
        forb = tuple(str(m.get("item", "")).strip() for m in bd.get("must_not_show", []) if str(m.get("item", "")).strip())
        for p in panels:
            by_panel[p.panel_id] = {"prompt": eng.compile_autonomous_prompt(p, wb, traits, forbidden_items=forb, spec_key_map=RI_SPEC_KEYS),
                                    "spec": dataclasses.asdict(p)}
    return by_panel


def compile_all() -> dict[str, dict[str, Any]]:
    """Plan panels are compiled from the plans alone: apply_scene_lighting_curve spreads one monotonic light ramp over the scene's
    panels, so appending the extra panels first changed s04/s06's time_grade (caught by the 05_compiled_prompts.json assert).
    Extra panels are compiled in the extended scene, so their time_grade sits on the longer ramp (documented caveat)."""
    base, ext = compile_set(False), compile_set(True)
    extra = json.loads(EXTRA.read_text())
    out: dict[str, dict[str, Any]] = {}
    for sid in SID_ORDER:
        if sid in PANEL_MAP:
            pid, how, src = PANEL_MAP[sid], "plan panel (beat/entity match)", base
        else:
            pid, how, src = extra[sid]["panel_id"], "extra panel written by Sonnet sub-agent in planner schema", ext
        out[sid] = {"panel_id": pid, "mapping": how, **src[pid]}
    return out


def cmd_prompts(a: argparse.Namespace) -> None:
    comp = compile_all()
    direct = json.loads(DIRECT.read_text())
    ref = {r["panel_id"]: r["prompt"] for r in json.loads((OUT / "ri_ch1/05_compiled_prompts.json").read_text())}
    rows = {}
    for sid in SID_ORDER:
        c = comp[sid]
        if c["panel_id"] in ref:  # self-check: the offline recompile reproduces the stored Part A compiled strings
            assert c["prompt"] == ref[c["panel_id"]], f"{sid}: recompiled prompt differs from 05_compiled_prompts.json"
        rows[sid] = {"panel_id": c["panel_id"], "mapping": c["mapping"], "compiled": c["prompt"], "direct": direct[sid],
                     "tokens": {"compiled": count_tokens(c["prompt"])[0], "direct": count_tokens(direct[sid])[0]},
                     "words": {"compiled": len(c["prompt"].split()), "direct": len(direct[sid].split())}}
    PROMPTS_OUT.write_text(json.dumps(rows, indent=1))
    print("wrote", PROMPTS_OUT, "token counter:", count_tokens("probe")[1])


def paths(arm: str, sid: str) -> tuple[Path, Path]:
    return C4 / arm / "raw" / f"{sid}.png", C4 / arm / "det" / f"{sid}.png"


def cmd_render(a: argparse.Namespace) -> None:
    from scripts.ceiling.ccip_utils import detect_faces
    from scripts.ceiling.zimage_runner import (
        ControlNetJob,
        DetailJob,
        RenderJob,
        extract_depth_map,
        render_controlnet_batch,
        render_face_detail_batch,
        render_t2i_batch,
    )

    rows = json.loads(PROMPTS_OUT.read_text())
    picks, _, boxes = load_refs()
    arms = a.arms or list(ARMS)
    for arm in arms:
        jobs = [RenderJob(prompt=rows[sid][arm], out_path=paths(arm, sid)[0], width=D1_PLAN[sid]["wh"][0], height=D1_PLAN[sid]["wh"][1],
                          seed=cand_seed(sid, 0)) for sid in SID_ORDER if sid != "s08_elders_kowtow"]
        gpu_step(f"c4 t2i {arm}", render_t2i_batch, jobs)
        depth = extract_depth_map(paths(arm, "s07_clan_head_prayer")[0], C4 / arm / "control/s07_depth.png")
        w, h = D1_PLAN["s08_elders_kowtow"]["wh"]
        gpu_step(f"c4 controlnet {arm}", render_controlnet_batch, [ControlNetJob(
            prompt=rows["s08_elders_kowtow"][arm], control_image_path=depth, out_path=paths(arm, "s08_elders_kowtow")[0], width=w, height=h,
            seed=cand_seed("s08_elders_kowtow", 0), control_scale=0.38)])
        det_jobs = []
        for sid in SID_ORDER:
            raw, det = paths(arm, sid)
            det.parent.mkdir(parents=True, exist_ok=True)
            fs = detect_faces(raw)
            if not fs or D1_PLAN[sid].get("skip_detail"):
                if not det.exists():
                    det.write_bytes(raw.read_bytes())
                continue
            best = max(fs, key=lambda f: (f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1]))
            ak = D1_PLAN[sid]["anchor"]
            det_jobs.append(DetailJob(
                src_path=raw, out_path=det, face_box=best.raw_box, prompt=detail_prompt(sid, rows[sid][arm]), seed=cand_seed(sid, 0) + 500,
                strength=0.45, anchor_ref_path=picks[ak] if ak else None, anchor_face_box=boxes.get(ak) if ak else None, anchor_blend=0.52))
        gpu_step(f"c4 detail {arm}", render_face_detail_batch, det_jobs)


def cmd_score(a: argparse.Namespace) -> None:
    from scripts.ceiling.style_eval import SENTINEL_CAST_MAP

    ys = load_yaml()
    _, refs, _ = load_refs()
    res: dict[str, Any] = {}
    for sid in SID_ORDER:
        exp, fc = SENTINEL_CAST_MAP[sid][0], bool(ys[sid].get("face_check"))
        row = {}
        for arm in ARMS:
            r = eval_image(paths(arm, sid)[1], exp, fc, refs)
            r["auto"] = auto_score(sid, r)
            r["faces_in_range"] = FACE_RANGE[sid][0] <= r["faces"] <= FACE_RANGE[sid][1]
            row[arm] = r
        res[sid] = row
    SCORES_OUT.write_text(json.dumps(res, indent=1))
    print("scored", len(res) * len(ARMS))


def passed(scores: dict[str, Any], judg: dict[str, Any], sid: str, arm: str) -> bool:
    """Same rule as D1: no failure code from the visual read AND, where a CCIP reference exists, the expected identity wins."""
    if judg[sid][arm]:
        return False
    r = scores[sid][arm]
    return not (r["ident_applicable"] and r.get("ident") != "PASS")


def cmd_sheets(a: argparse.Namespace) -> None:
    scores = json.loads(SCORES_OUT.read_text()) if SCORES_OUT.exists() else {}
    judg = json.loads(JUDGE.read_text()) if JUDGE.exists() else None
    d1 = json.loads((OUT / "D1_scores.json").read_text())

    def mark(sid: str, arm: str) -> tuple[int, int, int] | None:
        if not judg:
            return None
        return (60, 130, 70) if passed(scores, judg, sid, arm) else (140, 50, 50)

    items = []
    for sid in SID_ORDER:
        b = d1[sid]["baseline"]
        items.append((V3_DIR / "detailed" / f"{sid}.png", f"{sid[:3]} baseline-v3 faces={b.get('faces')} id={b.get('ident', '-')}", None))
        for arm in ARMS:
            r = scores.get(sid, {}).get(arm, {})
            items.append((paths(arm, sid)[1], f"{sid[:3]} {arm} faces={r.get('faces')} id={r.get('ident', '-')}", mark(sid, arm)))
    grid(items, 3, (260, 320), OUT / "C4_compiler_vs_direct_sheet.png")
    for i, half in enumerate((slice(0, 21), slice(21, 42))):  # half-sheets are what I read by eye; the full sheet is the deliverable
        grid(items[half], 3, (360, 440), C4 / f"view_{i}.png")
    print("sheets done")


def cmd_report(a: argparse.Namespace) -> None:
    scores = json.loads(SCORES_OUT.read_text())
    judg = json.loads(JUDGE.read_text())
    rows = json.loads(PROMPTS_OUT.read_text())
    d1 = json.loads((OUT / "D1_results.json").read_text())
    d1r = {r["id"]: r for r in d1["rows"]}
    tot = {"baseline": 0, "d1_b1": 0, "compiled": 0, "direct": 0}
    per = []
    for sid in SID_ORDER:
        base, b1 = bool(d1r[sid]["baseline"]), bool(d1r[sid]["best_of_1"])
        c, d = passed(scores, judg, sid, "compiled"), passed(scores, judg, sid, "direct")
        for k, v in (("baseline", base), ("d1_b1", b1), ("compiled", c), ("direct", d)):
            tot[k] += bool(v)
        per.append((sid, base, b1, c, d))
    codes = {arm: Counter(code for sid in SID_ORDER for code in judg[sid][arm]) for arm in ARMS}
    n = len(SID_ORDER)
    ident = {arm: [sum(scores[s][arm]["ident"] == "PASS" for s in SID_ORDER if scores[s][arm]["ident_applicable"]),
                   sum(scores[s][arm]["ident_applicable"] for s in SID_ORDER)] for arm in ARMS}
    fr = {arm: sum(scores[s][arm]["faces_in_range"] for s in SID_ORDER) for arm in ARMS}
    run = [json.loads(x) for x in (OUT / "D_run_log.jsonl").read_text().splitlines()]
    secs = {arm: round(sum(r["seconds"] for r in run if r["label"].startswith("c4") and arm in r["label"]) / 60, 1) for arm in ARMS}
    pm = lambda v: "PASS" if v else "FAIL"  # noqa: E731
    o = ["# C4 compiler vs Sonnet-direct prompts (14 RI sentinels, frozen renderer)", "",
         "Date 2026-12-05. Renderer frozen exactly as Part D1 (Z-Image-Turbo Q4_K_M, 9 steps, guidance 0, anchor face detailer .45/.52, ControlNet depth .38 for the hall cut, "
         "same size per sentinel, same seed = D1 candidate 0 = the baseline-v3 seed). Only the positive prompt differs. Judge: CCIP + YOLO face count (auto) plus my own reading of every image "
         "(one reader, not blind to the arm, no VLM), same pass rule as D1. Script `scripts/diagnostic/part_c4.py`; prompts `data/diagnostic/C4_prompts.json`; scores `C4_scores.json`; "
         "judgments `C4_judgments.json`; images `data/scratch/diagnostic/C4/<arm>/det/` (gitignored).", "",
         "## Arms",
         "- **compiled**: Sonnet storyboard (`data/scratch/ceiling/exp_directors/sonnet`, 9 panels) through our `compile_autonomous_prompt` path (with `merge_fact_cues`, `clean_facts`, prop ledger, "
         "`RI_SPEC_KEYS`), recompiled offline. The nine strings for plan panels are asserted identical to Part A `05_compiled_prompts.json`.",
         "- **direct**: a Sonnet sub-agent (medium effort) wrote each sentinel's final image prompt from the chapter text, the gold scene breakdowns (cast attire, must_not_show), the world bible, the style block and the "
         "Z-Image notes (no negative prompt, positive phrasing, Qwen3 encoder, tight budget). No compiler, no merged facts. It saw the sentinel title and block range only (no pass criteria).",
         "- **baseline-v3**: the existing engine render (`sentinels_v3`); **D1 best-of-1**: hand prompt, candidate 0 (Part D).", "",
         "## Sentinel to plan mapping (honest)",
         "The planner emits 9 panels, the gold set has 14 sentinels. Nine sentinels map to a plan panel by beat and entity; five have none, so the Sonnet sub-agent wrote one extra panel each in the planner schema "
         "(scene prompt rules, same cast keys) and it went through the same compiler. Limits: mapped panels were planned without knowing the sentinel, extra panels and the direct prompts were written knowing the "
         "sentinel title and blocks, so arm A on those five and arm B on all 14 had a slightly sharper target than arm A on the nine. s07 and s08 both come from the same prayer/kowtow beat (s07 = plan panel, s08 = extra).", "",
         "| sentinel | arm A source | tokens compiled / direct (CLIP counter) |", "|---|---|---|"]
    for sid in SID_ORDER:
        r = rows[sid]
        o.append(f"| {sid} | {r['panel_id']} ({'plan' if sid in PANEL_MAP else 'extra'}) | {r['tokens']['compiled']} / {r['tokens']['direct']} |")
    o += ["", "Z-Image encodes with Qwen3 (512 limit) so neither arm is truncated; the compiled strings are 2 to 4 times longer than the direct ones (see words in `C4_prompts.json`).", "",
          "## Result", "| column | pass | rate |", "|---|---|---|"]
    for k, lab in (("baseline", "baseline-v3 (engine prompts, existing render)"), ("d1_b1", "D1 hand prompt best-of-1"),
                   ("compiled", "arm A compiled (Sonnet plan through our compiler), 1 sample"), ("direct", "arm B Sonnet-direct prompt, 1 sample")):
        o.append(f"| {lab} | {tot[k]}/{n} | {round(100 * tot[k] / n)}% |")
    o += ["", f"Identity (CCIP relative test, sentinels with a reference): compiled {ident['compiled'][0]}/{ident['compiled'][1]}, direct {ident['direct'][0]}/{ident['direct'][1]}. "
          f"Face count inside the intended range: compiled {fr['compiled']}/{n}, direct {fr['direct']}/{n}. "
          f"Failure codes (my read): compiled {dict(codes['compiled'])}, direct {dict(codes['direct'])}. GPU minutes (t2i + controlnet + detailer): compiled {secs['compiled']}, direct {secs['direct']}.", "",
          "Contact sheet (rows = sentinels; columns baseline-v3 | compiled | direct; green = pass, red = fail): `data/diagnostic/C4_compiler_vs_direct_sheet.png`.", "",
          "| sentinel | baseline-v3 | D1 best-of-1 | compiled | direct | compiled fails | direct fails |", "|---|---|---|---|---|---|---|"]
    for sid, base, b1, c, d in per:
        def why(arm: str, sid=sid) -> str:  # CCIP-only fails are shown, otherwise a clean visual read looks like a pass in the table
            ccip = ["ident(CCIP)"] if scores[sid][arm]["ident_applicable"] and scores[sid][arm].get("ident") != "PASS" else []
            return ",".join(judg[sid][arm] + ccip) or "-"
        o.append(f"| {sid} | {pm(base)} | {pm(b1)} | {pm(c)} | {pm(d)} | {why('compiled')} | {why('direct')} |")
    notes = OUT / "C4_notes.md"
    if notes.exists():
        o += ["", notes.read_text()]
    (OUT / "C4_compiler_vs_direct.md").write_text("\n".join(o) + "\n")
    print(json.dumps(tot), "of", n)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prompts")
    p = sub.add_parser("render")
    p.add_argument("--arms", nargs="*", choices=list(ARMS))
    for n in ("score", "sheets", "report"):
        sub.add_parser(n)
    a = ap.parse_args()
    globals()["cmd_" + a.cmd](a)


if __name__ == "__main__":
    main()
