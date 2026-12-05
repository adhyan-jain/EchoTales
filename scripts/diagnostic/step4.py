"""Step 4 sequence test: baseline numbers on consecutive panels from the current pipeline output, and the owner blind flow sheet.

Diagnostic only; every metric is in seqmetrics.py (generic). This file only names the two sequences and writes the outputs.

  RI s2     panels p030-p039 of the latest full-chapter render on disk (v67_phase2, the storyboard route); p029 is missing there, so the
            10 consecutive panels start at p030. Characters per panel come from the render's own prompt fields ("character:<name>").
  LotM      panels 1-10 (windows w01+w02) of the last full-chapter autonomous render on disk (auto_suite_m13, older code: the Step 0
            LotM rerun rendered only its 6 sentinels, so no newer consecutive frames exist).

  baseline [--strength S]   metrics for A (as rendered) and B (each panel mean-shifted in Lab to the sequence's first panel at strength S, no contrast match)
                            -> data/diagnostic/Seq_baseline.json
  blind [--strength S]      A/B contact sheet with shuffled sides -> data/diagnostic/Seq_blind_sheet.png; key -> data/diagnostic/Seq_blind_key.json
                            (written, never read by the author) and the score sheet data/diagnostic/Seq_owner_score_sheet.md
Run: PYTHONPATH=. python -m scripts.diagnostic.step4 <subcommand>
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any

import cv2

from scripts.diagnostic import colormatch as cm
from scripts.diagnostic import seqmetrics as sm
from scripts.diagnostic.common import OUT, ROOT

RI_ART = ROOT / "data/novels/RI/panels/ch1/v67_phase2/ch1_storyboard/art"
LOTM_SUITE = ROOT / "data/scratch/ceiling/auto_suite_m13/lotm_ch01_full"
S4 = ROOT / "data/scratch/diagnostic/step4"


def ri_s2() -> tuple[list[Path], dict[str, list[Path]]]:
    ids = [f"reverend-insanity:1:p{n:03d}" for n in range(30, 40)]
    paths = [RI_ART / f"{i}.png" for i in ids]
    prompts = json.loads((RI_ART / "prompts.json").read_text())
    by_char: dict[str, list[Path]] = {}
    for i, p in zip(ids, paths, strict=True):
        for key, _ in prompts[i]:
            if key.startswith("character:"):
                by_char.setdefault(key.split(":", 1)[1], []).append(p)
    return paths, by_char


def lotm_ch1_first10() -> tuple[list[Path], dict[str, list[Path]]]:
    names = [f"w01/detailed/{n:03d}.png" for n in range(1, 6)] + [f"w02/detailed/{n:03d}.png" for n in range(1, 6)]
    return [LOTM_SUITE / n for n in names], {}


SEQUENCES = {"ri_s2": ri_s2, "lotm_ch1_first10": lotm_ch1_first10}


def matched_copy(name: str, paths: list[Path], strength: float) -> list[Path]:
    outs = []
    for p, im in zip(paths, cm.match_scene(paths, strength, match_std=False), strict=True):  # shift-only: Step 2b showed it moves line-art contrast least
        q = S4 / f"b_{name}_s{strength}" / f"{p.parent.parent.name}_{p.stem}.png".replace(":", "_")
        q.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(q), im)
        outs.append(q)
    return outs


def cmd_baseline(a: argparse.Namespace) -> None:
    res: dict[str, Any] = {"strength_for_B": a.strength, "B_mode": "lab_mean_shift_only_background_stats", "clip_model": sm.CLIP_ID, "sequences": {}}
    for name, fn in SEQUENCES.items():
        paths, by_char = fn()
        missing = [str(p) for p in paths if not p.exists()]
        if missing:
            res["sequences"][name] = {"missing": missing}
            continue
        b_paths = matched_copy(name, paths, a.strength)
        b_by_char = {c: [b_paths[paths.index(p)] for p in ps] for c, ps in by_char.items()}
        res["sequences"][name] = {"A_as_rendered": sm.sequence_report(paths, by_char), "B_colour_matched": sm.sequence_report(b_paths, b_by_char),
                                  "panels": [str(p.relative_to(ROOT)) for p in paths]}
        print(name, json.dumps({k: v for k, v in res["sequences"][name].items() if k != "panels"}, indent=1))
    (OUT / "Seq_baseline.json").write_text(json.dumps(res, indent=1))


def cmd_blind(a: argparse.Namespace) -> None:
    from PIL import Image, ImageDraw, ImageOps

    from scripts.diagnostic import part_d as d

    rng = random.Random(20261206)
    cell, pad, hdr = (190, 150), 4, 26
    f = d.font(13)
    rows: list[tuple[str, str, list[Path]]] = []
    key: dict[str, Any] = {}
    md = ["# Sequence flow score sheet (blind)", "",
          "Open `data/diagnostic/Seq_blind_sheet.png`. Each block has two strips of 10 consecutive panels, labelled X and Y (the pipeline behind each is hidden).",
          "Read each strip left to right as a comic. Per strip: flow 1-5 (does one panel lead to the next), 'nothing catches the eye' 1-5, and which strip you prefer.", "",
          "| sequence | strip | flow 1-5 | nothing catches the eye 1-5 | note |", "|---|---|---|---|---|"]
    for n, (name, fn) in enumerate(SEQUENCES.items(), 1):
        paths, _ = fn()
        if not all(p.exists() for p in paths):
            continue
        variants = {"A": paths, "B": matched_copy(name, paths, a.strength)}
        order = ["A", "B"]
        rng.shuffle(order)
        label = f"seq{n}"
        key[label] = {"sequence": name, "X": order[0], "Y": order[1], "B_strength": a.strength}
        for side, arm in zip(("X", "Y"), order, strict=True):
            rows.append((f"{label}-{side}", f"{label} strip {side}", variants[arm]))
            md.append(f"| {label} | {side} | | | |")
    W = pad + 10 * (cell[0] + pad)
    H = pad + len(rows) * (hdr + cell[1] + pad)
    canvas = Image.new("RGB", (W, H), (18, 20, 24))
    dr = ImageDraw.Draw(canvas)
    for r, (_lbl, title, ps) in enumerate(rows):
        y0 = pad + r * (hdr + cell[1] + pad)
        dr.text((pad + 2, y0 + 4), title, fill=(240, 244, 248), font=f)
        for c, p in enumerate(ps):
            with Image.open(p) as im:
                fit = ImageOps.contain(im.convert("RGB"), cell)
            x = pad + c * (cell[0] + pad)
            canvas.paste(fit, (x + (cell[0] - fit.width) // 2, y0 + hdr + (cell[1] - fit.height) // 2))
    canvas.save(OUT / "Seq_blind_sheet.png")
    (OUT / "Seq_blind_key.json").write_text(json.dumps(key, indent=1))
    (OUT / "Seq_owner_score_sheet.md").write_text("\n".join(md) + "\n")
    print("blind sheet", canvas.size, "rows", len(rows))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("baseline", "blind"):
        s = sub.add_parser(n)
        s.add_argument("--strength", type=float, default=0.5)
    a = ap.parse_args()
    {"baseline": cmd_baseline, "blind": cmd_blind}[a.cmd](a)


if __name__ == "__main__":
    main()
