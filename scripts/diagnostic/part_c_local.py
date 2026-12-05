"""Step 2a: replay the frozen RI ch1 planner prompts through a local model (default ministral-3:8b), ctx 4096, one model at a time.

Same prompt text and the same options as auto_panel_engine._ollama_json (temperature 0.1, JSON format, think off) except num_ctx, which the
laptop limit pins at 4096 instead of the engine's 8192. prompt_eval_count + eval_count is logged so a context overflow (which Ollama
resolves by silently dropping the oldest tokens, i.e. the head of the prompt) is visible rather than hidden inside a bad plan.
Writes data/diagnostic/C_plans/ri/local_ministral/<scene>.json and a run log. Diagnostic only."""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PROMPTS = Path("data/scratch/ceiling/exp_directors/prompts")
OUT = Path("data/diagnostic/C_plans/ri/local_ministral")
MODEL = sys.argv[1] if len(sys.argv) > 1 else "ministral-3:8b"
CTX = 4096


def call(prompt: str) -> dict:
    body = {"model": MODEL, "messages": [{"role": "user", "content": prompt}], "stream": False, "think": False, "keep_alive": 0, "format": "json",
            "options": {"temperature": 0.1, "num_ctx": CTX, "num_predict": 3600}}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read())


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    log = {}
    for sc in ("ri_ch01_s1", "ri_ch01_s2", "ri_ch01_s3"):
        t = time.time()
        d = call((PROMPTS / f"{sc}.prompt.txt").read_text())
        raw = d["message"]["content"].strip()
        (OUT / f"{sc}.raw.txt").write_text(raw)
        info = {"seconds": round(time.time() - t, 1), "prompt_tokens": d.get("prompt_eval_count"), "gen_tokens": d.get("eval_count"),
                "done_reason": d.get("done_reason")}
        info["ctx_overflow"] = (info["prompt_tokens"] or 0) + (info["gen_tokens"] or 0) > CTX
        try:
            plan = json.loads(raw[raw.find("{"): raw.rfind("}") + 1], strict=False)
            info["panels"] = len(plan.get("panels", []))
            (OUT / f"{sc}.json").write_text(json.dumps(plan, indent=1))
        except Exception as e:  # keep the raw text; an unparseable plan scores as NOT RUN for that scene, not as zero
            info["parse_error"] = str(e)[:120]
        log[sc] = info
        print(sc, info, flush=True)
    (OUT / "run_log.json").write_text(json.dumps({"model": MODEL, "num_ctx": CTX, "scenes": log}, indent=1))
    subprocess.run(["ollama", "stop", MODEL], check=False)


main()
