"""Score trial T1 (short scene-state prompt) against its pre-registered gate (data/eval/rnd2/RND2_PROGRESS.md).

Two steps so the judge never sees which side is the variant:
  sheets  -> flag counts, beat coverage, and pair contact sheets with a sealed key (data/scratch/t1/pair_key.json)
  score   -> reads the judge's verdicts (A/B/tie per pair, written before the key is opened) and applies the gate
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

SAMPLE_POSITIONS = (0, 3, 6, 10, 13, 16, 20, 23, 26, 30, 33, 36)  # fixed in the pre-registration, n=40 baseline


def _load(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))[0]["panels"]


def _key(panels: list[dict]) -> dict[tuple[str, int], dict]:
    pos: dict[str, int] = {}
    out = {}
    for p in panels:
        i = pos.get(p["scene_id"], 0)
        pos[p["scene_id"]] = i + 1
        out[(p["scene_id"], i)] = p
    return out


def flags(panels: list[dict]) -> dict:
    n = len(panels)
    return {
        "n": n,
        "extra_faces": sum(bool(p["qa"].get("extra_faces")) for p in panels),
        "setting_fail": sum(p["qa"].get("setting_error") == "FAIL" for p in panels),
        "prop_fail": sum(p["qa"].get("prop_error") == "FAIL" for p in panels),
        "vlm_prop_fail": sum(p.get("vlm_qa", {}).get("prop_error") == "FAIL" for p in panels),
        "collage_fail": sum(p["qa"].get("collage_error") == "FAIL" for p in panels),
        "beats_covered": len({(p["scene_id"], p["beat_index"]) for p in panels}),
    }


def _sheet(left: Path, right: Path, label: str, out: Path) -> None:
    w, h = 560, 560
    canvas = Image.new("RGB", (2 * w + 30, h + 40), (18, 20, 24))
    d = ImageDraw.Draw(canvas)
    d.text((10, 8), label, fill=(240, 240, 240))
    for i, p in enumerate((left, right)):
        with Image.open(p) as im:
            fit = ImageOps.contain(im.convert("RGB"), (w, h))
        canvas.paste(fit, (10 + i * (w + 10), 30))
        d.text((14 + i * (w + 10), 32), "AB"[i], fill=(255, 255, 0))
    canvas.save(out)


def cmd_sheets(a: argparse.Namespace) -> None:
    base, var = _load(Path(a.baseline)), _load(Path(a.variant))
    bk, vk = _key(base), _key(var)
    order = list(bk)
    rng = random.Random(a.seed)
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    key: dict[str, dict] = {}
    for n, pos in enumerate(a.positions):
        k = order[pos]
        if k not in vk:
            key[str(n)] = {"pair": list(k), "missing_variant": True}
            continue
        variant_left = rng.random() < 0.5
        l, r = (vk[k], bk[k]) if variant_left else (bk[k], vk[k])
        _sheet(Path(l["path"]), Path(r["path"]), f"pair {n}: {k[0]} #{k[1]}", out_dir / f"pair_{n:02d}.png")
        key[str(n)] = {"pair": list(k), "A": "variant" if variant_left else "baseline", "caption_base": bk[k]["caption_summary"], "caption_var": vk[k]["caption_summary"]}
    Path(a.key).parent.mkdir(parents=True, exist_ok=True)
    Path(a.key).write_text(json.dumps(key, indent=1), encoding="utf-8")
    print(json.dumps({"baseline": flags(base), "variant": flags(var), "missing_pairs": sum("missing_variant" in v for v in key.values())}, indent=1))


def cmd_score(a: argparse.Namespace) -> None:
    key = json.loads(Path(a.key).read_text(encoding="utf-8"))
    verdicts = json.loads(Path(a.verdicts).read_text(encoding="utf-8"))
    wins = ties = losses = 0
    for n, v in verdicts.items():
        k = key[n]
        if k.get("missing_variant") or v == "tie":
            ties += 1
        elif (k["A"] if v == "A" else ("baseline" if k["A"] == "variant" else "variant")) == "variant":
            wins += 1
        else:
            losses += 1
    base, var = flags(_load(Path(a.baseline))), flags(_load(Path(a.variant)))
    gate = {
        "extra_faces_le_14_of_40": var["extra_faces"] * 40 <= 14 * var["n"],
        "setting_not_worse": var["setting_fail"] <= base["setting_fail"],
        "beat_coverage_not_smaller": var["beats_covered"] >= base["beats_covered"],
        "preference_ge_8_of_12": wins >= 8,
    }
    res = {"baseline_flags": base, "variant_flags": var, "preference": {"variant": wins, "baseline": losses, "tie": ties}, "gate": gate, "passed": all(gate.values())}
    Path(a.result).write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("sheets", "score"):
        p = sub.add_parser(name)
        p.add_argument("--baseline", required=True)
        p.add_argument("--variant", required=True)
        p.add_argument("--key", default="data/scratch/t1/pair_key.json")
        if name == "sheets":
            p.add_argument("--out", default="data/scratch/t1/pairs")
            p.add_argument("--seed", type=int, default=12)
            p.add_argument("--positions", type=int, nargs="+", default=list(SAMPLE_POSITIONS))
            p.set_defaults(fn=cmd_sheets)
        else:
            p.add_argument("--verdicts", required=True)
            p.add_argument("--result", default="data/eval/rnd2/t1_short_scene_state.json")
            p.set_defaults(fn=cmd_score)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
