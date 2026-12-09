"""Held-out test evaluation for Priorities 2 & 3 (EGIS + multichannel + tuned E1).

Replays the cached fast-NER/gazetteer base spans from the E1 verification DBs so
mention detection, coreference resolution, and False-Merge Propagation Rate
(FMPR) are compared apples-to-apples on the exact same base spans without
re-running GLiNER. Runs f-coref on CPU so GPU memory remains uncontested.
"""

from __future__ import annotations

import json
import os
import random
import sqlite3
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from echotales.core.store import Store
from echotales.pipeline.anaphora.fcoref_evidence import FCorefPredictor, apply_coref_evidence
from echotales.pipeline.config import Settings
from echotales.pipeline.eval.bookcoref import (
    ingest_bookcoref_chapters,
    load_bookcoref_record,
    score_bookcoref,
    split_into_chapters,
    system_mentions_from_store,
    to_gold_set,
)
from echotales.pipeline.eval.gold import (
    GoldMention,
    GoldSet,
    MentionCategory,
    MentionKind,
    Provenance,
    ReviewDepth,
)
from echotales.pipeline.eval.litbank import (
    KeyMention,
    ingest_document,
    parse_document,
    person_clusters,
)
from echotales.pipeline.eval.litbank import score as score_litbank
from echotales.pipeline.eval.litbank import system_mentions as lb_sys_mentions
from echotales.pipeline.eval.mention_eval import (
    SystemMentionSpan,
    evaluate_fmpr,
    evaluate_mentions,
    mentions_to_system_spans,
)
from echotales.pipeline.mentions.lexicon import Lexicon
from echotales.pipeline.mentions.ner import MentionDetector, NerSpan
from echotales.pipeline.mentions.runner import detect_mentions
from echotales.pipeline.resolve.runner import resolve_novel

os.environ.setdefault("ECHOTALES_LLM_MODE", "stub")

ROOT = Path(__file__).resolve().parents[2]
SRC_E1_DIR = ROOT.parent / "EchoTales-kg-rnd" / "data" / "scratch" / "e1_verify"
LITBANK_BASE = ROOT / "data" / "external" / "litbank" / "coref"
BOOKCOREF_TEST = (
    ROOT / "data" / "external" / "bookcoref" / "annotations" / "bookcoref_annotations" / "full" / "test.jsonl"
)
BOOKCOREF_SENTS = (
    ROOT / "data" / "external" / "bookcoref" / "predictions" / "off_the_shelf" / "booknlp.jsonl"
)
OUT_JSON = ROOT / "data" / "eval" / "egis_verification.json"


class StoredReplayDetector(MentionDetector):
    """Deterministic MentionDetector replaying cached fast/gazetteer spans onto chapter sub-spans."""

    name = "fast-replay"

    def __init__(self, spans_by_text: dict[str, list[NerSpan]]) -> None:
        self._by_text = spans_by_text
        # Ordered list of (parent_block_text, spans) and progressive offset cursors
        # because detect_mentions_in_chapter scans classify_chapter spans left-to-right.
        self._blocks = list(spans_by_text.items())
        self._cursors: dict[int, int] = defaultdict(int)
        # Index by 32-char prefix/substring match fallback
        self._active_idx: int | None = None

    def reset(self) -> None:
        self._cursors.clear()
        self._active_idx = None

    def detect(self, text: str) -> list[NerSpan]:
        if not text:
            return []
        if text in self._by_text:
            return list(self._by_text[text])

        def _extract(idx: int, pos: int) -> list[NerSpan]:
            _btxt, spans = self._blocks[idx]
            end_pos = pos + len(text)
            self._cursors[idx] = end_pos
            self._active_idx = idx
            return [
                NerSpan(
                    text=sp.text,
                    start=sp.start - pos,
                    end=sp.end - pos,
                    label=sp.label,
                    score=sp.score,
                )
                for sp in spans
                if pos <= sp.start and sp.end <= end_pos
            ]

        # Try active block forward from cursor first (fast O(1) path)
        if self._active_idx is not None:
            idx = self._active_idx
            btxt = self._blocks[idx][0]
            pos = btxt.find(text, self._cursors[idx])
            if pos != -1:
                return _extract(idx, pos)

        # Otherwise scan remaining blocks from their current cursor, then from 0
        for start_from_cursor in (True, False):
            for idx, (btxt, _) in enumerate(self._blocks):
                pos = btxt.find(text, self._cursors[idx] if start_from_cursor else 0)
                if pos != -1:
                    return _extract(idx, pos)
        return []


def _load_cached_spans(src_db: Path, *, detectors: tuple[str, ...] = ("fast", "gazetteer")) -> dict[str, list[NerSpan]]:
    conn = sqlite3.connect(str(src_db))
    conn.row_factory = sqlite3.Row
    chapters: dict[tuple[str, float], str] = {}
    for row in conn.execute("SELECT novel_id, number, blocks_json FROM chapter"):
        blocks = json.loads(row["blocks_json"])
        if blocks:
            chapters[(row["novel_id"], float(row["number"]))] = blocks[0]["text"]

    placeholders = ",".join("?" for _ in detectors)
    sql = (
        f"SELECT novel_id, chapter, offset, end_offset, text, entity_label, ner_score, detector "
        f"FROM mention WHERE detector IN ({placeholders}) ORDER BY chapter, offset"
    )
    by_text: dict[str, list[NerSpan]] = defaultdict(list)
    seen_span: dict[str, set[tuple[int, int, str]]] = defaultdict(set)
    for row in conn.execute(sql, detectors):
        key = (row["novel_id"], float(row["chapter"]))
        btxt = chapters.get(key)
        if btxt is None:
            continue
        start = int(row["offset"])
        end = int(row["end_offset"] or (start + len(row["text"])))
        label = row["entity_label"] or "character"
        span_key = (start, end, label)
        if span_key in seen_span[btxt]:
            continue
        seen_span[btxt].add(span_key)
        score = float(row["ner_score"]) if row["ner_score"] is not None else 0.85
        by_text[btxt].append(
            NerSpan(
                text=row["text"],
                start=start,
                end=end,
                label=label,
                score=score,
            )
        )
    conn.close()
    return dict(by_text)


def _litbank_category(km: KeyMention) -> MentionCategory:
    mt = km.mention_type.upper()
    if mt == "PROP":
        return MentionCategory.PROPER
    if mt == "PRON":
        return MentionCategory.PRONOUN
    if mt == "NOM":
        return MentionCategory.NOMINAL
    return MentionCategory.OTHER


def _bookcoref_category(mtype: str) -> MentionCategory:
    mt = mtype.lower()
    if mt in ("proper", "prop"):
        return MentionCategory.PROPER
    if mt in ("pronoun", "pron"):
        return MentionCategory.PRONOUN
    if mt in ("nominal", "nom"):
        return MentionCategory.NOMINAL
    return MentionCategory.OTHER


def _litbank_maps(
    parsed: dict[str, tuple[str, list[KeyMention]]],
    docs: list[str],
    sys_by_doc: dict[str, list[tuple[int, int, str]]],
) -> tuple[dict[tuple[str, int, int], str], dict[tuple[str, int, int], str]]:
    g_map: dict[tuple[str, int, int], str] = {}
    s_map: dict[tuple[str, int, int], str] = {}
    for d in docs:
        _, gms = parsed[d]
        pcls = person_clusters(gms)
        for g in gms:
            if g.entity_type == "PER" or g.cluster in pcls:
                g_map[(d, g.start, g.end)] = f"{d}:{g.cluster}"
        for st, en, cl in sys_by_doc[d]:
            s_map[(d, st, en)] = f"{d}:{cl}"
    return g_map, s_map


def _wrong_merges(gold_map: dict[Any, str], sys_map: dict[Any, str]) -> dict[str, Any]:
    clusters: dict[str, list[str]] = defaultdict(list)
    for sp, sid in sys_map.items():
        if sp in gold_map:
            clusters[sid].append(gold_map[sp])
    linked = wrong = multi = corrupted = 0
    for gids in clusters.values():
        if len(gids) >= 2:
            multi += 1
            linked += len(gids)
            top = max(gids.count(x) for x in set(gids))
            w = len(gids) - top
            wrong += w
            if w > 0:
                corrupted += 1
    return {
        "linked": linked,
        "wrong": wrong,
        "rate_pct": round(100.0 * wrong / max(linked, 1), 2),
        "multi_clusters": multi,
        "corrupted_clusters": corrupted,
    }


def _run_litbank_test(
    predictor: FCorefPredictor,
    replay: StoredReplayDetector,
    tmpdir: Path,
) -> dict[str, Any]:
    all_docs = sorted(p.name.removesuffix("_brat.txt") for p in (LITBANK_BASE / "brat").glob("*_brat.txt"))
    test_docs = [d for i, d in enumerate(all_docs) if i % 5 != 0]

    parsed: dict[str, tuple[str, list[KeyMention]]] = {}
    gold_by_doc: dict[str, GoldSet] = {}
    for d in test_docs:
        txt, gms = parse_document(
            LITBANK_BASE / "brat" / f"{d}_brat.txt",
            LITBANK_BASE / "conll" / f"{d}_brat.conll",
            LITBANK_BASE / "brat" / f"{d}_brat.ann",
        )
        parsed[d] = (txt, gms)
        pcls = person_clusters(gms)
        nid = f"litbank-{d}"
        gold_list = [
            GoldMention(
                novel_id=nid,
                chapter=1.0,
                offset=g.start,
                surface=g.surface,
                identity=g.cluster,
                kind=MentionKind.CHARACTER,
                mention_category=_litbank_category(g),
                provenance=Provenance.HUMAN,
                confirmed=True,
                confirmed_by="LitBank-LREC2020",
                review_depth=ReviewDepth.PER_RECORD,
            )
            for g in gms
            if g.entity_type == "PER" or g.cluster in pcls
        ]
        gold_by_doc[d] = GoldSet(novel_id=nid, mentions=gold_list)

    modes = [
        ("baseline_fast", "fast", False),
        ("tuned_e1", "fast", True),
        ("egis_full", "multichannel", True),
    ]
    results: dict[str, Any] = {}
    sys_spans_by_mode: dict[str, dict[str, list[tuple[int, int, str]]]] = {}
    sys_linked_by_mode: dict[str, dict[str, list[tuple[int, int, str]]]] = {}

    for label, det_mode, use_e1 in modes:
        replay.reset()
        t0 = time.perf_counter()
        db_path = tmpdir / f"lb_{label}.db"
        store = Store(db_path)
        lex = Lexicon()
        cfg = Settings(mentions_detector=det_mode, lexicon_path=ROOT / "data" / "lexicon.yaml")
        all_gold_mentions: list[GoldMention] = []
        all_sys_mentions = []
        sys_by_doc: dict[str, list[tuple[int, int, str]]] = {}
        sys_linked_by_doc: dict[str, list[tuple[int, int, str]]] = {}

        fmpr_wrong_mentions = 0
        fmpr_linked_mentions = 0
        fmpr_corrupted_records = 0
        fmpr_total_records = 0

        for doc_idx, d in enumerate(test_docs, start=1):
            nid = f"litbank-{d}"
            txt, _gms = parsed[d]
            ingest_document(store, nid, txt)
            detect_mentions(nid, store, detector=replay, lexicon=lex, settings=cfg, use_commonness_filter=False)
            resolve_novel(nid, store, lexicon=lex, settings=cfg)
            if use_e1:
                apply_coref_evidence(store, nid, predictor=predictor, conflict_policy="decline")
            store.conn.commit()

            all_doc_sm = lb_sys_mentions(store, nid, persons_only=True)
            sys_by_doc[d] = all_doc_sm
            sys_linked_by_doc[d] = [x for x in all_doc_sm if not x[2].startswith("__single__")]
            doc_sys_spans = mentions_to_system_spans(store, nid)
            # Re-tag chapter with unique doc index so evaluate_mentions scores each doc independently
            synth_ch = float(doc_idx)
            for g in gold_by_doc[d].mentions:
                all_gold_mentions.append(
                    GoldMention(
                        novel_id=g.novel_id,
                        chapter=synth_ch,
                        offset=g.offset,
                        surface=g.surface,
                        identity=g.identity,
                        kind=g.kind,
                        mention_category=g.mention_category,
                        provenance=g.provenance,
                        confirmed=g.confirmed,
                        confirmed_by=g.confirmed_by,
                        review_depth=g.review_depth,
                    )
                )
            for sp in doc_sys_spans:
                all_sys_mentions.append(
                    SystemMentionSpan(
                        chapter=synth_ch,
                        start=sp.start,
                        end=sp.end,
                        surface=sp.surface,
                        entity_label=sp.entity_label,
                        cluster_id=sp.cluster_id,
                        alias_type=sp.alias_type,
                        is_address=sp.is_address,
                        is_person_target=sp.is_person_target,
                    )
                )

            fm = evaluate_fmpr(
                gold_by_doc[d],
                doc_sys_spans,
                store=store,
                novel_id=nid,
            )
            fmpr_wrong_mentions += fm.wrong_merge_mentions
            fmpr_linked_mentions += fm.linked_matched_mentions
            fmpr_corrupted_records += fm.corrupted_total
            fmpr_total_records += fm.total_active_downstream_records

        store.close()
        m_rep = evaluate_mentions(GoldSet(novel_id="litbank-test", mentions=all_gold_mentions), all_sys_mentions)
        coref = score_litbank({d: (parsed[d][1], sys_by_doc[d]) for d in test_docs}, prop_only=False, key_restricted=False)
        coref_resolved = score_litbank({d: (parsed[d][1], sys_linked_by_doc[d]) for d in test_docs}, prop_only=False, key_restricted=False)
        gm, sm = _litbank_maps(parsed, test_docs, sys_by_doc)
        wm = _wrong_merges(gm, sm)
        sys_spans_by_mode[label] = sys_by_doc
        sys_linked_by_mode[label] = sys_linked_by_doc
        results[label] = {
            "seconds": round(time.perf_counter() - t0, 2),
            "mention_eval": m_rep.to_dict(),
            "coref": coref,
            "coref_resolved": coref_resolved,
            "wrong_merges": wm,
            "fmpr": {
                "linked_matched_mentions": fmpr_linked_mentions,
                "wrong_merge_mentions": fmpr_wrong_mentions,
                "corrupted_downstream_records": fmpr_corrupted_records,
                "total_active_downstream_records": fmpr_total_records,
                "fmpr": round(fmpr_corrupted_records / max(fmpr_total_records, 1), 4),
            },
        }

    # Paired bootstrap over 80 docs for LEA_F1, CoNLL_F1, LEA_P, LEA_R
    rng = random.Random(42)
    sample_idx = [[rng.randrange(len(test_docs)) for _ in range(len(test_docs))] for _ in range(100)]

    def _boot_scores(mode_map: dict[str, dict[str, list[tuple[int, int, str]]]]) -> tuple[dict[str, dict[str, float]], dict[str, list[dict[str, float]]]]:
        pts: dict[str, dict[str, float]] = {}
        boots: dict[str, list[dict[str, float]]] = {}
        for mname in ("baseline_fast", "tuned_e1", "egis_full"):
            pm = {d: mode_map[mname][d] for d in test_docs}
            pts[mname] = score_litbank({d: (parsed[d][1], pm[d]) for d in test_docs}, prop_only=False, key_restricted=False)
            boots[mname] = [
                score_litbank(
                    {f"{i}:{test_docs[k]}": (parsed[test_docs[k]][1], pm[test_docs[k]]) for i, k in enumerate(idxs)},
                    prop_only=False,
                    key_restricted=False,
                )
                for idxs in sample_idx
            ]
        return pts, boots

    def _lb_ci_from(
        pts: dict[str, dict[str, float]],
        boots: dict[str, list[dict[str, float]]],
        mode_a: str,
        mode_b: str,
    ) -> dict[str, Any]:
        sa, sb = pts[mode_a], pts[mode_b]
        out: dict[str, Any] = {}
        for k in ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1"):
            sd = sorted(xb[k] - xa[k] for xa, xb in zip(boots[mode_a], boots[mode_b], strict=True))
            out[k] = {
                "before": sa[k],
                "after": sb[k],
                "delta": round(sb[k] - sa[k], 2),
                "ci_lo": round(sd[int(0.025 * len(sd))], 2),
                "ci_hi": round(sd[min(len(sd) - 1, int(0.975 * len(sd)))], 2),
            }
        return out

    pts_all, boots_all = _boot_scores(sys_spans_by_mode)
    pts_lnk, boots_lnk = _boot_scores(sys_linked_by_mode)

    return {
        "n_docs": len(test_docs),
        "modes": results,
        "paired_egis_vs_baseline": _lb_ci_from(pts_all, boots_all, "baseline_fast", "egis_full"),
        "paired_egis_vs_tuned_e1": _lb_ci_from(pts_all, boots_all, "tuned_e1", "egis_full"),
        "paired_egis_vs_baseline_resolved": _lb_ci_from(pts_lnk, boots_lnk, "baseline_fast", "egis_full"),
        "paired_egis_vs_tuned_e1_resolved": _lb_ci_from(pts_lnk, boots_lnk, "tuned_e1", "egis_full"),
    }


def _run_pnp_test(
    predictor: FCorefPredictor,
    replay: StoredReplayDetector,
    tmpdir: Path,
) -> dict[str, Any]:
    doc = load_bookcoref_record(BOOKCOREF_TEST, doc_key="pride_and_prejudice_1342", sentences_jsonl=BOOKCOREF_SENTS)
    chapters_bc = split_into_chapters(doc.tokens)
    gold_all, meta_all = to_gold_set(doc, novel_id="pride-and-prejudice")
    test_chs = sorted({int(m.chapter) for m in gold_all.mentions if m.chapter >= 21})

    gold_test_mentions: list[GoldMention] = []
    for m in gold_all.mentions:
        if int(m.chapter) < 21:
            continue
        mt = meta_all[m.key].mention_type if m.key in meta_all else "other"
        gold_test_mentions.append(
            GoldMention(
                novel_id=m.novel_id,
                chapter=m.chapter,
                offset=m.offset,
                surface=m.surface,
                identity=m.identity,
                kind=m.kind,
                mention_category=_bookcoref_category(mt),
                provenance=m.provenance,
                confirmed=m.confirmed,
                confirmed_by=m.confirmed_by,
                review_depth=m.review_depth,
            )
        )
    gold_test = GoldSet(novel_id="pride-and-prejudice", mentions=gold_test_mentions)

    modes = [
        ("baseline_fast", "fast", False),
        ("tuned_e1", "fast", True),
        ("egis_full", "multichannel", True),
    ]
    results: dict[str, Any] = {}
    sys_spans_by_mode: dict[str, list[tuple[float, int, int, str]]] = {}
    sys_linked_by_mode: dict[str, list[tuple[float, int, int, str]]] = {}

    for label, det_mode, use_e1 in modes:
        replay.reset()
        t0 = time.perf_counter()
        db_path = tmpdir / f"pnp_{label}.db"
        store = Store(db_path)
        lex = Lexicon()
        cfg = Settings(mentions_detector=det_mode, lexicon_path=ROOT / "data" / "lexicon.yaml")
        ingest_bookcoref_chapters(store, "pride-and-prejudice", chapters_bc)
        detect_mentions("pride-and-prejudice", store, detector=replay, lexicon=lex, settings=cfg, use_commonness_filter=False)
        resolve_novel("pride-and-prejudice", store, lexicon=lex, settings=cfg)
        if use_e1:
            apply_coref_evidence(store, "pride-and-prejudice", predictor=predictor, conflict_policy="decline")
        store.conn.commit()

        all_sys_spans_bc = system_mentions_from_store(store, "pride-and-prejudice", persons_only=True)
        test_sys_bc = [x for x in all_sys_spans_bc if int(x[0]) >= 21]
        test_sys_bc_resolved = [x for x in test_sys_bc if not x[3].startswith("__single__")]
        sys_spans_by_mode[label] = test_sys_bc
        sys_linked_by_mode[label] = test_sys_bc_resolved

        test_chs_float = [float(c) for c in test_chs]
        sys_eval_spans = mentions_to_system_spans(store, "pride-and-prejudice", chapters=test_chs_float)
        m_rep = evaluate_mentions(gold_test, sys_eval_spans)

        coref = score_bookcoref(gold_test, meta_all, test_sys_bc, mention_types=None, key_restricted=False)
        coref_resolved = score_bookcoref(gold_test, meta_all, test_sys_bc_resolved, mention_types=None, key_restricted=False)
        gm_test = {(int(m.chapter), m.offset, m.offset + len(m.surface)): (m.identity or "") for m in gold_test_mentions if m.identity}
        sm_test = {(int(ch), st, en): cl for ch, st, en, cl in test_sys_bc}
        wm = _wrong_merges(gm_test, sm_test)

        fm = evaluate_fmpr(
            gold_test,
            sys_eval_spans,
            store=store,
            novel_id="pride-and-prejudice",
        )
        store.close()
        results[label] = {
            "seconds": round(time.perf_counter() - t0, 2),
            "mention_eval": m_rep.to_dict(),
            "coref": coref,
            "coref_resolved": coref_resolved,
            "wrong_merges": wm,
            "fmpr": {
                "linked_matched_mentions": fm.linked_matched_mentions,
                "wrong_merge_mentions": fm.wrong_merge_mentions,
                "false_merge_clusters": fm.false_merge_clusters,
                "corrupted_downstream_records": fm.corrupted_total,
                "total_active_downstream_records": fm.total_active_downstream_records,
                "fmpr": round(fm.fmpr, 4),
            },
        }

    rng = random.Random(42)
    sample_idx = [[rng.randrange(len(test_chs)) for _ in range(len(test_chs))] for _ in range(100)]

    def _pnp_ci(
        mode_map: dict[str, list[tuple[float, int, int, str]]],
        mode_a: str,
        mode_b: str,
    ) -> dict[str, Any]:
        sa_all = mode_map[mode_a]
        sb_all = mode_map[mode_b]
        ca = score_bookcoref(gold_test, meta_all, sa_all, mention_types=None, key_restricted=False)
        cb = score_bookcoref(gold_test, meta_all, sb_all, mention_types=None, key_restricted=False)
        by_ch_g: dict[int, list[GoldMention]] = defaultdict(list)
        by_ch_a: dict[int, list[tuple[float, int, int, str]]] = defaultdict(list)
        by_ch_b: dict[int, list[tuple[float, int, int, str]]] = defaultdict(list)
        for m in gold_test_mentions:
            by_ch_g[int(m.chapter)].append(m)
        for x in sa_all:
            by_ch_a[int(x[0])].append(x)
        for x in sb_all:
            by_ch_b[int(x[0])].append(x)

        deltas: dict[str, list[float]] = defaultdict(list)
        for idxs in sample_idx:
            g_l: list[GoldMention] = []
            smeta: dict[Any, Any] = {}
            a_l: list[tuple[float, int, int, str]] = []
            b_l: list[tuple[float, int, int, str]] = []
            for pos, k in enumerate(idxs):
                ch = test_chs[k]
                fake_ch = float(1000 + pos)
                for m in by_ch_g[ch]:
                    nm = GoldMention(
                        novel_id=m.novel_id,
                        chapter=fake_ch,
                        offset=m.offset,
                        surface=m.surface,
                        identity=m.identity,
                        kind=m.kind,
                        alias_type=m.alias_type,
                        context=m.context,
                        provenance=m.provenance,
                        confirmed=m.confirmed,
                        confirmed_by=m.confirmed_by,
                        review_depth=m.review_depth,
                    )
                    g_l.append(nm)
                    if m.key in meta_all:
                        smeta[nm.key] = meta_all[m.key]
                for _, st, en, cl in by_ch_a[ch]:
                    a_l.append((fake_ch, st, en, f"{pos}:{cl}" if cl.startswith("__single__") else cl))
                for _, st, en, cl in by_ch_b[ch]:
                    b_l.append((fake_ch, st, en, f"{pos}:{cl}" if cl.startswith("__single__") else cl))
            xa = score_bookcoref(GoldSet("pnp", g_l), smeta, a_l, mention_types=None, key_restricted=False)
            xb = score_bookcoref(GoldSet("pnp", g_l), smeta, b_l, mention_types=None, key_restricted=False)
            for k in ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1"):
                deltas[k].append(xb[k] - xa[k])
        out: dict[str, Any] = {}
        for k in ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1"):
            sd = sorted(deltas[k])
            out[k] = {
                "before": ca[k],
                "after": cb[k],
                "delta": round(cb[k] - ca[k], 2),
                "ci_lo": round(sd[int(0.025 * len(sd))], 2),
                "ci_hi": round(sd[min(len(sd) - 1, int(0.975 * len(sd)))], 2),
            }
        return out

    return {
        "n_chapters": len(test_chs),
        "modes": results,
        "paired_egis_vs_baseline": _pnp_ci(sys_spans_by_mode, "baseline_fast", "egis_full"),
        "paired_egis_vs_tuned_e1": _pnp_ci(sys_spans_by_mode, "tuned_e1", "egis_full"),
        "paired_egis_vs_baseline_resolved": _pnp_ci(sys_linked_by_mode, "baseline_fast", "egis_full"),
        "paired_egis_vs_tuned_e1_resolved": _pnp_ci(sys_linked_by_mode, "tuned_e1", "egis_full"),
    }


def main() -> int:
    pnp_only = "--pnp-only" in sys.argv[1:]
    if not (SRC_E1_DIR / "litbank_e1.db").exists() or not (SRC_E1_DIR / "pnp_e1.db").exists():
        print(f"Missing cached E1 DBs in {SRC_E1_DIR}", file=sys.stderr)
        return 1

    print("Loading cached fast/gazetteer NER spans + FCorefPredictor(device='cpu')...", flush=True)
    lb_spans = {} if pnp_only else _load_cached_spans(SRC_E1_DIR / "litbank_e1.db")
    pnp_spans = _load_cached_spans(SRC_E1_DIR / "pnp_e1.db")
    predictor = FCorefPredictor(device="cpu")

    with tempfile.TemporaryDirectory(prefix="egis_verify_") as td:
        tmp = Path(td)
        if pnp_only and OUT_JSON.exists():
            lb_res = json.loads(OUT_JSON.read_text(encoding="utf-8"))["litbank_test"]
        else:
            print("\n=== Running LitBank Test (80 held-out docs) ===", flush=True)
            lb_res = _run_litbank_test(predictor, StoredReplayDetector(lb_spans), tmp)
            print("LitBank paired EGIS vs baseline:", json.dumps(lb_res["paired_egis_vs_baseline"], indent=2), flush=True)
            print("LitBank paired EGIS vs tuned_e1 (all):", json.dumps(lb_res["paired_egis_vs_tuned_e1"], indent=2), flush=True)
            print("LitBank paired EGIS vs tuned_e1 (resolved):", json.dumps(lb_res["paired_egis_vs_tuned_e1_resolved"], indent=2), flush=True)

        print("\n=== Running P&P BookCoref Test (ch 21-61) ===", flush=True)
        pnp_res = _run_pnp_test(predictor, StoredReplayDetector(pnp_spans), tmp)
        print("P&P paired EGIS vs baseline:", json.dumps(pnp_res["paired_egis_vs_baseline"], indent=2), flush=True)
        print("P&P paired EGIS vs tuned_e1 (all):", json.dumps(pnp_res["paired_egis_vs_tuned_e1"], indent=2), flush=True)
        print("P&P paired EGIS vs tuned_e1 (resolved):", json.dumps(pnp_res["paired_egis_vs_tuned_e1_resolved"], indent=2), flush=True)

    payload = {
        "litbank_test": lb_res,
        "pnp_test": pnp_res,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nSaved EGIS verification results to {OUT_JSON}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
