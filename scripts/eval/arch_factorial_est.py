"""No-spend estimator v3 for the architecture factorial: counted tokens, per-model columns, allocation solver.

Nothing here touches the network. Token counts come from the public tokenizers (HF tokenizer files only, never weights)
for DeepSeek V3.2, Qwen3 32B and gpt-oss-120b, with each model's chat-template framing added. Grok and Claude have no
public tokenizer, so they use the DeepSeek count x1.15 and are flagged estimated.

Plan (owner 2026-12-11): (a) DeepSeek V3.2 full coverage, (b) Qwen3 32B full coverage, (c) Grok 4.7 on a deterministic
stratified subset sized to about $3.50 gross, (d) DeepSeek reasoning probes sized to what remains of the $15 cap.
Subsets only ever shrink SECONDARY models, are shared by every arm, and never alter a prompt, dataset or arm.
"""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path
from typing import Any, Callable

import arch_factorial_packs as P
from echotales.research.backends import ledger
from echotales.research.backends.pricing import PriceUnverified, load_rows, require_verified

ROOT = Path(__file__).resolve().parents[2]
TOKDIR = ROOT / "data/scratch/arch_factorial/tokenizers"
TOKCACHE = ROOT / "data/scratch/arch_factorial/tokcounts.json"
GROK_FACTOR = 1.15  # no public Grok/Claude tokenizer: DeepSeek count x1.15, flagged estimated
RETRY = 1 + ledger.RETRY_SHARE
GROK_TARGET_GROSS = 3.50
GROK_E1_MIN_ITEMS = 50
GROK_LB_DOCS = 10
GRID = [round(1.0 - 0.01 * i, 2) for i in range(99)]  # 1.00 ... 0.02

# ctx/max_out from the AWS model cards (verified_bedrock.json). Reasoning allowances are ASSUMPTIONS until the pilot
# measures usage.reasoning tokens: they are counted as output tokens (reasoning is generated text, billed at the output rate).
SPEC: dict[str, dict[str, Any]] = {
    "ds": {"id": "deepseek.v3.2", "label": "DeepSeek V3.2", "ctx": 164_000, "max_out": 8192, "tok": "ds",
           "rs_exp": 0, "rs_worst": 0, "probe_rs_exp": 2000, "probe_rs_worst": 4000},
    "q32": {"id": "qwen.qwen3-32b-v1:0", "label": "Qwen3 32B", "ctx": 32_768, "max_out": 8192, "tok": "q32",
            "rs_exp": 600, "rs_worst": 3000, "probe_rs_exp": 600, "probe_rs_worst": 3000},  # hybrid thinking, default state unverified: assume on
    "grok": {"id": "global.xai.grok-4.7", "label": "Grok 4.7", "ctx": 524_288, "max_out": 524_288, "tok": "ds*1.15",
             "rs_exp": 800, "rs_worst": 4000, "probe_rs_exp": 800, "probe_rs_worst": 4000},  # reasoning always on; effort low assumed
    "oss": {"id": "openai.gpt-oss-120b-1:0", "label": "gpt-oss-120b (info)", "ctx": 128_000, "max_out": 16_384, "tok": "oss",
            "rs_exp": 500, "rs_worst": 3000, "probe_rs_exp": 500, "probe_rs_worst": 3000},  # reasoning on by default (low/medium/high)
    "s46": {"id": "global.anthropic.claude-sonnet-4-6", "label": "Sonnet 4.6 (what-if: Marketplace-billed, excluded)", "ctx": 200_000, "max_out": 64_000, "tok": "ds*1.15",
            "rs_exp": 0, "rs_worst": 0, "probe_rs_exp": 0, "probe_rs_worst": 0},
    "s55": {"id": "global.anthropic.claude-sonnet-5-5", "label": "Sonnet 5.5 (what-if: Marketplace-billed, excluded)", "ctx": 200_000, "max_out": 64_000, "tok": "ds*1.15",
            "rs_exp": 0, "rs_worst": 0, "probe_rs_exp": 0, "probe_rs_worst": 0},
}
CORE_EXPS = ["e1_chartom", "e1_opentom", "e3", "e2", "e4", "longctx", "ladder"]
SUBSET_EXPS = ["e1_chartom", "e1_opentom", "e2", "e3"]
UNRESTRICTED = ["ceiling_e2", "ceiling_chartom"]
LADDER = {"records": 84, "tin": 250_000, "tout": 70_000}  # plan numbers: prompts were not captured (flagged)


# ---------------------------------------------------------------------------------------------------- tokens
class Tokens:
    """Exact-tokenizer counts with chat-template framing; cached by row id so reruns are instant."""

    def __init__(self) -> None:
        from tokenizers import Tokenizer
        self.t = {k: Tokenizer.from_file(str(TOKDIR / d / "tokenizer.json")) for k, d in
                  (("ds", "deepseek-ai__DeepSeek-V3.2"), ("q32", "Qwen__Qwen3-32B"), ("oss", "openai__gpt-oss-120b"))}
        self.overhead = {"ds": self._ds_overhead(), "q32": self._tmpl_overhead("q32", "Qwen__Qwen3-32B"),
                         "oss": self._tmpl_overhead("oss", "openai__gpt-oss-120b")}
        self.cache: dict[str, dict[str, int]] = json.loads(TOKCACHE.read_text()) if TOKCACHE.exists() else {}

    def _n(self, k: str, s: str) -> int:
        return len(self.t[k].encode(s, add_special_tokens=False).ids)

    def _ds_overhead(self) -> int:
        # DeepSeek V3.2 ships no jinja template (its encoder is python); framing = BOS + User + Assistant (+think marker).
        full = "<｜begin▁of▁sentence｜>" + "S" + "<｜User｜>" + "U" + "<｜Assistant｜></think>"
        return self._n("ds", full) - self._n("ds", "S") - self._n("ds", "U")

    def _tmpl_overhead(self, k: str, d: str) -> int:
        from transformers import AutoTokenizer
        tk = AutoTokenizer.from_pretrained(str(TOKDIR / d))
        s = tk.apply_chat_template([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}], tokenize=False, add_generation_prompt=True)
        return self._n(k, s) - self._n(k, "S") - self._n(k, "U")

    def count(self, r: dict) -> dict[str, int]:
        if r["meta"].get("estimated_only"):  # synthetic round-2 sizing row: chars were built as tokens*3.2/1.15
            n = int(len(r["messages"][0]["content"]) * 1.15 / 3.2 + len(r["system"]) / 4)
            return {"ds": n, "q32": n, "oss": n}
        key = f"{r['id']}|{len(r['system'])}|{len(r['messages'][0]['content'])}"
        if key not in self.cache:
            u = r["messages"][0]["content"]
            self.cache[key] = {k: self._n(k, r["system"]) + self._n(k, u) + self.overhead[k] for k in self.t}
        return self.cache[key]

    def save(self) -> None:
        TOKCACHE.write_text(json.dumps(self.cache))


# ---------------------------------------------------------------------------------------------------- costing
PAID = ("ds", "q32", "grok")
FIRST_PARTY = "/offers/v1.0/aws/AmazonBedrock/"  # service code AmazonBedrock; Claude is AmazonBedrockFoundationModels (Marketplace software usage)


def require_first_party(mks: tuple[str, ...] = PAID) -> None:
    """Refuse a paid model unless every verified price row comes from the first-party AmazonBedrock offer.

    Marketplace-billed models (Claude) are not covered by the owner's promotional credits, so they may only appear as what-if columns."""
    for mk in mks:
        rows = [r for r in load_rows() if r.model_id == SPEC[mk]["id"]]
        bad = [r.mode for r in rows if FIRST_PARTY not in r.offer_url]
        if not rows or bad:
            raise PriceUnverified(f"{SPEC[mk]['id']}: price rows {'missing' if not rows else bad} are not AmazonBedrock first-party; refusing to plan a paid run")


def price(model_key: str) -> tuple[float, float, bool]:
    try:
        r = require_verified(SPEC[model_key]["id"], "on_demand")
        return r.usd_per_mtok_in, r.usd_per_mtok_out, True
    except PriceUnverified:
        return float("nan"), float("nan"), False


def group_key(r: dict) -> tuple[str, str, bool]:
    """(arm, evidence label, is round-2 linking). Evidence is never pooled: development vs untouched test vs exposed P&P test."""
    if r["evidence"] == "development":
        ev = "development"
    elif str(r["item_id"]).startswith("pp_test"):
        ev = "test, exposed P&P ch21-61 (never tuned)"
    else:
        ev = "test, untouched"
    return r["arm"], ev, r.get("round") == 2


def exp_of(r: dict) -> str:
    return r["task"]


def row_cost(mk: str, r: dict, tk: dict[str, int], expected_out: Callable[[dict], int], *, probe: bool = False) -> dict[str, Any]:
    sp = SPEC[mk]
    base = tk["ds"] * GROK_FACTOR if sp["tok"] == "ds*1.15" else tk[sp["tok"]]
    tin = int(base) + 1
    mt = r["max_tokens"]
    rs_e, rs_w = (sp["probe_rs_exp"], sp["probe_rs_worst"]) if probe else (sp["rs_exp"], sp["rs_worst"])
    if r.get("thinking"):  # pack already budgets its thinking inside max_tokens (6000)
        rs_e = rs_w = 0
    exp_raw = expected_out(r) + rs_e
    worst_raw = mt + rs_w
    cap = sp["max_out"]
    worst = min(worst_raw, cap)
    exp = min(exp_raw, cap)
    overflow = tin + worst > sp["ctx"]
    truncated = exp_raw > cap  # the answer itself cannot fit this model's output limit
    return {"tin": tin, "exp": exp, "worst": worst, "overflow": overflow, "truncated": truncated, "rs_exp": min(rs_e, exp), "rs_worst": min(rs_w, worst)}


def summarize(mk: str, rows: list[dict], tokens: Tokens, expected_out: Callable[[dict], int], tax: float, *, probe: bool = False,
             total_rows: int | None = None) -> dict[str, Any]:
    pin, pout, verified = price(mk)
    tin = texp = tworst = run = trunc = ovf = rse = rsw = 0
    covered_items: set[str] = set()
    for r in rows:
        c = row_cost(mk, r, tokens.count(r), expected_out, probe=probe)
        if c["overflow"]:
            ovf += 1
            continue
        run += 1
        trunc += c["truncated"]
        tin += c["tin"]
        texp += c["exp"]
        tworst += c["worst"]
        rse += c["rs_exp"]
        rsw += c["rs_worst"]
        if not c["truncated"]:
            covered_items.add(str(r["item_id"]))
    pre = (tin * pin + texp * pout) / 1e6
    worst_pre = (tin * pin + tworst * pout) / 1e6
    n_total = total_rows if total_rows is not None else len(rows)
    covered = run - trunc
    return {"rows_selected": len(rows), "records": run, "ctx_overflow": ovf, "truncation_risk": trunc, "input_tokens": tin,
            "expected_out": texp, "worst_case_out": tworst, "gross": round(pre * (1 + tax), 4), "plan_gross": round(pre * (1 + tax) * RETRY, 4),
            "worst_case_gross": round(worst_pre * (1 + tax) * RETRY, 4), "coverage_pct": round(100 * covered / n_total, 1) if n_total else 0.0,
            "price_verified": verified, "pre_tax": round(pre, 4), "worst_pre_tax": round(worst_pre, 4), "worst_gross": round(worst_pre * (1 + tax), 4),
            "retry_reserve": round(pre * (1 + tax) * ledger.RETRY_SHARE, 4), "answer_max_out": tworst - rsw, "reasoning_exp": rse, "reasoning_worst": rsw,
            "items_covered": len(covered_items)}


def ladder(mk: str, tax: float) -> dict[str, Any]:
    pin, pout, verified = price(mk)
    pre = (LADDER["tin"] * pin + LADDER["tout"] * pout) / 1e6
    g = pre * (1 + tax)
    return {"rows_selected": LADDER["records"], "records": LADDER["records"], "ctx_overflow": 0, "truncation_risk": 0, "input_tokens": LADDER["tin"],
            "expected_out": LADDER["tout"], "worst_case_out": LADDER["tout"], "gross": round(g, 4), "plan_gross": round(g * RETRY, 4),
            "worst_case_gross": round(g * RETRY, 4), "coverage_pct": 100.0, "price_verified": verified, "note": "plan numbers; prompts not captured",
            "pre_tax": round(pre, 4), "worst_pre_tax": round(pre, 4), "worst_gross": round(g, 4), "retry_reserve": round(g * ledger.RETRY_SHARE, 4),
            "answer_max_out": LADDER["tout"], "reasoning_exp": 0, "reasoning_worst": 0, "items_covered": LADDER["records"]}


def by_exp(exp: dict[str, list[dict]]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = collections.defaultdict(list)
    for rows in exp.values():
        for r in rows:
            out[exp_of(r)].append(r)
    return out


def subset(rows: list[dict], f: float, name: str, select_items: Callable, apply_subset: Callable, arms: set[str] | None = None) -> list[dict]:
    rows = [r for r in rows if arms is None or r["arm"] in arms]
    return rows if f >= 1.0 else apply_subset(rows, select_items(rows, f, name))


# ---------------------------------------------------------------------------------------------------- solver
def solve(exp: dict[str, list[dict]], select_items: Callable, apply_subset: Callable, expected_out: Callable, tax: float, cap: float) -> dict[str, Any]:
    require_first_party()
    tk = Tokens()
    E = by_exp(exp)
    table: list[dict[str, Any]] = []
    plan: dict[str, Any] = {}
    subsets: dict[str, dict[str, list[str]]] = {}

    def add(stage: str, mk: str, name: str, rows: list[dict], *, probe: bool = False, f: float = 1.0, label: str = "") -> dict[str, Any]:
        """One table row per (arm, evidence, round): development and untouched-test evidence are never pooled; round 2 (E3 linking) is its own row."""
        full_groups: dict[tuple, set[str]] = collections.defaultdict(set)
        for r in E.get(name, []):
            full_groups[group_key(r)].add(str(r["item_id"]))
        sel: dict[tuple, list[dict]] = collections.defaultdict(list)
        for r in rows:
            sel[group_key(r)].append(r)
        tot = {"plan_gross": 0.0, "gross": 0.0}
        for k, grp in sorted(sel.items()):
            s = summarize(mk, grp, tk, expected_out, tax, probe=probe)
            n_items = len(full_groups[k]) or 1
            s["coverage_pct"] = round(100 * s["items_covered"] / n_items, 1)
            s.update({"stage": stage, "model": SPEC[mk]["label"], "model_id": SPEC[mk]["id"], "experiment": (label or name) + (" (round 2 linking)" if k[2] else ""),
                      "arm": k[0], "evidence": k[1], "fraction": f, "items_in_prereg_set": n_items, "reasoning_probe": probe,
                      "input_counting": "estimated (DeepSeek count x1.15)" if SPEC[mk]["tok"] == "ds*1.15" else "counted (tokenizer + chat template)"})
            table.append(s)
            tot["plan_gross"] += s["plan_gross"]
            tot["gross"] += s["gross"]
        return tot

    def core(stage: str, mk: str) -> float:
        tot = 0.0
        for name in CORE_EXPS:
            if name == "ladder":
                s = ladder(mk, tax)
                s.update({"stage": stage, "model": SPEC[mk]["label"], "model_id": SPEC[mk]["id"], "experiment": "ladder", "arm": "-", "evidence": "development (P&P ch1-20)", "fraction": 1.0, "input_counting": "plan numbers (prompts not captured)", "items_in_prereg_set": LADDER["records"]})
                table.append(s)
            else:
                s = add(stage, mk, name, E.get(name, []))
            tot += s["plan_gross"]
        return tot

    plan["a_deepseek_full"] = round(core("a", "ds"), 4)
    plan["b_qwen_full"] = round(core("b", "q32"), 4)

    # (c) Grok (owner 2026-12-11 rebalance, ~$3.50 tax-inclusive gross): E1 CharToM >= 50 stratified items, E2 all 16 public-domain
    # cases, E3 = ~10 LitBank docs, plus the P&P test chunks and their linking pass only if they still fit; OpenToM gets what is left.
    # Same rank order as every other model, so the subsets are nested and shared by all arms.
    def g(rows: list[dict]) -> float:
        return summarize("grok", rows, tk, expected_out, tax)["gross"]

    ct = E.get("e1_chartom", [])
    f_ct = next(f for f in reversed(GRID) if len(select_items(ct, f, "e1_chartom")) >= GROK_E1_MIN_ITEMS)
    gsel: dict[str, list[dict]] = {"e1_chartom": subset(ct, f_ct, "e1_chartom", select_items, apply_subset), "e2": E.get("e2", []), "e1_opentom": []}
    e3rows = E.get("e3", [])
    lb_ids = set(sorted({r["item_id"] for r in e3rows if not r["item_id"].startswith("pp_")}, key=P.rank)[:GROK_LB_DOCS])
    lb = [r for r in e3rows if r["item_id"] in lb_ids]
    pp_test = [r for r in e3rows if r["item_id"].startswith("pp_test")]
    base = g(gsel["e1_chartom"]) + g(gsel["e2"]) + g(lb)
    gsel["e3"] = lb
    if base + g(pp_test) <= GROK_TARGET_GROSS:
        gsel["e3"] = lb + pp_test
        plan["c_grok_e3"] = "LitBank docs + P&P test chunks + linking pass"
    else:
        plan["c_grok_e3"] = f"LitBank only ({GROK_LB_DOCS} docs): P&P test (chunks + linking) would add ${g(pp_test):.2f} gross and does not fit"
    plan["c_grok_base_gross"] = round(base, 4)
    if base > GROK_TARGET_GROSS:
        plan["c_grok_note"] = "E1>=50, E2 full and 10 LitBank docs alone exceed $3.50 gross"
    rest = GROK_TARGET_GROSS - g(gsel["e1_chartom"]) - g(gsel["e2"]) - g(gsel["e3"])
    f_ot = 0.0
    for f in GRID:
        sub = subset(E.get("e1_opentom", []), f, "e1_opentom", select_items, apply_subset)
        if g(sub) <= rest:
            f_ot, gsel["e1_opentom"] = f, sub
            break
    chosen = (f_ct, gsel)
    plan["c_grok_opentom_fraction"] = f_ot
    fg, gsel = chosen
    gtot = 0.0
    for n in SUBSET_EXPS:
        if gsel[n]:
            gtot += add("c", "grok", n, gsel[n], f=fg)["plan_gross"]
    subsets["grok_subset"] = {n: sorted({str(r["item_id"]) for r in gsel[n] if r["arm"] != "X"}) for n in SUBSET_EXPS}
    plan["c_grok_e1_chartom_fraction"] = fg
    plan["c_grok"] = round(gtot, 4)

    # what-if / info columns on the SAME rows as Grok's subset (Claude is blocked pending owner acceptance; gpt-oss is info only)
    for mk in ("s55", "s46", "oss"):
        for n in SUBSET_EXPS:
            add("info", mk, n, gsel[n], f=fg)
    info_full = {mk: round(sum(summarize(mk, E.get(n, []), tk, expected_out, tax)["plan_gross"] for n in SUBSET_EXPS), 4) for mk in ("oss",)}
    plan["info_gpt_oss_full_e1_e2_e3_plan_gross"] = info_full["oss"]

    # (d) DeepSeek reasoning-enabled: unrestricted long-context/baseline packs at full coverage first, then a probe subset on the D arm
    # of E1+E2+E3 sized to what is left under the cap (expected-cost basis; worst-case is reported alongside).
    dtot = 0.0
    for n in UNRESTRICTED:
        dtot += add("d", "ds", n, E.get(n, []), probe=True, label=f"{n} (unrestricted, reasoning on)")["plan_gross"]
    spent = plan["a_deepseek_full"] + plan["b_qwen_full"] + plan["c_grok"] + dtot
    remaining = cap - spent
    plan["d_unrestricted_full"] = round(dtot, 4)
    plan["remaining_for_reasoning_probe"] = round(remaining, 4)
    fd, dsel = 0.0, {}
    if remaining > 0:
        for f in GRID:
            sel = {n: subset(E.get(n, []), f, n, select_items, apply_subset, arms={"D"}) for n in SUBSET_EXPS}
            if sum(summarize("ds", sel[n], tk, expected_out, tax, probe=True)["plan_gross"] for n in SUBSET_EXPS) <= remaining:
                fd, dsel = f, sel
                break
    ptot = 0.0
    for n in SUBSET_EXPS:
        if dsel:
            ptot += add("d", "ds", n, dsel[n], probe=True, f=fd, label=f"{n} (reasoning probe, D arm)")["plan_gross"]
    subsets["reasoning_probe_subset"] = {n: sorted({str(r["item_id"]) for r in dsel.get(n, []) if r["arm"] != "X"}) for n in SUBSET_EXPS}
    plan["d_reasoning_probe_fraction"] = fd
    plan["d_reasoning_probe"] = round(ptot, 4)
    plan["d_total"] = round(dtot + ptot, 4)
    total = plan["a_deepseek_full"] + plan["b_qwen_full"] + plan["c_grok"] + plan["d_total"]
    plan["combined_total_plan_gross"] = round(total, 4)
    plan["cap_usd"] = cap
    plan["fits_cap"] = total <= cap
    plan["core_fits_without_cut"] = plan["a_deepseek_full"] + plan["b_qwen_full"] <= cap
    # worst-case (every call hits its max_tokens incl. reasoning allowance) for the planned stages
    plan["combined_worst_case_gross"] = round(sum(t["worst_case_gross"] for t in table if t["stage"] in ("a", "b", "c", "d")), 4)
    tk.save()
    plan["totals"] = totals(table, cap)
    return {"plan": plan, "table": table, "subsets": subsets}


def totals(table: list[dict[str, Any]], cap: float) -> dict[str, Any]:
    """Expected and worst-case gross, and how far the worst case gets before the ledger cuts (stages run a, b, c, d in that order)."""
    st = {k: [t for t in table if t["stage"] == k] for k in "abcd"}
    out: dict[str, Any] = {"expected_gross": round(sum(t["gross"] for k in st for t in st[k]), 4),
                           "expected_gross_with_retry_reserve": round(sum(t["plan_gross"] for k in st for t in st[k]), 4),
                           "worst_case_gross": round(sum(t["worst_gross"] for k in st for t in st[k]), 4),
                           "worst_case_gross_with_retry_reserve": round(sum(t["worst_case_gross"] for k in st for t in st[k]), 4), "stages": {}}
    run = 0.0
    for k in "abcd":
        w = sum(t["worst_case_gross"] for t in st[k])
        allowed = 1.0 if run + w <= cap else max(0.0, (cap - run) / w) if w else 0.0
        out["stages"][k] = {"worst_case_gross": round(w, 4), "cumulative_before": round(run, 4), "fraction_allowed_if_every_call_hits_its_cap": round(allowed, 3)}
        run += w
    out["priority_order"] = "a DeepSeek core -> b Qwen3 32B -> c Grok subset -> d DeepSeek reasoning (unrestricted, then probe): the ledger refuses the first reservation past the cap, so an overrun cuts d first, then c"
    return out


EXPERIMENTS = {
    "e1_chartom": ("E1 CharToM-QA (human-gold anchor)", "accuracy per arm (D, R, E, N)", "accuracy by question dimension; E-minus-D gain; N-arm contamination floor",
                   "paired permutation (sign-flip) on item-level correctness between arms and between tiers, Holm within the E1 family; bootstrap 95% CI per cell; interaction: (E-D) gain compared across tiers by permutation on the paired differences"),
    "e1_opentom": ("E1 OpenToM (LLM-drafted proxy)", "accuracy per arm", "accuracy by question stratum; abstain/parse rate", "as E1 CharToM; reported separately, never pooled with CharToM"),
    "e2": ("E2 spoiler dossiers (16 public-domain cases)", "label accuracy per arm", "per disclosure type; N-arm floor", "as E1; n=16 so intervals are wide and stated"),
    "e3": ("E3 coreference (round 1 chunks + round 2 linking)", "LEA F1 (shared_person view, whole book after linking)", "CoNLL F1, false merges per 100 predicted links, splits per 100 gold links, linking coverage",
           "jackknife over documents (fair.jackknife_pseudovalues), sign-flip on per-unit differences, Holm; P&P ch21-61 is exposed-but-never-tuned and is the primary split; P&P ch1-20 and LitBank-80 are development and never pooled with it"),
    "e4": ("E4 MAVEN-Arg validation subset (300 docs)", "argument F1 (role-aware, overlap match)", "precision, recall", "paired permutation over documents between arms/tiers, Holm, bootstrap 95% CI"),
    "longctx": ("Long-context probe (12 E2 cases, full book prefix)", "label accuracy", "-", "descriptive only (n=12); never pooled with controlled arms"),
    "ceiling_e2": ("Unrestricted baseline, reasoning on (E2 12 cases)", "label accuracy", "-", "descriptive; separate result file"),
    "ceiling_chartom": ("Unrestricted baseline, reasoning on (CharToM 50 rows)", "accuracy", "-", "descriptive; separate result file"),
}


def render_markdown(res: dict[str, Any], tax: float, cap: float) -> str:
    L = ["# Architecture factorial: no-spend estimate (v3)", "",
         f"Prices are AWS first-party `AmazonBedrock` list prices; tax {tax:.0%}; retry reserve {ledger.RETRY_SHARE:.0%} of gross; cap ${cap:.0f}. "
         "Input tokens are counted with the public tokenizer plus chat template for DeepSeek, Qwen3 and gpt-oss, and estimated (DeepSeek x1.15) for Grok and Claude. "
         "Reasoning tokens are priced as output; their expected/worst values are assumptions until the pilot. Coverage = items run / items in the prereg set for that arm and evidence class. "
         "Development and untouched-test rows are never pooled. Claude columns are what-if only (Marketplace-billed, excluded from the total).", "",
         "| stage | model | experiment | arm | evidence | cov % | records | input tok | max out (answer cap x records) | expected out | reasoning exp | reasoning worst | exp $ pre-tax | exp $ gross | worst $ pre-tax | worst $ gross | retry reserve $ |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in res["table"]:
        L.append(f"| {t['stage']} | {t['model']} | {t['experiment']}{' (reasoning on)' if t.get('reasoning_probe') else ''} | {t['arm']} | {t['evidence']} | {t['coverage_pct']} | {t['records']} | "
                 f"{t['input_tokens']:,}{'~' if 'estimated' in t['input_counting'] or 'plan' in t['input_counting'] else ''} | {t['answer_max_out']:,} | {t['expected_out']:,} | "
                 f"{t['reasoning_exp']:,} | {t['reasoning_worst']:,} | {t['pre_tax']:.4f} | {t['gross']:.4f} | {t['worst_pre_tax']:.4f} | {t['worst_gross']:.4f} | {t['retry_reserve']:.4f} |")
    p, tt = res["plan"], res["plan"]["totals"]
    L += ["", "## Totals", "", f"- Expected gross: **${tt['expected_gross']}** (with retry reserve ${tt['expected_gross_with_retry_reserve']}); cap ${cap:.0f}.",
          f"- Worst-case gross (every call hits its cap, reasoning allowance included): **${tt['worst_case_gross']}** (with reserve ${tt['worst_case_gross_with_retry_reserve']}).",
          f"- Stage plan (gross with retry): a DeepSeek ${p['a_deepseek_full']}, b Qwen3 ${p['b_qwen_full']}, c Grok ${p['c_grok']}, d DeepSeek reasoning ${p['d_total']}; combined **${p['combined_total_plan_gross']}**.",
          f"- Ledger behaviour: {tt['priority_order']}. If every call ran to its cap the ledger would allow: " + "; ".join(
              f"stage {k} {v['fraction_allowed_if_every_call_hits_its_cap']:.0%} (worst ${v['worst_case_gross']})" for k, v in tt["stages"].items()) + ".",
          f"- Grok: {p.get('c_grok_e3', '')}; E1 CharToM fraction {p.get('c_grok_e1_chartom_fraction')}; OpenToM fraction {p.get('c_grok_opentom_fraction')}.", "", "## Per-experiment analysis plan", ""]
    for k, (name, prim, sec, stat) in EXPERIMENTS.items():
        L += [f"### {name}", f"- Primary metric: {prim}", f"- Secondary metrics: {sec}", f"- Statistics: {stat}", ""]
    L += ["Interaction test (all families): the E-minus-D gain per tier is computed per item; two tiers are compared by sign-flip permutation on the paired difference of those gains (`arch_factorial_score.interaction`)."]
    return "\n".join(L) + "\n"
