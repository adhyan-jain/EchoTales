"""Part A data audit: writes data/diagnostic/A_data_audit.md for RI ch1 and LotM ch1.

Every metric prints found/total; a zero denominator prints FAIL (0/0). Matching is a lexical proxy (content-word
overlap), stated in the report; nothing here calls a model. Quotes from the novels stay under 40 characters.

Run from the repo root:  python -m scripts.diagnostic.data_audit
"""

from __future__ import annotations

import argparse
import json
import re
from typing import Any

from scripts.diagnostic.common import (
    NOVELS,
    OUT,
    connect,
    load_blocks,
    load_breakdowns,
    load_facts,
    load_manifest,
    load_storyboard,
)

_STOP = frozenset(["the", "and", "was", "were", "that", "this", "with", "from", "his", "her", "their", "they", "them", "had", "has", "have", "for", "not", "but", "are", "its", "into", "over", "under", "then", "than", "there", "which", "what", "when", "while", "about", "would", "could", "been", "being", "also", "very", "just", "only", "some", "more", "most", "out", "off", "all", "any", "can"])
_APPEAR = re.compile(r"\b(hair|eyes?|face|robes?|clothed|wearing|wore|dressed|pale|skin|build|thin|tall|beard|gaze|wound|blood|shirt|palms?|expression|figure|lips|brow)\b", re.I)

# Wrong facts, curated by reading each world_facts.json row (index = row in the file). Category keys:
# type = wrong kind/entity, fig = figurative stored as literal, alias = insult/alias/reputation/lifespan as appearance,
# foot = footnote or translator note leaked, null = empty "no details" row stored as a fact.
WRONG: dict[str, dict[str, list[tuple[int, str]]]] = {
    "ri": {
        "type": [(14, "clothing row is a sentence about wounded warriors"), (19, "object row is an action (warriors step back)"),
                 (25, "era_tech row holds an item name"), (43, "wound row is a kowtow sound"), (44, "object row is an action (heads hitting floor)"),
                 (21, "appearance row is a past-life occupation, subject 'Name'"), (24, "location row is an idiom ('no place in heaven or earth')"),
                 (26, "location row is a plot event"), (96, "appearance row is the novel's alternative title")],
        "fig": [(8, "quote keeps the 'war flag' simile that produced a flag-pole risk"), (13, "eyes 'like deep pools' stored as literal appearance"),
                (18, "'silent as a sculpture' stored as appearance"), (20, "poetic line stored as era_tech"), (83, "'lights dancing in his eyes' stored as appearance")],
        "alias": [(65, "name/alias as appearance"), (66, "reputation as appearance"), (23, "lifespan (500 years) as era_tech"), (56, "training duration as era_tech"), (98, "translation of a name as appearance")],
        "foot": [(34, "footnote marker '(1)' inside the quote"), (97, "translator comment about the MC"), (99, "translator comment about the clan")],
        "null": [(52, "'No mention of era/technology' stored as a fact"), (53, "'No explicit appearance details mentioned' stored as a fact")],
    },
    "lotm": {
        "type": [(0, "dreamworld text stored as era_tech"), (2, "paralysis stored as location"), (24, "'buttocks slammed' stored as clothing"), (26, "sound 'Pa!' stored as object"),
                 (37, "'noticed himself in mirror' stored as appearance"), (48, "father's army service stored as location"), (46, "name stored as appearance, subject 'Name'"),
                 (69, "name self-identification stored as appearance"), (20, "emotion stored as appearance"), (56, "emotion stored as appearance")],
        "fig": [(5, "'blunt knife slicing through my brains' simile stored as a wound"), (1, "pain image stored as a wound"), (73, "'brain juices squirming' stored as a wound")],
        "alias": [(51, "family members stored as appearance"), (59, "family finances stored as era_tech")],
        "foot": [],
        "null": [(45, "'Fantasy setting' with quote 'such scenes' (no content)")],
    },
}


def words(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z']+", t.lower()) if len(w) > 2 and w not in _STOP}


def hit(sentence: str, item: str) -> bool:
    s, i = words(sentence), words(item)
    if not i:
        return False
    k = len(s & i)
    return k >= min(2, len(i)) and k / len(i) >= 0.6


def frac(n: int, d: int) -> str:
    return "FAIL (0/0)" if d == 0 else f"{n}/{d} ({100 * n / d:.0f}%)"


def sentences(blocks: list[dict[str, Any]]) -> list[tuple[int, str]]:
    out = []
    for b in blocks:
        for s in re.split(r"(?<=[.!?])\s+", b["text"]):
            if s.strip():
                out.append((b["index"], s.strip()))
    return out


def bd_items(bds: list[dict[str, Any]]) -> list[str]:
    it: list[str] = []
    for bd in bds:
        loc = bd.get("location", {})
        it += [str(x) for x in loc.get("visual_details", [])] + [str(x.get("value", "")) for x in loc.get("visual_facts", [])]
        for n in bd.get("participants", {}).get("named", []):
            it += [str(x) for x in n.get("appearance_cues", [])] + [str(x.get("value", "")) for x in n.get("attire_facts", []) + n.get("appearance_facts", [])]
        it += [f"{o.get('name', '')} {o.get('state_description', '')}" for o in bd.get("object_states", [])]
        it += [str(b.get("summary", "")) for b in bd.get("beats", [])]
        it += [str(f.get("literal_subject", "")) for f in bd.get("figurative_spans", [])]
    return [x for x in it if x.strip()]


def audit(key: str) -> list[str]:
    cfg = NOVELS[key]
    blocks = load_blocks(key)
    bds = load_breakdowns(key)
    facts = load_facts(key)
    sb = load_storyboard(key) or {"panels": [], "segments": []}
    man = load_manifest(key)
    d = f"data/diagnostic/{key}_ch1"
    facts_path = f"{cfg['suite'].relative_to(cfg['suite'].parents[3])}/{cfg['suite_name']}/world_facts.json"
    o = [f"## {key.upper()} ch1 ({cfg['novel_id']})\n", f"Artifacts: {d}/ ; facts file `{facts_path}` ; breakdowns: {cfg['breakdown_origin']}\n"]

    c = connect(cfg["db"])
    try:
        dlg = c.execute("select id,block_index,speaker_self_id from span where chapter=1 and span_type='DIALOGUE' order by block_index,start").fetchall()
        dtext = dict(c.execute("select id,text from span where chapter=1 and span_type='DIALOGUE'").fetchall())
    finally:
        c.close()

    # (a) missing ---------------------------------------------------------------
    utt = [str(u.get("text", "")) for bd in bds for u in bd.get("utterances", [])]
    letters = {x.get("source_span_id") for p in sb["panels"] for x in p.get("letters", []) if x.get("source_span_id")}
    man_ids = {r.get("span_id") for r in man}
    n = len(dlg)
    kb = sum(1 for _, _, s in dlg if s)
    in_bd = sum(1 for sid, _, _ in dlg if any(hit(dtext[sid], u) or hit(u, dtext[sid]) for u in utt))
    in_sb = sum(1 for sid, _, _ in dlg if sid in letters)
    in_au = sum(1 for sid, _, _ in dlg if sid in man_ids)
    o.append("### (a) Source facts missing from KB / breakdown / later stages\n")
    o.append("| Probe (every item, denominator = source items) | KB | breakdown | storyboard letters | audio manifest |\n|---|---|---|---|---|")
    o.append(f"| Dialogue lines (DB DIALOGUE spans) | speaker set {frac(kb, n)} | {frac(in_bd, n)} | {frac(in_sb, n)} | {frac(in_au, n)} |")
    sents = [(b, s) for b, s in sentences(blocks) if _APPEAR.search(s)]
    items = bd_items(bds)
    f_hit = sum(1 for b, s in sents if any(f["block"] == b and (hit(s, f["quote"]) or hit(s, f["value"])) for f in facts))
    b_hit = sum(1 for b, s in sents if any(hit(s, i) for i in items))
    both = sum(1 for b, s in sents if any(f["block"] == b and (hit(s, f["quote"]) or hit(s, f["value"])) for f in facts) or any(hit(s, i) for i in items))
    o.append(f"| Appearance sentences (regex-selected, all) | n/a (KB stores no per-sentence facts) | {frac(b_hit, len(sents))} | in world_facts {frac(f_hit, len(sents))} | either source {frac(both, len(sents))} |")
    every5 = [b["index"] for b in blocks if b["index"] % 5 == 0]
    ranges = [(x.get("block_from"), x.get("block_to")) for bd in bds for x in bd.get("beats", []) if isinstance(x.get("block_from"), int)]
    fb = {f["block"] for f in facts}
    pb = {i for p in sb["panels"] for i in p.get("source_blocks", [])}
    ab = {r.get("block_index") for r in man}
    c_bd = sum(1 for i in every5 if any(a <= i <= z for a, z in ranges))
    c_f = sum(1 for i in every5 if i in fb)
    c_p = sum(1 for i in every5 if i in pb)
    c_a = sum(1 for i in every5 if i in ab)
    o.append(f"| Every 5th block (index%5==0, all {len(every5)} sampled) | n/a | in a beat range {frac(c_bd, len(every5))} | has a world fact {frac(c_f, len(every5))}; in a storyboard panel {frac(c_p, len(every5))} | has an audio line {frac(c_a, len(every5))} |")
    miss = [i for i in every5 if i not in fb]
    o.append(f"\nSampled blocks with no world fact: {miss}. Blocks beyond the last beat range: {[i for i in every5 if not any(a <= i <= z for a, z in ranges)]}.")
    o.append("Match rule: >=60% of the item's content words (min 2) occur in the sentence; a lexical proxy, so paraphrase can under-count.")
    unk = sum(1 for r in man if r.get("span_type") == "DIALOGUE" and "Unknown" in str(r.get("speaker_label", "")))
    nd = sum(1 for r in man if r.get("span_type") == "DIALOGUE")
    o.append(f"\nFinding A1: KB has a speaker on {frac(kb, n)} dialogue lines but the audio script labels {frac(unk, nd)} of its dialogue lines `Unknown Speaker N` (see {d}/07_audio_script.md vs {d}/01_kb_entities.md). KB attribution is lost between KB and voice stage.")
    o.append(f"Finding A2: {len(every5) - c_f}/{len(every5)} sampled blocks carry no world fact ({d}/03_world_bible.md); {len(every5) - c_p}/{len(every5)} are in no storyboard panel ({d}/04_storyboard.md).\n")

    # (b) wrong ----------------------------------------------------------------
    o.append("### (b) Wrong facts (world_facts.json, raw before `clean_facts`)\n")
    cleaned_vals = set()
    try:
        from scripts.ceiling.world_state import Fact, clean_facts

        figs = [sp.get("span_text", "") for bd in bds for sp in bd.get("figurative_spans", [])]
        pov = (lambda lab: lab[0][0] if lab else "")(__import__("collections").Counter(n.get("label", "") for bd in bds for n in bd.get("participants", {}).get("named", []) if not n.get("referenced_only")).most_common(1))
        cleaned = clean_facts([Fact(**f) for f in facts], figs, pov)
        cleaned_vals = {(f.block, f.value) for f in cleaned}
    except Exception as exc:
        o.append(f"(clean_facts survivorship NOT PRODUCED: {type(exc).__name__}: {exc})")
    o.append(f"Total raw facts: {len(facts)}. After clean_facts: {len(cleaned_vals) if cleaned_vals else 'NOT PRODUCED'}.\n")
    o.append("| Category | Count / total facts | Survives clean_facts | Items (row = index in world_facts.json; file opens at the path above) |\n|---|---|---|---|")
    names = {"type": "wrong type or entity", "fig": "figurative stored as literal", "alias": "insult/alias/lifespan/reputation/backstory as appearance", "foot": "footnote or translator note leaked", "null": "empty 'no details' fact stored"}
    tot_wrong = set()
    for cat, lst in WRONG[key].items():
        idx = [i for i, _ in lst if i < len(facts)]
        tot_wrong |= set(idx)
        surv = [i for i in idx if cleaned_vals and (facts[i]["block"], facts[i]["value"]) in cleaned_vals]
        txt = "; ".join(f"#{i} b{facts[i]['block']} '{facts[i]['value'][:40]}' ({why})" for i, why in lst if i < len(facts))
        o.append(f"| {names[cat]} | {frac(len(idx), len(facts))} | {frac(len(surv), len(idx)) if cleaned_vals else 'n/a'} | {txt or 'none found'} |")
    o.append(f"\nDistinct wrong facts: {frac(len(tot_wrong), len(facts))}. Curated by reading all {len(facts)} rows; not exhaustive for subtle errors.")
    fn_blocks = [b["index"] for b in blocks if re.search(r"\(\d+\)", b["text"]) or b.get("block_type") == "NON_DIEGETIC"]
    leaked = [f["block"] for f in facts if f["block"] in fn_blocks]
    o.append(f"Footnote/translator-note blocks in source: {fn_blocks}; of those, {frac(len(set(leaked)), len(fn_blocks))} produced a world fact ({d}/00_source.md, local only).")
    cast = [c for p in sb["panels"] for c in p.get("cast", [])]
    srcs = {k: sum(1 for c in cast if c.get("look_source") == k) for k in {c.get("look_source") for c in cast}}
    o.append(f"Finding B1: storyboard cast entries by look_source: {srcs} of {len(cast)} ({d}/04_storyboard.md). Looks marked `bible` are generated, not read from the text; compare with breakdown cues in {d}/02_scene_breakdowns.md (RI: storyboard look says chestnut-brown hair, breakdown and prompt say black hair and deep green robes).\n")
    c = connect(cfg["db"])
    try:
        g = c.execute("select value,count(*) from attribute where key='gender' and learned_chapter<=1 group by 1").fetchall()
    finally:
        c.close()
    o.append(f"Finding B2: KB persona gender values learned by ch1: {dict(g)} ({d}/01_kb_entities.md).\n")

    # (c) lost between stages ---------------------------------------------------------
    o.append("### (c) Facts lost between stages (breakdown -> storyboard -> prompt -> audio)\n")
    o.append("| Item set | breakdown | storyboard | compiled prompt | audio |\n|---|---|---|---|---|")
    bt = [(x.get("block_from"), x.get("block_to")) for bd in bds for x in bd.get("beats", []) if isinstance(x.get("block_from"), int)]
    beat_sb = sum(1 for a, z in bt if any(a <= i <= z for i in pb))
    rows_p: list[dict[str, Any]] = []
    pj = OUT / f"{key}_ch1/05_compiled_prompts.json"
    if pj.exists():
        loaded = json.loads(pj.read_text(encoding="utf-8"))
        rows_p = loaded if isinstance(loaded, list) else []
    beat_pr = None
    if rows_p:
        covered = {int(r.get("beat_index", 0) or 0) for r in rows_p}
        beat_pr = f"{len(covered)} distinct beat_index values over {len(rows_p)} prompts"
    o.append(f"| Beats | {len(bt)} | covered by a panel {frac(beat_sb, len(bt))} | {beat_pr or 'NOT PRODUCED: no compiled prompts for this novel'} | n/a |")
    o.append(f"| Dialogue lines | {frac(in_bd, n)} | {frac(in_sb, n)} | n/a (dialogue is lettering, not in the image prompt) | {frac(in_au, n)} |")
    mns = [(m.get("item", ""), bd.get("scene_id")) for bd in bds for m in bd.get("must_not_show", [])]
    if rows_p:
        leak = [(it, sc) for it, sc in mns if any(r["scene"] == sc and hit(r["prompt"], it) for r in rows_p)]
        o.append(f"| must_not_show items | {len(mns)} | n/a | {frac(len(leak), len(mns))} leak into the positive prompt: {[i[:30] for i, _ in leak]} | n/a |")
        sc_rows = {}
        for r in rows_p:
            sc_rows.setdefault(r["scene"], []).append(r["prompt"])
        pf = [(f, sc) for f in facts if f["kind"] in ("appearance", "clothing", "wound") and f["subject"] not in ("world",)
              for sc in [bd.get("scene_id") for bd in bds if bd.get("block_from", 0) <= f["block"] <= bd.get("block_to", -1)][:1]]
        got = sum(1 for f, sc in pf if any(hit(p, f["value"]) for p in sc_rows.get(sc, [])))
        o.append(f"| Appearance/clothing/wound facts inside a scene window | {len(pf)} | n/a | {frac(got, len(pf))} appear in that scene's prompts | n/a |")
    else:
        o.append("| must_not_show items | " + str(len(mns)) + " | n/a | NOT PRODUCED: no compiled prompts (0/0 = FAIL) | n/a |")
    o.append(f"\nFiles: {d}/02_scene_breakdowns.md -> 04_storyboard.md -> 05_compiled_prompts.md -> 07_audio_script.md.")
    if key == "ri":
        o.append("Finding C1: RI compiled prompts (reconstructed, see 05 header) place the world attire and fact cues in the prompt twice (once after the subject, once under 'Appearance & attire'), which doubles attire tokens.")
    vs = {r.get("voice") for r in man}
    o.append(f"Finding C2: audio uses {len(vs)} distinct voices over {len(man)} lines; voice ids start with {sorted({str(v)[:1] for v in vs})} (VCTK-style `p###` ids; project memory records the VCTK bank as rejected by the owner).\n")

    # (d) long prompts ----------------------------------------------------------------
    o.append("### (d) Prompts too long for effective attention\n")
    if rows_p:
        toks = [r["tokens"] for r in rows_p]
        o.append(f"Prompts: {len(rows_p)}. Tokens (repo CLIP counter): min {min(toks)}, max {max(toks)}, mean {sum(toks) / len(toks):.0f}. Over 75 (CLIP budget): {frac(sum(t > 75 for t in toks), len(toks))}. Over 512 (Qwen3 encoder limit used by Z-Image): {frac(sum(t > 512 for t in toks), len(toks))}.")
        o.append(f"Clauses beyond the first 75 tokens, average: {sum(len(r['dropped_clip75']) for r in rows_p) / len(rows_p):.1f} per prompt. Files: {d}/05_compiled_prompts.md and 05_compiled_prompts.json. "
                 "Z-Image does not truncate at 75, so these clauses are read, but attention quality on a 300-500 token prompt is unmeasured here; the point is the subject and action sit after ~250 tokens of style and identity text.")
    else:
        o.append(f"NOT PRODUCED: no compiled prompts for {key} ch1 (0/0 = FAIL). See {d}/05_compiled_prompts.md.")
    o.append("")
    return o


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Write data/diagnostic/A_data_audit.md (read-only audit of the Part A dumps).")
    ap.parse_args(argv)
    out = ["# A data audit: RI ch1 and LotM ch1\n",
           "Generated by `python -m scripts.diagnostic.dump_stages` then `python -m scripts.diagnostic.data_audit`. Diagnostic only. 0/0 is printed as FAIL.\n"]
    for k in ("ri", "lotm"):
        out += audit(k)
    (OUT / "A_data_audit.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    print(OUT / "A_data_audit.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
