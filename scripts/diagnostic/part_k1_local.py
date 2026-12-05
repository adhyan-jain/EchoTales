"""Step 2b: induce the K1 genre profile with a local model through genre_profile.induce (ctx 4096, one model, unloaded after).

The excerpt is an even sample of chapter blocks sized to leave room for the profile JSON inside a 4096-token window (the chapter text
is ~11-15k chars, the schema output ~1.5-2k tokens). Excerpts are copyrighted and never written out; only block indices and a hash go
into the result. Compared with the Sonnet-induced profiles on: acceptance by validate_profile, quote pass rate (every evidence quote
verbatim in what the model saw), and leak-list agreement. Diagnostic only."""
import hashlib
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from scripts.diagnostic.genre_profile import (
    GenreProfile,
    ProfileRejected,
    _claims,
    _norm,
    induce,
    validate_profile,
)

MODEL = sys.argv[1] if len(sys.argv) > 1 else "qwen3:8b"
CTX, BUDGET = 4096, 4800
SRC = {"ri": "data/diagnostic/ri_ch1/00_source.md", "lotm": "data/diagnostic/lotm_ch1/00_source.md"}
TAG = MODEL.replace(":", "_")
RAW = Path("data/scratch/diagnostic/K1_local") / TAG


def excerpt(path: str) -> tuple[list[str], list[int]]:
    blocks = [(int(m.group(1)), m.group(2).strip()) for ln in Path(path).read_text().splitlines() if (m := re.match(r"\[(\d+)\] \(\w+\) (.*)", ln))]
    step = 1
    while sum(len(t) for _, t in blocks[::step]) > BUDGET:
        step += 1
    picked = [(i, t) for i, t in blocks[::step]]
    return [t for _, t in picked], [i for i, _ in picked]


def quote_rate(p: GenreProfile, hay: str) -> tuple[int, int]:
    qs = [q for _, c in _claims(p) for q in c.evidence] + [q for lt in p.leak_list for q in lt.contrast_evidence]
    return sum(_norm(q) in hay for q in qs), len(qs)


def main() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    for nov, path in SRC.items():
        ex, idx = excerpt(path)
        hay = _norm("\n".join(ex))
        calls = []

        def llm(prompt: str, nov: str = nov, calls: list = calls) -> str:
            body = {"model": MODEL, "messages": [{"role": "user", "content": prompt}], "stream": False, "think": False, "keep_alive": 0,
                    "format": "json", "options": {"temperature": 0.1, "num_ctx": CTX, "num_predict": 2300}}
            t = time.time()
            req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=900) as r:
                d = json.loads(r.read())
            out = d["message"]["content"]
            calls.append({"seconds": round(time.time() - t, 1), "prompt_tokens": d.get("prompt_eval_count"), "gen_tokens": d.get("eval_count"),
                          "done_reason": d.get("done_reason")})
            (RAW / f"{nov}_attempt{len(calls)}.txt").write_text(out)
            return out

        res = {"novel": nov, "model": MODEL, "num_ctx": CTX, "excerpt_blocks": idx, "excerpt_chars": sum(map(len, ex)),
               "excerpt_sha256": hashlib.sha256("\n".join(ex).encode()).hexdigest()[:16]}
        try:
            prof = induce(ex, llm, novel_id=nov, induced_by=f"{MODEL} via genre_profile.induce", max_attempts=2)
            res |= {"accepted": True, "profile": prof.model_dump()}
        except ProfileRejected as e:
            res |= {"accepted": False, "rejected_for": str(e)[:1500]}
            # Report what the last attempt would have scored even though it was rejected, so a near miss is distinguishable from garbage.
            try:
                raw = Path(RAW / f"{nov}_attempt{len(calls)}.txt").read_text()
                data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
                data.setdefault("novel_id", nov)
                data["induced_by"] = MODEL
                p = GenreProfile.model_validate(data)
                res["last_attempt_violations"] = len(validate_profile(p, ex))
                res["last_attempt_quote_rate"] = list(quote_rate(p, hay))
                res["last_attempt_leak_terms"] = [lt.term for lt in p.leak_list]
            except Exception as e2:
                res["last_attempt_unparseable"] = str(e2)[:200]
        res["calls"] = calls
        if res.get("accepted"):
            p = GenreProfile.model_validate(res["profile"])
            res["quote_rate"] = list(quote_rate(p, hay))
        Path(f"data/diagnostic/K1_local_{nov}_{TAG}.json").write_text(json.dumps(res, indent=1))
        print(nov, {k: v for k, v in res.items() if k not in ("profile", "excerpt_blocks")}, flush=True)
    subprocess.run(["ollama", "stop", MODEL], check=False)


main()
