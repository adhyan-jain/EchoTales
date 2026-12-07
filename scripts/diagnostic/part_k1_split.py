"""K1 split induction (D71): six small local calls per book instead of one whole-schema call.

Why: the whole-schema local induction failed 4/4 (K1_local_analysis.json: schema-shape errors and leak terms that occur in the
source). Here each part is its own call at ctx 8192 with its own validator and retry, so one bad part does not reject the rest.
Local models only (ollama), one GPU job at a time: the runner refuses to start while another process holds the GPU.

  python -m scripts.diagnostic.part_k1_split <model> <book> [<book> ...]     books: ri lotm orv pnp sherlock alice study

Copyrighted books (ri, lotm, orv): excerpts, raw model text and evidence quotes stay in data/scratch (gitignored); the committed
result keeps block indices, a hash, validity per part and error classes with quoted text removed. Public-domain books keep everything."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from scripts.diagnostic import k3_lib as k
from scripts.diagnostic.common import OUT, ROOT
from scripts.diagnostic.genre_profile import ALL_PARTS, PARTS, induce_split

CTX = 8192
NUM_PREDICT = 1400
RETRY_NUM_PREDICT = 800
BUDGET = 14000  # chars; ~4k tokens, leaves room for the ~700-token part prompt and the answer inside 8192
HOST = "http://127.0.0.1:11434"
TEXTS = ROOT / "data/scratch/diagnostic/texts"
RAW = ROOT / "data/scratch/diagnostic/K1_split"
RES = OUT / "K1_split"
TAG = os.environ.get("K1_TAG", "")  # names a later run so run 1 files are kept (run2 = new prompt, run3 = new prompt + repair, run4 = candidates)
REPAIR = os.environ.get("K1_REPAIR") == "1"  # run 2+: shape repairs, see genre_profile.repair_fragment
CANDIDATES = os.environ.get("K1_CANDIDATES", "1") == "1"  # run 4+: numbered candidate quotes, model cites IDs
COPYRIGHTED = {"ri", "lotm", "orv"}
FREE_MIB = 1500


def _blocks_from_md(path: str) -> tuple[list[str], list[int]]:
    rows = [(int(m.group(1)), m.group(2).strip()) for ln in (ROOT / path).read_text().splitlines() if (m := re.match(r"\[(\d+)\] \(\w+\) (.*)", ln))]
    return [t for _, t in rows], [i for i, _ in rows]


def _db_chapters(db_name: str) -> list[tuple[int, list[str]]]:
    c = sqlite3.connect(f"file:{ROOT / 'data/db' / db_name}?mode=ro", uri=True)
    try:
        rows = c.execute("select number, blocks_json from chapter order by number").fetchall()
    finally:
        c.close()
    out: list[tuple[int, list[str]]] = []
    for num, raw in rows:
        blocks = [k.normalize_source(b["text"]) for b in json.loads(raw) if b.get("text", "").strip()]
        if blocks:
            out.append((int(num), blocks))
    return out


def _orv_blocks() -> tuple[list[str], list[int]]:
    c = sqlite3.connect(f"file:{ROOT / 'data/db/omniscient-readers-viewpoint.db'}?mode=ro", uri=True)
    try:
        raw = c.execute("select blocks_json from chapter where number=1 limit 1").fetchone()[0]
    finally:
        c.close()
    blocks = json.loads(raw)
    return [b["text"] for b in blocks], [b["index"] for b in blocks]


def sample_even(texts: list[str], idx: list[int], budget: int = BUDGET) -> tuple[list[str], list[int]]:
    """Every n-th block, n the smallest step that fits budget, so the model sees the whole spread, not just the first page."""
    if not texts:
        return [], []
    step = 1
    while step < len(texts) and sum(len(t) for t in texts[::step]) > budget:
        step += 1
    out_t, out_i = texts[::step], idx[::step]
    # If a single paragraph still exceeds budget, truncate it to fit instead of returning empty.
    if len(out_t) == 1 and len(out_t[0]) > budget:
        out_t = [out_t[0][:budget]]
    while len(out_t) > 1 and sum(len(t) for t in out_t) > budget:
        out_t.pop()
        out_i.pop()
    return out_t, out_i


def sample_across_chapters(
    chapters: list[tuple[int, list[str]]],
    *,
    budget: int = BUDGET,
    max_chapters: int = 8,
) -> tuple[list[str], list[int]]:
    """Sample evenly across multiple chapters of a volume within `budget`."""
    if not chapters:
        return [], []
    if len(chapters) > max_chapters:
        indices = [int(round(i * (len(chapters) - 1) / (max_chapters - 1))) for i in range(max_chapters)]
        # Deduplicate while preserving order
        seen: set[int] = set()
        selected = [chapters[j] for j in indices if not (j in seen or seen.add(j))]
    else:
        selected = list(chapters)
    per_ch = max(1, budget // len(selected))
    all_texts: list[str] = []
    all_idx: list[int] = []
    for ch_num, blocks in selected:
        t_ch, i_ch = sample_even(blocks, [ch_num * 10000 + i for i in range(len(blocks))], budget=per_ch)
        all_texts.extend(t_ch)
        all_idx.extend(i_ch)
    return all_texts, all_idx


def _public_domain(book: str) -> list[str]:
    if book == "study":
        t = (TEXTS / "study.txt").read_text(encoding="utf-8")
        i = t.find("\nMR. SHERLOCK HOLMES.\n")  # the body heading; the table of contents line has the chapter number in front
        text = t[i : t.find("\nCHAPTER II.\n", i)]
    else:
        from scripts.diagnostic.part_k3 import _source_excerpt

        text = _source_excerpt(book)
    paras = [p for p in re.split(r"\n\s*\n", k.join_paragraph_lines(k.normalize_source(text))) if p.strip()]
    return paras


_BOOK_DBS = {
    "ri": "reverend-insanity.db",
    "lotm": "lord-of-the-mysteries.db",
    "orv": "omniscient-readers-viewpoint.db",
}


def _public_domain_volume(book: str) -> list[tuple[int, list[str]]]:
    raw_text = (TEXTS / f"{book}.txt").read_text(encoding="utf-8")
    paras = [p for p in re.split(r"\n\s*\n", k.join_paragraph_lines(k.normalize_source(raw_text))) if p.strip()]
    # Partition paragraphs into 8 equal sections so sampling spans early, middle, and late chapters.
    n_sec = 8
    size = max(1, len(paras) // n_sec)
    return [(i + 1, paras[i * size : (i + 1) * size if i < n_sec - 1 else len(paras)]) for i in range(n_sec) if paras[i * size :]]


def load_book(book: str, *, scope: str = "chapter1") -> tuple[list[str], list[int]]:
    if scope == "volume":
        if book in _BOOK_DBS:
            return sample_across_chapters(_db_chapters(_BOOK_DBS[book]))
        return sample_across_chapters(_public_domain_volume(book))
    if book in ("ri", "lotm"):
        texts, idx = _blocks_from_md(f"data/diagnostic/{book}_ch1/00_source.md")
    elif book == "orv":
        texts, idx = _orv_blocks()
    else:
        texts = _public_domain(book)
        idx = list(range(len(texts)))
    return sample_even([k.normalize_source(t) for t in texts], idx)


def gpu_used_mib() -> int:
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], capture_output=True, text=True, check=True)
    return int(out.stdout.strip().splitlines()[0])


def wait_for_free_gpu(max_wait_s: int = 5400) -> None:
    t0 = time.time()
    while gpu_used_mib() > FREE_MIB:
        if time.time() - t0 > max_wait_s:
            sys.exit(f"GPU still busy ({gpu_used_mib()} MiB) after {max_wait_s}s; not starting a second GPU job")
        time.sleep(30)


def ollama_ps() -> str:
    return subprocess.run(["ollama", "ps"], capture_output=True, text=True, check=False).stdout


def redact(msg: str) -> str:
    """Error text without any quoted source text (copyrighted books only)."""
    # Why: an apostrophe inside a quoted phrase left 30 characters of LotM text in run 3; cut at the first quote mark instead.
    return re.split(r"['\"]", re.sub(r"(['\"]).*?\1", "<quote>", msg))[0][:200]


def build_chat_options(repeat_retry: bool = False) -> dict:
    opts: dict[str, object] = {"temperature": 0.1, "num_ctx": CTX, "num_predict": NUM_PREDICT}
    if repeat_retry:
        opts["temperature"] = 0.2
        opts["repeat_penalty"] = 1.15
        opts["num_predict"] = RETRY_NUM_PREDICT
    return opts


def _is_repeat_limit_500(code: int, body: str) -> bool:
    return code == 500 and "repeat" in body.lower()


def call_ollama(
    model: str,
    prompt: str,
    *,
    part: str,
    errors: list[dict],
    repeat_parts: set[str] | None = None,
) -> tuple[str, dict]:
    d, out = None, ""
    repeat_retry = repeat_parts is not None and part in repeat_parts
    # Why: one ollama HTTP 500 killed a whole book on the first run (ri, after 8 calls). A failed call is retried once;
    # on token repeat-limit 500s, bump temperature/repeat_penalty and lower num_predict for that part.
    for attempt in (1, 2):
        body = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "think": False,
            "keep_alive": "2m",
            "format": "json",
            "options": build_chat_options(repeat_retry=repeat_retry),
        }
        req = urllib.request.Request(
            f"{HOST}/api/chat",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                d = json.loads(r.read())
            out = d["message"]["content"]
            break
        except urllib.error.HTTPError as e:
            err_body = e.read().decode(errors="replace")[:300]
            errors.append({"part": part, "attempt": attempt, "http": e.code, "body": err_body})
            if _is_repeat_limit_500(e.code, err_body):
                repeat_retry = True
                if repeat_parts is not None:
                    repeat_parts.add(part)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            errors.append({"part": part, "attempt": attempt, "error": str(e)[:200]})
        time.sleep(5)
    return out, d or {}


def run_book(model: str, book: str, *, parts_list: tuple[str, ...] | None = None, scope: str = "chapter1") -> dict:
    active_parts = parts_list or (ALL_PARTS if os.environ.get("K1_ALL_PARTS") == "1" else PARTS)
    texts, idx = load_book(book, scope=scope)
    tag = model.replace(":", "_") + (f"_{TAG}" if TAG else "")
    rawdir = RAW / tag
    rawdir.mkdir(parents=True, exist_ok=True)
    calls: list[dict] = []
    errors: list[dict] = []
    repeat_parts: set[str] = set()
    vram = {"seen": ""}

    def llm(prompt: str) -> str:
        t = time.time()
        m = re.search(r"PART: (\w+)", prompt)
        part = m.group(1) if m else "unknown"
        out, d = call_ollama(model, prompt, part=part, errors=errors, repeat_parts=repeat_parts)
        if not vram["seen"]:
            vram["seen"] = ollama_ps()
        calls.append({"part": part, "seconds": round(time.time() - t, 1),
                      "prompt_tokens": d.get("prompt_eval_count"), "gen_tokens": d.get("eval_count"), "done_reason": d.get("done_reason")})
        (rawdir / f"{book}_{len(calls):02d}_{calls[-1]['part']}.txt").write_text(out)
        return out

    res = induce_split(
        texts,
        llm,
        novel_id=book,
        induced_by=f"{model} via genre_profile.induce_split",
        max_attempts=2,
        repair=REPAIR,
        use_candidates=CANDIDATES,
        parts=active_parts,
    )
    copy = book in COPYRIGHTED
    parts = {}
    for n in active_parts:
        pr = res.parts[n]
        parts[n] = {"valid": pr.valid, "attempts": pr.attempts,
                    "errors": [redact(e) if copy else e[:300] for e in pr.errors]}
        if not copy:
            parts[n]["data"] = pr.data
    out = {"book": book, "model": model, "num_ctx": CTX, "num_predict": NUM_PREDICT, "copyrighted": copy,
           "scope": scope, "excerpt_blocks": idx, "excerpt_chars": sum(map(len, texts)), "excerpt_sha256": hashlib.sha256("\n".join(texts).encode()).hexdigest()[:16],
           "parts_valid": sum(p["valid"] for p in parts.values()), "parts_total": len(active_parts), "assembled": res.profile is not None,
           "parts": parts, "calls": calls, "call_errors": errors, "ollama_ps": vram["seen"]}
    if res.profile is not None and not copy:
        out["profile"] = res.profile.model_dump()
    RES.mkdir(parents=True, exist_ok=True)
    (RES / f"{book}_{tag}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(book, model, f"{out['parts_valid']}/{out['parts_total']} parts valid, assembled={out['assembled']}", flush=True)
    return out


def main() -> None:
    model, books = sys.argv[1], sys.argv[2:]
    for b in books:
        wait_for_free_gpu()
        run_book(model, b)
    subprocess.run(["ollama", "stop", model], check=False)


if __name__ == "__main__":
    main()
