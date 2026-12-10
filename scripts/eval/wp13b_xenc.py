"""WP13b dev: fine-tune a DeBERTa-v3-base pair cross-encoder (mention context x candidate packet text) on the same grouped
5-fold cross-fit as wp13_g_dev.py, out-of-fold predictions only, and add the arm to scorer_comparison.json.

    HF_HUB_OFFLINE=1 ECHOTALES_LLM_MODE=stub python scripts/eval/wp13b_xenc.py
"""

from __future__ import annotations

import json
import pickle
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import wp13_g_dev as G  # noqa: E402,N812
import wp13_lib as L  # noqa: E402,N812
import wp13b_text as T  # noqa: E402,N812

MODEL = "microsoft/deberta-v3-base"
MAXLEN, BS, EPOCHS, LR, SEED = 256, 16, 2, 2e-5, 0
OUT = ROOT / "data/eval/replan/scorer_comparison.json"
PROBS = L.WORK / "xenc_probs.pkl"


def load_dev():
    rows, texts, dsets = [], [], {}
    for kind in ("pp_dev", "lb"):
        ds, r = L.build_rows(kind)
        dsets[kind] = ds
        tx = [t for d in ds.docs for t in T.doc_texts(d)]
        assert T.align_ok(r, tx), kind
        rows.extend(r)
        texts.extend(tx)
    return dsets, rows, texts


def main() -> None:
    import torch
    from transformers import (
        AutoModelForSequenceClassification,
        AutoTokenizer,
        get_linear_schedule_with_warmup,
    )

    t0 = time.perf_counter()
    _ds, rows, texts = load_dev()
    fold = L.fold_of_group(rows)
    tok = AutoTokenizer.from_pretrained(MODEL)

    def enc(idx):
        return tok([texts[i][3] for i in idx], [texts[i][2] for i in idx], truncation="only_second", max_length=MAXLEN,
                   padding=True, return_tensors="pt")

    probs = [0.0] * len(rows)
    for k in range(L.FOLDS):
        random.seed(SEED + k)
        torch.manual_seed(SEED + k)
        train = [i for i, r in enumerate(rows) if r["label"] is not None and fold[r["group"]] != k]
        test = [i for i, r in enumerate(rows) if fold[r["group"]] == k]
        model = AutoModelForSequenceClassification.from_pretrained(MODEL, num_labels=1, dtype=torch.float32).cuda()
        opt = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=0.01)
        steps = EPOCHS * ((len(train) + BS - 1) // BS)
        sch = get_linear_schedule_with_warmup(opt, int(0.1 * steps), steps)
        scaler = torch.amp.GradScaler()
        model.train()
        for _ep in range(EPOCHS):
            random.shuffle(train)
            for s in range(0, len(train), BS):
                b = train[s:s + BS]
                x = {a: v.cuda() for a, v in enc(b).items()}
                y = torch.tensor([float(rows[i]["label"]) for i in b]).cuda()
                with torch.autocast("cuda", dtype=torch.float16):
                    logit = model(**x).logits.squeeze(-1)
                loss = torch.nn.functional.binary_cross_entropy_with_logits(logit.float(), y)
                opt.zero_grad()
                scaler.scale(loss).backward()
                scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                scaler.step(opt)
                scaler.update()
                sch.step()
        model.eval()
        with torch.no_grad():
            for s in range(0, len(test), 64):
                b = test[s:s + 64]
                x = {a: v.cuda() for a, v in enc(b).items()}
                with torch.autocast("cuda", dtype=torch.float16):
                    p = torch.sigmoid(model(**x).logits.squeeze(-1).float()).cpu().tolist()
                for i, v in zip(b, p, strict=True):
                    probs[i] = v
        print(f"fold {k} done train={len(train)} test={len(test)} {time.perf_counter() - t0:.0f}s", flush=True)
        del model, opt
        torch.cuda.empty_cache()
        PROBS.write_bytes(pickle.dumps({"probs": probs, "done_folds": k + 1}))

    g = pickle.loads((L.WORK / "g_dev_probs.pkl").read_bytes())["probs"]
    res = json.loads(OUT.read_text())
    ref = res["reference_coverage_pct_current_at_0.15"]
    res["models"]["xenc_deberta"] = {"metrics": G.summarise("xenc_deberta", rows, probs, ref), "bands": G.bands(rows, probs)}
    res["thresholds_at_matched_coverage"]["xenc_deberta"] = round(L.thr_for_coverage(L.mention_picks(rows, probs), ref["pooled"]), 4)
    res["cross_encoder"] = {"status": "run (dev, cross-fitted, no test)", "model": MODEL, "licence": "MIT", "max_len": MAXLEN, "batch": BS,
                            "epochs": EPOCHS, "lr": LR, "seed": SEED, "input": "(candidate packet, mention context) pair, text only; packet = names, "
                            "recent designations and last-seen sentence from mentions strictly before the pronoun", "wallclock_s": round(time.perf_counter() - t0, 1),
                            "arms_compared": sorted(g)}
    L.dump(OUT, res)
    for m in ("gbdt_packet", "logistic_packet", "xenc_deberta"):
        d = res["models"][m]["metrics"]["pooled"]
        print(m, d["auc"], d["ece_picks"], d["matched_coverage_to_current"])


if __name__ == "__main__":
    main()
