"""Chapter-indexed narrative-risk catalogue for the three design novels (RI, ORV, LotM vol. 1).

Why: the replan asks for a machine-readable catalogue of where each of 17 narrative challenges is *likely*
to occur, kept apart from measured EchoTales failures. Cues are generic English phrase lexicons (no
character names, no novel-specific terms, nothing induced from these novels); a hit is a `narrative_risk`
flag, never a measured failure, and cue precision is unmeasured.

Copyright: only novel id, chapter number, category, cue count, rule id and character offsets are stored.
Never passage text. Offsets index the chapter text = story-content blocks (PROSE, DIALOGUE, SYSTEM_WINDOW)
joined by "\\n", as produced by the repo's own EPUB adapters (`ingest/`), so a reader holding the EPUB can
locate every hit. Offsets per (chapter, category) are capped at MAX_OFFSETS; `cue_count` is never capped.
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
from echotales.pipeline.ingest.adapters import ChapterRange  # noqa: E402
from echotales.pipeline.ingest.sources import load_sources  # noqa: E402

OUT = ROOT / "data/eval/replan/challenge_catalogue.json"
NOVELS = ("reverend-insanity", "omniscient-readers-viewpoint", "lord-of-the-mysteries")
MAX_OFFSETS = 200
CI = re.IGNORECASE
SPEECH = "said|asked|replied|answered|shouted|whispered|muttered|cried|exclaimed|murmured|called|added|continued|snapped|demanded|sighed|laughed|retorted|inquired|declared"
FAMILY = "mother|father|mom|dad|mama|papa|son|daughter|brother|sister|wife|husband|uncle|aunt|cousin|grandfather|grandmother|grandson|granddaughter|nephew|niece|master|teacher|student|disciple|apprentice|servant|friend|lover|enemy|rival|boss|lord|lady|ancestor|descendant|junior|senior"

# category -> list of (rule_id, compiled regex). Generic cues only.
LEXICON: dict[str, list[tuple[str, re.Pattern]]] = {
    "identity_designation_change": [
        ("now_known_as", re.compile(r"\b(?:now|henceforth|from now on|since then)\s+(?:known|called|named)\s+as\b", CI)),
        ("renamed", re.compile(r"\b(?:renamed|changed\s+(?:his|her|their|my)\s+name|new\s+(?:name|identity)|true\s+identity|real\s+name)\b", CI)),
        ("formerly", re.compile(r"\b(?:formerly|previously|once)\s+(?:known|called)\s+as\b", CI)),
        ("assume_identity", re.compile(r"\bassum(?:e|ed|es|ing)\s+(?:the|a)\s+(?:new\s+)?(?:identity|name|persona)\b", CI)),
        ("no_longer_called", re.compile(r"\bno\s+longer\s+(?:known|called|named)\b", CI)),
        ("born_as", re.compile(r"\bborn\s+(?:as|with\s+the\s+name)\b", CI)),
    ],
    "aliases_titles_offices_pseudonyms": [
        ("aka", re.compile(r"\b(?:also\s+known\s+as|a\.?k\.?a\.?|alias|pseudonym|nickname|moniker|sobriquet|code\s?name|honorific)\b", CI)),
        ("goes_by", re.compile(r"\b(?:goes|go|went|going)\s+by\s+the\s+name\b|\bunder\s+the\s+name\b|\bso[- ]called\b", CI)),
        ("known_as", re.compile(r"\bknown\s+(?:to\s+\w+\s+)?as\b", CI)),
        ("appointed", re.compile(r"\b(?:appointed|named|crowned|installed)\s+(?:as\s+)?(?:the\s+)?(?:new\s+)?[A-Z]?\w+\b(?=.{0,30}\b(?:king|queen|emperor|duke|elder|leader|captain|general|chief|director|president|patriarch|head)\b)", CI)),
        ("title_word", re.compile(r"\b(?:Emperor|King|Queen|Prince|Princess|Duke|Marquis|Earl|Count|Baron|Elder|Patriarch|Headmaster|Captain|General|Chief|Director|President|Lord|Lady|Sir|Master|Senior|Junior)\b")),
    ],
    "unknown_entities": [
        ("mysterious_figure", re.compile(r"\b(?:a|an|the)\s+(?:mysterious|unknown|unidentified|strange|nameless|faceless|masked|hooded|cloaked)\s+(?:man|woman|figure|person|stranger|existence|being|voice|entity|presence|someone)\b", CI)),
        ("someone_unknown", re.compile(r"\b(?:someone|something)\s+(?:unknown|unseen|unfamiliar)\b|\bthe\s+stranger\b", CI)),
        ("who_was_that", re.compile(r"\bwho\s+(?:was|is)\s+(?:he|she|that|this|it)\b|\b(?:could|can)\s*(?:not|n't)\s+(?:tell|see|recogni[sz]e|identify)\s+(?:who|what)\b", CI)),
    ],
    "transmigration_reincarnation_body_continuity": [
        ("reincarnation", re.compile(r"\b(?:reincarnat\w*|transmigrat\w*|reborn|rebirth|regress(?:ed|ion|or)?)\b", CI)),
        ("possession", re.compile(r"\b(?:possess(?:ed|es|ing|ion)\s+(?:the|a|his|her)\s+body|took\s+over\s+(?:the|his|her)\s+body|body\s+(?:swap|snatch\w*))\b", CI)),
        ("past_life", re.compile(r"\b(?:past|previous|former|original)\s+(?:life|lives|self|body|owner)\b", CI)),
        ("soul_move", re.compile(r"\bsoul\s+(?:transfer|migrat\w+|travel\w*|moved|enter\w*)\b|\bwoke?\s+up\s+in\s+(?:another|a\s+different|someone\s+else's)\b", CI)),
    ],
    "avatars_copies_multiple_manifestations": [
        ("avatar", re.compile(r"\b(?:avatars?|clones?|doppelg\w+|incarnations?|manifestations?|projections?|puppets?)\b", CI)),
        ("copy_of", re.compile(r"\b(?:copy|duplicate|replica|double)\s+of\b|\bbody\s+double\b|\banother\s+(?:self|body|him|her)\b|\btrue\s+form\b|\bsplit\s+(?:soul|consciousness|self)\b", CI)),
    ],
    "timeline_world_line_branching": [
        ("alt_world", re.compile(r"\b(?:alternate|parallel)\s+(?:timeline|world|universe|reality)s?\b", CI)),
        ("timeline", re.compile(r"\b(?:time|world)[- ]?lines?\b|\btime\s+travel\w*\b|\b(?:rewind\w*|went\s+back\s+in\s+time|turn(?:ed)?\s+back\s+time)\b", CI)),
        ("loop_reset", re.compile(r"\b(?:time\s+)?loops?\b|\bpreviously\s+(?:iteration|loop|timeline)\b|\b(?:previous|prior)\s+(?:iteration|timeline|loop)\b", CI)),
    ],
    "memories_dreams_visions_predictions": [
        ("dream", re.compile(r"\b(?:dream(?:t|ed|s|ing)?|nightmares?|visions?|hallucinat\w*|flashbacks?|premonitions?|d[eé]j[aà]\s+vu)\b", CI)),
        ("memory", re.compile(r"\b(?:memor(?:y|ies)|remember(?:ed|ing|s)?|recall(?:ed|ing|s)?|reminisc\w+)\b", CI)),
        ("prediction", re.compile(r"\b(?:prophe\w+|foresaw|foresee\w*|foreseen|foretold|divin(?:e|ed|ation|ing)|predict\w*|prescien\w+|omens?)\b", CI)),
    ],
    "documents_diaries_records_nested_stories": [
        ("document", re.compile(r"\b(?:diary|diaries|journal|letters?|documents?|manuscripts?|scrolls?|notebooks?|newspapers?|ledgers?|archives?|inscriptions?|memos?|testament)\b", CI)),
        ("written_in", re.compile(r"\b(?:wrote|written)\s+(?:that|in|on|down)\b|\bthe\s+(?:text|note|entry|page|book|report)\s+(?:read|said|reads|says|stated)\b", CI)),
        ("nested_story", re.compile(r"\bonce\s+upon\s+a\s+time\b|\bthe\s+story\s+(?:goes|went|of)\b|\bin\s+the\s+(?:novel|book|story)\b", CI)),
    ],
    "unreliable_deceptive_claims": [
        ("lie", re.compile(r"\b(?:lied|lying|lies|liar|deceiv\w+|decept\w+|pretend\w*|feign\w*|disguis\w+|bluff\w*|masquerad\w+|fabricat\w+|fooled|misled|alibi|half[- ]truths?)\b", CI)),
        ("posing", re.compile(r"\b(?:claimed|pretended|posing|posed)\s+(?:to\s+be|as)\b|\bcover\s+story\b|\bnot\s+telling\s+the\s+truth\b|\bfalse(?:ly)?\s+(?:claim|identity|name|story)\b", CI)),
        ("trick", re.compile(r"\b(?:tricked|tricking|trickery|ruse|scheme[sd]?|ploy)\b", CI)),
    ],
    "observer_specific_knowledge_and_secrets": [
        ("secret", re.compile(r"\b(?:secrets?|secretly|concealed|conceal\w*|undercover)\b", CI)),
        ("did_not_know", re.compile(r"\b(?:did|does|do|had|has)\s*(?:not|n't)\s+(?:know|realize|realise|notice|understand)\b|\bunaware\b|\bhad\s+no\s+idea\b|\bwithout\s+(?:him|her|them|anyone)\s+knowing\b", CI)),
        ("only_knew", re.compile(r"\b(?:only|nobody|no\s+one|none)\s+(?:\w+\s+){0,2}(?:knew|know|knows)\b|\bhidden\s+(?:from|truth|identity)\b|\bkept\s+(?:it|him|her|them)\s+(?:hidden|secret)\b", CI)),
        ("learned", re.compile(r"\b(?:found\s+out|learned\s+(?:that|of|about)|realized\s+that|realised\s+that|it\s+dawned\s+on)\b", CI)),
    ],
    "event_recurrence_long_distance_references": [
        ("again", re.compile(r"\b(?:once\s+more|yet\s+again|as\s+before|just\s+like\s+(?:that|the)\s+(?:time|day|night)|history\s+repeat\w*)\b", CI)),
        ("previous_time", re.compile(r"\b(?:the|that|last|first|previous)\s+time\s+(?:he|she|they|I|we|it)\b|\b(?:years|months|days|decades)\s+(?:ago|earlier|before)\b|\b(?:long|once)\s+ago\b|\bback\s+then\b", CI)),
        ("reminded", re.compile(r"\breminded\s+(?:him|her|them|me|us)\s+of\b|\brecalled\s+the\s+(?:day|time|night)\b", CI)),
    ],
    "object_type_versus_instance": [
        ("same_kind", re.compile(r"\b(?:the\s+)?same\s+(?:kind|type|sort|model|make)\s+of\b|\b(?:identical|counterfeit|imitation|replica|prototype|mass[- ]produced)\b", CI)),
        ("one_of", re.compile(r"\b(?:one|another)\s+of\s+(?:the|those|these)\s+(?:\w+\s+){0,2}(?:items|artifacts|weapons|rings|swords|relics|treasures|objects)\b|\banother\s+(?:copy|one)\s+of\b|\ba\s+copy\s+of\b|\bone\s+of\s+a\s+(?:kind|pair|set)\b", CI)),
        ("same_object", re.compile(r"\bthe\s+same\s+(?:\w+\s+)?(?:sword|ring|item|artifact|weapon|object|book|box|bottle|necklace|relic)\b", CI)),
    ],
    "ownership_control_transfer": [
        ("gave_to", re.compile(r"\b(?:gave|given|handed|passed|transferred|transferred|bestowed|entrusted)\s+(?:it|them|him|her|the\s+\w+|his\s+\w+|her\s+\w+)\s+(?:to|over)\b", CI)),
        ("inherit_steal", re.compile(r"\b(?:inherit\w*|stole|stolen|steal\w*|seiz\w+|confiscat\w+|purchas\w+|bought|sold)\b", CI)),
        ("belongs", re.compile(r"\bbelong(?:ed|s|ing)\s+to\b|\b(?:took|taken)\s+(?:it|them)\s+(?:away\s+)?from\b|\btook\s+control\s+of\b|\bcontrol\s+of\s+(?:the|his|her|their)\b", CI)),
        ("enslave", re.compile(r"\b(?:enslav\w+|subjugat\w+|mind\s+control\w*|contracted\s+with|bound\s+to)\b", CI)),
    ],
    "fictional_world_rules": [
        ("rule_of", re.compile(r"\b(?:rules?|laws?|principles?|restrictions?|taboos?|prohibitions?)\s+(?:of|that|says?|stated?|forbids?)\b|\bforbidden\b|\b(?:must|can(?:not|'t))\s+(?:never|not)\b", CI)),
        ("rank_level", re.compile(r"\b(?:rank|level|stage|tier|grade|realm)\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|first|second|third|fourth|fifth)\b", CI)),
        ("ability", re.compile(r"\b(?:magic|mana|spells?|curses?|blessings?|abilit(?:y|ies)|skills?|techniques?|powers?)\s+(?:of|called|named)\b|\b(?:status|stat)\s+(?:window|screen)\b|\bsystem\s+(?:message|notification)\b", CI)),
        ("bracketed", re.compile(r"\[[^\]\n]{3,80}\]")),
    ],
    "relational_nominals": [
        ("possessive_kin", re.compile(rf"\b(?:his|her|their|my|your|our)\s+(?:{FAMILY})\b", CI)),
        ("the_old_man", re.compile(r"\b(?:the|that)\s+(?:old|young|little)\s+(?:man|woman|lady|boy|girl)\b|\b(?:senior|junior)\s+(?:brother|sister)\b|\b(?:the|that)\s+(?:man|woman|boy|girl|child|elder)\b", CI)),
    ],
    "dialogue_speaker_addressee": [
        ("quote_then_verb", re.compile(rf"[“\"][^”\"\n]{{1,400}}[”\"]\s*,?\s*(?:\w+\s+){{0,3}}(?:{SPEECH})\b", CI)),
        ("verb_then_quote", re.compile(rf"\b(?:{SPEECH})\b[ ,:]+[“\"]", CI)),
        ("unattributed_line", re.compile(r"(?m)^[“\"][^\n]{1,300}[”\"]\s*$")),
        ("turned_to", re.compile(r"\b(?:turn(?:ed|ing)?|look(?:ed|ing)?)\s+to(?:wards?)?\s+(?:\w+\s+){0,2}(?:and|,)\s+(?:said|asked)\b", CI)),
    ],
    "long_range_dependency_delayed_revelation": [
        ("later", re.compile(r"\b(?:only\s+)?(?:much\s+)?later\s+(?:that|did|would)\b|\bwould\s+(?:later|soon|eventually)\s+(?:learn|realize|realise|discover|understand|find\s+out)\b", CI)),
        ("not_until", re.compile(r"\b(?:only|not\s+until)\s+(?:then|later|years\s+later|much\s+later|after)\b.{0,40}\b(?:realized|realised|learned|understood|discovered|knew)\b", CI)),
        ("turns_out", re.compile(r"\b(?:it\s+(?:turned|turns)\s+out|little\s+did|in\s+hindsight|looking\s+back|foreshadow\w*)\b", CI)),
        ("truth_behind", re.compile(r"\b(?:truth|reason|secret|identity|meaning)\s+(?:behind|of)\b|\b(?:revealed|exposed|unveil\w+)\s+(?:that|the|his|her)\b|\bmysteries\b|\bunanswered\b", CI)),
    ],
}


def scan_chapter(text: str) -> dict[str, dict]:
    out = {}
    for cat, rules in LEXICON.items():
        hits: list[list] = []
        for rid, rx in rules:
            hits.extend([m.start(), m.end(), rid] for m in rx.finditer(text))
        if hits:
            hits.sort()
            out[cat] = {"cue_count": len(hits), "offsets": hits[:MAX_OFFSETS], "offsets_truncated": len(hits) > MAX_OFFSETS}
    return out


def main() -> None:
    t0 = time.perf_counter()
    sources = load_sources(ROOT / "data/sources.toml")
    entries: list[dict] = []
    novels: dict[str, dict] = {}
    for nid in NOVELS:
        cfg = sources[nid]
        epub, adapter = cfg.open_adapter()
        chapters_seen: list[float] = []
        per_cat_chapters: dict[str, int] = defaultdict(int)
        per_cat_cues: dict[str, int] = defaultdict(int)
        chars = 0
        try:
            for chapter in adapter.chapters(ChapterRange.parse("1-100000")):
                text = "\n".join(b.text for b in chapter.blocks if b.block_type.is_story_content and b.text)
                chars += len(text)
                chapters_seen.append(chapter.number)
                for cat, r in scan_chapter(text).items():
                    entries.append(
                        {"novel": nid, "chapter": chapter.number, "category": cat, "label": "narrative_risk", **r}
                    )
                    per_cat_chapters[cat] += 1
                    per_cat_cues[cat] += r["cue_count"]
        finally:
            epub.close()
        n = len(chapters_seen)
        novels[nid] = {
            "chapters_scanned": n,
            "first_chapter": min(chapters_seen) if n else None,
            "last_chapter": max(chapters_seen) if n else None,
            "story_chars_scanned": chars,
            "category_coverage": {
                c: {
                    "chapters_with_cue": per_cat_chapters.get(c, 0),
                    "pct_of_chapters": round(100 * per_cat_chapters.get(c, 0) / max(n, 1), 1),
                    "total_cues": per_cat_cues.get(c, 0),
                }
                for c in LEXICON
            },
        }
        print(nid, n, "chapters", flush=True)
    res = {
        "label": "narrative_risk: a cue flags where a challenge is likely to occur; it is NOT a measured EchoTales failure and cue precision is unmeasured",
        "copyright": "no passage text stored; only novel id, chapter number, category, cue count, rule id, char offsets",
        "offset_basis": "chapter text = story-content blocks (PROSE, DIALOGUE, SYSTEM_WINDOW) joined by newline, as produced by the repo EPUB adapters",
        "offsets_format": f"[start, end, rule_id]; capped at {MAX_OFFSETS} per (chapter, category), cue_count is exact",
        "categories": list(LEXICON),
        "rules": {c: [r for r, _ in rs] for c, rs in LEXICON.items()},
        "novels": novels,
        # A cue family hitting >=85% of a novel's chapters cannot rank chapters; consumers should use cue_count
        # density or a narrower rule id, not mere presence.
        "low_discrimination": {
            n: sorted(c for c, v in b["category_coverage"].items() if v["pct_of_chapters"] >= 85) for n, b in novels.items()
        },
        "entries": entries,
        "wallclock_s": round(time.perf_counter() - t0, 1),
    }
    OUT.write_text(json.dumps(res) + "\n")
    print("wrote", OUT, len(entries), "entries", f"{OUT.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    sys.exit(main())
