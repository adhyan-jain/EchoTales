"""The fastcoref workaround is evaluation-only: nothing under packages/ may import it."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_production_code_does_not_import_the_eval_compat_shim() -> None:
    offenders = [
        str(p.relative_to(ROOT))
        for p in (ROOT / "packages").rglob("*.py")
        if "fastcoref_compat" in p.read_text(encoding="utf-8", errors="ignore") and p.name != Path(__file__).name
    ]
    assert offenders == []
