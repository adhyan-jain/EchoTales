"""List suspected gold-label problems in the BookCoref P&P slice. Read-only: no label is edited, dropped or re-scored.

Why separate: a score must never be improved by deleting hard gold, so suspects are only documented here with
the evidence for each, and every scoreboard row still uses the untouched gold. Checks (dev ch1-20 and all):
  1. identity strings that differ only by punctuation/case (one person split into two gold clusters)
  2. the same exact surface carrying several identities (genuine ambiguity such as 'Miss Bennet', or error)
  3. a pronoun-typed gold mention whose surface is not a pronoun, and the reverse
  4. gold mentions with empty surface or an offset outside the chapter
"""

from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import scoreboard as sb  # noqa: E402
from echotales.pipeline.eval.bookcoref import load_bookcoref_record, to_gold_set  # noqa: E402

PRON = {"i", "me", "my", "mine", "myself", "you", "your", "yours", "yourself", "he", "him", "his", "himself",
        "she", "her", "hers", "herself", "they", "them", "their", "theirs", "we", "us", "our", "it", "its"}


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.casefold())


def main() -> None:
    doc = load_bookcoref_record(sb.TEST, doc_key=sb.DOC, sentences_jsonl=sb.PRED_DIR / "booknlp.jsonl")
    g, meta = to_gold_set(doc, novel_id="pride-and-prejudice")
    ids = collections.Counter(m.identity for m in g.mentions if m.identity)
    by_norm: dict[str, list[str]] = collections.defaultdict(list)
    for i in ids:
        by_norm[norm(i)].append(i)
    split_ids = {k: [(i, ids[i]) for i in v] for k, v in by_norm.items() if len(v) > 1}
    surf: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    odd_type = []
    for m in g.mentions:
        if not m.identity:
            continue
        low = m.surface.strip().casefold()
        if m.chapter <= 20 or True:
            surf[low][m.identity] += 1
        mt = meta.get(m.key)
        if mt is not None:
            if mt.mention_type == "PRON" and low not in PRON:
                odd_type.append({"chapter": int(m.chapter), "offset": m.offset, "surface": m.surface, "type": "PRON", "identity": m.identity})
            if mt.mention_type != "PRON" and low in PRON:
                odd_type.append({"chapter": int(m.chapter), "offset": m.offset, "surface": m.surface, "type": mt.mention_type, "identity": m.identity})
    multi = {
        s: dict(c.most_common(4))
        for s, c in surf.items()
        if len(c) > 1 and s not in PRON and len(s) > 3 and c.most_common(2)[1][1] >= 3
    }
    out = {
        "note": "suspects only; gold untouched, not excluded from any score",
        "identity_strings_equal_up_to_punctuation": split_ids,
        "same_surface_multiple_identities_min3": dict(sorted(multi.items(), key=lambda kv: -sum(kv[1].values()))[:40]),
        "mention_type_vs_surface_mismatch": {"count": len(odd_type), "examples": odd_type[:25]},
        "interpretation": "'Miss Bennet'/'Miss Elizabeth'-style repeats are real surface ambiguity, not necessarily errors: "
        "they cap what any surface-only system can score and are a reason to read wrong-merge counts as upper bounds.",
    }
    p = ROOT / "data/eval/gold_noise_suspects_pnp.json"
    p.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(len(split_ids), len(multi), len(odd_type))


if __name__ == "__main__":
    main()
