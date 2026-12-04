"""Part B: build provenance tables (stage x category counts, stage shares, top failures) from a labels JSON.

Why from JSON: the labels are judgement plus measured proxies; the counting must be reproducible and every ratio
must carry its denominator (0/0 prints FAIL, per the diagnostic plan's exit rule).
Usage: python -m scripts.diagnostic.provenance data/diagnostic/B_labels.json data/diagnostic/B_provenance
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def ratio(n: int, d: int) -> str:
    return "FAIL(0/0)" if d == 0 else f"{n}/{d} ({100 * n / d:.0f}%)"


def compute(doc: dict[str, Any]) -> dict[str, Any]:
    meta = doc["meta"]
    stages: list[str] = meta["stages"]
    vcats: list[str] = meta["visual_categories"]
    groups: dict[str, dict[str, Any]] = {}
    sx: dict[str, Counter[str]] = defaultdict(Counter)  # category -> stage -> failures
    top: list[dict[str, Any]] = []
    for kind, units in (("visual", doc["visual"]), ("audio", doc["audio"])):
        for u in units:
            g = groups.setdefault(u["group"], {"kind": kind, "units": 0, "cat": Counter(), "units_failed": 0})
            g["units"] += 1
            if u["failures"]:
                g["units_failed"] += 1
            for fl in u["failures"]:
                g["cat"][fl["category"]] += 1
                sx[fl["category"]][fl["stage"]] += 1
                top.append({"kind": kind, "group": u["group"], "unit": u.get("panel") or u["unit"], "path": u.get("image") or u.get("audio"), **fl})
    total = sum(sum(c.values()) for c in sx.values())
    by_stage = Counter()
    for c in sx.values():
        by_stage.update(c)
    # visual: top by severity, then confidence, then high-confidence first; keep one row per (unit, category)
    conf = {"high": 0, "medium": 1, "low": 2}
    vis_top = sorted((t for t in top if t["kind"] == "visual"), key=lambda t: (-t["severity"], conf[t["confidence"]], t["unit"]))[:10]
    aud_top = sorted((t for t in top if t["kind"] == "audio" and t["category"] not in ("audio_artifact",)),
                     key=lambda t: (-t["severity"], conf[t["confidence"]], t["unit"]))[:10]
    return {"groups": groups, "stage_category": {c: dict(v) for c, v in sx.items()}, "stage_totals": dict(by_stage), "total_labels": total,
            "top_visual": vis_top, "top_audio": aud_top, "stages": stages, "vcats": vcats, "audio_status": meta["audio_status"]}


def render(r: dict[str, Any], doc: dict[str, Any]) -> str:
    out = ["# Part B: provenance of failures (RI ch1, LotM ch1)", "",
         "Date 2026-12-05. Built by `python -m scripts.diagnostic.provenance` from `data/diagnostic/B_labels.json` (written by `scripts/diagnostic/build_b_labels.py`).",
         "Every ratio is failing/denominator; FAIL(0/0) means no denominator. " + doc["meta"]["labeller"] + ".", ""]
    out += ["## Method and limits", "",
          "- Visual: RI primary arm = `data/scratch/ceiling/exp_directors/frozen_opus/ri_ch01_full` (9 panels), second arm = `frozen_sonnet` (9 panels), LotM = newest run with a `lotm_ch01_full` dir = `auto_suite_m16b` (23 panels; m17 has RI only).",
          "- A panel label counts as a failure only when the image contradicts the plan, the breakdown or the source. Panels were viewed on the contact sheets (about 400 px per panel), so small-detail failures (hands, jewellery, text) are under-counted.",
          "- 'First stage' = earliest stage where the wrong information already exists in a stored artifact. RI Opus prompts were rebuilt offline from the stored Opus plans with the repo's compile path (`data/diagnostic/B_prompts_ri_opus.json`, CPU only, stub LLM); RI Sonnet prompts are `data/diagnostic/ri_ch1/05_compiled_prompts.json`. LotM compiled prompts were never stored (`data/diagnostic/lotm_ch1/05_compiled_prompts.md`: NOT PRODUCED), so LotM stages are bounded to 'storyboard or later'.",
          "- Several labels share one root cause (RI scene 3: unscoped world facts reach the boy panels). Label counts are not unique defects; see root-cause list.",
          "- Audio: the newest RI chapter-1 audio is `data/novels/RI/audio_showcase/ch1` (chatterbox, 95 lines + `chapter.wav`). `data/novels/RI/audio/ch1` (97 lines, Sept) is stub output: every file is exactly 150 wpm and -70 LUFS (silence), excluded from counts. LotM audio is `data/novels/LOTM/audio/ch1` (88 real lines, 2026-09-01). Speaker 'ground truth' for RI is the Sonnet audio plan (`data/diagnostic/C_plans/ri/sonnet_audio.json`), not gold, so speaker rows are proxies. Nothing was listened to; no ASR is installed.", ""]
    out += ["## Denominators by group", "", "| group | units | units with >=1 failure |", "|---|---|---|"]
    for g, v in r["groups"].items():
        out.append(f"| {g} | {v['units']} | {ratio(v['units_failed'], v['units'])} |")
    out += ["", "## Visual: failures by category per group (failing panels labelled / panels checked)", "",
          "| category | " + " | ".join(g for g, v in r["groups"].items() if v["kind"] == "visual") + " |", "|---|" + "---|" * sum(v["kind"] == "visual" for v in r["groups"].values())]
    for c in r["vcats"]:
        cells = []
        for v in r["groups"].values():
            if v["kind"] != "visual":
                continue
            if c == "lettering":
                cells.append(f"0/{v['units']} (VLM QA baked_text=False on all, measured)")
            else:
                cells.append(ratio(v["cat"].get(c, 0), v["units"]))
        out.append(f"| {c} | " + " | ".join(cells) + " |")
    out += ["", "Categories with 0 failures were checked by eye on the sheets; `lettering` is the one measured by the renderer's own QA field. `gender`, `setting_era`, `style_drift`, `caption_invented`, `prop_misuse` found nothing visible at sheet resolution (LotM VLM QA flagged prop_error FAIL on 11/23 panels and setting_error FAIL on 1/23, `data/scratch/ceiling/auto_suite_m16b/autonomous_suite_report.json`; I could not confirm those by eye, so they are not counted as labels).", ""]
    out += ["## Audio: category status and counts", "", "| category | status | group | failing / denominator |", "|---|---|---|---|"]
    aud_groups = [g for g, v in r["groups"].items() if v["kind"] == "audio"]
    den = doc.get("audio_denominators", {})
    for c, st in r["audio_status"].items():
        shown = False
        for g in aud_groups:
            n = r["groups"][g]["cat"].get(c, 0)
            d = den.get(g, {}).get(c)
            if d is None or st["status"].startswith("NOT MEASURED"):
                continue
            shown = True
            out.append(f"| {c} | {st['status']} | {g} | {ratio(n, d)} |")
        if not shown:
            out.append(f"| {c} | {st['status']} | all | FAIL(0/0): no measurement |")
    out += ["", "## Counts: stage x category (label counts, all groups)", ""]
    st = r["stages"]
    out += ["| category | " + " | ".join(st) + " | total |", "|---|" + "---|" * (len(st) + 1)]
    for c, row in sorted(r["stage_category"].items()):
        out.append(f"| {c} | " + " | ".join(str(row.get(s, 0)) for s in st) + f" | {sum(row.values())} |")
    out += ["| **total** | " + " | ".join(str(r["stage_totals"].get(s, 0)) for s in st) + f" | {r['total_labels']} |", ""]
    out += ["## Share of failures by first stage", "", "| stage | labels | share of all labels |", "|---|---|---|"]
    for s in st:
        out.append(f"| {s} | {r['stage_totals'].get(s, 0)} | {ratio(r['stage_totals'].get(s, 0), r['total_labels'])} |")
    out += ["", "Per-line clip-risk labels (audio_artifact at TTS) dominate the raw counts; shares excluding them are in `B_provenance.json` key `stage_totals_excl_clip`.", ""]
    out += ["## Top 10 visual failures (severity, then confidence)", "", "| # | unit | category | first stage | image | evidence |", "|---|---|---|---|---|---|"]
    for i, t in enumerate(r["top_visual"], 1):
        out.append(f"| {i} | {t['group']} {t['unit']} | {t['category']} | {t['stage']} ({t['confidence']}) | `{t['path']}` | {t['evidence']} |")
    out += ["", "## Top 10 audio failures (excluding clip-risk)", "", "| # | unit | category | first stage | audio | evidence |", "|---|---|---|---|---|---|"]
    for i, t in enumerate(r["top_audio"], 1):
        out.append(f"| {i} | {t['unit']} | {t['category']} | {t['stage']} ({t['confidence']}) | `{t['path']}` | {t['evidence']} |")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    a = argv or sys.argv[1:]
    doc = json.loads(Path(a[0]).read_text(encoding="utf-8"))
    r = compute(doc)
    clip = sum(1 for u in doc["audio"] for f in u["failures"] if f["category"] == "audio_artifact" and f["stage"] == "TTS")
    r["stage_totals_excl_clip"] = {k: v - (clip if k == "TTS" else 0) for k, v in r["stage_totals"].items()}
    out = Path(a[1])
    out.with_suffix(".json").write_text(json.dumps({k: v for k, v in r.items()}, indent=1, default=dict), encoding="utf-8")
    out.with_suffix(".md").write_text(render(r, doc), encoding="utf-8")
    print("wrote", out.with_suffix(".md"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
