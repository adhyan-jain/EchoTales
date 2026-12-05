"""Step 0 verification rerun: the 14 RI sentinels and the 7 LotM sentinels through the current compiler path.

Diagnostic only. The renderer is frozen exactly as Part C4/D1 (Z-Image-Turbo Q4_K_M, 9 steps, guidance 0, zero-LoRA anchor face
detailer .45/.52, ControlNet depth .38 for the s07 to s08 hall cut, sizes and seeds of D1 candidate 0 = the baseline-v3 seeds), so
the only thing that changes between the C4 "compiled" arm and this one is the code between the plan and the prompt string:
merge_fact_cues scoping (5209ea9b), per-scene canon facts (abf3e64a), outfit ledger (53f63ff1), WORLD_STYLE_LEAD removal (3897e730,
with the live suite's induced-profile style lead put back, as run_chapter_scenes does).

  ri-prompts                      compile the 14 RI prompts offline (CPU)
  render --set ri|lotm_old|lotm_new
  score                           CCIP + face count (RI) and face count (LotM) into Step0_scores.json
  sheets | report                 contact sheets and the numbers (needs Step0_judgments.json, written after looking at the images)
Run: python -m scripts.diagnostic.step0_rerun <subcommand>
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from scripts.diagnostic import part_c4 as c4
from scripts.diagnostic import part_d as d
from scripts.diagnostic.common import OUT, ROOT

V4 = ROOT / "data/scratch/ceiling/sentinels_v4_step0"
RUN_LOG = V4 / "run_log.jsonl"
LOTM_YAML = ROOT / "data/gold/sentinels/lotm_ch1.yaml"
LOTM_SEED0 = 7201  # same convention as D1 (base + index), its own base so no LotM image shares an RI seed


def _lotm_yaml() -> list[dict[str, Any]]:
    import yaml

    return yaml.safe_load(LOTM_YAML.read_text())["sentinels"]


def _set_dirs(which: str) -> tuple[Path, Path, Path]:
    base = V4 if which == "ri" else V4 / which
    return base / "raw", base / "detailed", base / "control"


# --- prompts ------------------------------------------------------------------------------------------------------

def cmd_ri_prompts(a: argparse.Namespace) -> None:
    """Offline compile through part_c4.compile_all with the live suite's style rule applied to the stored bible: part_c4 builds the
    bible straight from the stored report (empty style_lead), but run_chapter_scenes fills it from the induced K1 profile."""
    import dataclasses

    import scripts.ceiling.world_director as wd
    from scripts.ceiling.auto_panel_engine import induced_style_lead
    from scripts.ceiling.run_autonomous_suite import INDUCED_PROFILES

    orig = wd.WorldBible

    def with_lead(**kw: Any) -> Any:
        wb = orig(**kw)
        if not wb.style_lead and "reverend-insanity" in INDUCED_PROFILES:
            wb = dataclasses.replace(wb, style_lead=induced_style_lead(INDUCED_PROFILES["reverend-insanity"]))
        return wb

    wd.WorldBible = with_lead  # type: ignore[assignment,misc]
    try:
        comp = c4.compile_all()
    finally:
        wd.WorldBible = orig  # type: ignore[assignment,misc]
    rows = {sid: {"panel_id": v["panel_id"], "mapping": v["mapping"], "prompt": v["prompt"]} for sid, v in comp.items()}
    V4.mkdir(parents=True, exist_ok=True)
    (V4 / "ri_prompts.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    (OUT / "Step0_prompts_ri.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print("wrote", len(rows), "RI prompts; style lead:", induced_style_lead(INDUCED_PROFILES["reverend-insanity"])[:120])


def lotm_map(which: str) -> dict[str, dict[str, Any]]:
    """Sentinel -> panel of that code version's own plan, by overlap of the sentinel block range with the panel's beat block range
    (ties: the earlier panel). A sentinel whose range no beat touches maps to the nearest beat; the overlap is recorded."""
    panels = json.loads((V4 / f"lotm_{which}_capture.json").read_text())
    out: dict[str, dict[str, Any]] = {}
    for y in _lotm_yaml():
        lo, hi = y["block_range"]
        best, best_key = None, None
        for p in panels:
            bf, bt = p["beat_blocks"]
            if bf is None or bt is None:
                continue
            ov = max(0, min(hi, bt) - max(lo, bf) + 1)
            dist = 0 if ov else min(abs(lo - bt), abs(bf - hi))
            key = (-ov, dist, bt - bf)
            if best_key is None or key < best_key:
                best, best_key = p, key
        assert best is not None
        out[y["id"]] = {"panel_id": best["panel_id"], "overlap_blocks": -best_key[0], "beat_blocks": best["beat_blocks"], "prompt": best["prompt"],
                        "w": best["spec"]["aspect_w"], "h": best["spec"]["aspect_h"], "extreme_closeup": bool(best["spec"].get("is_extreme_closeup"))}
    return out


# --- render -------------------------------------------------------------------------------------------------------

def _gpu(label: str, fn: Any, *args: Any) -> Any:
    d.RUN_LOG = RUN_LOG  # gpu_step reads the module global; keep this run's timing out of D_run_log.jsonl
    return d.gpu_step(label, fn, *args)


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

    which = a.set
    raw_d, det_d, cn_d = _set_dirs(which)
    if which == "ri":
        rows = json.loads((V4 / "ri_prompts.json").read_text())
        items = [(sid, rows[sid]["prompt"], d.D1_PLAN[sid]["wh"], d.cand_seed(sid, 0), d.D1_PLAN[sid]["anchor"], bool(d.D1_PLAN[sid].get("skip_detail")))
                 for sid in d.SID_ORDER]
        picks, _, boxes = d.load_refs()
    else:
        m = lotm_map(which.removeprefix("lotm_"))
        # a sentinel whose block range no planned beat touches has no panel to render: it is scored as a coverage failure, not given a neighbour's image
        items = [(sid, v["prompt"], (v["w"], v["h"]), LOTM_SEED0 + i, None, v["extreme_closeup"]) for i, (sid, v) in enumerate(m.items()) if v["overlap_blocks"] > 0]
        picks, boxes = {}, {}
        (V4 / f"{which}_map.json").write_text(json.dumps({k: {x: y for x, y in v.items() if x != "prompt"} for k, v in m.items()}, indent=1))
        (V4 / f"{which}_prompts.json").write_text(json.dumps({k: v["prompt"] for k, v in m.items()}, indent=1))
    t2i = [RenderJob(prompt=p, out_path=raw_d / f"{sid}.png", width=wh[0], height=wh[1], seed=sd)
           for sid, p, wh, sd, _, _ in items if sid != "s08_elders_kowtow"]
    _gpu(f"step0 t2i {which}", render_t2i_batch, t2i)
    if which == "ri":
        s08 = next(i for i in items if i[0] == "s08_elders_kowtow")
        depth = extract_depth_map(raw_d / "s07_clan_head_prayer.png", cn_d / "s07_hall_depth.png")
        _gpu(f"step0 controlnet {which}", render_controlnet_batch, [ControlNetJob(
            prompt=s08[1], control_image_path=depth, out_path=raw_d / "s08_elders_kowtow.png", width=s08[2][0], height=s08[2][1], seed=s08[3], control_scale=0.38)])
    det_jobs = []
    det_d.mkdir(parents=True, exist_ok=True)
    for sid, p, wh, sd, ak, skip in items:
        raw, det = raw_d / f"{sid}.png", det_d / f"{sid}.png"
        fs = detect_faces(raw)
        if not fs or skip:
            det.write_bytes(raw.read_bytes())
            continue
        best = max(fs, key=lambda f: (f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1]))
        det_jobs.append(DetailJob(
            src_path=raw, out_path=det, face_box=best.raw_box, prompt=d.detail_prompt(sid, p) if which == "ri" else p, seed=sd + 500, strength=0.45,
            anchor_ref_path=picks[ak] if ak else None, anchor_face_box=boxes.get(ak) if ak else None, anchor_blend=0.52))
    _gpu(f"step0 detail {which}", render_face_detail_batch, det_jobs)


# --- score --------------------------------------------------------------------------------------------------------

def cmd_score(a: argparse.Namespace) -> None:
    from scripts.ceiling.ccip_utils import detect_faces
    from scripts.ceiling.style_eval import SENTINEL_CAST_MAP

    ys = d.load_yaml()
    _, refs, _ = d.load_refs()
    res: dict[str, Any] = {"ri": {}, "lotm_old": {}, "lotm_new": {}}
    for sid in d.SID_ORDER:
        exp, fc = SENTINEL_CAST_MAP[sid][0], bool(ys[sid].get("face_check"))
        r = d.eval_image(V4 / "detailed" / f"{sid}.png", exp, fc, refs)
        r["auto"] = d.auto_score(sid, r)
        res["ri"][sid] = r
    for which in ("lotm_old", "lotm_new"):
        for y in _lotm_yaml():
            p = V4 / which / "detailed" / f"{y['id']}.png"
            if p.exists():
                res[which][y["id"]] = {"faces": len(detect_faces(p)), "face_check": bool(y.get("face_check")), "ident_applicable": False}
    (OUT / "Step0_scores.json").write_text(json.dumps(res, indent=1))
    print({k: len(v) for k, v in res.items()})


# --- sheets and report --------------------------------------------------------------------------------------------

GREEN, RED = (60, 130, 70), (140, 50, 50)


def _passed(rec: dict[str, Any] | None, fails: list[str]) -> bool:
    return bool(rec) and not fails and not (rec.get("ident_applicable") and rec.get("ident") != "PASS")


def cmd_sheets(a: argparse.Namespace) -> None:
    sc = json.loads((OUT / "Step0_scores.json").read_text())
    jd = json.loads((OUT / "Step0_judgments.json").read_text()) if (OUT / "Step0_judgments.json").exists() else None
    d1s = json.loads((OUT / "D1_scores.json").read_text())
    c4s = json.loads((OUT / "C4_scores.json").read_text())
    c4j = json.loads((OUT / "C4_judgments.json").read_text())
    d1j = json.loads((OUT / "D1_judgments.json").read_text())
    items = []
    for sid in d.SID_ORDER:
        b_ok = d.d1_pass(d1s, d1j, sid, "baseline")
        c_ok = c4.passed(c4s, c4j, sid, "compiled")
        n_ok = _passed(sc["ri"].get(sid), jd["ri"][sid]) if jd else None
        col = lambda ok: None if ok is None else (GREEN if ok else RED)  # noqa: E731
        items += [(d.V3_DIR / "detailed" / f"{sid}.png", f"{sid[:3]} baseline-v3 faces={d1s[sid]['baseline'].get('faces')}", col(b_ok)),
                  (c4.paths("compiled", sid)[1], f"{sid[:3]} C4 compiled (old code) faces={c4s[sid]['compiled']['faces']}", col(c_ok)),
                  (V4 / "detailed" / f"{sid}.png", f"{sid[:3]} v4_step0 faces={sc['ri'][sid]['faces']} id={sc['ri'][sid].get('ident', '-')}", col(n_ok))]
    d.grid(items, 3, (300, 380), OUT / "Step0_ri_sheet.png")
    litems = []
    for y in _lotm_yaml():
        sid = y["id"]
        for which in ("lotm_old", "lotm_new"):
            r = sc[which].get(sid)
            ok = _passed(r, jd[which][sid]) if (jd and r) else None
            litems.append((V4 / which / "detailed" / f"{sid}.png", f"{sid[:3]} {which.split('_')[1]} faces={r['faces'] if r else '-'}", None if ok is None else (GREEN if ok else RED)))
    d.grid(litems, 2, (380, 380), OUT / "Step0_lotm_sheet.png")
    print("sheets written")


def cmd_report(a: argparse.Namespace) -> None:
    sc = json.loads((OUT / "Step0_scores.json").read_text())
    jd = json.loads((OUT / "Step0_judgments.json").read_text())
    d1s = json.loads((OUT / "D1_scores.json").read_text())
    c4s = json.loads((OUT / "C4_scores.json").read_text())
    c4j = json.loads((OUT / "C4_judgments.json").read_text())
    d1j = json.loads((OUT / "D1_judgments.json").read_text())
    lines = ["| sentinel | baseline-v3 | C4 compiled (old code) | v4_step0 (new) | v4 fail codes |", "|---|---|---|---|---|"]
    tot = {"b": 0, "c": 0, "n": 0}
    for sid in d.SID_ORDER:
        b, c, n = d.d1_pass(d1s, d1j, sid, "baseline"), c4.passed(c4s, c4j, sid, "compiled"), _passed(sc["ri"][sid], jd["ri"][sid])
        tot["b"] += bool(b)
        tot["c"] += bool(c)
        tot["n"] += n
        pf = lambda x: "PASS" if x else "FAIL"  # noqa: E731
        ident = sc["ri"][sid].get("ident") if sc["ri"][sid]["ident_applicable"] else None
        lines.append(f"| {sid} | {pf(b)} | {pf(c)} | {pf(n)} | {','.join(jd['ri'][sid] + ([f'ident(CCIP)'] if ident and ident != 'PASS' else [])) or '-'} |")
    lines.append(f"| RI total | {tot['b']}/14 | {tot['c']}/14 | {tot['n']}/14 | |")
    lines += ["", "| LotM sentinel | old code | new code | old fail codes | new fail codes |", "|---|---|---|---|---|"]
    lt = {"lotm_old": 0, "lotm_new": 0}
    for y in _lotm_yaml():
        sid = y["id"]
        o, n = (_passed(sc[w].get(sid), jd[w][sid]) for w in ("lotm_old", "lotm_new"))
        lt["lotm_old"] += o
        lt["lotm_new"] += n
        lines.append(f"| {sid} | {'PASS' if o else 'FAIL'} | {'PASS' if n else 'FAIL'} | {','.join(jd['lotm_old'][sid]) or '-'} | {','.join(jd['lotm_new'][sid]) or '-'} |")
    lines.append(f"| LotM total | {lt['lotm_old']}/7 | {lt['lotm_new']}/7 | | |")
    log = [json.loads(x) for x in RUN_LOG.read_text().splitlines()] if RUN_LOG.exists() else []
    lines += ["", "| step | seconds |", "|---|---|", *(f"| {r['label']} | {r['seconds']} |" for r in log)]
    txt = "\n".join(lines)
    (OUT / "Step0_report_tables.md").write_text(txt + "\n")
    print(txt)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("ri-prompts", "score", "sheets", "report"):
        sub.add_parser(n)
    r = sub.add_parser("render")
    r.add_argument("--set", required=True, choices=["ri", "lotm_old", "lotm_new"])
    a = ap.parse_args()
    globals()["cmd_" + re.sub("-", "_", a.cmd)](a)


if __name__ == "__main__":
    main()
