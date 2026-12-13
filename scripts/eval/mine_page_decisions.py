"""Mine numeric page decisions without persisting transcript text."""

import argparse
import json
import re
import statistics
from pathlib import Path

# LotM and ORV transcripts write "Page 2 of 7 — Title" with no chapter in the header, so the chapter then comes from the turn key.
HEADER = re.compile(r"\b(?:Chapter\s+(\d+)\s*[—–-]\s*)?Page\s+(\d+)\s*(?:/|of)\s*(\d+)", re.I)
PANELS = re.compile(r"\bPanels?\s+(\d+)\s*[–—-]\s*(\d+)\b", re.I)
WORDS = re.compile(r"\b[\w]+(?:['’][\w]+)*\b")
KEYWORDS = ("splash", "full-page", "wide", "establishing", "close-up", "two-shot", "over-the-shoulder")


def mine(transcript, chapters=None):
    pages = []
    for line in transcript:
        turn = json.loads(line)
        # Setup turns use non-numeric keys such as "setup1" (LotM and ORV transcripts); skip them.
        if not str(turn["ch"]).isdigit() or int(turn["ch"]) < 1 or turn["role"].lower() != "assistant":
            continue
        text = turn["text"]
        header = HEADER.search(text)
        if not header:
            continue
        chapter = int(header.group(1) or turn["ch"])
        page, total = int(header.group(2)), int(header.group(3))
        if chapters is not None and chapter not in chapters:
            continue
        panel_match = PANELS.search(text)
        panels = None
        if panel_match:
            start, end = map(int, panel_match.groups())
            if end >= start:
                panels = end - start + 1
        # The wrapper and header are transcript metadata, not lettering.
        lines = text.splitlines()
        lettering = "\n".join(
            line for line in lines
            if not HEADER.search(line) and line.strip().lower() != "chatgpt said:"
        )
        flags = {
            keyword: bool(re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", text, re.I))
            for keyword in KEYWORDS
        }
        pages.append({
            "chapter": chapter, "page": page, "total_pages": total, "panels": panels,
            "lettering_words": len(WORDS.findall(lettering)),
            "dialogue_spans": len(re.findall(r'"[^"\n]*"', lettering)),
            "caption_lines": sum(bool(re.match(r"\s*(?:caption|narration)\b", line, re.I)) for line in lettering.splitlines()),
            "shot_keywords": flags, "images": len(turn.get("images") or []),
        })
    summary = {}
    for chapter in sorted({page["chapter"] for page in pages}):
        group = [page for page in pages if page["chapter"] == chapter]
        known = [page for page in group if page["panels"] is not None]
        panel_counts = [page["panels"] for page in known]
        summary[str(chapter)] = {
            "pages": len(group),
            "mean_panels_per_page": statistics.mean(panel_counts) if panel_counts else None,
            "median_panels_per_page": statistics.median(panel_counts) if panel_counts else None,
            "mean_lettering_words_per_panel": (
                sum(page["lettering_words"] for page in known) / sum(panel_counts)
                if panel_counts else None
            ),
            "shot_keyword_counts": {keyword: sum(page["shot_keywords"][keyword] for page in group) for keyword in KEYWORDS},
        }
    return {"pages": pages, "chapters": summary}


def chapter_range(value):
    match = re.fullmatch(r"(\d+)-(\d+)", value)
    if not match or int(match[1]) < 1 or int(match[1]) > int(match[2]):
        raise argparse.ArgumentTypeError("chapters must be an inclusive range, e.g. 4-6")
    return range(int(match[1]), int(match[2]) + 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--chapters", type=chapter_range)
    args = parser.parse_args()
    with args.transcript.open(encoding="utf-8") as source:
        result = mine(source, args.chapters)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
