"""Deterministic chapter scoreboard (heuristics require human review).

Manifest JSON: {"chapters": [{"chapter": 1, "epub": "book.epub",
"adapter": "generic", "inventory": "inventory.json", "systems":
{"local": {"units": "local.json", "plan": "plan.jsonl"},
"frontier": {"units": "frontier.json"}}}]}. Paths are relative to the
manifest. Units are a JSON list of strings or frontier_verify unit objects;
objects may explicitly list names, kinship and ranks assertions. Inventory:
{"entities": [{"name": "Mira", "aliases": ["M"]}], "kinship":
[{"term": "sister", "subject": "Mira", "object": "Sol"}], "ranks":
[{"term": "captain", "subject": "Mira"}]}. Facts are chapter-scoped.
Lexical term support does not establish who a relation belongs to; review quotes.
Fact rates use flagged non-sfx units / non-sfx units; unmatched uses readable dialogue.
A plan is JSONL with panel_id, prompt and cast [{self_id, label}]. Descriptors
are attributed only in single-character panels, since multi-cast prompts are ambiguous.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

if __package__:
    from scripts.eval.frontier_verify import build_chapter_index, dialogue_metrics
else:
    from frontier_verify import build_chapter_index, dialogue_metrics

KIN = re.compile(r"\b(?:father|mother|brother|sister|uncle|aunt|grandfather|grandmother|son|daughter|parent|parents|husband|wife|cousin)\b", re.I)
RANK = re.compile(r"\b(?:king|queen|prince|princess|emperor|empress|captain|general|commander|lord|lady|duke|duchess|chief|master|elder|baron|knight)\b", re.I)
NAME = re.compile(r"\b[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)*\b")
WORD = re.compile(r"\b[A-Za-z]+(?:[-’'][A-Za-z]+)*\b")
SUFFIX = re.compile(r"(?:['’](?:s|ve|ll|re|d|m)|n['’]t)$", re.I)
SFX = re.compile(r"[A-Z]+(?:[-'’][A-Z]+)*(?:\s+[A-Z]+(?:[-'’][A-Z]+)*){0,2}[.!?]*")
COMMON_WORDS = frozenset(
    word for line in Path(__file__).with_name("common_words.txt").read_text(encoding="utf-8").splitlines()
    if not line.startswith("#") for word in line.split()
)
DESCRIPTORS = {
    "age_band": re.compile(r"\b(?:child|young|teenager|teen|adult|elderly|old)\b", re.I),
    "gender": re.compile(r"\b(?:male|female|man|woman|boy|girl)\b", re.I),
    "hair": re.compile(r"\b(?:black|brown|blond|blonde|red|white|silver|gray|grey|blue|green)\s+hair\b", re.I),
}


def _text(unit):
    if isinstance(unit, str):
        return unit
    return " ".join(unit["parts"]) if "parts" in unit else unit.get("text") or ""


def _unit_class(unit):
    if isinstance(unit, str):
        return "sfx" if SFX.fullmatch(unit.strip()) else "dialogue"
    if unit.get("kind") == "sfx":
        return "sfx"
    return "narration" if unit.get("kind") in ("narration", "caption") else "dialogue"


def _base(word):
    base = SUFFIX.sub("", word).casefold()
    if word.casefold().endswith(("n't", "n’t")):
        return {"ca": "can", "wo": "will", "sha": "shall"}.get(base, base)
    return base


def _name_candidates(text, source_words):
    matches = list(WORD.finditer(text))
    candidates = []
    for match in matches:
        word = match.group()
        if word[0].isupper() and _base(word) not in source_words and _base(word) not in COMMON_WORDS:
            candidates.append(match)
    # Preserve adjacent name components as a single assertion.
    result = []
    for match in candidates:
        if result and text[result[-1][-1].end():match.start()].isspace():
            result[-1].append(match)
        else:
            result.append([match])
    return [text[group[0].start():group[-1].end()] for group in result]


def evaluate(index, units, inventory):
    names = {s.casefold() for e in inventory.get("entities", []) for s in [e["name"], *e.get("aliases", [])]}
    source = " ".join(b["text"] for b in index["blocks"])
    source_words = {_base(m.group()) for m in WORD.finditer(source)}
    names |= source_words
    # Individual components of attested multiword names should not be flagged.
    names |= {m.group().casefold() for name in names for m in NAME.finditer(name.title())}
    terms = {key: {v["term"].casefold() for v in inventory.get(key, [])} for key in ("kinship", "ranks")}
    findings = {key: [] for key in ("names", "kinship", "ranks")}
    totals = dict.fromkeys(findings, 0)
    classes = [_unit_class(unit) for unit in units]
    scored_count = len(units) - classes.count("sfx")
    for i, unit in enumerate(units):
        if classes[i] == "sfx":
            continue
        text = _text(unit)
        explicit = unit if isinstance(unit, dict) else {}
        for key, pattern in (("names", NAME), ("kinship", KIN), ("ranks", RANK)):
            values = (list(explicit.get(key, [])) if key in explicit else
                      _name_candidates(text, source_words | names) if key == "names" else
                      [m.group() for m in pattern.finditer(text)])
            for value in values:
                totals[key] += 1
                supported = (all(_base(m.group()) in names for m in WORD.finditer(value))
                             if key == "names" and WORD.search(value) else
                             value.casefold() in (names if key == "names" else terms[key]))
                if not supported:
                    findings[key].append({"unit": i, "quote": value})
    result = {}
    for key, values in findings.items():
        flagged = len({v["unit"] for v in values})
        result[key] = {"count": len(values), "assertion_count": totals[key],
                       "units_with_flag": flagged, "denominator": scored_count,
                       "rate": flagged / scored_count if scored_count else None, "quotes": values}
    # Match only dialogue, retaining original indexes for actionable quotes.
    dialogue = [(i, unit) for i, unit in enumerate(units) if classes[i] == "dialogue"]
    metrics = dialogue_metrics(index, [unit for _, unit in dialogue])
    unmatched = [{"unit": i, "quote": row["quote"]} for (i, _), row in zip(dialogue, metrics["units"], strict=True) if row["status"] == "unmatched"]
    readable = len(dialogue) - metrics["counts"]["unreadable"]
    result["unmatched"] = {"count": len(unmatched), "denominator": readable,
                           "units_with_flag": len(unmatched), "rate": len(unmatched) / readable if readable else None, "quotes": unmatched}
    flagged_units = {v["unit"] for values in findings.values() for v in values} | {v["unit"] for v in unmatched}
    result["any"] = {"count": len(flagged_units), "units_with_flag": len(flagged_units),
                     "denominator": scored_count, "rate": len(flagged_units) / scored_count if scored_count else None}
    result["sfx_units"] = classes.count("sfx")
    result["narration_units"] = classes.count("narration")
    return result


def identity_consistency(rows):
    characters = {}
    for row in rows:
        cast = row.get("cast", [])
        if len(cast) != 1:
            continue
        person = cast[0]
        key = person.get("self_id") or person["label"]
        record = characters.setdefault(key, {"label": person.get("label", key), "values": {k: set() for k in DESCRIPTORS}})
        for category, pattern in DESCRIPTORS.items():
            record["values"][category].update(m.group().casefold() for m in pattern.finditer(row.get("prompt", "")))
    return {key: {"label": value["label"], "values": {k: sorted(v) for k, v in value["values"].items()},
                  "conflicts": [k for k, v in value["values"].items() if len(v) > 1]}
            for key, value in characters.items()}


def comparison(chapters):
    metrics = ("names", "kinship", "ranks", "unmatched", "any")
    rows = []
    for chapter in chapters:
        scores = {system: {key: report[key] for key in (*metrics, "sfx_units", "narration_units")}
                  for system, report in chapter["systems"].items()}
        lower = {}
        for key in metrics:
            a = scores.get("local", {}).get(key, {}).get("rate")
            b = scores.get("frontier", {}).get(key, {}).get("rate")
            lower[key] = a < b if a is not None and b is not None else None
        rows.append({"chapter": chapter["chapter"], "systems": scores, "local_lower": lower})
    eligible = len(rows) == 6 and len({r["chapter"] for r in rows}) == 6
    summary = {}
    for key in metrics:
        wins = sum(r["local_lower"][key] is True for r in rows)
        summary[key] = {"win_count": wins, "win": eligible and wins >= 5}
    return {"rows": rows, "metrics": summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    base = args.manifest.resolve().parent
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    chapters = []
    for item in manifest["chapters"]:
        index = build_chapter_index(base / item["epub"], item["chapter"], item.get("adapter", "generic"))
        inventory = json.loads((base / item["inventory"]).read_text(encoding="utf-8"))
        systems = {}
        for name, spec in item["systems"].items():
            units = json.loads((base / spec["units"]).read_text(encoding="utf-8"))
            report = evaluate(index, units, inventory)
            if "plan" in spec:
                lines = (base / spec["plan"]).read_text(encoding="utf-8").splitlines()
                report["identity"] = identity_consistency([json.loads(line) for line in lines if line.strip()])
            systems[name] = report
        chapters.append({"chapter": item["chapter"], "systems": systems})
    print(json.dumps({"chapters": chapters, "comparison": comparison(chapters)}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
