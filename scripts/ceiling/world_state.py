"""Stepwise, block-by-block world-state tracker grounded in verbatim text quotes."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

VALID_KINDS: frozenset[str] = frozenset({"appearance", "clothing", "wound", "location", "object", "era_tech"})

DEFAULT_CLAIM_VOCAB: tuple[str, ...] = (
    "beard", "goatee", "mustache", "moustache", "glowing", "grey hair", "gray hair",
    "long hair", "short hair", "robe", "uniform", "armor", "cloak", "hat", "top hat",
    "glasses", "spectacles", "scar", "lantern", "typewriter", "sword", "revolver",
    "candle", "neon", "computer",
)

_PROMPT_TEMPLATE = """Extract ONLY visual, physical, location, object, or era/technology facts directly stated in the numbered text blocks below.
Return JSON matching exactly:
{{"facts":[{{"block":0,"subject":"Name","kind":"appearance|clothing|wound|location|object|era_tech","value":"concise fact","quote":"verbatim substring <=160 chars"}}]}}

Rules:
- Only include facts explicitly stated in the text. Never infer or invent details.
- "quote" MUST be copied character-for-character from that block's text (at most 160 characters).
- Use subject "world" when kind is "era_tech".

Blocks:
{blocks_text}
"""


@dataclass(frozen=True, slots=True)
class Fact:
    """Single canon fact anchored to a chapter block by a verbatim quote."""

    block: int
    subject: str
    kind: str
    value: str
    quote: str


def _norm_ws(text: str) -> str:
    return " ".join(text.split())


def _ollama_json(prompt: str, *, model: str = "ministral-3:8b", max_tokens: int = 1200, keep_alive: int | str = "5m") -> dict[str, Any]:
    # Retry without `format="json"` if the local model rejects structured output mode.
    for use_format in (True, False):
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "think": False,
            "keep_alive": keep_alive,
            "options": {"temperature": 0.1, "num_ctx": 8192, "num_predict": max_tokens},
        }
        if use_format:
            body["format"] = "json"
        req = urllib.request.Request(
            "http://127.0.0.1:11434/api/chat",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            raw = data.get("message", {}).get("content", "{}").strip()
            s_i, e_i = raw.find("{"), raw.rfind("}")
            if s_i != -1 and e_i > s_i:
                raw = raw[s_i : e_i + 1]
            parsed = json.loads(raw, strict=False)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            if not use_format:
                raise
    return {}


_ASIDE = re.compile(
    r"\b(proverb|idiom|saying|fable|parable|legend (?:has|says)|in (?:ancient|olden) times|once upon a time|"
    r"translator'?s? note|author'?s? note)\b",
    re.IGNORECASE,
)


def is_aside(block: str) -> bool:
    """True for a narrator's proverb, fable or note: it names things (dragons, robes) that are not in the scene.

    Why: LotM ch1 block 72 explains the "Lord Ye loves dragons" proverb; its dragons became embroidered dragon robes
    on the protagonist in 7 of 8 m9 panels (independent judge, 2026-12-04).
    """
    return bool(_ASIDE.search(block.replace("\u2019", "'")))


def extract_facts(
    blocks: list[str],
    *,
    model: str = "ministral-3:8b",
    window: int = 6,
    llm: Callable[[str], dict[str, Any]] | None = None,
) -> list[Fact]:
    """Walk blocks in windows and keep only facts whose quote appears verbatim in the block."""
    if not blocks:
        return []
    step = max(1, window)
    norm_blocks = [_norm_ws(b) for b in blocks]
    caller = llm or (lambda p: _ollama_json(p, model=model))
    facts: list[Fact] = []

    for start in range(0, len(blocks), step):
        end = min(len(blocks), start + step)
        blocks_text = "\n".join(f"[{idx}] {blocks[idx]}" for idx in range(start, end))
        res = caller(_PROMPT_TEMPLATE.format(blocks_text=blocks_text))
        raw_facts = res.get("facts") if isinstance(res, dict) else None
        if not isinstance(raw_facts, list):
            continue
        for item in raw_facts:
            if not isinstance(item, dict):
                continue
            blk = item.get("block")
            if not isinstance(blk, int) or isinstance(blk, bool) or not (0 <= blk < len(blocks)):
                continue
            kind = str(item.get("kind", "")).strip()
            subject = str(item.get("subject", "")).strip()
            value = str(item.get("value", "")).strip()
            quote = str(item.get("quote", "")).strip()
            if kind not in VALID_KINDS or not subject or not value or not quote or len(quote) > 160:
                continue
            # Hallucination guard: drop any claim not anchored by a verbatim substring of the block.
            if _norm_ws(quote) not in norm_blocks[blk]:
                continue
            if is_aside(blocks[blk]):
                continue
            if kind == "era_tech":
                subject = "world"
            facts.append(Fact(block=blk, subject=subject, kind=kind, value=value, quote=quote))
    return facts


_GENERIC_SUBJECT = frozenset({"appearance", "wound", "person", "name", "someone", "character", "figure", "clothing", "body"})
_META_WORDS = frozenset(
    ["material", "appearance", "state", "style", "size", "location", "glow", "design", "pattern", "patterns", "quantity", "arrangement", "reaction", "lettering", "color", "colour", "tip", "cap"]
)
_INJURY_RE = re.compile(r"blood|bleed|\bcut\b|gash|bruis|burn|scar|wound|bullet|\bhole|fractur|bandag|stab|swollen|gunshot|injur", re.I)
_SIMILE_RE = re.compile(r"\b(?:like|as though|as if|resembl\w*|seemed|similar to)\b", re.I)
_GARMENT = re.compile(
    r"shirt|coat|robe|dress|gown|trouser|pants|boot|shoe|hat|cap|cloak|cape|uniform|jacket|vest|scarf|skirt|tunic|"
    r"cravat|tie|sash|belt|glove|apron|armor|armour|kimono|sweater|collar|sleeve|mask|veil|pajama|nightgown|pyjama",
    re.I,
)
_PLACE_RE = re.compile(
    r"room|hall|house|home|street|city|town|village|kingdom|county|country|apartment|chamber|study|corridor|forest|"
    r"mountain|river|school|universit|palace|temple|shop|inn\b|garden|building|floor|window|door|wall|light|night|day|"
    r"cave|hill|road|bridge|market|harbou?r|ship|train|carriage|desk|bed",
    re.I,
)
_STATE_RE = re.compile(r"\bfelt\b|\bfeel|horrif|headache|\bpain\b|\bgaze\b|stupor|thinking|self-question|throbbing", re.I)
_ERA_RE = re.compile(
    r"revolver|\bgun|gas|pipe|lamp|steam|gear|machine|mechanical|carriage|railway|train|rifle|cannon|sword|armou?r|"
    r"castle|telegraph|candle|electric|phone|computer|subway|\bcar\b|era\b|century|ancient|western|european|medieval|"
    r"futur|modern|industrial|cultivat",
    re.I,
)


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", text.lower())}


def clean_facts(facts: list[Fact], figurative_spans: Iterable[str] = (), pov_subject: str = "") -> list[Fact]:
    """Drop facts that are not what their kind says, and bind generic subjects to the viewpoint character.

    m15 world_facts.json (72 facts) stored similes as wounds ("a blunt knife slicing through brain"), a sentence
    about sitting down as clothing, "unable to move limbs" as a location, "Klein Moretti" as an appearance, and
    subjects like "person"/"wound"/"world" with no owner. Every fact reaches the planner as canon, so each wrong one
    is drawn. The checks are structural (kind needs its own noun class), never per novel.
    """
    spans = [_tokens(x) for x in figurative_spans]
    out: list[Fact] = []
    for f in facts:
        q, v = _tokens(f.quote), _tokens(f.value)
        if q and any(sp and len(q & sp) / len(q) >= 0.6 for sp in spans):
            continue
        content = v or _tokens(f.value + " " + f.quote)
        if content and content <= _META_WORDS:
            continue
        subject = f.subject
        if f.kind in ("appearance", "wound", "clothing") and subject.strip().lower() in _GENERIC_SUBJECT:
            if not pov_subject:
                continue
            subject = pov_subject
        text = f"{f.value} {f.quote}"
        if f.kind == "wound" and (not _INJURY_RE.search(f.value) or (_SIMILE_RE.search(f.quote) and not _INJURY_RE.search(f.quote))):
            continue
        if f.kind == "clothing" and not _GARMENT.search(f.value):
            continue
        if f.kind == "location" and not (_PLACE_RE.search(f.value) or re.search(r"\b[A-Z][a-z]+ [A-Z][a-z]+", f.value)):
            continue
        if f.kind == "appearance" and (_STATE_RE.search(f.value) or re.fullmatch(r"(?:[A-Z][\w'-]*\s?)+(?:\(.*\))?", f.value.strip())):
            continue
        if f.kind == "era_tech" and not _ERA_RE.search(text):
            continue
        out.append(Fact(block=f.block, subject=subject, kind=f.kind, value=f.value, quote=f.quote))
    return out


def state_at(facts: list[Fact], block: int) -> dict[str, dict[str, str]]:
    """Return latest known value per kind for each subject up to `block` inclusive."""
    state: dict[str, dict[str, str]] = {}
    for fact in sorted((f for f in facts if f.block <= block), key=lambda f: f.block):
        subj = "world" if fact.kind == "era_tech" else fact.subject
        state.setdefault(subj, {})[fact.kind] = fact.value
    return state


def render_state_for_prompt(state: dict[str, dict[str, str]], subjects: list[str]) -> str:
    """Render requested subjects and world era_tech as compact plain-English lines."""
    lines: list[str] = []
    era = state.get("world", {}).get("era_tech")
    if era:
        lines.append(f"Setting is {era}.")
    seen: set[str] = set()
    for subj in subjects:
        if subj == "world" or subj in seen or not state.get(subj):
            continue
        seen.add(subj)
        lines.append(f"{subj} has {', '.join(state[subj].values())}.")
    return "\n".join(lines)


def unsupported_claims(text: str, state_blob: str, vocab: Iterable[str] = DEFAULT_CLAIM_VOCAB) -> list[str]:
    """Return appearance/clothing terms found in `text` that are absent from `state_blob`."""
    low_text, low_state = text.lower(), state_blob.lower()
    flagged: list[str] = []
    for term in vocab:
        t = term.strip().lower()
        if not t or t in flagged:
            continue
        pat = rf"\b{re.escape(t)}\b"
        if re.search(pat, low_text) and not re.search(pat, low_state):
            flagged.append(t)
    return flagged


def _load_chapter_blocks(db_path: Path, novel_id: str, chapter_num: int) -> list[str]:
    with sqlite3.connect(db_path) as conn:
        row = conn.execute("SELECT blocks_json FROM chapter WHERE novel_id=? AND number=?", (novel_id, chapter_num)).fetchone()
    if not row or not row[0]:
        raise ValueError(f"Chapter {chapter_num} for novel {novel_id!r} not found in {db_path}")
    return [b["text"] if isinstance(b, dict) else str(b) for b in json.loads(row[0])]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract stepwise world-state facts from a chapter.")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--novel", required=True)
    parser.add_argument("--chapter", required=True, type=int)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--model", default="ministral-3:8b")
    parser.add_argument("--window", type=int, default=6)
    args = parser.parse_args(argv)

    blocks = _load_chapter_blocks(args.db, args.novel, args.chapter)
    facts = extract_facts(blocks, model=args.model, window=args.window)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps([asdict(f) for f in facts], indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
