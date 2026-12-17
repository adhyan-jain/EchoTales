"""Phase 3 B3 page-first vs flat-baseline comparison harness on existing panels."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import blind_pairs
from echotales.pipeline.pages.adapt_export import export_adaptation
from echotales.pipeline.storyboard.schema import Storyboard
from echotales.pipeline.storyboard.sequence import plan_sequence


def _flat_baseline_pages(panel_count: int, per_page: int = 2) -> list[list[int]]:
    return [list(range(i, min(i + per_page, panel_count))) for i in range(0, panel_count, per_page)]


def run_b3_comparison(
    board: Storyboard,
    images: dict[str, Path],
    out_dir: Path,
    *,
    quality: str = "standard",
) -> dict:
    """Compare page-first `plan_sequence` against flat 2-panel baseline on existing panels."""
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=False)

    page_first_plan = plan_sequence(board, quality=quality)
    flat_plan = {
        "panels": page_first_plan["panels"],
        "pages": _flat_baseline_pages(len(board.panels)),
    }

    pf_dir = root / "page_first"
    bl_dir = root / "flat_baseline"
    pf_export = export_adaptation(board, page_first_plan, images, pf_dir, "comic")
    bl_export = export_adaptation(board, flat_plan, images, bl_dir, "comic")

    pf_pages = [Path(p) for p in pf_export["formats"]["comic"]["paths"] if str(p).endswith(".png")]
    bl_pages = [Path(p) for p in bl_export["formats"]["comic"]["paths"] if str(p).endswith(".png")]
    pair_count = min(len(pf_pages), len(bl_pages))

    ids_list = [f"page_{i + 1:03d}" for i in range(pair_count)]
    pf_blind_src = root / "blind_src_pf"
    bl_blind_src = root / "blind_src_bl"
    pf_blind_src.mkdir()
    bl_blind_src.mkdir()
    for pid, pf_p, bl_p in zip(ids_list, pf_pages[:pair_count], bl_pages[:pair_count], strict=True):
        (pf_blind_src / f"{pid}.png").write_bytes(pf_p.read_bytes())
        (bl_blind_src / f"{pid}.png").write_bytes(bl_p.read_bytes())

    ids_path = root / "ids.txt"
    ids_path.write_text("\n".join(ids_list) + "\n", encoding="utf-8")
    if pair_count:
        blind_pairs.build(
            pf_blind_src,
            bl_blind_src,
            ids_path,
            root / "blind",
            "page_first",
            "flat_baseline",
            both_orders=True,
        )
        sealed = root / "sealed"
        sealed.mkdir(mode=0o700)
        os.replace(root / "blind" / "key_SEALED.json", sealed / "key_SEALED.json")
        (sealed / "key_commitment.txt").write_bytes((root / "blind" / "key_commitment.txt").read_bytes())

    flags = ["calibrated_independent_ballots_missing"]
    if len(pf_pages) < 30:
        flags.append("pages_under_30")

    report = {
        "status": "unverified",
        "flags": flags,
        "panel_count": len(board.panels),
        "page_first_pages": len(pf_pages),
        "flat_baseline_pages": len(bl_pages),
        "blind_pair_count": pair_count,
        "hero_openings": sum(1 for p in page_first_plan.get("page_plan", []) if p.get("opens_hero_beat")),
        "page_first_overflow": len(pf_export["overflow"]),
        "flat_baseline_overflow": len(bl_export["overflow"]),
    }
    (root / "b3_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storyboard", required=True)
    parser.add_argument("--images-dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--quality", default="standard")
    args = parser.parse_args()
    board = Storyboard.model_validate_json(Path(args.storyboard).read_text(encoding="utf-8"))
    img_dir = Path(args.images_dir)
    images = {p.panel_id: img_dir / f"{i:04d}.png" for i, p in enumerate(board.panels)}
    print(json.dumps(run_b3_comparison(board, images, Path(args.out), quality=args.quality), indent=2))


if __name__ == "__main__":
    main()
