"""Step 2 (cheap consistency pieces), base arm AD = Z-Image Q4_K_M + anchor face detailer, as in the Step 1 bake-off.

Diagnostic only. Same frozen Step 0 plans, D1_PLAN sizes, cand_seed seeds, auto-metric (bakeoff.auto_pass) as Step 1.

  2a  outfit ledger alone: ECHOTALES_OUTFIT_LEDGER=0 recompiles the 14 RI prompts without it (CPU), then renders arm A + AD.
        prompts-on | prompts-off   -> data/scratch/diagnostic/step2/prompts_{on,off}.json (must equal Step 0's ri_prompts.json when on)
        render                     -> step2/ledger_off/raw/{A,AD}   (resumable; timing in step2/ledger_off/run_log.jsonl)
        score-2a                   -> data/diagnostic/Step2a_scores.json and Step2a_report.md (needs the Step 1 AD frames as the "on" arm)
        sheet-2a                   -> contact sheet of the sentinels whose prompt changed plus the s12-s14 / s01-s04 groups
  2b  colour match (CPU only) lives in scripts/diagnostic/colormatch.py.

Run: PYTHONPATH=. python -m scripts.diagnostic.step2 <subcommand>
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
from pathlib import Path
from typing import Any

from scripts.diagnostic import bakeoff as b
from scripts.diagnostic import part_d as d
from scripts.diagnostic.common import OUT, ROOT

S2 = ROOT / "data/scratch/diagnostic/step2"
STEP0_PROMPTS = ROOT / "data/scratch/ceiling/sentinels_v4_step0/ri_prompts.json"
# (sentinel, ...) groups whose members are one person across panels; the auto-metric cannot see costume, so these are measured separately
SAME_PERSON_GROUPS = {"boy_s12_s14": ["s12_reborn_eyes_match_cut", "s13_young_palms_fist", "s14_reborn_window"],
                      "adult_s03_s04_s06": ["s03_fy_cliff_calm", "s04_fy_laughing", "s06_energy_surge_boom"]}


def compile_prompts(path: Path) -> None:
    """Offline compile of the 14 RI prompts through the same path as step0_rerun.cmd_ri_prompts (induced style lead put back)."""
    import scripts.ceiling.world_director as wd
    from scripts.ceiling.auto_panel_engine import induced_style_lead
    from scripts.ceiling.run_autonomous_suite import INDUCED_PROFILES
    from scripts.diagnostic import part_c4 as c4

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
    rows = {sid: {"panel_id": v["panel_id"], "prompt": v["prompt"], "costume": v["spec"].get("costume", ""), "outfit_id": v["spec"].get("outfit_id", "")}
            for sid, v in comp.items()}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print("wrote", len(rows), "prompts to", path, "ledger_enabled=", os.environ.get("ECHOTALES_OUTFIT_LEDGER", "1"))


def prompts_changed(on: dict[str, Any], off: dict[str, Any]) -> list[str]:
    return [sid for sid in on if on[sid]["prompt"] != off[sid]["prompt"]]


def cmd_prompts_on(_a: argparse.Namespace) -> None:
    os.environ.pop("ECHOTALES_OUTFIT_LEDGER", None)
    compile_prompts(S2 / "prompts_on.json")
    on = json.loads((S2 / "prompts_on.json").read_text())
    stored = json.loads(STEP0_PROMPTS.read_text())
    same = sum(on[s]["prompt"] == stored[s]["prompt"] for s in stored)
    print(f"ledger-on recompile equals Step 0 frozen prompts: {same}/{len(stored)}")


def cmd_prompts_off(_a: argparse.Namespace) -> None:
    os.environ["ECHOTALES_OUTFIT_LEDGER"] = "0"
    compile_prompts(S2 / "prompts_off.json")
    on = json.loads((S2 / "prompts_on.json").read_text())
    off = json.loads((S2 / "prompts_off.json").read_text())
    print("prompts that differ with the ledger off:", prompts_changed(on, off))


def _patch_bakeoff(root: Path, prompts: Path) -> None:
    """bakeoff's helpers read module globals at call time, so pointing them at the 2a directory reuses the Step 1 render code unchanged."""
    b.BO = root
    b.PROMPTS = prompts
    b.RUN_LOG = root / "run_log.jsonl"


def cmd_render(_a: argparse.Namespace) -> None:
    _patch_bakeoff(S2 / "ledger_off", S2 / "prompts_off.json")
    b.render_zimage("A", b.Q4)
    b.render_detail_a()


# --- score 2a -----------------------------------------------------------------------------------------------------------

def _score_dir(raw_root: Path, arm: str) -> dict[str, Any]:
    from scripts.ceiling.style_eval import SENTINEL_CAST_MAP

    ys = d.load_yaml()
    _, refs, _ = d.load_refs()
    res = {}
    for sid in d.SID_ORDER:
        for k in b.SEEDS:
            p = raw_root / "raw" / arm / f"{sid}_s{k}.png"
            if not p.exists():
                continue
            r = d.eval_image(p, SENTINEL_CAST_MAP[sid][0], bool(ys[sid].get("face_check")), refs)
            lo, hi = d.FACE_RANGE[sid]
            r["faces_ok"] = lo <= r["faces"] <= hi
            r["pass"] = b.auto_pass(sid, r)
            res[f"{sid}_s{k}"] = r
    return res


def cmd_score_2a(_a: argparse.Namespace) -> None:
    from scripts.diagnostic import seqmetrics as sm

    on_root, off_root = b.BO, S2 / "ledger_off"
    out: dict[str, Any] = {"on": _score_dir(on_root, "AD"), "off": _score_dir(off_root, "AD")}
    changed = prompts_changed(json.loads((S2 / "prompts_on.json").read_text()), json.loads((S2 / "prompts_off.json").read_text()))
    out["prompts_changed"] = changed
    # costume consistency: mean pairwise clothing-histogram distance within a one-person group, per seed, then averaged over seeds
    cons: dict[str, Any] = {}
    for name, sids in SAME_PERSON_GROUPS.items():
        cons[name] = {}
        for arm_name, root in (("on", on_root), ("off", off_root)):
            vals = []
            for k in b.SEEDS:
                paths = [root / "raw" / "AD" / f"{sid}_s{k}.png" for sid in sids]
                if all(p.exists() for p in paths):
                    vals.append(sm.costume_spread(paths))
            cons[name][arm_name] = {"per_seed": vals, "mean": round(sum(v for v in vals if v is not None) / max(1, len([v for v in vals if v is not None])), 4)}
    out["costume_spread"] = cons
    (OUT / "Step2a_scores.json").write_text(json.dumps(out, indent=1))
    tot = {k: f"{sum(v['pass'] for v in out[k].values())}/{len(out[k])}" for k in ("on", "off")}
    print(tot)
    print(json.dumps(cons, indent=1))


def _timing(root: Path) -> dict[str, Any]:
    p = root / "run_log.jsonl"
    recs = [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
    # the Step 1 log mixes arms A, C and D; only arm A (the t2i stage of AD) and AD's detail batch are comparable with the 2a run
    imgs = [r["seconds"] for r in recs if r.get("phase") == "image" and r.get("status") is None and r.get("arm") == "A"]
    det = [r for r in recs if r.get("phase") == "detail_batch" and r.get("arm") == "AD"]
    return {"t2i_s_per_shot": round(sum(imgs) / len(imgs), 2) if imgs else None,
            "detail_s_per_shot": round(sum(r["seconds"] for r in det) / sum(r["n"] for r in det), 2) if det else None}


def cmd_report_2a(_a: argparse.Namespace) -> None:
    sc = json.loads((OUT / "Step2a_scores.json").read_text())
    lines = ["| arm | pass (of 42) | faces in range | CCIP identity | t2i s/shot | detail s/shot |", "|---|---|---|---|---|---|"]
    for k, root in (("on", ROOT / "data/scratch/diagnostic/bakeoff"), ("off", S2 / "ledger_off")):
        rows = sc[k]
        ia = [v for v in rows.values() if v["ident_applicable"]]
        t = _timing(root)
        lines.append(f"| ledger {k} | {sum(v['pass'] for v in rows.values())}/{len(rows)} | {sum(v['faces_ok'] for v in rows.values())}/{len(rows)} | "
                     f"{sum(v.get('ident') == 'PASS' for v in ia)}/{len(ia)} | {t['t2i_s_per_shot']} | {t['detail_s_per_shot']} |")
    lines += ["", "prompts that differ with the ledger off: " + ", ".join(sc["prompts_changed"]), "", "| sentinel | on (of 3) | off (of 3) |", "|---|---|---|"]
    for sid in d.SID_ORDER:
        lines.append(f"| {sid} | " + " | ".join(str(sum(sc[k].get(f"{sid}_s{s}", {}).get("pass", False) for s in b.SEEDS)) for k in ("on", "off")) + " |")
    lines += ["", "| one-person group | spread on | spread off |", "|---|---|---|"]
    for name, v in sc["costume_spread"].items():
        lines.append(f"| {name} | {v['on']['mean']} | {v['off']['mean']} |")
    (OUT / "Step2a_report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def cmd_sheet_2a(_a: argparse.Namespace) -> None:
    on_root, off_root = ROOT / "data/scratch/diagnostic/bakeoff", S2 / "ledger_off"
    items = []
    for sid in [*SAME_PERSON_GROUPS["boy_s12_s14"], *SAME_PERSON_GROUPS["adult_s03_s04_s06"], "s07_clan_head_prayer", "s11_clan_head_window"]:
        for k in b.SEEDS[:1]:
            items += [(on_root / "raw/AD" / f"{sid}_s{k}.png", f"{sid[:3]} ON s{k}", None), (off_root / "raw/AD" / f"{sid}_s{k}.png", f"{sid[:3]} OFF s{k}", None)]
    d.grid(items, 4, (300, 340), OUT / "Step2a_sheet.png")
    print("sheet written")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("prompts-on", "prompts-off", "render", "score-2a", "report-2a", "sheet-2a"):
        sub.add_parser(n)
    a = ap.parse_args()
    globals()["cmd_" + re.sub("-", "_", a.cmd)](a)


if __name__ == "__main__":
    main()
