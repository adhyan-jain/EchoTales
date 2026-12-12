"""Exploratory position-in-chat study of locally supplied transcripts and EPUBs."""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

try:
    from scripts.eval.frontier_extract_units import extract_units, read_transcript
    from scripts.eval.frontier_verify import build_chapter_index, dialogue_metrics, verify_quotes
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from scripts.eval.frontier_extract_units import extract_units, read_transcript
    from scripts.eval.frontier_verify import build_chapter_index, dialogue_metrics, verify_quotes


def chat_positions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    chats: dict[str, list[str]] = {}
    result = []
    current_url = None
    turn_counts: dict[str, int] = {}
    for row in rows:
        current_url = row.get("url") or current_url
        if not current_url:
            continue
        chapters = chats.setdefault(current_url, [])
        preceding = turn_counts.get(current_url, 0)
        turn_counts[current_url] = preceding + 1
        key = str(row.get("ch") or "")
        # Setup keys are not chapter numbers and must not consume a position.
        if not current_url or not re.fullmatch(r"(?:ch(?:apter)?[ _-]*)?\d+(?:\.\d+)?", key, re.I):
            continue
        # Key "0" is a setup/reference turn in the real transcripts (the EPUB has no chapter 0,
        # which crashed the first real run), so it must not consume a chat position.
        if float(re.search(r"\d+(?:\.\d+)?", key).group()) < 1:
            continue
        if key not in chapters:
            chapters.append(key)
            result.append({"chapter_key": key, "chapter_number": float(re.search(r"\d+(?:\.\d+)?", key).group()),
                           "chat_index": list(chats).index(current_url) + 1,
                           "position": len(chapters), "url": current_url,
                           "preceding_turns": preceding})
    return result


def _ranks(values: list[float]) -> list[float]:
    ordered = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    i = 0
    while i < len(ordered):
        j = i + 1
        while j < len(ordered) and values[ordered[j]] == values[ordered[i]]:
            j += 1
        for k in ordered[i:j]:
            ranks[k] = (i + 1 + j) / 2
        i = j
    return ranks


def spearman(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    a, b = _ranks(xs), _ranks(ys)
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    numerator = sum((x - ma) * (y - mb) for x, y in zip(a, b, strict=True))
    denominator = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return numerator / denominator if denominator else None


def run_study(novels: list[tuple[str, str, str]], adapter: str = "generic",
              inventory: list[str] | None = None) -> dict[str, Any]:
    chapters = []
    for code, transcript, epub in novels:
        rows = read_transcript(transcript)
        positions = chat_positions(rows)
        for entry in positions:
            extraction = extract_units(transcript, entry["chapter_key"], chat_url=entry["url"])
            index = build_chapter_index(epub, entry["chapter_number"], adapter)
            dialogue = [u for u in extraction["units"] if u["kind"] == "dialogue"]
            for unit in dialogue:
                if unit.get("speaker"):
                    unit["names"] = [unit["speaker"]]
            metrics = dialogue_metrics(index, dialogue, inventory)
            quotes = [u["text"] for u in extraction["units"] if u["kind"] == "evidence_quote"]
            evidence = verify_quotes(index, quotes)
            exact = sum(r["status"] == "exact" for r in evidence)
            fuzzy = sum(r["status"] == "fuzzy" for r in evidence)
            chapters.append({"novel": code, **entry, "truncated": extraction["truncated"],
                             "json_found": extraction["json_found"],
                             "dialogue": metrics, "evidence": {"denominator": len(evidence),
                             "exact_precision": exact / len(evidence) if evidence else None,
                             "fuzzy_inclusive_precision": (exact + fuzzy) / len(evidence) if evidence else None,
                             "units": evidence}, "source_sha256": index["source_sha256"]})
    aggregates = {}
    for metric in ("exact_precision", "fuzzy_inclusive_precision"):
        aggregates[metric] = {}
        for pos in range(1, 6):
            values = [c["dialogue"][metric] for c in chapters if c["position"] == pos
                      and c["dialogue"][metric] is not None]
            aggregates[metric][str(pos)] = {"n": len(values), "mean": sum(values) / len(values) if values else None}
        pairs = [(c["position"], c["dialogue"][metric]) for c in chapters
                 if c["dialogue"][metric] is not None]
        aggregates[metric]["spearman"] = {"n": len(pairs), "rho": spearman(
            [p[0] for p in pairs], [p[1] for p in pairs])}
    return {"note": "Exploratory: small samples and chapter difficulty and chat history confound position.",
            "chapters": chapters, "aggregates": aggregates}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--novel", nargs=3, action="append", required=True, metavar=("CODE", "TRANSCRIPT", "EPUB"))
    parser.add_argument("--adapter", default="generic")
    parser.add_argument("--inventory", help="JSON list of chapter-visible names and aliases")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    inventory = json.loads(Path(args.inventory).read_text(encoding="utf-8")) if args.inventory else None
    result = run_study(args.novel, args.adapter, inventory)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
