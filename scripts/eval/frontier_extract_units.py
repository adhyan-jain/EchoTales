"""Extract locally logged storyboard lettering and evidence as verifier units."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

LETTERING_KEYS = {
    "dialogue": "dialogue", "dialog": "dialogue", "lines": "dialogue",
    "line": "dialogue", "speech": "dialogue", "balloons": "dialogue",
    "balloon": "dialogue", "thoughts": "thought", "thought": "thought",
    "captions": "narration", "caption": "narration", "narration": "narration",
    "sfx": "sfx", "sound_effects": "sfx", "sound_effect": "sfx",
}


def read_transcript(path: str | Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def _json_candidates(text: str) -> list[tuple[dict[str, Any], bool]]:
    # Close only complete JSON values; an unfinished string must never become evidence.
    decoder = json.JSONDecoder()
    candidates = []
    for match in re.finditer(r'\{\s*"chapter"\s*:', text):
        fragment = text[match.start():]
        try:
            obj, _ = decoder.raw_decode(fragment)
            candidates.append((obj, True))
            continue
        except json.JSONDecodeError:
            pass
        stack: list[str] = []
        in_string = escaped = False
        boundaries = []
        for i, char in enumerate(fragment):
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
            elif char == '"':
                in_string = True
            elif char in "[{":
                stack.append(char)
            elif char in "]}" and stack and stack[-1] == ("[" if char == "]" else "{"):
                stack.pop()
                boundaries.append((i + 1, stack.copy()))
        for end, open_stack in reversed(boundaries):
            repaired = fragment[:end] + "".join("]" if c == "[" else "}" for c in reversed(open_stack))
            try:
                obj = json.loads(repaired)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                candidates.append((obj, False))
                break
    return candidates


def _walk(obj: Any, keys: dict[str, str], turn: int, panel: Any = None,
          kind: str | None = None) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    if isinstance(obj, list):
        for value in obj:
            units.extend(_walk(value, keys, turn, panel, kind))
    elif isinstance(obj, str) and kind and obj.strip():
        units.append({"kind": kind, "text": obj, "panel_id": panel, "source_turn_index": turn})
    elif isinstance(obj, dict):
        panel = obj.get("panel_id", obj.get("panel_number", panel))
        if panel is None and ("panel" in obj or any(k in obj for k in keys)):
            panel = obj.get("panel", obj.get("id"))
        if kind and isinstance(obj.get("text"), str):
            unit = {"kind": kind, "text": obj["text"], "panel_id": panel, "source_turn_index": turn}
            if obj.get("speaker"):
                unit["speaker"] = obj["speaker"]
            units.append(unit)
        else:
            for key, value in obj.items():
                normalized = key.lower().replace(" ", "_").replace("-", "_")
                units.extend(_walk(value, keys, turn, panel, keys.get(normalized, kind)))
    return units


def _evidence(text: str, turn: int) -> list[dict[str, Any]]:
    # Restrict prose quotes to A so quoted storyboard dialogue is not counted twice.
    start = re.search(r"deliverable\s+a\b", text, re.I)
    if not start:
        return []
    end = re.search(r"deliverable\s+b\b", text[start.end():], re.I)
    section = text[start.end():start.end() + end.start()] if end else text[start.end():]
    quotes: list[str] = []

    def collect(value: Any, evidence: bool = False) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                collect(item, evidence or bool(re.search(r"evidence|quote", key, re.I)))
        elif isinstance(value, list):
            for item in value:
                collect(item, evidence)
        elif evidence and isinstance(value, str) and value.strip():
            quotes.append(value)

    decoder = json.JSONDecoder()
    spans = []
    for match in re.finditer(r"[{\[]", section):
        if any(lo <= match.start() < hi for lo, hi in spans):
            continue
        try:
            obj, end_pos = decoder.raw_decode(section[match.start():])
        except json.JSONDecodeError:
            continue
        spans.append((match.start(), match.start() + end_pos))
        collect(obj)
    prose = "".join(" " if any(lo <= i < hi for lo, hi in spans) else ch
                    for i, ch in enumerate(section))
    for quote in re.findall(r'“([^”]+)”|"([^"\n]+)"|「([^」]+)」', prose):
        quotes.append(next(q for q in quote if q))
    return [{"kind": "evidence_quote", "text": quote,
             "panel_id": None, "source_turn_index": turn} for quote in quotes]


def extract_units(path: str | Path, chapter_key: str,
                  lettering_keys: dict[str, str] | None = None,
                  chat_url: str | None = None) -> dict[str, Any]:
    """Return units and extraction diagnostics; turn indices are zero-based JSONL rows."""
    rows = read_transcript(path)
    turns = []
    current_url = None
    for i, row in enumerate(rows):
        current_url = row.get("url") or current_url
        if (row.get("role") == "assistant" and str(row.get("ch", "")) == str(chapter_key)
                and (chat_url is None or current_url == chat_url)):
            turns.append((i, str(row.get("text") or "")))
    keys = LETTERING_KEYS if lettering_keys is None else lettering_keys
    candidates = []
    for index, text in turns:
        for obj, complete in _json_candidates(text):
            candidates.append((complete, index, obj))
    # Continuations can complete an object started in an earlier assistant turn.
    for pos, (index, text) in enumerate(turns):
        if _json_candidates(text) and not any(c[0] and c[1] == index for c in candidates):
            combined = text + "".join(t for _, t in turns[pos + 1:])
            for obj, complete in _json_candidates(combined):
                if complete:
                    candidates.append((True, index, obj))
    selected = max(candidates, key=lambda c: (c[0], c[1]), default=None)
    units = _walk(selected[2], keys, selected[1]) if selected else []
    if selected:
        # A reconstructed object can contain complete panels from later turns.
        for unit in units:
            for index, text in turns:
                if index >= selected[1] and unit["text"] in text:
                    unit["source_turn_index"] = index
                    break
    evidence = []
    for index, text in turns:
        found = _evidence(text, index)
        if found:
            evidence = found
    units.extend(evidence)
    return {"units": units, "truncated": bool((selected and not selected[0]) or
                              (not selected and any(re.search(r'{\s*"chapter"\s*:', text) for _, text in turns))),
            "json_found": bool(candidates), "assistant_turns": len(turns)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transcript", required=True)
    parser.add_argument("--chapter", required=True, help="Transcript chapter key")
    parser.add_argument("--output", required=True, help="Verifier-compatible JSON list")
    parser.add_argument("--lettering-keys", help="JSON mapping of field names to kinds")
    args = parser.parse_args()
    keys = json.loads(Path(args.lettering_keys).read_text(encoding="utf-8")) if args.lettering_keys else None
    result = extract_units(args.transcript, args.chapter, keys)
    Path(args.output).write_text(json.dumps(result["units"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "units"}), file=sys.stderr)


if __name__ == "__main__":
    main()
