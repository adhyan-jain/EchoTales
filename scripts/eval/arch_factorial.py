"""Model x architecture factorial: pack building, pre-registration, cost estimate, guarded on-demand runs, scoring, report.

    python scripts/eval/arch_factorial.py packs | prereg | estimate          # local, no network
    python scripts/eval/arch_factorial.py pilot|submit --experiment E --execute   # PAID: needs ECHOTALES_FRONTIER_PAID_OK=1
    python scripts/eval/arch_factorial.py collect | score | report           # from cached answers, no calls
    python scripts/eval/arch_factorial.py verify                              # free AWS control-plane checks (owner runs)

The only paid mode is on-demand Converse (2026-12-11: no S3 or service-role rights, so batch is unused). Nothing here edits a
prompt, dataset, model setting or arm to make a run cheaper: a shortfall is met with a deterministic stratified subset shared
by every arm and tier, and the subset is recorded before any paid call.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import arch_factorial_e3 as E3  # noqa: E402
import arch_factorial_packs as P  # noqa: E402
from echotales.research.backends import ledger, ondemand  # noqa: E402
from echotales.research.backends.pricing import PriceUnverified, require_verified  # noqa: E402
from echotales.research.backends.tokens import LocalEstimate  # noqa: E402

ROOT = P.ROOT
OUT = ROOT / "data/eval/arch_factorial"
RESULTS = ROOT / "data/scratch/arch_factorial/results"
SONNET, QWEN = P.SONNET, "qwen.qwen3-32b-v1:0"
S55, H55 = "global.anthropic.claude-sonnet-5-5", "global.anthropic.claude-haiku-5-5"
MODELS = [S55, SONNET, H55]  # S55 is the likely primary frontier model (owner 2026-12-11); H55 is a cheap middle tier
# Plan prices, used ONLY when verified_pricing.json lacks a row; every use is printed as UNVERIFIED.
PLAN_PRICES = {S55: {"on_demand": (2.0, 10.0), "cache_write": (2.5, 0.0), "cache_read": (0.10, 0.0)}, H55: {"on_demand": (0.10, 0.5), "cache_write": (0.125, 0.0), "cache_read": (0.01, 0.0)}, SONNET: {"on_demand": (3.0, 15.0), "cache_write": (3.75, 0.0), "cache_read": (0.30, 0.0)}, QWEN: {"on_demand": (0.15, 0.6)}}
PRIORITY = ["e1_chartom", "e3", "e2", "ceiling", "e1_opentom", "ladder", "qwen3_m", "e4"]
RETRY = 1 + ledger.RETRY_SHARE
STEPS = [1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.25]
EXPECTED_OUT = {"e1_chartom": 2, "e1_opentom": 6, "e2": 3, "longctx": 3}
ASSUMPTIONS = [
    "Packs: E1 CharToM uses all 200 pre-registered rows (rows_full_200); the local L tier ran only the 100-row amended subset, so L-vs-F comparison is on those 100 (meta.in_local_L_subset).",
    "E1 E-arm round 2 is built from the LOCAL L-tier extraction (proxy, flagged); the real round 2 is rebuilt from frontier extraction outputs. OpenToM rows answered deterministically by the state path locally make no LLM call and have no record.",
    "E2: 36 of the 52 adjudicated cases are Reverend Insanity / Lord of the Mysteries / Omniscient Reader (copyrighted, hard-denied by the allowlist) and are NOT sent; only the 16 public-domain cases (Oliver Twist, Three Musketeers) run. E2 is therefore n=16, not 48.",
    "E2 E arm shows only the local system's served value and mention count (compromise: no frontier extraction over whole novels).",
    "E3 candidates are system detections only; candidate recall vs gold is reported separately (candidate_recall in pack_manifest.json). P&P ch21-61 = exposed_test (primary); P&P ch1-20 and LitBank-80 = development.",
    "E3 round 2 (cross-block linking) and E1 frontier-extraction-based E rounds are estimated until round 1 outputs exist.",
    "Ladder F rung: prompts were NOT captured (the reader/facts/claims passes need a populated P&P store and a recording provider); cost uses the plan's 0.25M in / 0.07M out, flagged.",
    "Long-context probe puts the book text first and the character last (E2 puts the character first) so cases cut at the same chapter share a cacheable prefix; question and schema are otherwise identical.",
    "Token counts are LocalEstimate (x1.15 safety, flagged estimated) until `estimate --count-tokens` is run with a configured profile; expected output is from L-tier answer lengths, worst case is max_tokens x records.",
    "Qwen3 M tier reuses the same packs; Qwen3 may emit thinking text by default, so its max_tokens may truncate answers (optional tier, price-verified only).",
]


# ---------------------------------------------------------------------------------------------------- packs
def build_packs() -> dict[str, list[dict]]:
    packs: dict[str, list[dict]] = {}
    ct, ot = P.e1_chartom(), P.e1_opentom()
    for nm, d in (("e1_chartom", ct), ("e1_opentom", ot)):
        for arm, rows in d.items():
            packs[f"{nm}__{arm}"] = rows
    for arm, rows in P.e2().items():
        packs[f"e2__{arm}"] = rows
    e3rows, rec = E3.e3()
    packs["e3__D"] = e3rows
    packs["longctx__D-native"] = P.long_context()
    packs["ceiling_e2__D-native"] = P.long_context(thinking=True)
    packs["ceiling_chartom__D-native"] = P.ceiling_chartom()
    packs["e4__D"] = P.e4()
    packs["_candidate_recall"] = [rec]  # type: ignore[list-item]
    return packs


def cmd_packs() -> None:
    packs = build_packs()
    rec = packs.pop("_candidate_recall")[0]
    man: dict[str, Any] = {"packs": {}, "candidate_recall": rec, "pilot_docs_litbank": E3.pilot_docs(),
                           "annotation_pilot": ("No separate pack: E3 LitBank outputs convert to Studio machine candidates via "
                                                "scripts/review/annotation_studio/import_candidates.py; evidence span = candidate offset (row.meta.offsets), "
                                                "stable per-doc entity ids from En, provenance {model_id, prompt_hash, run_id, ledger job_id}. Mention recall "
                                                "is bounded by the candidate set (candidate_recall.litbank80); this measures annotation quality, not EGIS generalisation."),
                           "assumptions": ASSUMPTIONS}
    for name, rows in packs.items():
        p = P.write_pack(name, rows)
        man["packs"][name] = {"records": len(rows), "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                              "evidence": sorted({r["evidence"] for r in rows}), "source_ids": sorted({r["source_id"] for r in rows}),
                              "optional": any(r["optional"] for r in rows), "max_tokens": sorted({r["max_tokens"] for r in rows})[-1],
                              "estimated_rows": sum(bool(r["meta"].get("estimated")) for r in rows)}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "pack_manifest.json").write_text(json.dumps(man, indent=1))
    print({k: v["records"] for k, v in man["packs"].items()}, "\ncandidate_recall", rec)


def load_pack(name: str) -> list[dict]:
    return [json.loads(ln) for ln in (P.PACKS / f"{name}.jsonl").read_text().splitlines()]


def experiment_rows() -> dict[str, list[dict]]:
    exp: dict[str, list[dict]] = {}
    man = json.loads((OUT / "pack_manifest.json").read_text())["packs"]
    for name in man:
        e = name.split("__")[0]
        exp.setdefault({"longctx": "ceiling", "ceiling_e2": "ceiling", "ceiling_chartom": "ceiling"}.get(e, e), []).extend(load_pack(name))
    # E3 round 2 (cross-block linking) cannot be built before round 1 outputs exist; sized here from candidate counts (about one
    # entity per 12 candidates, ~40 prompt tokens and ~12 answer tokens per entity). `estimated_only` rows are never sent.
    for sp in ("pp_test", "pp_dev"):
        cands = sum(r["meta"]["candidates"] for r in exp.get("e3", []) if r["item_id"].startswith(sp))
        ent = cands // 12
        exp.setdefault("e3", []).append(P.row("e3", "D", f"{sp}_link", "pride_and_prejudice", E3.SYSTEM, "x" * int((ent * 40 + 300) * 3.2 / 1.15),
                                              "E-id equivalences", ent * 12 + 100, rnd=2, evidence="exposed_test" if sp == "pp_test" else "development",
                                              estimated_only=True, candidates=ent * 12 // 5))
    return exp


# ---------------------------------------------------------------------------------------------------- subsets
def stratum(r: dict) -> str:
    m = r["meta"]
    return str(m.get("stratum") or f"{m.get('book', '')}|{m.get('disclosure_type', '')}")


def select_items(rows: list[dict], f: float, exp: str) -> set[str]:
    """Item ids kept at fraction f: first ceil(f*n) per stratum by sha256(seed, item_id). Same set for every arm and tier."""
    if exp == "e3":
        tests = [r["item_id"] for r in rows if r["item_id"].startswith("pp_test")]
        lb = sorted((r["item_id"] for r in rows if not r["item_id"].startswith("pp")), key=P.rank)
        dev = [r["item_id"] for r in rows if r["item_id"].startswith("pp_dev")] if f >= 1.0 else []  # development evidence goes first
        return set(tests + dev + lb[: -(-int(len(lb) * f * 1000) // 1000)])
    by: dict[str, set[str]] = collections.defaultdict(set)
    for r in rows:
        if r["arm"] != "X":
            by[stratum(r)].add(r["item_id"])
    keep: set[str] = set()
    for ids in by.values():
        k = max(1, -(-int(len(ids) * f * 1000) // 1000))
        keep |= set(sorted(ids, key=P.rank)[:k])
    return keep


def apply_subset(rows: list[dict], keep: set[str]) -> list[dict]:
    out = [r for r in rows if r["arm"] != "X" and r["item_id"] in keep]
    need = {str(r["meta"][k]) if k == "passage" else f"s{r['meta'][k]}" for r in out for k in ("passage", "story") if k in r["meta"]}
    return out + [r for r in rows if r["arm"] == "X" and r["item_id"] in need]


# ---------------------------------------------------------------------------------------------------- cost model
class Prices:
    def __init__(self, model: str) -> None:
        self.model, self.unverified = model, []

    def get(self, mode: str) -> tuple[float, float]:
        try:
            r = require_verified(self.model, mode)
            return r.usd_per_mtok_in, r.usd_per_mtok_out
        except PriceUnverified:
            self.unverified.append(mode)
            return PLAN_PRICES.get(self.model, {}).get(mode, (float("nan"), float("nan")))


_X_OUT: dict[str, int] = {}


def expected_out(r: dict) -> int:
    t, a = r["task"], r["arm"]
    if r.get("thinking"):
        return r["thinking"]["budget_tokens"] + 10
    if a == "X":
        if t not in _X_OUT:  # mean size of the LOCAL L-tier extraction JSON, chars/3.2
            try:
                c = (P.C.cache("eval", "extract_c2") if t == "e1_chartom" else P.W.load_cache("eval", "extract_c2"))
                v = [len(json.dumps(e["data"])) for e in c.values() if e.get("ok")]
                _X_OUT[t] = int(sum(v) / len(v) / 3.2)
            except Exception:
                _X_OUT[t] = 450
        return _X_OUT[t]
    if t == "e3":
        return 5 * r["meta"]["candidates"]
    if t == "e4":
        return 25 * r["meta"]["events"]
    return EXPECTED_OUT.get(t, EXPECTED_OUT.get("longctx", 3) if t.startswith("ceiling") else 6)


def cost_rows(rows: list[dict], pr: Prices, counter: Any, tax: float, *, cache: bool = True) -> dict[str, Any]:
    pin, pout = pr.get("on_demand")
    pw, pw_out = pr.get("cache_write") if cache else (float("nan"), 0.0)
    prd, _ = pr.get("cache_read") if cache else (float("nan"), 0.0)
    groups: dict[str, list[dict]] = collections.defaultdict(list)
    for r in rows:
        if r.get("cache_group"):
            groups[r["cache_group"]].append(r)
    cached_ids: set[str] = set()
    cache_note: list[dict] = []
    tok_in = tok_out = worst_out = 0
    pre = worst_pre = 0.0
    est = False
    for r in rows:
        t = counter.count(r["messages"], SONNET, system=r["system"])
        tok_in += t.tokens
        est = est or t.estimated
        eo = expected_out(r)
        tok_out += eo
        worst_out += r["max_tokens"]
        pre += (t.tokens * pin + eo * pout) / 1e6
        worst_pre += (t.tokens * max(pin, pw if pw == pw else pin) + r["max_tokens"] * pout) / 1e6
    for g, rs in groups.items():
        k = len(rs)
        pre_tok = counter.count([{"role": "user", "content": rs[0]["messages"][0]["content"][: rs[0]["cache_split"]]}], SONNET, system=rs[0]["system"]).tokens
        raw = pre_tok / 1.15  # LocalEstimate pads x1.15; only count a prefix that is >= 1,024 tokens before the padding
        plain = k * pre_tok * pin
        with_cache = pre_tok * pw + (k - 1) * pre_tok * prd if pw == pw else plain
        if k >= 2 and raw >= ondemand.CACHE_MIN_TOKENS and with_cache < plain:
            pre -= (plain - with_cache) / 1e6
            cached_ids |= {x["id"] for x in rs}
            cache_note.append({"group": g, "k": k, "prefix_tokens_est": pre_tok, "saved_usd_pre_tax": round((plain - with_cache) / 1e6, 4)})
    gross = pre * (1 + tax)
    return {"records": len(rows), "input_tokens": tok_in, "input_estimated": est, "expected_out": tok_out, "worst_case_out": worst_out,
            "mode": "on_demand+cache" if cached_ids else "on_demand", "cached_records": len(cached_ids), "cache_groups": cache_note,
            "pre_tax": round(pre, 4), "gross": round(gross, 4), "plan_gross": round(gross * RETRY, 4),
            "worst_case_gross": round(worst_pre * (1 + tax) * RETRY, 4)}


def ladder_row(pr: Prices) -> dict[str, Any]:
    p_in, p_out = pr.get("on_demand")
    pre = (0.25e6 * p_in + 0.07e6 * p_out) / 1e6
    g = pre * (1 + ledger.tax_rate())
    return {"records": 84, "input_tokens": 250_000, "input_estimated": True, "expected_out": 70_000, "worst_case_out": 70_000,
            "mode": "on_demand", "cached_records": 0, "cache_groups": [], "pre_tax": round(pre, 4), "gross": round(g, 4),
            "plan_gross": round(g * RETRY, 4), "worst_case_gross": round(g * RETRY, 4), "note": "plan estimate, prompts not captured"}


def fit(model: str, counter: Any, tax: float, cap: float, exp: dict[str, list[dict]]) -> dict[str, Any]:
    pr, qp = Prices(model), Prices(QWEN)
    cum, lines, subsets = 0.0, [], {}
    selected: dict[str, list[dict]] = {}
    for name in PRIORITY:
        rows = None if name == "ladder" else exp.get(name, [])
        if name == "qwen3_m":
            rows = [r for e in ("e1_chartom", "e1_opentom", "e2", "e3") for r in selected.get(e, []) if r["arm"] != "X" or e.startswith("e1")]
            by_exp = {e: selected.get(e, []) for e in ("e1_chartom", "e1_opentom", "e2", "e3")}
        remaining = cap - cum
        chosen = None
        for f in STEPS:
            sub = None
            if name == "ladder":
                c = ladder_row(pr)
            elif name == "qwen3_m":
                # Same stratified rule as every other experiment, so the M tier's subset is nested inside the frontier subset.
                sub = [r for e, rs in by_exp.items() for r in (apply_subset(rs, select_items(rs, f, e)) if f < 1.0 else rs)
                       if r["arm"] != "X" or e.startswith("e1")]
                c = cost_rows(sub, qp, counter, tax, cache=False)
            else:
                sub = apply_subset(rows, select_items(rows, f, name)) if f < 1.0 else rows
                c = cost_rows(sub, pr, counter, tax)
            if c["plan_gross"] <= remaining:
                chosen = (f, c, sub)
                break
            if name == "ladder":
                break
        if chosen is None:
            lines.append({"experiment": name, "status": "DROPPED (does not fit)", "cumulative": round(cum, 4)})
            continue
        f, c, sub = chosen
        cum += c["plan_gross"]
        if name not in ("ladder", "qwen3_m"):
            selected[name] = sub
            subsets[name] = {"fraction": f, "items": sorted({str(r["item_id"]) for r in sub if r["arm"] != "X"})}
        c.update({"experiment": name, "fraction": f, "items": len({r["item_id"] for r in (sub or rows or []) if r["arm"] != "X"}),
                  "items_full": len({r["item_id"] for r in (rows or []) if r["arm"] != "X"}),
                  "status": "FULL" if f == 1.0 else f"REDUCED to {f:.0%}", "cumulative": round(cum, 4)})
        lines.append(c)
    return {"model": model, "prices_unverified": {"frontier": sorted(set(pr.unverified)), "qwen": sorted(set(qp.unverified))},
            "lines": lines, "subsets": subsets, "total_plan_gross": round(cum, 4)}


def cmd_estimate(count_tokens: bool) -> None:
    tax, cap = ledger.tax_rate(), ledger.budget_usd()
    counter: Any = LocalEstimate()
    if count_tokens:  # free control-plane call, owner-run; needs a configured AWS profile
        import boto3

        from echotales.research.backends.tokens import BedrockCountTokens
        counter = BedrockCountTokens(boto3.Session(profile_name=os.environ.get("ECHOTALES_BEDROCK_PROFILE") or None).client("bedrock-runtime"))
    exp = experiment_rows()
    res = {"primary_model": S55, "mode": "on_demand (batch unused)", "tax_rate": tax, "retry_share": ledger.RETRY_SHARE, "cap_usd": cap,
           "token_counts": "CountTokens" if count_tokens else "LocalEstimate x1.15 (estimated)", "assumptions": ASSUMPTIONS,
           "fit_rule": "per model column, experiments in priority order; each takes the largest shared stratified subset whose expected gross x1.10 retry fits what is left of the cap. Columns are independent what-ifs: pick one model before any paid call so the subset is shared by all arms",
           "models": {m: fit(m, counter, tax, cap, exp) for m in MODELS}}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "estimate.json").write_text(json.dumps(res, indent=1))
    print(f"tokens: {res['token_counts']}   cap ${cap}  tax {tax}")
    for m, r in res["models"].items():
        print(f"\n### {m}   unverified: {r['prices_unverified']}   total ${r['total_plan_gross']}")
        print("| experiment | status | items | records | input tok | expected out | worst-case out | mode | gross $ (x1.10) | worst-case $ | cumulative $ |\n|---|---|---|---|---|---|---|---|---|---|---|")
        for c in r["lines"]:
            if "records" not in c:
                print(f"| {c['experiment']} | {c['status']} | | | | | | | | | {c['cumulative']} |")
                continue
            print(f"| {c['experiment']} | {c['status']} | {c['items']}/{c['items_full']} | {c['records']} | {c['input_tokens']:,}{'~' if c['input_estimated'] else ''} | "
                  f"{c['expected_out']:,}~ | {c['worst_case_out']:,} | {c['mode']} ({c['cached_records']} cached) | {c['plan_gross']} | {c['worst_case_gross']} | {c['cumulative']} |")


# ---------------------------------------------------------------------------------------------------- prereg
def cmd_prereg() -> None:
    packs = json.loads((OUT / "pack_manifest.json").read_text())
    exp = experiment_rows()
    ranks = {n: {"rule": "sha256(f'{seed}:{salt}:{item_id}'); first ceil(f*n) per stratum", "strata": "E1: question type (OpenToM stratum / CharToM dimension); E2: book x disclosure type; E3: corpus x doc"}
             for n in ("e1_chartom", "e1_opentom", "e2", "e3", "ceiling", "e4")}
    items = {n: sorted({str(r["item_id"]) for r in rs if r["arm"] != "X"}, key=lambda i: P.rank(i)) for n, rs in exp.items()}
    pre = {"registered": "before any paid call", "seed": P.SEED, "model_candidates": MODELS, "model_primary": S55, "model_qwen3_m_optional": QWEN,
           "datasets": {"e1_chartom": "data/external/chartom_qa (prereg data/eval/replan/chartom_prereg.json eval.rows_full_200)",
                        "e1_opentom": "OpenToM, data/eval/replan/state_qa_prereg.json eval.question_rows (600; proxy, LLM-drafted)",
                        "e2": "data/eval/validation/disclosure_labels/adjudicated.json, public-domain cases only (n=16 of 52; copyrighted hard-denied)",
                        "e3": "BOOKCOREF P&P (dev ch1-20 development, test ch21-61 primary exposed_test), LitBank-80 (i%5!=0, development)",
                        "e4": "data/external/maven_arg/validation.jsonl, 300 docs by hash rank (docs with mapped events)",
                        "ceiling": "long-context probe: 12 E2 cases; unrestricted baseline: CharToM 50 rows + E2 12 cases, separate result files, never pooled"},
           "arms": {"D": "direct", "R": "flat retrieval", "E": "EchoTales state", "N": "no context", "X": "frontier extraction (E round 1)"},
           "model_settings": {"temperature": 0, "thinking": "off except ceiling arm: enabled budget_tokens 4000, max_tokens 6000", "mode": "on-demand Converse",
                              "max_tokens": {n: sorted({r["max_tokens"] for r in rs}) [-1] for n, rs in exp.items()}},
           "evidence_labels": {"e3": "development|exposed_test per row (row.evidence)", "e1,e2,e4": "exposed_test"},
           "priority_order": ["E1", "E3", "E2", "ceiling(long-context probe + unrestricted baseline)", "ladder", "Qwen3", "E4"],
           "priority_order_note": "estimate.py fit order is E1 CharToM, E3, E2, ceiling, E1 OpenToM, ladder, Qwen3, E4 (owner 2026-12-11)",
           "stratified_reduction_rule": "same subset for all arms and tiers; recorded in estimate.json before any paid call; L-tier results re-scored on it for free",
           "item_rank_order": {n: v for n, v in items.items()}, "rank_rules": ranks,
           "pack_hashes": {k: v["sha256"] for k, v in packs["packs"].items()}, "assumptions": ASSUMPTIONS}
    (OUT / "prereg.json").write_text(json.dumps(pre, indent=1))
    print("wrote prereg.json", {k: len(v) for k, v in items.items()})


# ---------------------------------------------------------------------------------------------------- paid runs / results
def _client() -> Any:
    ledger.require_paid_ok()
    import boto3

    s = boto3.Session(profile_name=os.environ.get("ECHOTALES_BEDROCK_PROFILE") or None)
    return s.client("bedrock-runtime", region_name=os.environ.get("ECHOTALES_BEDROCK_REGION") or None)


def select_for_run(experiment: str, arm: str | None, limit: int | None, dev_only: bool, model: str) -> list[dict]:
    est = json.loads((OUT / "estimate.json").read_text())
    keep = set(est["models"][model]["subsets"].get(experiment, {}).get("items", []))
    rows = [r for r in experiment_rows().get(experiment, []) if (r["arm"] == "X" or r["item_id"] in keep or not keep) and (arm is None or r["arm"] == arm)]
    if dev_only:
        rows = [r for r in rows if r["evidence"] == "development"]
    rows = [r for r in rows if not r["meta"].get("estimated_only")]
    rows.sort(key=lambda r: (r.get("cache_group") or "", r["id"]))  # same-prefix rows are consecutive so the 5 minute cache is hit
    return rows[:limit] if limit else rows


def cmd_run(a: argparse.Namespace, dev_only: bool) -> None:
    rows = select_for_run(a.experiment, a.arm, a.limit, dev_only, a.model)
    print(f"{len(rows)} rows for {a.experiment}/{a.arm or 'all arms'} model {a.model}; ledger {ledger.summary()}")
    if not a.execute:
        print("dry run (no --execute): nothing sent")
        return
    client = _client()
    RESULTS.mkdir(parents=True, exist_ok=True)
    counts = collections.Counter(r.get("cache_group") for r in rows)
    for r in rows:
        out = ondemand.run_row(r, a.model, client, use_cache=bool(r.get("cache_group") and counts[r["cache_group"]] >= 2))
        with open(RESULTS / f"{a.experiment}__{a.model.replace(':', '_')}.jsonl", "a") as f:
            f.write(json.dumps({**out, "arm": r["arm"], "item_id": r["item_id"], "evidence": r["evidence"]}) + "\n")
    print("done", ledger.summary())


def load_results() -> list[dict]:
    return [json.loads(ln) for p in sorted(RESULTS.glob("*.jsonl")) for ln in p.read_text().splitlines()] if RESULTS.exists() else []


def parse(row: dict, text: str) -> str | None:
    import re
    t = text.strip()
    if row["task"] == "e1_chartom" or row["task"] == "ceiling_chartom":
        m = re.search(r"\b([ABCD])\b", t.upper()[:20])
        return m.group(1) if m else None
    if row["task"] in ("e2", "longctx", "ceiling_e2"):
        m = re.search(r"male|female|undetermined", t.lower())
        return m.group(0) if m and not (m.group(0) == "male" and t.lower().find("female") >= 0) else (m.group(0) if m else None)
    if row["task"] == "e1_opentom":
        return next((o for o in row["meta"]["options"] if o.lower() in t.lower()), None)
    return None


def cmd_score() -> None:
    gold = {}
    for name, rows in experiment_rows().items():
        for r in rows:
            gold[r["id"]] = r
    acc: dict[str, list[int]] = collections.defaultdict(list)
    for res in load_results():
        r = gold.get(res["id"])
        if not r or "gold" not in r["meta"] and "q1" not in r["meta"]:
            continue
        g = r["meta"].get("gold", r["meta"].get("q1"))
        key = f"{r['task']}|{r['arm']}|{res['model']}|{r['evidence']}"
        acc[key].append(int(parse(r, res["text"]) == (g.lower() if isinstance(g, str) and r["task"] != "e1_chartom" else g)))
    out = {k: {"n": len(v), "accuracy": round(sum(v) / len(v), 4)} for k, v in sorted(acc.items())}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "scores.json").write_text(json.dumps({"scores": out, "note": "E3/E4 need the coref/arg scorers over parsed outputs; not computed here. ceiling_* and longctx are separate rows, never pooled with controlled arms."}, indent=1))
    for k, v in out.items():
        print(k, v)


def cmd_report() -> None:
    s = ledger.summary()
    print("ledger", s)
    sc = OUT / "scores.json"
    print(sc.read_text() if sc.exists() else "no scores yet (run score)")


def cmd_verify() -> None:
    """Free control-plane checks. The owner runs this; it is never run by the build."""
    import boto3

    s = boto3.Session(profile_name=os.environ.get("ECHOTALES_BEDROCK_PROFILE") or None)
    b = s.client("bedrock", region_name=os.environ.get("ECHOTALES_BEDROCK_REGION") or None)
    fm = [m["modelId"] for m in b.list_foundation_models()["modelSummaries"] if "claude-sonnet-4-6" in m["modelId"] or "qwen3-32b" in m["modelId"]]
    ip = [p["inferenceProfileId"] for p in b.list_inference_profiles()["inferenceProfileSummaries"] if "sonnet-4-6" in p["inferenceProfileId"]]
    print(json.dumps({"foundation_models": fm, "inference_profiles": ip}, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("packs", "prereg", "collect", "score", "report", "verify"):
        sub.add_parser(n)
    e = sub.add_parser("estimate")
    e.add_argument("--count-tokens", action="store_true")
    for n in ("pilot", "submit"):
        s = sub.add_parser(n)
        s.add_argument("--experiment", required=True)
        s.add_argument("--arm")
        s.add_argument("--limit", type=int)
        s.add_argument("--model", default=S55)
        s.add_argument("--execute", action="store_true", help="actually call Bedrock (also needs ECHOTALES_FRONTIER_PAID_OK=1)")
    a = ap.parse_args()
    {"packs": cmd_packs, "prereg": cmd_prereg, "score": cmd_score, "report": cmd_report, "verify": cmd_verify,
     "collect": lambda: print("on-demand answers are written as they arrive; ledger", ledger.summary(), "results", len(load_results())),
     "estimate": lambda: cmd_estimate(a.count_tokens), "pilot": lambda: cmd_run(a, True), "submit": lambda: cmd_run(a, False)}[a.cmd]()


if __name__ == "__main__":
    main()
