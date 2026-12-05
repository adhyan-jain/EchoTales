"""Part E shot grammar: reference analysis table and the RI s1 grammar test (frozen renderer, same seeds).

Diagnostic only: no pipeline code is edited. The renderer, detailer, refs and judge harness are imported from
`scripts.diagnostic.part_d`, which freezes them to what `scripts/ceiling` uses (Z-Image-Turbo Q4_K_M, 9 steps, guidance 0,
anchor face detailer .45 / blend .52). One GPU job at a time: never run ollama alongside this.

  python -m scripts.diagnostic.part_e ref-report     # E_shot_grammar.md (no GPU)
  python -m scripts.diagnostic.part_e render         # 12 grammar + 12 control images (GPU, resumable)
  python -m scripts.diagnostic.part_e score          # CCIP + face count -> E_scores.json
  python -m scripts.diagnostic.part_e sheets         # contact sheets -> E_grammar_sheet.png
  python -m scripts.diagnostic.part_e report         # E_grammar_test.md (needs E_judgments.json from a human read)
Run from the repo root.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.ceiling.ccip_utils import ccip_sim, detect_faces, embed_ccip
from scripts.ceiling.style_eval import relative_identity_eval
from scripts.ceiling.world_director import RI_WORLD_BIBLE, WORLD_STYLE_LEAD
from scripts.diagnostic.common import OUT
from scripts.diagnostic.part_d import (
    AFT,
    DUSK,
    GROUPS,
    MARGIN,
    SCR,
    SUN,
    TWI,
    cast_clause,
    gpu_step,
    grid,
    load_refs,
)

ESCR = SCR / "E"  # data/scratch/diagnostic/E (images never committed)

# --- reference analysis: hand-labelled shots of the owner's LotM donghua clip ---------------------------------------
# Why hand labels: the anime-face YOLO fired on 1 of 202 frames of this clip (dark painterly light, partial faces) and
# ffmpeg scene detection at 0.15 found 19 cuts where a read of the 1 fps sheet finds 33 (dissolves and flare cuts are
# under-detected), so type, people count and cut count are my own read of the frames. t = start second in the file; the
# first 8 s are a browser window and are excluded (clip is a screen recording of a stream, 58.6 s, 1280x720).
# type: ECU extreme close-up (eye, hand), CU close-up, MS medium or wide with a person, ESTAB establishing (no person),
# INSERT object detail, INSET vignette panel, ABSTRACT flash or burst, VFX effect wide. people = distinct people in frame.
REF_SHOTS: list[tuple[int, str, int]] = [
    (10, "ECU", 1), (12, "CU", 1), (14, "VFX", 0), (18, "MS", 1), (19, "ABSTRACT", 0), (20, "INSERT", 0), (21, "INSERT", 0),
    (22, "INSERT", 0), (24, "ABSTRACT", 0), (25, "ECU", 1), (26, "ESTAB", 0), (29, "ESTAB", 0), (32, "INSERT", 0), (33, "CU", 1),
    (35, "INSERT", 0), (36, "INSERT", 0), (37, "MS", 1), (38, "CU", 1), (40, "INSERT", 0), (41, "ECU", 1), (43, "CU", 1),
    (44, "CU", 1), (45, "INSET", 0), (46, "INSET", 0), (47, "INSET", 0), (48, "INSET", 1), (49, "INSET", 1), (50, "CU", 1),
    (51, "ECU", 1), (52, "MS", 1), (55, "MS", 1), (56, "INSERT", 0), (57, "MS", 1),
]
REF_SPAN_S = 50.0  # 8 s to 58 s


def ref_summary(shots: list[tuple[int, str, int]] = REF_SHOTS, span_s: float = REF_SPAN_S) -> dict[str, Any]:
    """Shot-type mix, cuts per 10 s and single-vs-multi-subject share from a labelled shot list (pure, tested)."""
    n = len(shots)
    types = Counter(t for _, t, _ in shots)
    people = Counter(min(p, 2) for _, _, p in shots)
    with_person = [s for s in shots if s[2] >= 1]
    close = [s for s in with_person if s[1] in ("ECU", "CU")]
    return {
        "shots": n,
        "cuts_per_10s": round(n / span_s * 10, 1),
        "mean_shot_s": round(span_s / n, 2) if n else 0.0,
        "types": dict(types),
        "people": {"0": people.get(0, 0), "1": people.get(1, 0), "2+": people.get(2, 0)},
        "person_shots": len(with_person),
        "person_shots_close": len(close),
        "single_subject_share_of_person_shots": round(sum(1 for s in with_person if s[2] == 1) / len(with_person), 2) if with_person else 0.0,
    }


def cmd_ref_report(a: argparse.Namespace) -> None:
    s = ref_summary()
    t = s["types"]
    n = s["shots"]
    face_sizes = Counter(ty for _, ty, p in REF_SHOTS if p >= 1)
    lines = [
        "# E shot grammar (Part E1)", "",
        "## Reference availability",
        "The owner's commercial reference IS available: the official Lord of the Mysteries anime, episode 1 opening, a 58.6 s screen "
        "recording at `/home/adhyan/2026-11-20 19-04-38.mp4` (outside the repo, never committed; contact sheets of it are under "
        "`data/scratch/reference/lotm_anime/`). The first 8 s are a browser window, so the analysed span is 8 s to 58 s (50 s). "
        "It is one scene with one protagonist alone in a room, so its single-subject share is a property of this scene, not a "
        "general law of donghua; a crowd or dialogue scene would show more people per frame. Nothing here covers manhua or "
        "manhwa pacing in seconds (there is no clock), only the RI manhua reference notes below.", "",
        "## Method and its limits",
        "- Shots, shot types, people per frame and face-size class are my own hand labels of a 1 fps contact sheet (`REF_SHOTS` in "
        "`scripts/diagnostic/part_e.py`, start second per shot). One reader, not blind.",
        "- Automatic checks failed on this clip, so they are not used for the numbers: the anime-face YOLO found a face in 1 of 202 "
        "frames sampled at 4 fps (0.5%, dark painterly light and partial faces); ffmpeg scene detection found 19 cuts at threshold 0.15 "
        "and 116 at 0.05 (flicker and flare), against 33 by hand. The hand count is the reported one; treat it as +-3.", "",
        "## Shot grammar table (clip, 8 s to 58 s)",
        "| measure | value | denominator |", "|---|---|---|",
        f"| shots | {n} | 50 s |",
        f"| cuts per 10 s | {s['cuts_per_10s']} | 50 s |",
        f"| mean shot length | {s['mean_shot_s']} s | {n} shots |",
        f"| extreme close-up (eye, hand, wound) | {t.get('ECU', 0)}/{n} ({t.get('ECU', 0) / n:.0%}) | shots |",
        f"| close-up (face, hand on body) | {t.get('CU', 0)}/{n} ({t.get('CU', 0) / n:.0%}) | shots |",
        f"| medium or wide with a person | {t.get('MS', 0)}/{n} ({t.get('MS', 0) / n:.0%}) | shots |",
        f"| object insert | {t.get('INSERT', 0)}/{n} ({t.get('INSERT', 0) / n:.0%}) | shots |",
        f"| inset vignette panel (flash-back, imagined) | {t.get('INSET', 0)}/{n} ({t.get('INSET', 0) / n:.0%}) | shots |",
        f"| establishing wide, no person | {t.get('ESTAB', 0)}/{n} ({t.get('ESTAB', 0) / n:.0%}) | shots |",
        f"| effect wide or abstract flash | {t.get('VFX', 0) + t.get('ABSTRACT', 0)}/{n} ({(t.get('VFX', 0) + t.get('ABSTRACT', 0)) / n:.0%}) | shots |",
        f"| shots with no person | {s['people']['0']}/{n} ({s['people']['0'] / n:.0%}) | shots |",
        f"| shots with exactly one person | {s['people']['1']}/{n} ({s['people']['1'] / n:.0%}) | shots |",
        f"| shots with two or more people | {s['people']['2+']}/{n} ({s['people']['2+'] / n:.0%}) | shots |",
        f"| single-subject share of shots that show a person | {s['person_shots']}/{s['person_shots']} (100%) | {s['person_shots']} person shots |",
        f"| ECU+CU share of shots that show a person | {s['person_shots_close']}/{s['person_shots']} ({s['person_shots_close'] / s['person_shots']:.0%}) | {s['person_shots']} person shots |",
        "",
        "## Face-size distribution (person shots only, face height as share of frame height, by eye)",
        "| class | face height | shots |", "|---|---|---|",
        f"| extreme close-up | over 40% | {face_sizes.get('ECU', 0)}/{s['person_shots']} |",
        f"| close-up | 20-40% | {face_sizes.get('CU', 0)}/{s['person_shots']} |",
        f"| medium or wide | under 20% or no face (back of head, silhouette) | {face_sizes.get('MS', 0)}/{s['person_shots']} |",
        f"| inset vignette | small, inside a frame within the frame | {face_sizes.get('INSET', 0)}/{s['person_shots']} |",
        "",
        "## What the reference does (visible in the frames)",
        "1. It never shows two people in one frame in this scene; every person shot is one subject, and 10 of 17 are close or extreme close.",
        "2. Faces are partial (half in shadow, one eye, back of head, reflection in a mirror), which removes the face-identity burden.",
        "3. Two empty establishing wides (the attic, the red-moon city with a date card) each open a location; none is used as filler.",
        "4. About 40% of shots are object inserts or insets (blood, revolver, notebook, flash-back vignettes), at a pace of about 6.6 cuts per 10 s.",
        "5. Imagined or remembered content is boxed as an inset with a blurred border, never staged in the room.", "",
        "## RI manhua reference (from `docs/results/MANHWA_DIRECTING_PATTERNS.md`, 179 slices of RI ch1, read by Opus 2026-11-27)",
        "- The cliff siege (slices 6-37, the same scene as our s1) turns the anonymous besiegers into five or more individual accusers, each with a "
        "close-up and a grudge line, plus a tall full-body hero shot and three inserts (blood drop, whipping hair, eye extreme close-up).",
        "- Peak beats get 3-5 panels (shout, face, reaction, insert); exposition shrinks to captions.",
        "- Crowds appear only as wide strips or SFX spreads, not as a hero-and-crowd group portrait.", "",
        "## Our own gold: RI ch1 s1 (`data/gold/breakdowns/ri_ch01_s1.json`)",
        "- 31 blocks, 5 beats, 10 utterances, 7 speaker slots (4 accusers, 3 crowd speakers) plus Fang Yuan, who has 3 lines (one poem, two thoughts).",
        "- Beat 1 accusers, beat 2 turn and poem at sunset, beat 3 memory (flash-back inset), beat 4 laugh, beat 5 alarm then blinding burst.",
        "- `must_not_show`: literal war flag or banner pole, a floating cicada insect.", "",
        "## Derived shot-grammar targets for a generator on this renderer",
        "| rule | source | evidence |", "|---|---|---|",
        "| at least 70% of shots are one person as close-up or medium | clip: 17/17 person shots single-subject; D3 single CU 8/8, MS 7/8 | `D_renderer_limits.md` |",
        "| two-person exchange as over-the-shoulder, not two-shot | D3 two-shot 0/8 vs OTS 7/8 (the second person gets no anchor) | `D3_results.json` |",
        "| crowds as soft out-of-focus background or tiny silhouettes, never a sharp group | D3 crowd_wide 1/8; manhua uses strips and SFX | `D3_results.json` |",
        "| no empty-establishing frame promised by a negation | D3 establishing 0/8 (guidance 0 ignores 'empty of people') | `D3_results.json` |",
        "| about one in three shots is an object insert or an inset | clip: 8 inserts + 5 insets of 33 | this file |",
        "| 4-7 cuts per 10 s of screen time | clip: 6.6 | this file |", "",
        "Next: `E_grammar_test.md` tests these rules on RI s1.",
    ]
    (OUT / "E_shot_grammar.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote E_shot_grammar.md")


# --- grammar test: RI s1, 12 beats, grammar arm vs control arm ----------------------------------------------------

LIGHT = {"aft": AFT, "sun": SUN, "dusk": DUSK, "twi": TWI}
SOFT = "a loose ring of robed warriors dissolving into soft out-of-focus blur far behind"


def _s(**k: Any) -> dict[str, Any]:
    return k


# Each shot: beat (gold block range + beat index), kind, cast keys, anchor key, size, light key, text, expected faces, identity rule.
# rule: single = cast[0] must win the relative CCIP test, both = both argmax groups present, na = no named cast.
# Why guidance-0 wording is all positive: Z-Image-Turbo has no CFG, a negation plants the thing it forbids (part_d.clean_action).
GRAMMAR: list[dict[str, Any]] = [
    _s(id="G01", blocks="0", beat=1, kind="OTS", cast=["accuser_male"], anchor="accuser_male", wh=(896, 768), light="aft", faces=(1, 1), rule="single",
       text="Over-the-shoulder shot: in the left foreground the back of a ragged man's head and shoulder in torn dark green robe is blurred and out of focus; "
            "across from him, in sharp focus and filling the right half of the frame, a single man shouts accusingly. {c0}."),
    _s(id="G02", blocks="1-2", beat=1, kind="MS", cast=["accuser_male"], anchor="accuser_male", wh=(768, 960), light="aft", faces=(1, 1), rule="single",
       text="Medium shot from the waist up of a single grim man pointing accusingly on a blood-stained mountain cliff, {soft}. {c0}."),
    _s(id="G03", blocks="3", beat=1, kind="CU", cast=["accuser_female"], anchor="accuser_female", wh=(768, 960), light="aft", faces=(1, 1), rule="single",
       text="Close-up of a single furious woman, face and shoulders filling the frame, lips parted shouting, wind whipping loose strands of her hair, "
            "blurred blood-red mountain far behind her. {c0}."),
    _s(id="G04", blocks="5-8", beat=1, kind="MS", cast=["fy_body1"], anchor="fy_body1", wh=(768, 960), light="sun", faces=(1, 1), rule="single",
       text="Medium shot from the waist up of a single bloodied man standing motionless in a shallow pool of dark red blood on grey mountain rock, "
            "torn robes lifting in the breeze, {soft}. {c0}."),
    _s(id="G05", blocks="5-6", beat=1, kind="INSERT", cast=[], anchor=None, wh=(896, 768), light="sun", faces=(0, 0), rule="na",
       text="Extreme close-up of a shallow pool of dark red blood spreading across grey mountain rock with the frayed hem of a torn dark green cloth trailing "
            "into it, shallow depth of field, only stone, blood and cloth fill the frame."),
    _s(id="G06", blocks="15-17", beat=2, kind="CU", cast=["fy_body1"], anchor="fy_body1", wh=(768, 960), light="sun", faces=(1, 1), rule="single",
       text="Close-up three-quarter profile of a single man's deathly pale face and shoulders turned toward a blazing sunset, calm dark eyes like deep wells, "
            "blurred mountain peaks behind. {c0}."),
    _s(id="G07", blocks="16", beat=2, kind="OTS", cast=["fy_body1"], anchor="fy_body1", wh=(896, 768), light="sun", faces=(1, 1), rule="single",
       text="Over-the-shoulder shot: in the left foreground the back of a warrior's head and shoulder in slate-blue robe is blurred and out of focus, leaning away; "
            "across from him, in sharp focus, a single man stands facing the camera in a pool of blood on a rocky cliff at sunset. {c0}."),
    _s(id="G08", blocks="18", beat=2, kind="CU", cast=["fy_body1"], anchor="fy_body1", wh=(768, 960), light="dusk", faces=(1, 1), rule="single",
       text="Close-up of a single man, face and shoulders filling the frame, a faint serene smile, eyes half closed, looking at a setting sun, "
            "blurred blood-red sky behind. {c0}."),
    _s(id="G09", blocks="18", beat=2, kind="MS", cast=["fy_body1"], anchor="fy_body1", wh=(768, 960), light="sun", faces=(1, 1), rule="single",
       text="Low-angle medium shot from the knees up of a single man standing calmly with relaxed hands, tattered robes whipping in the wind, "
            "a blazing orange sunset sky behind him. {c0}."),
    _s(id="G10", blocks="26", beat=5, kind="CU", cast=[], anchor=None, wh=(768, 960), light="dusk", faces=(1, 1), rule="na",
       text="Close-up of a single young robed cultivator in slate-blue and indigo robes, face and shoulders filling the frame, wide frightened eyes and open mouth, "
            "blurred rocky ridge behind him."),
    _s(id="G11", blocks="29", beat=5, kind="MS", cast=["fy_body1"], anchor="fy_body1", wh=(768, 960), light="twi", faces=(0, 2), rule="single",
       text="Medium shot of a single man engulfed by a blinding column of crimson-and-emerald energy, his green robes whipping violently, tiny dark silhouettes of "
            "distant robed warriors blurred and hurled backwards. {c0}."),
    _s(id="G12", blocks="29", beat=5, kind="CU", cast=["fy_body1"], anchor="fy_body1", wh=(768, 960), light="twi", faces=(1, 1), rule="single",
       text="Close-up of a single man's face lit from the front by blinding crimson-and-emerald light, eyes narrowed, long black hair streaming, "
            "glowing particles drifting past. {c0}."),
]

# Control arm: the same twelve beats directed the way the v3 default does (what D3 measured as failing): two-shots for
# exchanges, a sharp crowd for the siege, empty establishing wides for place. Same seeds as the grammar arm.
# Why it is a designed contrast: the baseline-v3 s01-s06 renders below are the real ungrammared pipeline output, but only six
# of the twelve beats exist there, so this arm gives the paired 12 vs 12 denominator.
CONTROL: list[dict[str, Any]] = [
    _s(id="C01", blocks="0", beat=1, kind="TWO", cast=["fy_body1", "accuser_male"], anchor="fy_body1", wh=(896, 768), light="aft", faces=(2, 2), rule="both",
       text="Medium two-shot of two men standing face to face with a gap between them on a blood-stained mountain cliff. On the left: {c0}. On the right: {c1}."),
    _s(id="C02", blocks="1-2", beat=1, kind="CROWD", cast=[], anchor=None, wh=(1024, 768), light="aft", faces=(0, 99), rule="na",
       text="Wide shot of a crowd of about twenty robed cultivators in slate-blue, indigo and dark grey robes surrounding a lone man in torn dark green robes on a "
            "blood-stained mountain cliff plateau."),
    _s(id="C03", blocks="3", beat=1, kind="TWO", cast=["fy_body1", "accuser_female"], anchor="fy_body1", wh=(896, 768), light="aft", faces=(2, 2), rule="both",
       text="Medium two-shot of a man and a woman standing face to face on a blood-stained mountain cliff. On the left: {c0}. On the right: {c1}."),
    _s(id="C04", blocks="5-8", beat=1, kind="CROWD", cast=[], anchor=None, wh=(1024, 768), light="sun", faces=(0, 99), rule="na",
       text="Wide shot of a bloodied man in torn dark green robes standing in a pool of blood at the centre of a ring of about twenty robed warriors in slate-blue "
            "and dark grey robes, all facing him, on a mountain cliff at sunset."),
    _s(id="C05", blocks="5-6", beat=1, kind="ESTAB", cast=[], anchor=None, wh=(1024, 768), light="sun", faces=(0, 0), rule="na",
       text="Wide establishing landscape of a blood-stained grey mountain cliff plateau and distant jagged peaks at sunset, empty of people."),
    _s(id="C06", blocks="15-17", beat=2, kind="WIDE", cast=["fy_body1"], anchor="fy_body1", wh=(1024, 768), light="sun", faces=(1, 6), rule="single",
       text="Medium-wide shot of a man in torn dark green robes standing facing a group of five robed warriors in slate-blue robes across a gap on a mountain cliff at "
            "sunset. The man: {c0}."),
    _s(id="C07", blocks="16", beat=2, kind="TWO", cast=["fy_body1", "accuser_male"], anchor="fy_body1", wh=(896, 768), light="sun", faces=(2, 2), rule="both",
       text="Medium two-shot of two men standing side by side facing the camera on a rocky cliff at sunset. On the left: {c0}. On the right: {c1}."),
    _s(id="C08", blocks="18", beat=2, kind="WIDE", cast=["fy_body1"], anchor="fy_body1", wh=(1024, 768), light="dusk", faces=(1, 6), rule="single",
       text="Wide shot of a man in torn dark green robes laughing at the setting sun on a cliff edge, a crowd of about fifteen robed warriors standing close behind him. "
            "The man: {c0}."),
    _s(id="C09", blocks="18", beat=2, kind="ESTAB", cast=[], anchor=None, wh=(1024, 768), light="dusk", faces=(0, 0), rule="na",
       text="Wide establishing view of a blazing orange sunset over jagged mountain ridges, empty of people."),
    _s(id="C10", blocks="26", beat=5, kind="CROWD", cast=[], anchor=None, wh=(1024, 768), light="dusk", faces=(3, 8), rule="na",
       text="Medium-wide group shot of five robed cultivators in slate-blue, indigo and dark grey robes standing in a loose group on a rocky ridge, staring wide-eyed "
            "with fear, each stepping backwards, facing the camera."),
    _s(id="C11", blocks="29", beat=5, kind="WIDE", cast=["fy_body1"], anchor="fy_body1", wh=(1024, 768), light="twi", faces=(0, 8), rule="single",
       text="Wide shot of a man in green robes engulfed by a blinding column of crimson-and-emerald energy on a mountain cliff while about twenty robed warriors "
            "are hurled backwards around him. The man: {c0}."),
    _s(id="C12", blocks="29", beat=5, kind="CROWD", cast=[], anchor=None, wh=(1024, 768), light="twi", faces=(0, 99), rule="na",
       text="Wide shot of a blinding crimson-and-emerald energy burst on a dark mountain cliff with a crowd of about twenty robed warriors flung backwards around it."),
]
ARMS = {"grammar": GRAMMAR, "control": CONTROL}


def shot_prompt(sh: dict[str, Any]) -> str:
    cl = {f"c{i}": cast_clause(k) for i, k in enumerate(sh["cast"])}
    text = sh["text"].format(soft=SOFT, **cl)
    return f"{WORLD_STYLE_LEAD} {LIGHT[sh['light']]} {text} {RI_WORLD_BIBLE.forbidden_tropes}."


def shot_seed(i: int) -> int:
    """Same seed for beat i in both arms, so the arms differ in shot grammar only."""
    return 11000 + 13 * i


def paths(arm: str, sid: str) -> tuple[Path, Path]:
    return ESCR / arm / "raw" / f"{sid}.png", ESCR / arm / "det" / f"{sid}.png"


def grammar_stats(shots: list[dict[str, Any]]) -> dict[str, Any]:
    """Shot-kind mix of a planned shot list: the grammar's own compliance check (pure, tested)."""
    n = len(shots)
    kinds = Counter(s["kind"] for s in shots)
    single_cu_ms = sum(1 for s in shots if s["kind"] in ("CU", "MS"))
    single_sharp = single_cu_ms + kinds.get("OTS", 0)
    multi = sum(1 for s in shots if s["kind"] in ("TWO", "CROWD"))
    return {"n": n, "kinds": dict(kinds), "single_cu_ms": single_cu_ms, "single_cu_ms_share": round(single_cu_ms / n, 3) if n else 0.0,
            "single_sharp_incl_ots": single_sharp, "single_sharp_share": round(single_sharp / n, 3) if n else 0.0,
            "multi_or_empty_share": round((multi + kinds.get("ESTAB", 0)) / n, 3) if n else 0.0}


def cmd_render(a: argparse.Namespace) -> None:
    from scripts.ceiling.zimage_runner import (
        DetailJob,
        RenderJob,
        render_face_detail_batch,
        render_t2i_batch,
    )

    picks, _, boxes = load_refs()
    from scripts.ceiling.world_director import WORLD_CHARACTER_SPECS

    for arm, shots in ARMS.items():
        if a.arm and arm not in a.arm:
            continue
        jobs = [RenderJob(prompt=shot_prompt(s), out_path=paths(arm, s["id"])[0], width=s["wh"][0], height=s["wh"][1], seed=shot_seed(i))
                for i, s in enumerate(shots)]
        gpu_step(f"e {arm} t2i", render_t2i_batch, jobs)
        det_jobs = []
        for i, s in enumerate(shots):
            raw, det = paths(arm, s["id"])
            det.parent.mkdir(parents=True, exist_ok=True)
            fs = detect_faces(raw)
            ak = s["anchor"]
            if not fs or not ak:
                if not det.exists():
                    det.write_bytes(raw.read_bytes())
                continue
            best = max(fs, key=lambda f: (f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1]))
            sp = WORLD_CHARACTER_SPECS[s["cast"][0]]
            det_jobs.append(DetailJob(src_path=raw, out_path=det, face_box=best.raw_box, seed=shot_seed(i) + 500, strength=0.45,
                                      prompt=f"Dark moody crimson-and-ink painterly Korean dark-fantasy webtoon close-up, {sp.age} {sp.gender}, {sp.face_shape}, "
                                             f"{sp.facial_hair}, {sp.expression_default}, {LIGHT[s['light']]}",
                                      anchor_ref_path=picks[ak], anchor_face_box=boxes.get(ak), anchor_blend=0.52))
        if det_jobs:
            gpu_step(f"e {arm} detail", render_face_detail_batch, det_jobs)


def cmd_score(a: argparse.Namespace) -> None:
    _, refs, _ = load_refs()
    res: dict[str, Any] = {}
    for arm, shots in ARMS.items():
        rows = []
        for s in shots:
            p = paths(arm, s["id"])[1]
            fs = detect_faces(p)
            embs = [embed_ccip(f.crop) for f in fs]
            lo, hi = s["faces"]
            rec: dict[str, Any] = {"id": s["id"], "kind": s["kind"], "faces": len(fs), "faces_ok": lo <= len(fs) <= hi, "rule": s["rule"]}
            if s["rule"] == "both":
                groups = []
                for e in embs:
                    sc = {c: ccip_sim(e, refs[c]) for c in ("fy_body1", "clan_head", "accuser_female", "accuser_male", "elder_1")}
                    groups.append(max(sc, key=sc.get))
                rec["argmax_per_face"] = groups
                rec["ident"] = "PASS" if len(fs) == 2 and all(c in groups for c in s["cast"]) else "FAIL"
            elif s["rule"] == "single":
                rel = relative_identity_eval(embs, [s["cast"][0]], refs, margin=MARGIN, identity_groups=GROUPS)
                rec.update(ident=rel["status"], ident_score=rel.get("expected_best_score"), ident_margin=rel.get("margin"))
            else:
                rec["ident"] = "N/A"
            rows.append(rec)
        res[arm] = rows
    (OUT / "E_scores.json").write_text(json.dumps(res, indent=1))
    print("E scored", {k: len(v) for k, v in res.items()})


def cmd_sheets(a: argparse.Namespace) -> None:
    sc = json.loads((OUT / "E_scores.json").read_text())
    judg = json.loads(E_JUDGE.read_text()) if E_JUDGE.exists() else {}
    items = []
    for i in range(12):
        for arm in ("grammar", "control"):
            r = sc[arm][i]
            sid = r["id"]
            codes = judg.get(arm, {}).get(sid)
            ok = r["ident"] in ("PASS", "N/A") and r["faces_ok"] and codes == []
            tag = "PASS" if ok else ("FAIL " + ",".join(([] if r["ident"] in ("PASS", "N/A") else ["identity"]) + (codes or [])) if codes is not None else "?")
            items.append((paths(arm, sid)[1], f"{sid} {r['kind']} {tag}", (36, 56, 44) if arm == "grammar" else (60, 44, 44)))
    full = grid(items, 4, (360, 400), ESCR / "E_grammar_sheet_full.png")
    small = grid(items, 4, (210, 240), ESCR / "E_grammar_sheet_small.png")
    # Committed copy is a JPEG: the full-size PNG sheet is several MB and images stay in data/scratch.
    from PIL import Image

    dst = OUT / "E_grammar_sheet.jpg"
    Image.open(small).convert("RGB").save(dst, quality=68, optimize=True)
    print("sheet ->", full, dst, dst.stat().st_size, "bytes")


E_JUDGE = OUT / "E_judgments.json"


def pass_counts(scores: list[dict[str, Any]], judg: dict[str, list[str]]) -> dict[str, Any]:
    """Counts with denominators. A shot passes when identity (where a named cast applies) holds and no eye-read code fires.
    Codes: attire, must_not_show, extra_person, shot (not the shot type asked), expression, action (the beat's pose or event not shown). Missing judgement = failure (unjudged)."""
    n = len(scores)
    ident_n = sum(1 for r in scores if r["ident"] != "N/A")
    ident_ok = sum(1 for r in scores if r["ident"] == "PASS")
    c = Counter(code for r in scores for code in judg.get(r["id"], ["unjudged"]))
    allpass = sum(1 for r in scores if (r["ident"] in ("PASS", "N/A")) and r["faces_ok"] and not judg.get(r["id"], ["unjudged"]))
    return {"n": n, "identity_ok": ident_ok, "identity_applicable": ident_n,
            "attire_ok": n - c.get("attire", 0), "must_not_show_ok": n - c.get("must_not_show", 0) - c.get("extra_person", 0),
            "shot_ok": n - c.get("shot", 0), "intent_ok": n - c.get("expression", 0) - c.get("action", 0), "face_count_ok": sum(1 for r in scores if r["faces_ok"]), "pass_all": allpass,
            "codes": dict(c)}


def cmd_report(a: argparse.Namespace) -> None:
    sc = json.loads((OUT / "E_scores.json").read_text())
    judg = json.loads(E_JUDGE.read_text())
    d1 = json.loads((OUT / "D1_results.json").read_text())
    s16 = [r for r in d1["rows"] if r["id"][:3] in ("s01", "s02", "s03", "s04", "s05", "s06")]
    base_pass = sum(bool(r["baseline"]) for r in s16)
    b1_pass = sum(bool(r["best_of_1"]) for r in s16)
    g, c = pass_counts(sc["grammar"], judg["grammar"]), pass_counts(sc["control"], judg["control"])
    gs, cs = grammar_stats(GRAMMAR), grammar_stats(CONTROL)
    out_lines = ["# E grammar test: RI s1, 12 shots, frozen renderer, same seeds", "",
         "Scene: `data/gold/breakdowns/ri_ch01_s1.json` (cliff siege, blocks 0-30, 5 beats). Renderer frozen as in D (Z-Image-Turbo Q4_K_M, 9 steps, guidance 0, "
         "anchor face detailer .45/.52). Seed of beat i is identical in both arms (`11000 + 13 i`). Judge: CCIP + YOLO face count (auto) plus my own reading of every "
         "image (no VLM; ollama not allowed), one reader, not blind to the arm. Codes in `E_judgments.json`. 0/0 = FAIL.", "",
         "## Shot plan compliance (planned kinds, before rendering)",
         "| arm | shots | CU or MS single subject | + OTS | two-shot / crowd / empty establishing |", "|---|---|---|---|---|",
         f"| grammar | {gs['n']} | {gs['single_cu_ms']}/{gs['n']} ({gs['single_cu_ms_share']:.0%}) | {gs['single_sharp_incl_ots']}/{gs['n']} ({gs['single_sharp_share']:.0%}) | {round(gs['multi_or_empty_share'] * gs['n'])}/{gs['n']} |",
         f"| control | {cs['n']} | {cs['single_cu_ms']}/{cs['n']} ({cs['single_cu_ms_share']:.0%}) | {cs['single_sharp_incl_ots']}/{cs['n']} ({cs['single_sharp_share']:.0%}) | {round(cs['multi_or_empty_share'] * cs['n'])}/{cs['n']} |",
         "", "Grammar arm target: at least 70% single-subject CU/MS (the strict count above), soft crowds, OTS for exchanges, no two-shot, no empty establishing. "
         "The control arm is my construction of the shot mix the default pipeline produces and D3 measured as failing; it is a designed contrast, not a measured pipeline output.", "",
         "## Rendered results (paired, 12 beats per arm)",
         "| arm | identity (where a named cast applies) | attire | must_not_show + extra person | shot type achieved | expression + action as asked | face count in range | pass all |", "|---|---|---|---|---|---|---|---|"]
    for name, r in (("grammar", g), ("control (no grammar)", c)):
        out_lines.append(f"| {name} | {r['identity_ok']}/{r['identity_applicable']} | {r['attire_ok']}/{r['n']} | {r['must_not_show_ok']}/{r['n']} | {r['shot_ok']}/{r['n']} | {r['intent_ok']}/{r['n']} | {r['face_count_ok']}/{r['n']} | {r['pass_all']}/{r['n']} |")
    out_lines += ["", "## Baseline-v3 on the same scene (real pipeline renders, blocks 0-30 = sentinels s01-s06)",
          "| column | pass | denominator |", "|---|---|---|",
          f"| baseline-v3 engine prompts, sentinels s01-s06 | {base_pass} | {len(s16)} |",
          f"| hand prompt best-of-1 (D1 candidate 0), s01-s06 | {b1_pass} | {len(s16)} |",
          f"| grammar arm (this test) | {g['pass_all']} | {g['n']} |",
          f"| control arm (this test) | {c['pass_all']} | {c['n']} |", "",
          "The baseline rows come from `D1_results.json` under the D1 rule (eye codes plus CCIP). The sentinels cover six of the beats with single-image shots, so the "
          "denominators differ (6 vs 12) and the rows are context, not a paired test; the paired comparison is grammar vs control.", "",
          "## Per-shot", "| id | arm | kind | faces | identity | judge codes |", "|---|---|---|---|---|---|"]
    for arm in ("grammar", "control"):
        for r in sc[arm]:
            out_lines.append(f"| {r['id']} | {arm} | {r['kind']} | {r['faces']} | {r['ident']}{'/' + str(round(r['ident_score'], 2)) if r.get('ident_score') else ''} | {','.join(judg[arm].get(r['id'], ['unjudged'])) or '-'} |")
    out_lines += ["", "Contact sheet (rows = beats; columns grammar | control; green border = grammar arm): `data/diagnostic/E_grammar_sheet.jpg`. Full-size sheet and images: "
          "`data/scratch/diagnostic/E/` (not committed).", ""]
    notes = OUT / "E_grammar_notes.md"
    if notes.exists():
        out_lines.append(notes.read_text())
    (OUT / "E_grammar_test.md").write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print("wrote E_grammar_test.md", json.dumps({"grammar": g, "control": c}))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ref-report")
    p = sub.add_parser("render")
    p.add_argument("--arm", nargs="*", choices=list(ARMS))
    sub.add_parser("score")
    sub.add_parser("sheets")
    sub.add_parser("report")
    a = ap.parse_args()
    globals()["cmd_" + a.cmd.replace("-", "_")](a)


if __name__ == "__main__":
    main()
