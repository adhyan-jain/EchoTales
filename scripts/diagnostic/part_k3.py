"""K3 genre generalization driver: induce a profile per genre from text, storyboard through two arms, render, score.

Diagnostic only, no pipeline edits. Held-out genres (dracula, wotw) are refused unless `--final` is passed, which
is only done after the dev results are committed. Subcommands are resumable; LLM steps are file hand-offs
(prompt file written here, answer file written by a Sonnet sub-agent, validated here) because ollama is off limits.

  texts | induce-prompt | induce-check            step 1: profile induced from text only
  wb-prompt | wb-build | plan-prompt | plan-build  arm A: our compiler path (library called with seams)
  direct-check                                     arm B: profile-driven direct prompts
  render | judge-sheets | judge-apply | report     step 2-4
Run from the repo root:  python -m scripts.diagnostic.part_k3 <subcommand> --genre pnp
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from scripts.diagnostic import k3_lib as k
from scripts.diagnostic.common import OUT, ROOT
from scripts.diagnostic.genre_profile import MAX_QUOTE, PROMPT, GenreProfile, validate_profile

K3 = OUT / "K3"
TEXTS = ROOT / "data/scratch/diagnostic/texts"
GOLD = OUT / "K2/gold"


def gdir(g: str) -> Path:
    d = K3 / g
    d.mkdir(parents=True, exist_ok=True)
    return d


def wdir(g: str) -> Path:
    """Work files (prompts embed source text, raw model answers, images) live in the ignored scratch tree, never in git."""
    d = ROOT / "data/scratch/diagnostic/K3" / g
    d.mkdir(parents=True, exist_ok=True)
    return d


def guard(g: str, final: bool) -> None:
    if g not in k.GENRES:
        sys.exit(f"unknown genre {g}")
    if k.GENRES[g]["held_out"] and not final:
        sys.exit(f"{g} is HELD-OUT: refused without --final (final evaluation only, no tuning)")


def load_gold(g: str) -> dict:
    return json.loads((GOLD / k.GENRES[g]["gold"]).read_text(encoding="utf-8"))


def _source_excerpt(g: str) -> str:
    """The induction input: the K2 scene plus its surrounding chapter text, so the profile sees more than the scene alone."""
    raw = lambda n: (TEXTS / n).read_text(encoding="utf-8")  # noqa: E731
    if g == "pnp":
        t = raw("pnp.txt")
        i = t.find("CHAPTER III.")
        i = t.find("CHAPTER III.", i + 1) if t.count("CHAPTER III.") > 1 else i
        return t[i : t.find("CHAPTER IV.", i)]
    if g == "sherlock":
        t = raw("sherlock.txt")
        i = t.find("To Sherlock Holmes she is always")
        j = t.find("Quite so! You have not observed", i)
        return t[i : j + 700]
    if g == "alice":
        t = raw("alice.txt")
        i = [m.start() for m in re.finditer(r"CHAPTER I\.", t)][-1]
        return t[i : t.find("CHAPTER II.", i)]
    raise KeyError(g)


def cmd_texts(a: argparse.Namespace) -> None:
    guard(a.genre, a.final)
    text = k.join_paragraph_lines(k.normalize_source(_source_excerpt(a.genre)))
    p = gdir(a.genre) / "00_source.md"
    p.write_text(text, encoding="utf-8")
    print(p, len(text.split()), "words")


def cmd_induce_prompt(a: argparse.Namespace) -> None:
    """Write the exact K1 prompt (genre_profile.PROMPT) with the excerpt and, on a retry, the validator's feedback."""
    guard(a.genre, a.final)
    d, w = gdir(a.genre), wdir(a.genre)
    fb = ""
    if a.retry and (w / "profile_violations.txt").exists():
        fb = (
            "A previous answer was rejected for: "
            + (w / "profile_violations.txt").read_text()
            + "\n"
        )
    prompt = PROMPT.format(
        mq=MAX_QUOTE, feedback=fb, excerpts=(d / "00_source.md").read_text(encoding="utf-8")
    )
    (w / "induce_prompt.txt").write_text(prompt, encoding="utf-8")
    print(w / "induce_prompt.txt", len(prompt.split()), "words")


def cmd_induce_check(a: argparse.Namespace) -> None:
    guard(a.genre, a.final)
    d, w = gdir(a.genre), wdir(a.genre)
    raw = (w / "profile_raw.json").read_text(encoding="utf-8")
    m = re.search(r"\{.*\}", raw, re.S)
    errs: list[str] = []
    try:
        data = json.loads(m.group(0)) if m else {}
        data.setdefault("novel_id", a.genre)
        data["induced_by"] = a.induced_by
        prof = GenreProfile.model_validate(data)
        errs = validate_profile(prof, [(d / "00_source.md").read_text(encoding="utf-8")])
    except Exception as e:
        errs = [str(e)[:600]]
    log = (
        d / "induce_log.jsonl"
    )  # committed: one line per attempt, the record that the validator gated the profile
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"attempt_file": "profile_raw.json", "violations": errs}) + "\n")
    if errs:
        (w / "profile_violations.txt").write_text("; ".join(errs[:12]), encoding="utf-8")
        print("REJECTED", len(errs), errs[:6])
        sys.exit(1)
    OUT.joinpath(f"K3_profile_{a.genre}.json").write_text(
        prof.model_dump_json(indent=1), encoding="utf-8"
    )
    (w / "profile_violations.txt").unlink(missing_ok=True)
    print(f"ACCEPTED -> data/diagnostic/K3_profile_{a.genre}.json")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("texts", "induce-prompt", "induce-check"):
        p = sub.add_parser(name)
        p.add_argument("--genre", required=True)
        p.add_argument("--final", action="store_true")
        p.add_argument("--retry", action="store_true")
        p.add_argument("--induced-by", default="claude-sonnet-5-5 (sub-agent, effort medium)")
    a = ap.parse_args()
    globals()["cmd_" + a.cmd.replace("-", "_")](a)


if __name__ == "__main__":
    main()
