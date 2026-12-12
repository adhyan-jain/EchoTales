"""Local chapter verification. Inputs and output stay on the caller's machine.

Units are strings or objects with ``text`` or ordered ``parts``; objects can
also carry ``names``, ``kinship`` and ``ranks`` lists of asserted strings.
An inventory is a JSON list of attested strings (names and aliases included).
Offsets are zero-based, end-exclusive Unicode character offsets within a block.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from echotales.pipeline.ingest.adapters import get_adapter
from echotales.pipeline.ingest.epub import Epub

FUZZY_THRESHOLD = 0.90
_QUOTES = re.compile(r'“[^”]*”|"[^"\n]*"|「[^」]*」|『[^』]*』')
_TOKENS = re.compile(r"\w+(?:['’]\w+)*", re.UNICODE)
_TRANSLATE = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "—": "-", "–": "-"})


def build_chapter_index(epub_path: str | Path, chapter: float, adapter: str = "generic") -> dict[str, Any]:
    """Use the ingestion adapter, including its TOC and source-specific rules."""
    path = Path(epub_path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with Epub(path) as epub:
        # The plan records shared-file chapters previously ingested as duplicates;
        # using the same adapter retains its anchor and continuation fixes.
        chapters = [c for c in get_adapter(adapter)(epub, "verification").chapters() if c.number == chapter]
    if len(chapters) != 1:
        raise ValueError(f"expected one chapter {chapter:g}, found {len(chapters)}")
    found = chapters[0]
    return {"source_sha256": digest, "chapter": found.number, "adapter": adapter,
            "source_href": found.source_href,
            "blocks": [{"index": b.index, "text": b.text} for b in found.blocks]}


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).translate(_TRANSLATE).split())


def _mapped(text: str) -> tuple[str, list[tuple[int, int]]]:
    # Preserve source offsets through NFC and collapsed whitespace, including combining marks.
    chars: list[str] = []
    spans: list[tuple[int, int]] = []
    for m in re.finditer(r"\s+|[^\s\u0300-\u036f][\u0300-\u036f]*|[\u0300-\u036f]+", text):
        value = " " if m.group().isspace() else unicodedata.normalize("NFC", m.group()).translate(_TRANSLATE)
        for char in value:
            chars.append(char)
            spans.append((m.start(), m.end()))
    while chars and chars[0] == " ":
        chars.pop(0)
        spans.pop(0)
    while chars and chars[-1] == " ":
        chars.pop()
        spans.pop()
    return "".join(chars), spans


def _distance(a: list[str], b: list[str]) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            new.append(min(new[-1] + 1, row[j] + 1, row[j - 1] + (x != y)))
        row = new
    return row[-1]


def _match(index: dict[str, Any], quote: str, dialogue: bool) -> dict[str, Any]:
    needle = _normalized(quote)
    if dialogue and len(needle) >= 2 and needle[0] == needle[-1] == '"':
        needle = needle[1:-1].strip()
    exact: list[dict[str, Any]] = []
    fuzzy: list[dict[str, Any]] = []
    for block in index["blocks"]:
        text = block["text"]
        regions = [(m.start() + 1, m.end() - 1) for m in _QUOTES.finditer(text)] if dialogue else [(0, len(text))]
        for lo, hi in regions:
            normalized, mapping = _mapped(text[lo:hi])
            if not needle:
                continue
            start = 0
            while (pos := normalized.find(needle, start)) >= 0:
                exact.append({"block": block["index"], "start": lo + mapping[pos][0],
                              "end": lo + mapping[pos + len(needle) - 1][1], "similarity": 1.0})
                start = pos + 1
            tokens = list(_TOKENS.finditer(normalized))
            query = [m.group().casefold() for m in _TOKENS.finditer(needle)]
            if len(query) < 5:
                continue
            # At 0.90, only lengths within this range can possibly pass.
            for size in range(max(1, int(len(query) * FUZZY_THRESHOLD)), int(len(query) / FUZZY_THRESHOLD) + 1):
                for i in range(len(tokens) - size + 1):
                    window = tokens[i:i + size]
                    words = [m.group().casefold() for m in window]
                    score = 1 - _distance(query, words) / max(len(query), len(words))
                    if score >= FUZZY_THRESHOLD:
                        a, b = window[0].start(), window[-1].end()
                        fuzzy.append({"block": block["index"], "start": lo + mapping[a][0],
                                      "end": lo + mapping[b - 1][1], "similarity": score})
    # Overlapping fuzzy windows are alternative alignments, not independent occurrences.
    fuzzy.sort(key=lambda m: (-m["similarity"], m["block"], m["start"]))
    unique: list[dict[str, Any]] = []
    for hit in fuzzy:
        if not any(hit["block"] == other["block"] and hit["start"] < other["end"] and other["start"] < hit["end"] for other in unique):
            unique.append(hit)
    matches = exact if exact else unique
    return {"quote": quote, "status": "exact" if exact else "fuzzy" if unique else "unmatched",
            "matches": matches, "ambiguous": len(matches) > 1}


def verify_quotes(chapter_index: dict[str, Any], quotes: list[str]) -> list[dict[str, Any]]:
    """Find evidence anywhere in chapter blocks; dialogue scoring is stricter."""
    return [_match(chapter_index, quote, False) for quote in quotes]


def dialogue_metrics(chapter_index: dict[str, Any], emitted_units: list[Any], inventory: list[str] | None = None) -> dict[str, Any]:
    """Score readable units and explicitly supplied assertions against the inventory."""
    results = []
    assertions: dict[str, list[str]] = {key: [] for key in ("names", "kinship", "ranks")}
    for unit in emitted_units:
        if isinstance(unit, str):
            text = unit
        else:
            text = " ".join(unit["parts"]) if "parts" in unit else unit.get("text")
            for key in assertions:
                assertions[key].extend(unit.get(key, []))
        results.append(_match(chapter_index, text, True) if isinstance(text, str) and text.strip() else
                       {"quote": text, "status": "unreadable", "matches": [], "ambiguous": False})
    counts = {key: sum(r["status"] == key for r in results) for key in ("exact", "fuzzy", "unmatched", "unreadable")}
    total = len(results)
    attested = {_normalized(item).casefold() for item in inventory} if inventory is not None else None
    facts = {}
    for category, values in assertions.items():
        normalized = [_normalized(v).casefold() for v in values]
        missing = sorted(set(normalized) - attested) if attested is not None else None
        facts[category] = {"assertions": len(values), "unique_assertions": len(set(normalized)),
                           "unattested_count": len(missing) if missing is not None else None,
                           "unattested": missing}
    return {"threshold": FUZZY_THRESHOLD, "denominator": total, "counts": counts,
            "exact_precision": counts["exact"] / total if total else None,
            "fuzzy_inclusive_precision": (counts["exact"] + counts["fuzzy"]) / total if total else None,
            "inventory_supplied": inventory is not None, "assertions": facts, "units": results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--epub", required=True)
    parser.add_argument("--chapter", required=True, type=float)
    parser.add_argument("--units", required=True, help="JSON list of strings or unit objects")
    parser.add_argument("--inventory", help="JSON list of chapter-visible attested names, aliases and terms")
    parser.add_argument("--adapter", default="generic", help="pipeline source adapter (default: generic)")
    args = parser.parse_args()
    index = build_chapter_index(args.epub, args.chapter, args.adapter)
    units = json.loads(Path(args.units).read_text(encoding="utf-8"))
    inventory = json.loads(Path(args.inventory).read_text(encoding="utf-8")) if args.inventory else None
    print(json.dumps({"source_sha256": index["source_sha256"], "chapter": index["chapter"],
                      "adapter": index["adapter"], "metrics": dialogue_metrics(index, units, inventory)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
