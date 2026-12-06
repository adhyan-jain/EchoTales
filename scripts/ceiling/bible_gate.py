"""Step 8 bible validation gate: a locked fact is reused across chapters only after its evidence is found in the text.

Why: an unverified bible fact is copied into every later prompt, so one bad line (the unscoped adult-robe fact that
reached the reborn-boy panels, HANDOFF 1) repeats across a whole volume. Precision over recall (non-negotiable 7):
a fact the gate cannot verify goes to the owner's veto sheet instead of being reused, even if it is probably right.

What it checks is deliberately narrow and mechanical: a provenance label from a closed set, and that every evidence
quote occurs verbatim (after whitespace, case and quote-mark normalisation) in the stated chapter. It does NOT check
that the quote supports the value; that needs a judge and is reported as unmeasured, not assumed.

Outputs carry source text, so the CLI writes only under data/scratch/ (gitignored) and never to a committed path.
Usage: python -m scripts.ceiling.bible_gate --bible B.json --chapter ch1.txt [--chapter ch2.txt] [--out data/scratch/bible_gate]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# text: the text states it. inferred: the text implies it (a quote still anchors it). owner: the owner decided it.
# default: a renderer or model prior; it can never be shown to come from the text, so it is always vetoed.
PROVENANCE = ("text", "inferred", "owner", "default")
MIN_QUOTE_WORDS = 3  # a 1-2 word quote ("grey robe") matches almost any chapter, so it proves nothing.
SCRATCH = Path("data/scratch")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')).strip().lower()


def ratio(n: int, d: int) -> str:
    return "FAIL(0/0)" if d == 0 else f"{n}/{d} ({100 * n / d:.0f}%)"


@dataclass
class FactResult:
    id: str
    kind: str
    value: str
    provenance: str
    chapter: str | None
    quotes: list[str]
    reasons: list[str] = field(default_factory=list)
    basis: str = ""

    @property
    def validated(self) -> bool:
        return not self.reasons


@dataclass
class Report:
    results: list[FactResult]

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def validated(self) -> int:
        return sum(r.validated for r in self.results)

    @property
    def verdict(self) -> str:
        # 0/0 must fail: an empty bible or a mis-parsed file would otherwise "pass" with nothing checked.
        return "PASS" if self.total > 0 and self.validated == self.total else "FAIL"

    @property
    def by_kind(self) -> dict[str, tuple[int, int]]:
        out: dict[str, list[int]] = {}
        for r in self.results:
            c = out.setdefault(r.kind, [0, 0])
            c[0] += r.validated
            c[1] += 1
        return {k: (v[0], v[1]) for k, v in out.items()}

    @property
    def reason_counts(self) -> dict[str, int]:
        return dict(Counter(x for r in self.results for x in r.reasons))


def validate_fact(fact: Any, chapters: dict[str, str]) -> FactResult:
    if not isinstance(fact, dict):
        return FactResult("?", "?", "", "", None, [], ["malformed_fact"])
    quotes = [str(q) for q in (fact.get("evidence") or []) if str(q).strip()]
    chapter = fact.get("chapter") or None
    prov = str(fact.get("provenance") or "").strip().lower()
    res = FactResult(
        str(fact.get("id") or "?"), str(fact.get("kind") or "?"), str(fact.get("value") or ""), prov, chapter, quotes,
    )
    if not fact.get("id") or not fact.get("value"):
        res.reasons.append("malformed_fact")
    if not prov:
        res.reasons.append("provenance_missing")
    elif prov not in PROVENANCE:
        res.reasons.append("provenance_unknown")
    elif prov == "default":
        res.reasons.append("provenance_not_verifiable")
    if res.reasons:
        return res
    if prov == "owner":
        res.basis = "owner"
        return res
    if not quotes:
        res.reasons.append("no_evidence_quote")
        return res
    if chapter is not None and chapter not in chapters:
        # Widening to "any chapter" would let a quote from a different chapter vouch for a scoped fact.
        res.reasons.append("chapter_not_supplied")
        return res
    hay = _norm(chapters[chapter]) if chapter else " ".join(_norm(t) for t in chapters.values())
    for q in quotes:
        if len(_norm(q).split()) < MIN_QUOTE_WORDS:
            res.reasons.append("quote_too_short")
        elif _norm(q) not in hay:
            res.reasons.append("quote_not_in_text")
    res.reasons = list(dict.fromkeys(res.reasons))
    res.basis = "quote" if not res.reasons else ""
    return res


def validate_bible(bible: dict[str, Any], chapters: dict[str, str]) -> Report:
    raw = bible.get("facts") or []
    results = [validate_fact(f, chapters) for f in raw]
    ids = Counter(r.id for r in results if r.id != "?")
    for r in results:
        if ids[r.id] > 1:
            r.reasons.append("duplicate_id")
            r.basis = ""
    return Report(results)


def render_summary(rep: Report) -> str:
    lines = [f"Bible gate: {rep.verdict}", f"validated: {ratio(rep.validated, rep.total)}"]
    for k, (n, d) in sorted(rep.by_kind.items()):
        lines.append(f"  {k}: {ratio(n, d)}")
    for k, n in sorted(rep.reason_counts.items()):
        lines.append(f"  veto reason {k}: {n}/{rep.total}")
    return "\n".join(lines)


def render_veto_sheet(rep: Report) -> str:
    bad = [r for r in rep.results if not r.validated]
    out = [
        "# Bible veto sheet",
        "",
        f"Verdict **{rep.verdict}**; validated {ratio(rep.validated, rep.total)}. A fact below is NOT reused across chapters until you",
        "mark it `keep` (and it is relabelled `owner`) or `drop`. Silence means it stays out (precision over recall).",
        "Quote presence is checked mechanically; whether a quote supports its value is NOT checked.",
        "",
    ]
    if not bad:
        out.append("No facts to veto." if rep.total else "FAIL(0/0): no facts were supplied, nothing was checked.")
        return "\n".join(out) + "\n"
    out += ["| id | kind | value | provenance | chapter | reasons | decision |", "|---|---|---|---|---|---|---|"]
    for r in bad:
        cell = lambda s: str(s).replace("|", "/").replace("\n", " ")  # noqa: E731
        out.append(
            f"| `{r.id}` | {cell(r.kind)} | {cell(r.value)[:80]} | {cell(r.provenance) or '-'} | {r.chapter or 'any'} | "
            f"{', '.join(r.reasons)} | keep / drop |"
        )
    out += ["", "## Quotes offered", ""]
    for r in bad:
        for q in r.quotes:
            out.append(f"- `{r.id}`: \"{_norm(q)[:60]}\"")
    return "\n".join(out) + "\n"


def _under_scratch(out: Path) -> bool:
    try:
        out.resolve().relative_to((Path.cwd() / SCRATCH).resolve())
        return True
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bible", required=True, type=Path)
    ap.add_argument("--chapter", action="append", required=True, type=Path, help="chapter text file; its stem is the chapter id")
    ap.add_argument("--out", type=Path, default=SCRATCH / "bible_gate")
    a = ap.parse_args(argv)
    if not _under_scratch(a.out):
        ap.error(f"--out must be under {SCRATCH}/ (outputs quote source text and must never be committed): {a.out}")
    chapters = {p.stem: p.read_text(encoding="utf-8") for p in a.chapter}
    rep = validate_bible(json.loads(a.bible.read_text(encoding="utf-8")), chapters)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "veto_sheet.md").write_text(render_veto_sheet(rep), encoding="utf-8")
    doc = {"verdict": rep.verdict, "validated": rep.validated, "total": rep.total, "by_kind": rep.by_kind,
           "reasons": rep.reason_counts, "results": [asdict(r) | {"validated": r.validated} for r in rep.results]}
    (a.out / "report.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    print(render_summary(rep))
    return 0 if rep.verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
