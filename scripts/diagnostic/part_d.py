"""Part D renderer-limit experiments (D1 ceiling, D2 attribute binding, D3 shot reliability).

Diagnostic only: no pipeline code is edited, the renderer is frozen to what `scripts/ceiling` uses
(Z-Image-Turbo Q4_K_M, 9 steps, guidance 0, WORLD_STYLE_LEAD, anchor face detailer strength .45/blend .52,
ControlNet depth lock .38 for the hall cut). One GPU job at a time: never run ollama alongside this.

Subcommands are resumable (the runner skips outputs that already exist):
  d1-render --k-from 0 --k-to 3   d1-score   d1-sheets   d1-report
  d2-render [--stage a|b|c]       d2-sheets  d2-report
  d3-render   d3-score   d3-sheets   d3-report      report (compose data/diagnostic/D_renderer_limits.md)
Run from the repo root:  python -m scripts.diagnostic.part_d <subcommand>
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path
from typing import Any

import yaml
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from scripts.ceiling.ccip_utils import ccip_sim, detect_faces, embed_ccip
from scripts.ceiling.style_eval import SENTINEL_CAST_MAP, relative_identity_eval
from scripts.ceiling.world_director import RI_WORLD_BIBLE, WORLD_CHARACTER_SPECS, WORLD_STYLE_LEAD
from scripts.diagnostic.common import OUT, ROOT

SCR = ROOT / "data" / "scratch" / "diagnostic"
YAML_PATH = ROOT / "data/gold/sentinels/ri_ch1.yaml"
V3_DIR = ROOT / "data/scratch/ceiling/sentinels_v3"
PICKS = ROOT / "data/scratch/ceiling/cast_v2/picks.json"
RUN_LOG = OUT / "D_run_log.jsonl"
MARGIN = 0.05  # identical to run_v3_sentinels.DEFAULT_MARGIN
GROUPS = {"fy_body1": "fang_yuan", "fy_body2": "fang_yuan"}
K_DEFAULT = 8

# --- shared plumbing -------------------------------------------------------------------------------------


def gpu_step(label: str, fn, *args, **kw):
    """Run one GPU batch and append wall time and peak torch VRAM to D_run_log.jsonl (the audit trail for timing)."""
    import torch

    torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    res = fn(*args, **kw)
    rec = {
        "label": label,
        "seconds": round(time.time() - t0, 1),
        "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
        "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / 2**30, 2),
        "t": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    RUN_LOG.parent.mkdir(parents=True, exist_ok=True)
    with RUN_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    print("[gpu]", rec, flush=True)
    return res


def font(size: int = 13):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"):
        if Path(p).exists():
            return ImageFont.truetype(p, size=size)
    return ImageFont.load_default()


def load_refs() -> tuple[dict[str, Path], dict[str, Any], dict[str, tuple[int, int, int, int] | None]]:
    picks = {k: ROOT / v for k, v in json.loads(PICKS.read_text()).items()}
    embs, boxes = {}, {}
    for cid, p in picks.items():
        fs = detect_faces(p)
        embs[cid] = embed_ccip(fs[0].crop if fs else Image.open(p).convert("RGB"))
        boxes[cid] = fs[0].raw_box if fs else None
    return picks, embs, boxes


def grid(items: list[tuple[Path | None, str, tuple[int, int, int] | None]], cols: int, cell: tuple[int, int], out: Path) -> Path:
    """Contact sheet: each item is (image, caption, border colour). Missing image renders as an empty tile."""
    cw, ch = cell
    cap = 34
    rows = (len(items) + cols - 1) // cols
    pad = 6
    canvas = Image.new("RGB", (pad + cols * (cw + pad), pad + rows * (ch + cap + pad)), (18, 20, 24))
    d = ImageDraw.Draw(canvas)
    f = font(12)
    for i, (p, label, col) in enumerate(items):
        x = pad + (i % cols) * (cw + pad)
        y = pad + (i // cols) * (ch + cap + pad)
        d.rectangle([x, y, x + cw, y + cap + ch], fill=col or (44, 48, 56))
        d.text((x + 4, y + 3), label, fill=(240, 244, 248), font=f)
        if p and Path(p).exists():
            with Image.open(p) as im:
                fit = ImageOps.contain(im.convert("RGB"), (cw - 4, ch - 4))
            canvas.paste(fit, (x + 2 + (cw - 4 - fit.width) // 2, y + cap + 2 + (ch - 4 - fit.height) // 2))
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    return out


# --- D1: the 14 RI sentinels with hand prompts --------------------------------------------------------------

AFT = "Late-afternoon slanted amber-gold raking sunlight casting long hard slate shadows across dark jagged cliff stone."
SUN = "Blazing bronze-orange late sunset sky behind distant dark mountain peaks, warm crimson rim light."
DUSK = "Deepening blood-red dusk twilight sky with heavy violet-crimson shadows."
TWI = "Dark crimson-and-black final twilight sky with dramatic hard shadows lit by flaring emerald-and-crimson energy."
HALL = "Dim candlelit warm amber-ochre interior of a dark-timber clan ancestral hall at night, deep black ink shadows in the rafters."
CORR = "Warm hanging lantern glow along a dark-timber clan corridor while cool slate-blue spring rain falls outside the eaves."
WIN = "Cool dark slate-blue rain-washed night light from an open wooden lattice window, tiny warm village lantern lights far below."

# sid -> (cast keys, shot + place, light, extra scene clause, (w, h), anchor key or None, skip detailer)
# Why hand-written: the point of D1 is the renderer's ceiling when the director is a careful human. Every field
# the YAML states (gender, age band, robe colour, action, forbidden props) is honoured below; an assert in
# build_prompt checks the robe colour word is actually present.
D1_PLAN: dict[str, dict[str, Any]] = {
    "s01_accuser1": dict(cast=["accuser_male"], shot="Medium-close low-angle shot of a single man on a blood-stained rocky mountain cliff.", light=AFT,
                         extra="He is the only person in frame, misty mountain peaks blurred behind him.", wh=(768, 960), anchor="accuser_male"),
    "s02_accuser4_female": dict(cast=["accuser_female"], shot="Dramatic medium-close shot of a single woman on a jagged rocky cliff plateau.", light=AFT,
                                extra="She is the only person in frame, wind whipping loose strands of her hair.", wh=(768, 960), anchor="accuser_female"),
    "s03_fy_cliff_calm": dict(cast=["fy_body1"], shot="Dramatic low-angle medium-wide shot of a lone man standing on a jagged blood-stained mountain cliff ledge.", light=SUN,
                              extra="Shallow pools of dark red blood on the stone at his feet; a wide loose ring of small distant robed warriors stands far back across the plateau.", wh=(768, 1024), anchor="fy_body1"),
    "s04_fy_laughing": dict(cast=["fy_body1"], shot="Expressive medium close-up of a lone man at the cliff edge above a vast blood-red sunset sky.", light=DUSK,
                            extra="Head thrown slightly back, he laughs wildly with his mouth wide open showing his teeth; nobody else is in frame.", wh=(768, 960), anchor="fy_body1"),
    "s05_crowd_reaction_laugh": dict(cast=[], shot="Medium-wide reverse shot on a dark rocky mountain ridge of five robed Gu Master cultivators in slate-blue, indigo and dark grey robes, in a loose group.", light=DUSK,
                                     extra="They stare wide-eyed with fear, each taking a hesitant step backwards, hands half raised in alarm; the crowd faces the camera.", wh=(896, 768), anchor=None),
    "s06_energy_surge_boom": dict(cast=["fy_body1"], shot="Vertical full-bleed low-angle climax shot on the dark mountain cliff edge: a man at center engulfed by a blinding column of crimson-and-emerald energy.", light=TWI,
                                  extra="Shockwave hurls distant dark silhouettes of robed warriors backwards across the cliff; his green robes whip violently.", wh=(768, 1152), anchor="fy_body1"),
    "s07_clan_head_prayer": dict(cast=["clan_head"], shot="Medium-wide three-quarter shot inside a solemn dark-timber ancestral hall, one man kneeling alone in the foreground.", light=HALL,
                                 extra="Before him stands a tall black-lacquered case of tiered wooden memorial tablets beside smoking copper incense; graying sideburns, eyes shut.", wh=(768, 960), anchor="clan_head"),
    "s08_elders_kowtow": dict(cast=[], shot="Symmetrical one-point-perspective high-angle shot down the central stone aisle of the candlelit dark-timber ancestral hall.", light=HALL,
                              extra="Ten elders in loose white ceremonial robes kneel in two straight columns seen from behind, bowing with foreheads to the floor, behind one kneeling white-haired clan head, all facing the tall black-lacquered memorial shrine on the far wall.", wh=(896, 768), anchor=None),
    "s09_corridor_elder": dict(cast=["elder_1"], shot="Medium shot of one man standing in a traditional dark-wood ancestral temple corridor at night, chatting casually.", light=CORR,
                               extra="His loose ceremonial robes are plain white. He is the only person in frame, rain beyond the open eaves.", wh=(768, 960), anchor="elder_1"),
    "s10_bai_ning_bing_inset": dict(cast=[], shot="Dramatic medium-close portrait emerging from swirling cool white mist, in a vignette inset.", light="Cool pale mist and chiaroscuro night ink lighting.",
                                    extra="A strikingly handsome 15-year-old adolescent boy with shoulder-length glossy silver-white hair, sharp refined pale features, cold ice-blue eyes, an aloof half-smirk, wearing crisp white and ice-blue Chinese cultivation martial robes.", wh=(640, 832), anchor=None),
    "s11_clan_head_window": dict(cast=["clan_head"], shot="Atmospheric interior three-quarter back view inside a third-floor dark wooden garret at night: a man standing beside an open lattice window seen mostly from behind.", light=WIN,
                                 extra="He overlooks rain-slicked dark roofs and warm lit village lanterns below.", wh=(768, 960), anchor=None),
    "s12_reborn_eyes_match_cut": dict(cast=["fy_body2"], shot="Extreme close-up of a youth's eyes only, filling the frame, inside a dark-wood bedroom at an open rainy window.", light=WIN,
                                      extra="Clear dark obsidian eyes of a 15-year-old reflecting small warm golden village lantern lights.", wh=(768, 896), anchor=None, skip_detail=True),
    "s13_young_palms_fist": dict(cast=["fy_body2"], shot="Medium-close three-quarter shot inside a dark-wood bedroom at night beside an open rainy lattice window, framing his hands.", light=WIN,
                                 extra="He holds up both pale soft palms in front of him, fingers slowly curling into a clenched fist, a dark rainy night outside the window.", wh=(768, 896), anchor="fy_body2"),
    "s14_reborn_window": dict(cast=["fy_body2"], shot="Full-figure three-quarter side view inside a dark-wood bedroom, a boy standing right beside a tall open wooden lattice window.", light=WIN,
                              extra="He gazes intently out over the rainy village lantern lights far below, hands at his sides, clear rainy night air outside.", wh=(768, 1024), anchor="fy_body2"),
}
SID_ORDER = list(D1_PLAN)
FACE_RANGE = {  # (min, max) detected faces that count as the intended composition, used by the auto picker only
    "s01_accuser1": (1, 1), "s02_accuser4_female": (1, 1), "s03_fy_cliff_calm": (1, 3), "s04_fy_laughing": (1, 1),
    "s05_crowd_reaction_laugh": (3, 6), "s06_energy_surge_boom": (0, 3), "s07_clan_head_prayer": (1, 1),
    "s08_elders_kowtow": (0, 2), "s09_corridor_elder": (1, 1), "s10_bai_ning_bing_inset": (1, 1),
    "s11_clan_head_window": (0, 1), "s12_reborn_eyes_match_cut": (1, 1), "s13_young_palms_fist": (0, 1), "s14_reborn_window": (1, 1),
}
COLOUR_WORD = {"green": "green", "white": "white", "not_green": "", "any": ""}


def load_yaml() -> dict[str, dict[str, Any]]:
    return {s["id"]: s for s in yaml.safe_load(YAML_PATH.read_text())["sentinels"]}


def clean_action(text: str) -> str:
    """Z-Image-Turbo has no CFG, so a negation ("NOT bearded elder") only plants the thing it forbids; keep positives."""
    keep = [c.strip() for c in text.split(",") if not re.match(r"^(NOT|NO|zero)\b", c.strip(), re.I)]
    return ", ".join(keep)


def cast_clause(key: str) -> str:
    s = WORLD_CHARACTER_SPECS[key]
    return f"{s.age} {s.gender}, {s.face_shape}, {s.hair}, {s.facial_hair}, {s.build}, wearing {s.attire}"


def build_prompt(sid: str, y: dict[str, Any]) -> str:
    p = D1_PLAN[sid]
    cast = "; ".join(cast_clause(k) for k in p["cast"])
    action = clean_action(y["required_action_or_expression"])
    parts = [WORLD_STYLE_LEAD, p["shot"], p["light"], f"{cast}." if cast else "", p["extra"], f"{action}.", f"{RI_WORLD_BIBLE.forbidden_tropes}."]
    prompt = " ".join(x for x in parts if x)
    word = COLOUR_WORD.get(y.get("expected_robe_colour", "any"), "")
    assert not word or word in prompt.lower(), f"{sid}: YAML robe colour '{word}' missing from prompt"
    return prompt


def cand_seed(sid: str, k: int) -> int:
    return 7001 + SID_ORDER.index(sid) + 101 * k  # candidate 0 reuses the v3 seed of the same sentinel


def d1_paths(sid: str, k: int) -> tuple[Path, Path]:
    return SCR / "D1/raw" / f"{sid}_c{k}.png", SCR / "D1/det" / f"{sid}_c{k}.png"


def detail_prompt(sid: str, prompt: str) -> str:
    cast = D1_PLAN[sid]["cast"]
    if not cast:
        return prompt
    s = WORLD_CHARACTER_SPECS[cast[0]]
    return (f"Dark moody crimson-and-ink painterly Korean dark-fantasy webtoon close-up, {s.age} {s.gender}, {s.face_shape}, "
            f"{s.facial_hair}, {s.expression_default}, {D1_PLAN[sid]['light']}")


def cmd_d1_render(a: argparse.Namespace) -> None:
    from scripts.ceiling.zimage_runner import (
        ControlNetJob,
        DetailJob,
        RenderJob,
        extract_depth_map,
        render_controlnet_batch,
        render_face_detail_batch,
        render_t2i_batch,
    )

    ys = load_yaml()
    picks, _, boxes = load_refs()
    ks = range(a.k_from, a.k_to + 1)
    sids = [s for s in SID_ORDER if not a.only or s.split("_")[0] in a.only]
    jobs, cn_jobs = [], []
    for k in ks:
        for sid in sids:
            raw, _ = d1_paths(sid, k)
            w, h = D1_PLAN[sid]["wh"]
            prompt = build_prompt(sid, ys[sid])
            if sid == "s08_elders_kowtow":
                continue
            jobs.append(RenderJob(prompt=prompt, out_path=raw, width=w, height=h, seed=cand_seed(sid, k)))
    gpu_step(f"d1 t2i k{a.k_from}-{a.k_to}", render_t2i_batch, jobs)
    for k in ks:  # s08 locked on the same-index s07 hall depth, exactly as run_v3_sentinels does (scale .38)
        if "s08_elders_kowtow" in sids:
            s07 = d1_paths("s07_clan_head_prayer", k)[0]
            depth = extract_depth_map(s07, SCR / f"D1/control/s07_c{k}_depth.png")
            w, h = D1_PLAN["s08_elders_kowtow"]["wh"]
            cn_jobs.append(ControlNetJob(prompt=build_prompt("s08_elders_kowtow", ys["s08_elders_kowtow"]), control_image_path=depth,
                                         out_path=d1_paths("s08_elders_kowtow", k)[0], width=w, height=h,
                                         seed=cand_seed("s08_elders_kowtow", k), control_scale=0.38))
    if cn_jobs:
        gpu_step(f"d1 controlnet k{a.k_from}-{a.k_to}", render_controlnet_batch, cn_jobs)
    det_jobs = []
    for k in ks:
        for sid in sids:
            raw, det = d1_paths(sid, k)
            fs = detect_faces(raw)
            det.parent.mkdir(parents=True, exist_ok=True)
            if not fs or D1_PLAN[sid].get("skip_detail"):
                if not det.exists():
                    det.write_bytes(raw.read_bytes())
                continue
            best = max(fs, key=lambda f: (f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1]))
            ak = D1_PLAN[sid]["anchor"]
            det_jobs.append(DetailJob(
                src_path=raw, out_path=det, face_box=best.raw_box, prompt=detail_prompt(sid, build_prompt(sid, ys[sid])),
                seed=cand_seed(sid, k) + 500, strength=0.45,
                anchor_ref_path=picks[ak] if ak else None, anchor_face_box=boxes.get(ak) if ak else None, anchor_blend=0.52,
            ))
    if det_jobs:
        gpu_step(f"d1 detail k{a.k_from}-{a.k_to}", render_face_detail_batch, det_jobs)


def eval_image(path: Path, expected: list[str], face_check: bool, refs: dict[str, Any]) -> dict[str, Any]:
    fs = detect_faces(path)
    embs = [embed_ccip(f.crop) for f in fs]
    rec: dict[str, Any] = {"faces": len(fs), "ident_applicable": bool(face_check and expected)}
    if rec["ident_applicable"]:
        rel = relative_identity_eval(embs, expected, refs, margin=MARGIN, identity_groups=GROUPS)
        rec.update(ident=rel["status"], ident_score=rel.get("expected_best_score"), ident_margin=rel.get("margin"), argmax=rel.get("argmax_group"))
    return rec


def auto_score(sid: str, rec: dict[str, Any]) -> float:
    lo, hi = FACE_RANGE[sid]
    ok = lo <= rec["faces"] <= hi
    s = 0.5 if ok else 0.0
    if rec["ident_applicable"]:
        s += (1.0 if rec.get("ident") == "PASS" else 0.0) + float(rec.get("ident_score") or 0.0)
    return round(s, 4) + (0.0 if ok else -0.2 * abs(rec["faces"] - min(max(rec["faces"], lo), hi)))


def cmd_d1_score(a: argparse.Namespace) -> None:
    ys = load_yaml()
    _, refs, _ = load_refs()
    res: dict[str, Any] = {}
    for sid in SID_ORDER:
        exp = SENTINEL_CAST_MAP[sid][0]
        fc = bool(ys[sid].get("face_check"))
        row: dict[str, Any] = {"cands": {}}
        base = V3_DIR / "detailed" / f"{sid}.png"
        row["baseline"] = eval_image(base, exp, fc, refs) if base.exists() else {"missing": True}
        for k in range(K_DEFAULT):
            _, det = d1_paths(sid, k)
            if det.exists():
                r = eval_image(det, exp, fc, refs)
                r["auto"] = auto_score(sid, r)
                row["cands"][str(k)] = r
        if row["cands"]:
            row["auto_pick"] = max(row["cands"], key=lambda c: (row["cands"][c]["auto"], -int(c)))
        res[sid] = row
    (OUT / "D1_scores.json").write_text(json.dumps(res, indent=1))
    print("scored", sum(len(r["cands"]) for r in res.values()), "candidates")


def cmd_d1_sheets(a: argparse.Namespace) -> None:
    scores = json.loads((OUT / "D1_scores.json").read_text())
    for sid in SID_ORDER:
        items = []
        for k in range(K_DEFAULT):
            r = scores[sid]["cands"].get(str(k), {})
            lab = f"c{k} faces={r.get('faces')} id={r.get('ident', '-')}/{r.get('ident_score', '')} auto={r.get('auto')}"
            items.append((d1_paths(sid, k)[1], lab, (60, 40, 40) if str(k) == scores[sid].get("auto_pick") else None))
        b = V3_DIR / "detailed" / f"{sid}.png"
        items.insert(0, (b, f"BASELINE-v3 faces={scores[sid]['baseline'].get('faces')} id={scores[sid]['baseline'].get('ident', '-')}", (40, 40, 80)))
        grid(items, 3, (400, 480), SCR / f"D1/sheets/{sid}.png")
    print("sheets ->", SCR / "D1/sheets")


JUDGE_D1 = OUT / "D1_judgments.json"


def d1_pass(scores: dict[str, Any], judg: dict[str, Any], sid: str, which: str, k: str | None = None) -> bool | None:
    """An image passes when my eye found no failure code AND (where a reference exists) CCIP matched the expected cast."""
    rec = scores[sid]["baseline"] if which == "baseline" else scores[sid]["cands"].get(k or "")
    if not rec or rec.get("missing"):
        return None
    fails = judg[sid]["baseline"] if which == "baseline" else judg[sid]["fails"].get(k or "", ["unjudged"])
    if which == "baseline":
        fails = judg[sid]["baseline"]
    if fails:
        return False
    return not (rec["ident_applicable"] and rec.get("ident") != "PASS")


def cmd_d1_report(a: argparse.Namespace) -> None:
    scores = json.loads((OUT / "D1_scores.json").read_text())
    judg = json.loads(JUDGE_D1.read_text())
    rows, tot = [], {"base": 0, "b1": 0, "b8auto": 0, "b8or": 0}
    for sid in SID_ORDER:
        s = scores[sid]
        pick = s["auto_pick"]
        base = d1_pass(scores, judg, sid, "baseline")
        c0 = d1_pass(scores, judg, sid, "cand", "0")
        ap = d1_pass(scores, judg, sid, "cand", pick)
        orc = any(d1_pass(scores, judg, sid, "cand", k) for k in s["cands"])
        npass = sum(bool(d1_pass(scores, judg, sid, "cand", k)) for k in s["cands"])
        for key, v in (("base", base), ("b1", c0), ("b8auto", ap), ("b8or", orc)):
            tot[key] += bool(v)
        rows.append({"id": sid, "baseline": base, "best_of_1": c0, "auto_pick": pick, "best_of_8_auto": ap, "best_of_8_oracle": orc,
                     "cands_passing": f"{npass}/{len(s['cands'])}", "baseline_fails": judg[sid]["baseline"],
                     "pick_fails": judg[sid]["fails"].get(pick, []), "c0_fails": judg[sid]["fails"].get("0", [])})
    out = {"n": len(SID_ORDER), "totals": tot, "rows": rows}
    (OUT / "D1_results.json").write_text(json.dumps(out, indent=1))
    mark = lambda v: {True: (60, 130, 70), False: (140, 50, 50), None: (90, 90, 96)}[v]  # noqa: E731
    items = []
    for r in rows:
        sid = r["id"]
        items += [
            (V3_DIR / "detailed" / f"{sid}.png", f"{sid[:3]} baseline-v3 {'PASS' if r['baseline'] else 'FAIL'}", mark(r["baseline"])),
            (d1_paths(sid, 0)[1], f"{sid[:3]} best-of-1 (c0) {'PASS' if r['best_of_1'] else 'FAIL'}", mark(r["best_of_1"])),
            (d1_paths(sid, int(r["auto_pick"]))[1], f"{sid[:3]} best-of-8 (c{r['auto_pick']}) {'PASS' if r['best_of_8_auto'] else 'FAIL'}", mark(r["best_of_8_auto"])),
        ]
    grid(items, 3, (230, 280), OUT / "D1_ceiling_sheet.png")
    print(json.dumps(out["totals"]), "of", out["n"])


# --- D2: attribute binding ---------------------------------------------------------------------------------

D2_PAIRS = [  # (left person, left attire, right person, right attire)
    ("a young man", "a plain white linen robe with wide sleeves", "a young man", "a black silk robe with wide sleeves"),
    ("a woman", "a deep crimson silk dress with long sleeves", "a man", "a deep forest-green wide-sleeved robe"),
    ("a man", "an indigo-blue wide-sleeved robe", "a woman", "a saffron-yellow layered silk dress"),
    ("an old man", "a black hooded cloak over dark trousers", "an old man", "a spotless white long robe"),
    ("a man", "a long grey cultivation robe with wide sleeves", "a man", "a short brown leather jerkin with bare forearms"),
    ("a woman", "a pale sky-blue dress", "a woman", "a dark purple dress"),
    ("a teenage boy", "a pale grey cotton sleeping tunic", "a middle-aged man", "an ornate white ceremonial robe with silver trim"),
    ("a man", "a bright orange monk robe", "a man", "a dark blue scholar robe"),
    ("a woman", "a white robe with a red sash", "a man", "a black robe with a gold sash"),
    ("a man", "a green robe", "a man", "a red robe"),
]
D2_SEEDS = (8101, 8202)
D2_WH = (1024, 768)


def d2_prompts(i: int) -> tuple[str, str, str]:
    la, lat, ra, rat = D2_PAIRS[i]
    scene = "in a lantern-lit stone courtyard at dusk"
    single = (f"{WORLD_STYLE_LEAD} Medium-wide shot of two people standing side by side with a clear gap between them {scene}, "
              f"both fully visible from head to knees. On the left stands {la} wearing {lat}. On the right stands {ra} wearing {rat}.")
    left = f"{WORLD_STYLE_LEAD} A single person, {la} wearing {lat}, standing {scene}, medium shot."
    right = f"{WORLD_STYLE_LEAD} A single person, {ra} wearing {rat}, standing {scene}, medium shot."
    return single, left, right


def d2_path(cond: str, i: int, s: int) -> Path:
    return SCR / f"D2/{cond}/p{i:02d}_s{s}.png"


def person_boxes(img_path: Path) -> tuple[list[tuple[int, int, int, int]], str]:
    """Two person regions (x0,y0,x1,y1 of a head-to-bottom column) from the two largest detected faces, else halves."""
    with Image.open(img_path) as im:
        w, h = im.size
    fs = sorted(sorted(detect_faces(img_path), key=lambda f: -(f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1]))[:2], key=lambda f: f.raw_box[0])
    if len(fs) == 2:
        mid = ((fs[0].raw_box[0] + fs[0].raw_box[2]) // 2 + (fs[1].raw_box[0] + fs[1].raw_box[2]) // 2) // 2
        out = []
        for j, f in enumerate(fs):
            x0, y0, x1, y1 = f.raw_box
            fw, fh = x1 - x0, y1 - y0
            cx = (x0 + x1) // 2
            lo = max(0, cx - int(1.9 * fw))
            hi = min(w, cx + int(1.9 * fw))
            # the shared boundary is the midpoint between the two face centres, so the masks never overlap
            out.append((lo if j == 0 else max(lo, mid), max(0, y0 - int(0.6 * fh)), min(hi, mid) if j == 0 else hi, h))
        return out, "faces"
    return [(0, 0, int(w * 0.49), h), (int(w * 0.51), 0, w, h)], f"halves(faces={len(fs)})"


def inpaint_batch(jobs: list[dict[str, Any]]) -> None:
    """Per-person inpaint via diffusers' ZImageInpaintPipeline with the same frozen transformer/VAE/9 steps/guidance 0."""
    import gc

    import torch
    from diffusers import ZImageInpaintPipeline

    from scripts.ceiling import zimage_runner as zr

    pending = [j for j in jobs if not j["out"].exists()]
    if not pending:
        return
    root = zr.model_dir()
    prompts = [r["prompt"] for j in pending for r in j["regions"]]
    embeds = zr.encode_prompts(prompts, root=root)
    transformer, vae, scheduler = zr._load_transformer_and_vae(root)
    pipe = ZImageInpaintPipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None, transformer=transformer)
    n = 0
    for j in pending:
        img = Image.open(j["src"]).convert("RGB")
        w, h = img.size
        for r in j["regions"]:
            x0, y0, x1, y1 = r["box"]
            mask = Image.new("L", (w, h), 0)
            ImageDraw.Draw(mask).rectangle([x0, y0, x1, y1], fill=255)
            mask = mask.filter(ImageFilter.GaussianBlur(radius=10))
            gen = torch.Generator("cuda").manual_seed(int(j["seed"]) + n)
            img = pipe(prompt_embeds=[embeds[n].to("cuda")], image=img, mask_image=mask, strength=r.get("strength", 0.85),
                       height=h, width=w, num_inference_steps=zr.STEPS, guidance_scale=zr.GUIDANCE, generator=gen).images[0]
            n += 1
        j["out"].parent.mkdir(parents=True, exist_ok=True)
        img.save(j["out"])
        print("[inpaint]", j["out"].name, flush=True)
    del pipe, transformer, vae
    gc.collect()
    torch.cuda.empty_cache()


def cmd_d2_render(a: argparse.Namespace) -> None:
    from scripts.ceiling.zimage_runner import (
        DetailJob,
        RenderJob,
        render_face_detail_batch,
        render_t2i_batch,
    )

    stages = a.stage or ["a", "b", "c"]
    if "a" in stages:
        jobs = [RenderJob(prompt=d2_prompts(i)[0], out_path=d2_path("a", i, s), width=D2_WH[0], height=D2_WH[1], seed=s + i)
                for i in range(10) for s in D2_SEEDS]
        gpu_step("d2 (a) single prompt", render_t2i_batch, jobs)
    meta_path = OUT / "D2_regions.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    if "b" in stages:
        ij = []
        for i in range(10):
            for s in D2_SEEDS:
                boxes, how = person_boxes(d2_path("a", i, s))
                meta[f"p{i:02d}_s{s}"] = {"boxes": boxes, "source": how}
                _, lp, rp = d2_prompts(i)
                ij.append(dict(src=d2_path("a", i, s), out=d2_path("b", i, s), seed=s + i + 17,
                               regions=[dict(box=boxes[0], prompt=lp), dict(box=boxes[1], prompt=rp)]))
        gpu_step("d2 (b) per-person inpaint", inpaint_batch, ij)
        meta_path.write_text(json.dumps(meta, indent=1))
    if "c" in stages:
        # DetailJob crops a square 1.9x the box it is given; handing it a head-plus-torso box instead of a face box
        # makes the existing face detailer re-denoise the attire too. Left person first, then right on its output.
        for pass_i, key in enumerate(("L", "R")):
            jobs = []
            for i in range(10):
                for s in D2_SEEDS:
                    m = meta.get(f"p{i:02d}_s{s}") or {"boxes": person_boxes(d2_path("a", i, s))[0]}
                    fs = sorted(sorted(detect_faces(d2_path("a", i, s)), key=lambda f: -(f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1]))[:2], key=lambda f: f.raw_box[0])
                    if len(fs) == 2:
                        x0, y0, x1, y1 = fs[pass_i].raw_box
                    else:
                        bx = m["boxes"][pass_i]
                        x0, y0, x1, y1 = bx[0] + (bx[2] - bx[0]) // 3, bx[1] + 60, bx[2] - (bx[2] - bx[0]) // 3, bx[1] + 200
                    fw, fh = x1 - x0, y1 - y0
                    box = (max(0, int(x0 - 0.1 * fw)), max(0, int(y0 - 0.1 * fh)), int(x1 + 0.1 * fw), int(y1 + 1.3 * fh))
                    _, lp, rp = d2_prompts(i)
                    src = d2_path("a", i, s) if pass_i == 0 else SCR / f"D2/c_tmp/p{i:02d}_s{s}.png"
                    out = SCR / f"D2/c_tmp/p{i:02d}_s{s}.png" if pass_i == 0 else d2_path("c", i, s)
                    jobs.append(DetailJob(src_path=src, out_path=out, face_box=box, prompt=lp if pass_i == 0 else rp,
                                          seed=s + i + 700 + pass_i, strength=0.55))
            gpu_step(f"d2 (c) face+attire detailer {key}", render_face_detail_batch, jobs)


def cmd_d2_sheets(a: argparse.Namespace) -> None:
    for i in range(10):
        items = []
        for s in D2_SEEDS:
            for cond, name in (("a", "single"), ("b", "inpaint"), ("c", "detailer")):
                _la, lat, _ra, rat = D2_PAIRS[i]
                items.append((d2_path(cond, i, s), f"p{i:02d} s{s} ({name}) L:{lat[:22]} | R:{rat[:22]}", None))
        grid(items, 3, (500, 380), SCR / f"D2/sheets/p{i:02d}.png")
    print("sheets ->", SCR / "D2/sheets")


JUDGE_D2 = OUT / "D2_judgments.json"


def cmd_d2_report(a: argparse.Namespace) -> None:
    """judgments: {"p00_s8101": {"a": ["ok","leak"], "b": [...], "c": [...]}} one entry per person (left,right):
    ok = shows exactly its own attire; leak = wears the other person's colour/garment or a blend; miss = person absent/merged."""
    j = json.loads(JUDGE_D2.read_text())
    out: dict[str, Any] = {}
    for cond, name in (("a", "single prompt"), ("b", "per-person inpaint"), ("c", "per-person face+attire detailer")):
        persons = [v for e in j.values() for v in e.get(cond, [])]
        imgs = [e[cond] for e in j.values() if cond in e]
        out[cond] = {"name": name, "persons": len(persons), "ok": persons.count("ok"), "leak": persons.count("leak"), "miss": persons.count("miss"),
                     "images": len(imgs), "images_both_ok": sum(all(p == "ok" for p in e) for e in imgs)}
    (OUT / "D2_results.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out))


# --- D3: shot reliability ----------------------------------------------------------------------------------

D3_LIGHT = "Dim dramatic sunset light with warm crimson rim light."
D3_TYPES: dict[str, dict[str, Any]] = {
    "single_cu": dict(wh=(768, 960), cast=["fy_body1"], anchor="fy_body1", exp_faces=(1, 1),
                      text="Close-up portrait of a single man, face and shoulders filling the frame, the collar of his tattered deep green robe visible, on a rocky cliff at sunset. {cast0}."),
    "single_ms": dict(wh=(768, 960), cast=["fy_body1"], anchor="fy_body1", exp_faces=(1, 1),
                      text="Medium shot of a single man from the waist up standing on a rocky mountain cliff at sunset, his tattered deep green robes visible. {cast0}."),
    "two_shot": dict(wh=(896, 768), cast=["fy_body1", "clan_head"], anchor="fy_body1", exp_faces=(2, 2),
                     text="Medium two-shot of two men standing side by side facing the camera on a stone terrace at sunset. On the left: {cast0}. On the right: {cast1}."),
    "ots": dict(wh=(896, 768), cast=["fy_body1"], anchor="fy_body1", exp_faces=(1, 1),
                text="Over-the-shoulder shot: in the left foreground the back of a woman's head and shoulder in crimson and off-white robes is out of focus; across from her, in sharp focus, stands a man facing the camera on a rocky cliff at sunset: {cast0}."),
    "crowd_wide": dict(wh=(1024, 768), cast=[], anchor=None, exp_faces=(0, 99),
                       text="Wide shot of a crowd of about twenty robed cultivators in slate-blue, indigo and dark grey Chinese cultivation robes, standing close together on a rocky mountain cliff plateau at sunset, seen from behind and the side."),
    "establishing": dict(wh=(1024, 768), cast=[], anchor=None, exp_faces=(0, 0),
                         text="Wide establishing landscape of an ancient mountain village of dark-timber houses with tiled roofs and glowing lanterns beneath towering jagged peaks at night in spring rain, empty of people."),
}
D3_N = 8


def d3_prompt(t: str) -> str:
    d = D3_TYPES[t]
    cl = {f"cast{i}": cast_clause(k) for i, k in enumerate(d["cast"])}
    return f"{WORLD_STYLE_LEAD} {D3_LIGHT} " + d["text"].format(**cl) + f" {RI_WORLD_BIBLE.forbidden_tropes}."


def d3_paths(t: str, k: int) -> tuple[Path, Path]:
    return SCR / f"D3/raw/{t}_{k}.png", SCR / f"D3/det/{t}_{k}.png"


def cmd_d3_render(a: argparse.Namespace) -> None:
    from scripts.ceiling.zimage_runner import (
        DetailJob,
        RenderJob,
        render_face_detail_batch,
        render_t2i_batch,
    )

    picks, _, boxes = load_refs()
    types = a.types or list(D3_TYPES)
    gpu_step("d3 t2i", render_t2i_batch, [RenderJob(prompt=d3_prompt(t), out_path=d3_paths(t, k)[0], width=D3_TYPES[t]["wh"][0],
                                                    height=D3_TYPES[t]["wh"][1], seed=9000 + 100 * list(D3_TYPES).index(t) + k)
                                          for t in types for k in range(D3_N)])
    det_jobs = []
    for t in types:
        for k in range(D3_N):
            raw, det = d3_paths(t, k)
            det.parent.mkdir(parents=True, exist_ok=True)
            fs = detect_faces(raw)
            ak = D3_TYPES[t]["anchor"]
            if not fs or not ak:
                if not det.exists():
                    det.write_bytes(raw.read_bytes())
                continue
            best = max(fs, key=lambda f: (f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1]))
            s = WORLD_CHARACTER_SPECS[D3_TYPES[t]["cast"][0]]
            det_jobs.append(DetailJob(src_path=raw, out_path=det, face_box=best.raw_box, seed=9500 + 100 * list(D3_TYPES).index(t) + k, strength=0.45,
                                      prompt=f"Dark moody crimson-and-ink painterly Korean dark-fantasy webtoon close-up, {s.age} {s.gender}, {s.face_shape}, {s.facial_hair}, {s.expression_default}, {D3_LIGHT}",
                                      anchor_ref_path=picks[ak], anchor_face_box=boxes.get(ak), anchor_blend=0.48))
    if det_jobs:
        gpu_step("d3 detail", render_face_detail_batch, det_jobs)


def cmd_d3_score(a: argparse.Namespace) -> None:
    _, refs, _ = load_refs()
    res: dict[str, Any] = {}
    for t, d in D3_TYPES.items():
        rows = []
        for k in range(D3_N):
            p = d3_paths(t, k)[1]
            fs = detect_faces(p)
            embs = [embed_ccip(f.crop) for f in fs]
            rec: dict[str, Any] = {"k": k, "faces": len(fs)}
            lo, hi = d["exp_faces"]
            rec["faces_ok"] = lo <= len(fs) <= hi
            if t == "two_shot":
                groups = []
                for e in embs:
                    sc = {c: ccip_sim(e, refs[c]) for c in ("fy_body1", "clan_head", "accuser_female", "accuser_male", "elder_1")}
                    groups.append(max(sc, key=sc.get))
                rec["argmax_per_face"] = groups
                rec["ident"] = "PASS" if len(fs) == 2 and "fy_body1" in groups and "clan_head" in groups else "FAIL"
            elif d["cast"]:
                rel = relative_identity_eval(embs, d["cast"], refs, margin=MARGIN, identity_groups=GROUPS)
                rec.update(ident=rel["status"], ident_score=rel.get("expected_best_score"), ident_margin=rel.get("margin"))
            else:
                rec["ident"] = "N/A"
            rows.append(rec)
        res[t] = rows
    (OUT / "D3_scores.json").write_text(json.dumps(res, indent=1))
    print("D3 scored")


def cmd_d3_sheets(a: argparse.Namespace) -> None:
    sc = json.loads((OUT / "D3_scores.json").read_text())
    for t in D3_TYPES:
        items = [(d3_paths(t, k)[1], f"{t} #{k} faces={sc[t][k]['faces']} id={sc[t][k]['ident']}/{sc[t][k].get('ident_score', '')}", None) for k in range(D3_N)]
        grid(items, 4, (400, 440), SCR / f"D3/sheets/{t}.png")
    print("sheets ->", SCR / "D3/sheets")


JUDGE_D3 = OUT / "D3_judgments.json"


def cmd_d3_report(a: argparse.Namespace) -> None:
    """judgments: {type: {"<k>": ["attire", "must_not_show", "shot", "extra_person"]}} failure codes from my eye; absent = clean."""
    sc = json.loads((OUT / "D3_scores.json").read_text())
    j = json.loads(JUDGE_D3.read_text())
    out: dict[str, Any] = {}
    for t in D3_TYPES:
        n = ident_ok = attire_ok = mns_ok = shot_ok = allpass = 0
        for k in range(D3_N):
            codes = j.get(t, {}).get(str(k), [])
            r = sc[t][k]
            n += 1
            i_ok = r["ident"] in ("PASS", "N/A")
            ident_ok += i_ok
            attire_ok += "attire" not in codes
            mns_ok += "must_not_show" not in codes and "extra_person" not in codes
            shot_ok += "shot" not in codes
            allpass += i_ok and not any(c in codes for c in ("attire", "must_not_show", "extra_person"))
        out[t] = dict(n=n, identity=ident_ok, attire=attire_ok, must_not_show=mns_ok, shot_type=shot_ok, pass_all=allpass,
                      ident_applicable=("N/A" if sc[t][0]["ident"] == "N/A" else "yes"))
    (OUT / "D3_results.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out))


# --- composed report ---------------------------------------------------------------------------------------


def cmd_report(a: argparse.Namespace) -> None:
    def load(n: str) -> Any:
        p = OUT / n
        return json.loads(p.read_text()) if p.exists() else None

    lines = ["# D renderer limits (Part D)", "",
         "Frozen renderer: Z-Image-Turbo Q4_K_M, 9 steps, guidance 0, WORLD_STYLE_LEAD, zero-LoRA anchor face detailer "
         "(strength .45, blend .52), ControlNet depth .38 for the hall cut. Judge: CCIP + YOLO face count (auto) plus my own "
         "reading of every image (no VLM: ollama was not allowed). 0/0 = FAIL. Timing and peak VRAM: `data/diagnostic/D_run_log.jsonl`.", ""]
    d1 = load("D1_results.json")
    lines.append("## D1 ceiling (14 RI sentinels, hand prompts)")
    if d1:
        t, n = d1["totals"], d1["n"]
        lines += ["| column | pass | rate |", "|---|---|---|",
              f"| baseline-v3 (engine prompts, existing render) | {t['base']}/{n} | {t['base'] / n:.0%} |",
              f"| hand prompt, best-of-1 (candidate 0) | {t['b1']}/{n} | {t['b1'] / n:.0%} |",
              f"| hand prompt, best-of-8 picked by auto score (CCIP + face count) | {t['b8auto']}/{n} | {t['b8auto'] / n:.0%} |",
              f"| hand prompt, best-of-8 oracle (any of 8 passes my read) | {t['b8or']}/{n} | {t['b8or'] / n:.0%} |", "",
              "Contact sheet: `data/diagnostic/D1_ceiling_sheet.png` (rows = sentinels; columns baseline-v3 | best-of-1 | best-of-8). Per-sentinel: `D1_results.json`.", "",
              "| sentinel | baseline | best-of-1 | best-of-8 auto | oracle | candidates passing | best-of-1 fail codes | auto-pick fail codes |", "|---|---|---|---|---|---|---|---|"]
        yn = lambda v: "PASS" if v else "FAIL"  # noqa: E731
        for r in d1["rows"]:
            lines.append(f"| {r['id']} | {yn(r['baseline'])} | {yn(r['best_of_1'])} | {yn(r['best_of_8_auto'])} | {yn(r['best_of_8_oracle'])} | {r['cands_passing']} | {','.join(r['c0_fails']) or '-'} | {','.join(r['pick_fails']) or '-'} |")
    else:
        lines.append("NOT RUN")
    lines += ["", "## D2 attribute binding (10 two-person prompts x 2 seeds = 20 images, 40 person judgements per condition)"]
    d2 = load("D2_results.json")
    if d2:
        lines += ["| condition | persons ok | leak | miss | leak rate | images with both persons ok |", "|---|---|---|---|---|---|"]
        for c in ("a", "b", "c"):
            r = d2.get(c)
            if r:
                lines.append(f"| ({c}) {r['name']} | {r['ok']}/{r['persons']} | {r['leak']}/{r['persons']} | {r['miss']}/{r['persons']} | {(r['leak'] / r['persons']) if r['persons'] else 0:.0%} | {r['images_both_ok']}/{r['images']} |")
    else:
        lines.append("NOT RUN")
    lines += ["", "## D3 shot reliability (8 samples per shot type)"]
    d3 = load("D3_results.json")
    if d3:
        lines += ["| shot type | identity | attire | must_not_show | shot type achieved | pass (identity+attire+must_not_show) |", "|---|---|---|---|---|---|"]
        for t, r in d3.items():
            idt = f"{r['identity']}/{r['n']}" if r["ident_applicable"] == "yes" else "n/a (no named cast)"
            lines.append(f"| {t} | {idt} | {r['attire']}/{r['n']} | {r['must_not_show']}/{r['n']} | {r['shot_type']}/{r['n']} | {r['pass_all']}/{r['n']} |")
    else:
        lines.append("NOT RUN")
    extra = OUT / "D_renderer_notes.md"
    if extra.exists():
        lines += ["", extra.read_text()]
    (OUT / "D_renderer_limits.md").write_text("\n".join(lines) + "\n")
    print("wrote D_renderer_limits.md")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("d1-render")
    p.add_argument("--k-from", type=int, default=0)
    p.add_argument("--k-to", type=int, default=K_DEFAULT - 1)
    p.add_argument("--only", nargs="*", default=[])
    sub.add_parser("d1-score")
    sub.add_parser("d1-sheets")
    sub.add_parser("d1-report")
    p = sub.add_parser("d2-render")
    p.add_argument("--stage", nargs="*", choices=["a", "b", "c"])
    sub.add_parser("d2-sheets")
    sub.add_parser("d2-report")
    p = sub.add_parser("d3-render")
    p.add_argument("--types", nargs="*", choices=list(D3_TYPES))
    sub.add_parser("d3-score")
    sub.add_parser("d3-sheets")
    sub.add_parser("d3-report")
    sub.add_parser("report")
    a = ap.parse_args()
    globals()["cmd_" + a.cmd.replace("-", "_")](a)


if __name__ == "__main__":
    main()
