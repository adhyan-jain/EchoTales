"""List which end-to-end baseline artifacts exist for one chapter; exit 1 if any is missing.

Why: the 2026-11-22 e2e run found missing outputs (stats, monitor logs) only when writing the README. This gives one
checklist per (novel code, chapter) for the 2026-12-11 baseline.

Usage:  python scripts/eval/e2e_check.py --code RI --chapter 1 --version-dir data/novels/RI/panels/ch1/v1_baseline
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

VERSION_FILES = [
    "panel_plan.jsonl", "prompt_cache.json", "manifest.jsonl", "vision_check.jsonl", "render_artifact.jsonl",
    "run_stats.json",
]


def check(code: str, chapter: int, version_dir: Path, root: Path) -> dict[str, bool]:
    res: dict[str, bool] = {}
    for f in VERSION_FILES:
        res[f"version/{f}"] = (version_dir / f).is_file()
    refs = version_dir / "references"
    res["version/references/"] = refs.is_dir() and any(refs.iterdir())
    pages = root / "data" / "novels" / code / "pages" / f"ch{chapter}"
    for ext in ("png", "pdf", "cbz"):
        res[f"pages/*.{ext}"] = pages.is_dir() and any(pages.rglob(f"*.{ext}"))
    ev = root / "data" / "eval" / "e2e_baseline_20261211" / code / f"ch{chapter}"
    res["eval/*.summary.json"] = ev.is_dir() and any(ev.glob("*.summary.json"))
    res["eval/*.monitor.jsonl"] = ev.is_dir() and any(ev.glob("*.monitor.jsonl"))
    res["eval/e2e_dump_ch*.json"] = ev.is_dir() and any(ev.glob("e2e_dump_ch*.json"))
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True)
    ap.add_argument("--chapter", required=True, type=int)
    ap.add_argument("--version-dir", required=True, type=Path)
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    a = ap.parse_args()
    res = check(a.code, a.chapter, a.version_dir, a.root)
    for k, ok in res.items():
        print(f"{'OK     ' if ok else 'MISSING'} {k}")
    missing = [k for k, ok in res.items() if not ok]
    print(json.dumps({"missing": missing}))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
