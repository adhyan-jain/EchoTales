"""Step 0 rerun, LotM ch1: capture what the live suite path would render, without rendering.

Runs `run_autonomous_suite.run_chapter_scenes` for the `lotm_ch01_full` job (same breakdowns, panel cap, style override as the
suite) with `run_autonomous_scene_render` replaced by a recorder. The planner, world bible, fact cleaning, prop ledger and
(where the tree has them) outfit ledger and scoped facts all run exactly as in a real run; only the diffusion step is skipped, so
the same file works against an old code tree (git archive of the commit before the Step 0 fixes) and the current one.

  python -m scripts.diagnostic.step0_lotm_capture <out.json>      (run from the tree root; needs ollama for the planner)
"""

from __future__ import annotations

import dataclasses
import json
import shutil
import sys
from pathlib import Path


def main(out_path: Path) -> None:
    from scripts.ceiling import run_autonomous_suite as suite
    from scripts.ceiling.auto_panel_engine import compile_autonomous_prompt
    from scripts.ceiling.world_director import DONGHUA_STYLE_LEAD, LOTM_PALETTE

    recs: list[dict] = []

    def recorder(bd, wb, traits, panels, out_dir, *, picks=None, spec_key_map=None, **_kw):
        forb = tuple(str(m.get("item", "")).strip() for m in bd.get("must_not_show", []) if str(m.get("item", "")).strip())
        beats = {b.get("beat_index"): (b.get("block_from"), b.get("block_to")) for b in bd.get("beats", [])}
        for p in panels:
            recs.append({
                "scene": str(bd.get("scene_id", "")),
                "panel_id": p.panel_id,
                "beat_index": p.beat_index,
                "beat_blocks": list(beats.get(p.beat_index, (None, None))),
                "prompt": compile_autonomous_prompt(p, wb, traits, forbidden_items=forb, spec_key_map=spec_key_map),
                "spec": dataclasses.asdict(p),
                "wb_style_lead": wb.style_lead,
            })
        return []

    suite.run_autonomous_scene_render = recorder
    work = out_path.parent / (out_path.stem + "_work")
    work.mkdir(parents=True, exist_ok=True)
    # the fact extractor is an LLM pass that was cached by the m16b run; reusing it keeps old/new arms on the same facts
    cached = Path("data/scratch/ceiling/auto_suite_m16b/lotm_ch01_full/world_facts.json")
    if cached.exists():
        shutil.copy(cached, work / "world_facts.json")
    try:
        suite.run_chapter_scenes(
            "lotm_ch01_full", "lord-of-the-mysteries", Path("data/db/lord-of-the-mysteries.db"), 1,
            sorted(Path("data/scratch/ceiling/chapter_bd/lotm_ch01").glob("w*.json")), work, max_panels_per_scene=5,
            wb_overrides={"style_lead": f"{DONGHUA_STYLE_LEAD} {LOTM_PALETTE}", "cinematic": True},
        )
    except Exception as exc:  # the sheet/pdf step after an empty render is expected to fail; the recorder already has the panels
        print("post-capture step ended with", type(exc).__name__, exc, file=sys.stderr)
    out_path.write_text(json.dumps(recs, indent=1), encoding="utf-8")
    print("captured", len(recs), "panels ->", out_path)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
