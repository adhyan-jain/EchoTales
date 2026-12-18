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
from PIL import Image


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
    # Compare spans ending at shared page boundaries. Each pair contains
    # exactly the same panels, even when the two layouts paginate differently.
    def boundaries(pages):
        result, total = {}, 0
        for index, page in enumerate(pages):
            total += len(page)
            result[total] = index + 1
        return result

    pf_bounds = boundaries(page_first_plan["pages"])
    bl_bounds = boundaries(flat_plan["pages"])
    ends = sorted(pf_bounds.keys() & bl_bounds.keys())
    groups = []
    previous, pf_start, bl_start = 0, 0, 0
    pf_blind_src = root / "blind_src_pf"
    bl_blind_src = root / "blind_src_bl"
    pf_blind_src.mkdir()
    bl_blind_src.mkdir()

    def concatenate(paths, target):
        images = []
        for path in paths:
            with Image.open(path) as image:
                images.append(image.convert("RGB"))
        canvas = Image.new("RGB", (max(i.width for i in images),
                                   sum(i.height for i in images)), "white")
        y = 0
        for image in images:
            canvas.paste(image, (0, y))
            y += image.height
        canvas.save(target)

    for end in ends:
        pid = f"span_{previous:04d}_{end:04d}"
        pf_end, bl_end = pf_bounds[end], bl_bounds[end]
        concatenate(pf_pages[pf_start:pf_end], pf_blind_src / f"{pid}.png")
        concatenate(bl_pages[bl_start:bl_end], bl_blind_src / f"{pid}.png")
        groups.append({"id": pid,
                       "panel_ids": [p.panel_id for p in board.panels[previous:end]],
                       "page_first_pages": list(range(pf_start, pf_end)),
                       "flat_baseline_pages": list(range(bl_start, bl_end))})
        previous, pf_start, bl_start = end, pf_end, bl_end
    if previous != len(board.panels):
        raise ValueError("comparison does not cover the complete storyboard")
    pair_count = len(groups)
    ids_list = [group["id"] for group in groups]
    (root / "comparison_groups.json").write_text(json.dumps(groups, indent=2), encoding="utf-8")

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
    if min(len(pf_pages), len(bl_pages)) < 30:
        flags.append("pages_under_30")

    report = {
        "status": "unverified",
        "flags": flags,
        "comparison_unit": "matched_panel_span",
        "comparison_groups": groups,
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
