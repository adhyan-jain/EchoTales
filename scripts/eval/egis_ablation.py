"""Systematic EGIS ablations and PDNC human-gold speaker attribution evaluation.

Runs purely on CPU without loading GPU LLMs or f-coref:
  1. Mention-channel ablation across the 14 adversarial cases in `novel_benchmark.py`.
  2. Evidence-vector prefilter & firewall ablation via `eval/ablate.py` over LitBank test.
  3. PDNC Pride & Prejudice human-gold speaker attribution (`fast` vs `multichannel` EGIS).

Outputs real measurements to `data/eval/egis_ablation.json`.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from echotales.core.enums import AttributionMethod, BlockType
from echotales.core.models import Block, Chapter
from echotales.core.store import Store
from echotales.pipeline.config import Settings
from echotales.pipeline.eval.ablate import CONDITIONS, run_condition
from echotales.pipeline.eval.calibrate import (
    CalibrationSample,
    brier_score,
    expected_calibration_error,
)
from echotales.pipeline.eval.evidence_cache import load_evidence
from echotales.pipeline.eval.litbank import ingest_document, parse_document, person_clusters
from echotales.pipeline.eval.mention_eval import (
    evaluate_fmpr,
    evaluate_mentions,
    mentions_to_system_spans,
)
from echotales.pipeline.eval.novel_benchmark import build_all_benchmark_cases
from echotales.pipeline.eval.pdnc import load_pdnc_novel
from echotales.pipeline.ingest.normalize import comparison_key
from echotales.pipeline.mentions.lexicon import Lexicon
from echotales.pipeline.mentions.ner import HeuristicDetector
from echotales.pipeline.mentions.proposers import (
    ProposalChannel,
    propose_person_nominals,
    propose_pronouns,
    propose_relational_nps,
    propose_title_nominals,
    propose_vocatives,
)
from echotales.pipeline.mentions.referentiality import merge_and_filter_proposals
from echotales.pipeline.mentions.runner import detect_mentions
from echotales.pipeline.resolve.runner import resolve_novel
from echotales.pipeline.resolve.score import ScoringModel
from echotales.pipeline.spans import classify_chapter
from echotales.pipeline.speakers.runner import attribute_novel

from scripts.eval.egis_verify import SRC_E1_DIR, StoredReplayDetector, _load_cached_spans

os.environ.setdefault("ECHOTALES_LLM_MODE", "stub")

ROOT = Path(__file__).resolve().parents[2]
LITBANK_BASE = ROOT / "data" / "external" / "litbank" / "coref"
PDNC_PNP = ROOT / "data" / "external" / "pdnc" / "PrideAndPrejudice"
OUT_JSON = ROOT / "data" / "eval" / "egis_ablation.json"


def _ablate_channels_on_benchmark() -> dict[str, Any]:
    """Measure each proposal channel's contribution on the 14 adversarial benchmark cases."""
    cases = build_all_benchmark_cases()
    lex = Lexicon()
    det = HeuristicDetector()
    configs = (
        "ner_only",
        "ner+vocative",
        "ner+relational",
        "ner+title_office",
        "ner+nominal+pronoun",
        "full_multichannel",
    )
    summary: dict[str, Any] = {}

    for cname in configs:
        t0 = time.perf_counter()
        gold_all = []
        sys_all = []
        for idx_c, case in enumerate(cases, start=1):
            for ch in case.chapters:
                synth_ch = float(idx_c * 100 + int(ch.number))
                lowercase_words = frozenset(re.findall(r"\b[a-z]+\b", ch.story_text))
                for sp in classify_chapter(ch):
                    ner_spans = det.detect(sp.text)
                    props = []
                    from echotales.pipeline.mentions.proposers import MentionProposal

                    for ns in ner_spans:
                        props.append(
                            MentionProposal(
                                surface=ns.text,
                                start=ns.start,
                                end=ns.end,
                                channel=ProposalChannel.NER,
                                entity_label=ns.label or "character",
                                score=ns.score,
                                ner_span=ns,
                            )
                        )
                    if cname in ("ner+vocative", "full_multichannel"):
                        props.extend(
                            propose_vocatives(
                                sp.text,
                                span_type=sp.span_type,
                                lexicon=lex,
                                lowercase_words=lowercase_words,
                            )
                        )
                    if cname in ("ner+relational", "full_multichannel"):
                        props.extend(propose_relational_nps(sp.text, lexicon=lex))
                    if cname in ("ner+title_office", "full_multichannel"):
                        props.extend(propose_title_nominals(sp.text, lexicon=lex))
                    if cname in ("ner+nominal+pronoun", "full_multichannel"):
                        props.extend(propose_person_nominals(sp.text, lexicon=lex))
                        props.extend(propose_pronouns(sp.text, span_type=sp.span_type))

                    for mp in merge_and_filter_proposals(props, text=sp.text, lexicon=lex):
                        from echotales.pipeline.eval.mention_eval import SystemMentionSpan

                        sys_all.append(
                            SystemMentionSpan(
                                chapter=synth_ch,
                                start=sp.start + mp.start,
                                end=sp.start + mp.end,
                                surface=mp.surface,
                                entity_label=mp.entity_label or "character",
                                cluster_id=None,
                                alias_type="GENERIC_DESCRIPTOR",
                                is_address=mp.is_address,
                                is_person_target=True,
                            )
                        )
            for gm in case.gold_mentions.mentions:
                from echotales.pipeline.eval.gold import GoldMention

                gold_all.append(
                    GoldMention(
                        novel_id="bench",
                        chapter=float(idx_c * 100 + int(gm.chapter)),
                        offset=gm.offset,
                        surface=gm.surface,
                        identity=gm.identity,
                        kind=gm.kind,
                        alias_type=gm.alias_type,
                        mention_category=gm.mention_category,
                        provenance=gm.provenance,
                        confirmed=gm.confirmed,
                        confirmed_by=gm.confirmed_by,
                        review_depth=gm.review_depth,
                    )
                )
        from echotales.pipeline.eval.gold import GoldSet

        rep = evaluate_mentions(GoldSet("bench", gold_all), sys_all).to_dict()
        rep["seconds"] = round(time.perf_counter() - t0, 3)
        summary[cname] = rep
    return summary


def _ablate_litbank_prefilters(tmpdir: Path) -> dict[str, Any]:
    """Capture EGIS resolution evidence vectors on LitBank test and replay all prefilter ablations."""
    lb_spans = _load_cached_spans(SRC_E1_DIR / "litbank_e1.db")
    replay = StoredReplayDetector(lb_spans)
    all_docs = sorted(p.name.removesuffix("_brat.txt") for p in (LITBANK_BASE / "brat").glob("*_brat.txt"))
    test_docs = [d for i, d in enumerate(all_docs) if i % 5 != 0]

    db_path = tmpdir / "lb_ablate.db"
    store = Store(db_path)
    lex = Lexicon()
    cfg = Settings(mentions_detector="multichannel", lexicon_path=ROOT / "data" / "lexicon.yaml")
    captured_vectors = []
    cal_samples: list[CalibrationSample] = []
    model = ScoringModel()

    from echotales.pipeline.eval.gold import (
        GoldMention,
        GoldSet,
        MentionKind,
        Provenance,
        ReviewDepth,
    )

    t0 = time.perf_counter()
    gold_all_ms = []
    fm_wrong = fm_linked = 0

    for idx_d, d in enumerate(test_docs, start=1):
        nid = f"litbank-{d}"
        txt, gms = parse_document(
            LITBANK_BASE / "brat" / f"{d}_brat.txt",
            LITBANK_BASE / "conll" / f"{d}_brat.conll",
            LITBANK_BASE / "brat" / f"{d}_brat.ann",
        )
        ingest_document(store, nid, txt)
        detect_mentions(nid, store, detector=replay, lexicon=lex, settings=cfg, use_commonness_filter=False)
        resolve_novel(nid, store, lexicon=lex, settings=cfg, capture_evidence=True, evidence_run_tag="ablate")
        doc_ev = load_evidence(store, nid, run_tag="ablate")
        captured_vectors.extend(vec for _ch, _mid, _surf, _cid, vec in doc_ev)

        pcls = person_clusters(gms)
        gs = GoldSet(
            nid,
            [
                GoldMention(
                    nid,
                    1.0,
                    g.start,
                    g.surface,
                    g.cluster,
                    MentionKind.CHARACTER,
                    provenance=Provenance.HUMAN,
                    confirmed=True,
                    confirmed_by="LitBank-LREC2020",
                    review_depth=ReviewDepth.PER_RECORD,
                )
                for g in gms
                if g.entity_type == "PER" or g.cluster in pcls
            ],
        )
        sp_doc = mentions_to_system_spans(store, nid)
        fm = evaluate_fmpr(gs, sp_doc, store=store, novel_id=nid)
        fm_wrong += fm.wrong_merge_mentions
        fm_linked += fm.linked_matched_mentions
        for g in gs.mentions:
            gold_all_ms.append((idx_d, g))

        # Approximate label-compatibility sample for scorer calibration diagnostics
        self_map = {s.id: comparison_key(s.canonical_label) for s in store.all_selves(nid)}
        for _ch, _mid, surf, cid, ev in doc_ev:
            cand_key = self_map.get(cid, "")
            is_ok = bool(cand_key and cand_key in comparison_key(surf))
            cal_samples.append(CalibrationSample(probability=model.probability(ev), is_correct=is_ok))

    store.close()
    elapsed = round(time.perf_counter() - t0, 2)

    ablation_rows: dict[str, Any] = {}
    for cond in CONDITIONS:
        row = run_condition(captured_vectors, condition=cond, model=model)
        ablation_rows[cond] = {
            "pairs": row.pairs,
            "force_links": row.force_links,
            "force_link_share": round(row.force_link_share, 4),
            "blocks": row.blocks,
            "scored": row.scored,
            "links_above_threshold": row.links_above_threshold,
            "by_method": dict(row.by_method),
        }

    return {
        "n_docs": len(test_docs),
        "seconds": elapsed,
        "wrong_merge_mentions_pre_fcoref": fm_wrong,
        "linked_mentions_pre_fcoref": fm_linked,
        "calibration": {
            "n_pairs": len(cal_samples),
            "brier_score": round(brier_score(cal_samples), 4),
            "ece_10bins": round(expected_calibration_error(cal_samples, n_bins=10), 4),
        },
        "prefilter_ablations": ablation_rows,
    }


def _split_pdnc_chapters(text: str) -> list[tuple[float, int, int, str]]:
    """Split PDNC raw text on Chapter headings into `(chapter_num, start, end, body)`."""
    matches = list(re.finditer(r"(?m)^Chapter\s+(\d+)\b.*$", text))
    if not matches:
        return [(1.0, 0, len(text), text)]
    out: list[tuple[float, int, int, str]] = []
    for i, m in enumerate(matches):
        ch_num = float(int(m.group(1)))
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        out.append((ch_num, start, end, text[start:end]))
    return out


def _eval_pdnc_speaker_attribution(tmpdir: Path) -> dict[str, Any]:
    """Compare `fast` vs `multichannel` EGIS speaker attribution on PDNC Pride & Prejudice."""
    if not PDNC_PNP.exists():
        return {"skipped": f"missing {PDNC_PNP}"}
    pdnc = load_pdnc_novel(PDNC_PNP)
    chapters = _split_pdnc_chapters(pdnc.text)

    # Map canonical main_name + all aliases to comparison keys per character
    char_keys: dict[str, set[str]] = {}
    alias_to_char: dict[str, set[str]] = defaultdict(set)
    for cname, ch_info in pdnc.characters.items():
        ks: set[str] = set()
        for raw in (cname, *ch_info.aliases):
            ck = comparison_key(raw)
            if ck:
                ks.add(ck)
                alias_to_char[ck].add(cname)
        char_keys[cname] = ks

    # Group PDNC quotes by chapter + substring quote text for span alignment
    quotes_by_ch: dict[float, list[tuple[int, str, str]]] = defaultdict(list)
    for q in pdnc.quotes:
        if not q.byte_spans or not q.speaker:
            continue
        q_off = q.byte_spans[0][0]
        for ch_num, c_start, c_end, _body in chapters:
            if c_start <= q_off < c_end:
                quotes_by_ch[ch_num].append((q_off - c_start, q.text, q.speaker))
                break

    out: dict[str, Any] = {}
    lex = Lexicon()
    det = HeuristicDetector()

    for mode in ("fast", "multichannel"):
        t0 = time.perf_counter()
        st = Store(tmpdir / f"pdnc_pnp_{mode}.db")
        st.add_novel("pdnc-pnp", "Pride and Prejudice", "pdnc", "realist")
        for ch_num, _s, _e, body in chapters:
            paras = [p for p in body.split("\n\n") if p.strip()]
            blocks = [Block(index=i, block_type=BlockType.PROSE, text=p) for i, p in enumerate(paras)]
            st.add_chapter(Chapter(novel_id="pdnc-pnp", number=ch_num, title=f"Ch {int(ch_num)}", source_href="pdnc", blocks=blocks))
        st.conn.commit()

        cfg = Settings(mentions_detector=mode, lexicon_path=ROOT / "data" / "lexicon.yaml")
        detect_mentions("pdnc-pnp", st, detector=det, lexicon=lex, settings=cfg, use_commonness_filter=False)
        resolve_novel("pdnc-pnp", st, lexicon=lex, settings=cfg)
        att_rep = attribute_novel("pdnc-pnp", st)

        total_gold = matched_spans = attributed = correct = wrong = anon = unresolved = 0
        for ch_num, qlist in quotes_by_ch.items():
            spans = [
                s
                for s in st.get_spans("pdnc-pnp", ch_num)
                if s.span_type.value in ("DIALOGUE", "INNER_MONOLOGUE", "CROWD_REACTION")
            ]
            for _qoff, qtxt, gspeaker in qlist:
                total_gold += 1
                qlow = re.sub(r"\s+", " ", qtxt.strip().strip('"\'“”')).casefold()[:36]
                cand = None
                for sp in spans:
                    slow = re.sub(r"\s+", " ", sp.text.strip().strip('"\'“”')).casefold()
                    if qlow and qlow in slow:
                        cand = sp
                        break
                if cand is None:
                    continue
                matched_spans += 1
                if cand.attribution_method is AttributionMethod.ANONYMOUS_SLOT:
                    anon += 1
                elif cand.attribution_method is AttributionMethod.UNRESOLVED or not cand.speaker_self_id:
                    unresolved += 1
                else:
                    attributed += 1
                    sp_key = comparison_key(cand.speaker_self_id)
                    # If resolved to a Self id, look up its canonical label / aliases
                    ent = st.get_self(cand.speaker_self_id)
                    keys_for_sys = set()
                    if ent is not None:
                        keys_for_sys.add(comparison_key(ent.canonical_label))
                    elif sp_key:
                        keys_for_sys.add(sp_key)
                    gkeys = char_keys.get(gspeaker, {comparison_key(gspeaker)})
                    if keys_for_sys & gkeys:
                        correct += 1
                    else:
                        wrong += 1

        st.close()
        out[mode] = {
            "seconds": round(time.perf_counter() - t0, 2),
            "report_attributed": att_rep.attributed,
            "report_dialogue_spans": att_rep.dialogue_spans,
            "report_coverage": round(att_rep.coverage, 4),
            "report_office_attributed": att_rep.office_attributed,
            "report_provisional_speakers": att_rep.provisional_speakers,
            "pdnc_gold_quotes": total_gold,
            "pdnc_aligned_spans": matched_spans,
            "pdnc_attributed": attributed,
            "pdnc_correct": correct,
            "pdnc_wrong": wrong,
            "pdnc_anonymous_slots": anon,
            "pdnc_unresolved": unresolved,
            "pdnc_precision_among_attributed": round(correct / max(attributed, 1), 4),
            "pdnc_wrong_rate_among_aligned": round(wrong / max(matched_spans, 1), 4),
        }
    return out


def main() -> int:
    print("Running EGIS systematic ablations & PDNC speaker evaluation...", flush=True)
    with tempfile.TemporaryDirectory(prefix="egis_ablate_") as td:
        tmp = Path(td)
        ch_abl = _ablate_channels_on_benchmark()
        print("Channel ablation (14 benchmark cases) done.", flush=True)
        lb_abl = _ablate_litbank_prefilters(tmp)
        print("LitBank prefilter & calibration ablation done.", flush=True)
        pdnc_res = _eval_pdnc_speaker_attribution(tmp)
        print("PDNC Pride & Prejudice speaker attribution done.", flush=True)

    payload = {
        "benchmark_channel_ablation": ch_abl,
        "litbank_prefilter_ablation": lb_abl,
        "pdnc_pnp_speaker_attribution": pdnc_res,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
