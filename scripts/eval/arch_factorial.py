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
import arch_factorial_est as EST  # noqa: E402
import arch_factorial_packs as P  # noqa: E402
from echotales.research.backends import ledger, ondemand  # noqa: E402

ROOT = P.ROOT
OUT = ROOT / "data/eval/arch_factorial"
RESULTS = ROOT / "data/scratch/arch_factorial/results"
SONNET, QWEN = P.SONNET, "qwen.qwen3-32b-v1:0"
DEEPSEEK, GROK = "deepseek.v3.2", "global.xai.grok-4.7"
S55 = "global.anthropic.claude-sonnet-5-5"
EXPECTED_OUT = {"e1_chartom": 2, "e1_opentom": 6, "e2": 3, "longctx": 3}
MODELS = [DEEPSEEK, QWEN, GROK, "openai.gpt-oss-120b-1:0", SONNET, S55]  # primary, scaling, independent, info, what-if x2 (owner 2026-12-11)
ASSUMPTIONS = [
    "Packs: E1 CharToM uses all 200 pre-registered rows (rows_full_200); the local L tier ran only the 100-row amended subset, so L-vs-F comparison is on those 100 (meta.in_local_L_subset).",
    "E1 E-arm round 2 is built from the LOCAL L-tier extraction (proxy, flagged); the real round 2 is rebuilt from frontier extraction outputs. OpenToM rows answered deterministically by the state path locally make no LLM call and have no record.",
    "E2: 36 of the 52 adjudicated cases are Reverend Insanity / Lord of the Mysteries / Omniscient Reader (copyrighted, hard-denied by the allowlist) and are NOT sent; only the 16 public-domain cases (Oliver Twist, Three Musketeers) run. E2 is therefore n=16, not 48.",
    "E2 E arm shows only the local system's served value and mention count (compromise: no frontier extraction over whole novels).",
    "E3 candidates are system detections only; candidate recall vs gold is reported separately (candidate_recall in pack_manifest.json). P&P ch21-61 = exposed_test (primary); P&P ch1-20 and LitBank-80 = development.",
    "E3 round 2 (cross-block linking) and E1 frontier-extraction-based E rounds are estimated until round 1 outputs exist.",
    "Ladder F rung: prompts were NOT captured (the reader/facts/claims passes need a populated P&P store and a recording provider); cost uses the plan's 0.25M in / 0.07M out, flagged.",
    "Long-context probe puts the book text first and the character last (E2 puts the character first) so cases cut at the same chapter share a cacheable prefix; question and schema are otherwise identical.",
    "Expected output is from L-tier answer lengths; worst case is max_tokens (+ reasoning allowance) x records, clamped to the model max output.",
    "Qwen3 32B reuses the same packs; it has hybrid thinking whose default is unverified until pilot, so a reasoning allowance is assumed.",
]
EST_ASSUMPTIONS = [
    "Tokens: DeepSeek V3.2, Qwen3 32B and gpt-oss-120b are counted with the public tokenizer plus chat-template framing; Bedrock may add hidden framing, so counts are exact for text only. Grok and Claude use the DeepSeek count x1.15 (estimated).",
    "Reasoning allowances (expected/worst per call) are ASSUMPTIONS until the pilot reads usage: Grok 800/4000 (reasoning is always on, effort low assumed), Qwen3 600/3000, gpt-oss 500/3000, DeepSeek probe 2000/4000, DeepSeek core 0. Reasoning tokens are costed as output.",
    "Models with a max output below a row's answer size (DeepSeek and Qwen3: 8,192; the 7 P&P E3 chunks need up to 18k) are costed at the clamped output and reported as truncation_risk, not counted as covered. Rows whose input plus worst-case output exceed the context window (Qwen3 32K: long-context probe, many E3/E1 rows) are ctx_overflow and are not costed or counted as covered. Neither case edits a prompt.",
    "No prompt caching is assumed for any model (DeepSeek and Qwen3 list none; Grok implicit caching savings unknown), so costs are conservative.",
    "Batch is unavailable (no S3 or service role). DeepSeek batch/flex list at $0.31/$0.925 per Mtok and Qwen3 batch at $0.075/$0.30, info only.",
    "Combined plan cost is plan_gross = pre-tax x (1+tax) x 1.10 retry reserve. Grok is sized so tax-inclusive gross (without the retry reserve) is at most $3.50.",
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
    # E3 round 2 (cross-chunk linking) is built chunk by chunk from round-1 outputs, so it cannot exist yet; it is sized here from the
    # candidate counts (about one entity per 12 candidates). Each call carries the growing KNOWN registry (book entities ~0.35 per chunk
    # entity, capped at 250, ~30 tokens each) plus the chunk's entities (~70 tokens each) and answers ~10 tokens per entity.
    # `estimated_only` rows are never sent.
    for sp in ("pp_test", "pp_dev"):
        seen = 0
        for r in sorted((r for r in exp.get("e3", []) if r["item_id"].startswith(sp) and "_b" in r["item_id"]), key=lambda r: E3.chunk_index(r["item_id"])):
            ent = max(1, r["meta"]["candidates"] // 12)
            known = min(250, int(seen * 0.35))
            seen += ent
            tin = 250 + known * 30 + ent * 70
            exp.setdefault("e3", []).append(P.row("e3", "D", f"{sp}_link{E3.chunk_index(r['item_id'])}", "pride_and_prejudice", E3.SYSTEM_LINK, "x" * int(tin * 3.2 / 1.15),
                                                  "cK:En=Bn pairs", min(8_000, ent * 12 + 100), rnd=2, evidence=r["evidence"], estimated_only=True, candidates=(ent * 10 + 50) // 5))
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


def cmd_estimate() -> None:
    """v3: counted tokens (public tokenizers), per-model columns, allocation solver. No network, no spend."""
    tax, cap = ledger.tax_rate(), ledger.budget_usd()
    res = EST.solve(experiment_rows(), select_items, apply_subset, expected_out, tax, cap)
    out = {"version": 3, "mode": "on_demand (batch unused: no S3/service role)", "tax_rate": tax, "retry_share": ledger.RETRY_SHARE, "cap_usd": cap,
           "roles": {"deepseek.v3.2": "primary high-capability baseline (full coverage)", "qwen.qwen3-32b-v1:0": "model-scaling comparison (full coverage; local qwen3:8b is free)",
                     "global.xai.grok-4.7": "independent high-end model, stratified subset ~$3.50 gross",
                     "global.anthropic.claude-sonnet-4-6 / claude-sonnet-5-5": "what-if only, BLOCKED (agreement NOT_AVAILABLE)", "openai.gpt-oss-120b-1:0": "info only"},
           "token_counting": "deepseek/qwen/gpt-oss: public tokenizer + chat-template framing (counted, not billed-verified); grok/claude: DeepSeek x1.15 (estimated)",
           "assumptions": ASSUMPTIONS + EST_ASSUMPTIONS, **res}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "estimate.json").write_text(json.dumps(out, indent=1))
    md = EST.render_markdown(res, tax, cap)
    (OUT / "ESTIMATE_TABLE.md").write_text(md)
    print(md)


def cmd_prereg() -> None:
    packs = json.loads((OUT / "pack_manifest.json").read_text())
    exp = experiment_rows()
    ranks = {n: {"rule": "sha256(f'{seed}:{salt}:{item_id}'); first ceil(f*n) per stratum", "strata": "E1: question type (OpenToM stratum / CharToM dimension); E2: book x disclosure type; E3: corpus x doc"}
             for n in ("e1_chartom", "e1_opentom", "e2", "e3", "ceiling", "e4")}
    items = {n: sorted({str(r["item_id"]) for r in rs if r["arm"] != "X"}, key=lambda i: P.rank(i)) for n, rs in exp.items()}
    pre = {"version": 3, "registered": "before any paid call", "seed": P.SEED, "model_candidates": MODELS, "model_primary": DEEPSEEK, "model_scaling": QWEN, "model_independent_subset": GROK,
           "subsets": json.loads((OUT / "estimate.json").read_text()).get("subsets", {}) if (OUT / "estimate.json").exists() else {},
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
           "priority_order_note": "v3 solver: (a) DeepSeek full, (b) Qwen3 32B full, (c) Grok subset ~$3.50, (d) DeepSeek unrestricted full + reasoning probe from the remainder (owner 2026-12-11)",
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
    keep = set(est.get("subsets", {}).get("grok_subset" if model == GROK else "", {}).get(experiment, []))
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


def stage_rows() -> list[tuple[str, str, str, list[dict]]]:
    """(stage, model, experiment, rows) in PRIORITY order: a DeepSeek core, b Qwen3, c Grok subset, d DeepSeek reasoning.

    The sequential runner walks this list, and the ledger refuses the first reservation that would pass the cap, so an overrun cuts the
    LAST stage (the reasoning probe) first. Rows that cannot run on a model (context overflow) are left out and reported, never trimmed."""
    sub = json.loads((OUT / "estimate.json").read_text())["subsets"]
    by = EST.by_exp(experiment_rows())
    tk = EST.Tokens()

    def real(n: str) -> list[dict]:
        return [r for r in by.get(n, []) if not r["meta"].get("estimated_only")]

    out: list[tuple[str, str, str, list[dict]]] = []
    for stage, model, mk in (("a", DEEPSEEK, "ds"), ("b", QWEN, "q32")):
        for n in ("e1_chartom", "e1_opentom", "e3", "e2", "e4", "longctx"):
            out.append((stage, model, n, [r for r in real(n) if not EST.row_cost(mk, r, tk.count(r), expected_out)["overflow"]]))
    for n in EST.SUBSET_EXPS:
        out.append(("c", GROK, n, apply_subset(real(n), set(sub["grok_subset"][n]))))
    for n in EST.UNRESTRICTED:
        out.append(("d", DEEPSEEK, n, [dict(r, reasoning_probe=True) for r in real(n)]))
    for n in EST.SUBSET_EXPS:
        keep = set(sub["reasoning_probe_subset"][n])
        out.append(("d", DEEPSEEK, n, [dict(r, reasoning_probe=True) for r in real(n) if r["arm"] == "D" and r["item_id"] in keep]))
    return out


def _execute(rows: list[dict], model: str, client: Any, tag: str, label: str) -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    counts = collections.Counter(r.get("cache_group") for r in rows)
    for r in rows:
        out = ondemand.run_row(r, model, client, use_cache=bool(r.get("cache_group") and counts[r["cache_group"]] >= 2))
        with open(RESULTS / f"{label}__{model.replace(':', '_')}{tag}.jsonl", "a") as f:
            f.write(json.dumps({**out, "model": model + tag, "arm": r["arm"], "item_id": r["item_id"], "evidence": r["evidence"]}) + "\n")


def cmd_plan(execute: bool) -> None:
    stages = stage_rows()
    for st, model, n, rows in stages:
        print(f"stage {st} {model:<26} {n:<12} {len(rows):>5} rows")
    print("ledger", ledger.summary())
    if not execute:
        print("dry run (no --execute): nothing sent; the stages run in this order and the ledger stops the run at the first refused reservation")
        return
    client = _client()
    for st, model, n, rows in stages:
        _execute(rows, model, client, "#reasoning" if st == "d" else "", f"{st}_{n}")
    print("done", ledger.summary())


def cmd_link(split: str, model: str, execute: bool) -> None:
    """E3 round 2 for one split and model: builds each linking prompt from that model's round-1 answers, chunk by chunk."""
    ev = "exposed_test" if split == "pp_test" else "development"
    chunks = [r for r in load_pack("e3__D") if r["item_id"].startswith(split)]
    r1 = {x["item_id"]: x["text"] for x in load_results() if x.get("model") == model and x.get("item_id", "").startswith(split) and "_link" not in x["item_id"]}
    print(f"{len(chunks)} chunks, {len(r1)} round-1 answers for {split}/{model}")
    if not execute:
        print("dry run (no --execute): nothing sent")
        return
    client = _client()

    def ask(row: dict) -> str:
        out = ondemand.run_row(row, model, client)
        RESULTS.mkdir(parents=True, exist_ok=True)
        with open(RESULTS / f"link_{split}__{model.replace(':', '_')}.jsonl", "a") as f:
            f.write(json.dumps({**out, "model": model, "arm": "D", "item_id": row["item_id"], "evidence": ev}) + "\n")
        return out["text"]

    E3.run_link_round(split, ev, chunks, r1, ask)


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


def score_structured(rows_by_id: dict[str, dict]) -> dict[str, Any]:
    """E3 coreference and E4 argument scores per model from cached answers. Imported lazily: it loads gold corpora."""
    import arch_factorial_score as S

    per: dict[str, dict[str, list]] = collections.defaultdict(lambda: {"e3": [], "e4": []})
    links: dict[str, dict[str, list[str]]] = collections.defaultdict(lambda: collections.defaultdict(list))
    for res in load_results():
        if "_link" in str(res.get("item_id", "")):  # round-2 rows are built at run time, so they are not in rows_by_id
            links[res["model"]][res["item_id"].rsplit("_link", 1)[0]].append(res["text"])
            continue
        r = rows_by_id.get(res["id"])
        if r and r["task"] in ("e3", "e4"):
            per[res["model"]][r["task"]].append((r, res["text"]))
    out: dict[str, Any] = {}
    maven = S.load_maven() if any(v["e4"] for v in per.values()) else []
    for model, d in per.items():
        if d["e3"]:
            out[f"e3|{model}"] = S.score_e3(d["e3"], links.get(model))
        if d["e4"]:
            out[f"e4|{model}|exposed_test"] = S.summarize_e4([S.score_e4(maven[int(r["item_id"])], t) for r, t in d["e4"]])
    return out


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
    out.update(score_structured(gold))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "scores.json").write_text(json.dumps({"scores": out, "note": "E3 (coref, shared_person headline view, per-split evidence label) and E4 (arguments) are scored from cached answers by arch_factorial_score; E3 is round 1 only (no cross-block links). ceiling_* and longctx are separate rows, never pooled with controlled arms."}, indent=1))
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
    pl = sub.add_parser("plan")
    pl.add_argument("--execute", action="store_true", help="run every stage in priority order (also needs ECHOTALES_FRONTIER_PAID_OK=1)")
    lk = sub.add_parser("link")
    lk.add_argument("--split", choices=["pp_test", "pp_dev"], required=True)
    lk.add_argument("--model", default=DEEPSEEK)
    lk.add_argument("--execute", action="store_true")
    sub.add_parser("estimate")
    for n in ("pilot", "submit"):
        s = sub.add_parser(n)
        s.add_argument("--experiment", required=True)
        s.add_argument("--arm")
        s.add_argument("--limit", type=int)
        s.add_argument("--model", default=DEEPSEEK)
        s.add_argument("--execute", action="store_true", help="actually call Bedrock (also needs ECHOTALES_FRONTIER_PAID_OK=1)")
    a = ap.parse_args()
    {"packs": cmd_packs, "prereg": cmd_prereg, "score": cmd_score, "report": cmd_report, "verify": cmd_verify,
     "collect": lambda: print("on-demand answers are written as they arrive; ledger", ledger.summary(), "results", len(load_results())),
     "estimate": cmd_estimate, "plan": lambda: cmd_plan(a.execute), "link": lambda: cmd_link(a.split, a.model, a.execute), "pilot": lambda: cmd_run(a, True), "submit": lambda: cmd_run(a, False)}[a.cmd]()


if __name__ == "__main__":
    main()
