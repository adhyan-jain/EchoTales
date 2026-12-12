#!/usr/bin/env python
"""Resumable loop that has the owner's ChatGPT Plus draft more gold-candidate annotations.

Why this exists: the owner decided (2026-12-12) that the frontier LLM itself drafts the candidate
annotations for RI, LotM and ORV, which then serve as the frontier reference ("agreement with frontier")
and as machine_candidate rows in the Annotation Studio. They are NOT truth: nothing here promotes a row.

One batch = upload (new chat only) -> prompt -> wait -> download the returned cumulative ZIP -> local
checks -> import the new rows into the Studio as machine_candidate. Order (owner):
LotM 4-8, ORV 4-8, LotM 9-13, ... until both reach 35; then RI 36-40, LotM 36-40, ORV 36-40, ... to 100.

Rules baked in (owner, 2026-12-11/12): normal UI only, 0-20 s random pacing before every action, ONE tab
for the whole job, one chat for several batches (fresh chat every --batches-per-chat, re-uploading the
latest ZIP plus the EPUBs), stop with BLOCKED.md on a captcha/verification, wait out usage limits, never
resend silently (RETRIES.md). Browser primitives come from frontier_chatgpt_driver.Run; everything that
does not need a browser (planning, ZIP checks, import) is plain functions so tests can run without one.

The zip's own scripts are never executed: ChatGPT's verify_cumulative.py / import_studio.py are replaced by
the owner-reviewed copies pinned in <GOLD>/tools (verify_cumulative.py with its /mnt/data path patched),
because running model-written code from a downloaded archive is not something to do unreviewed.
"""
import argparse, hashlib, json, os, random, re, shutil, subprocess, sys, time, zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GOLD = REPO / "data" / "gold" / "frontier_gpt"
UPLOADS = REPO / "data" / "scratch" / "frontier_uploads"  # symlinks carrying the file names ChatGPT's source_index.py expects
STUDIO_DIR = REPO / "data" / "gold" / "ri_studio"
PROMPT_FILE = Path(__file__).with_name("frontier_gold_prompt.md")
VENV_PY = REPO / ".venv" / "bin" / "python"
PINNED = REPO / "data" / "gold" / "ri_owner_20261211" / "raw"  # the owner's reviewed zip, unpacked
START_ZIP = Path.home() / "Downloads" / "EchoTales_cumulative_RI_ch035.zip"
START_SHA = "83b48973e55c5e5665051ce1e3480579a49819fce5f3081307121b5c400f07dd"
CANDIDATE_SET = "owner_gpt62"  # same set as the RI 1-35 import, so a later zip repeating earlier rows adds nothing

NOVELS = {
    "reverend-insanity": dict(code="RI", title="Reverend Insanity", epub="reverend-insanity-c1-c500(1).epub", target=100),
    "lord-of-the-mysteries": dict(code="LOTM", title="Lord of the Mysteries (Vol. 1)", epub="Clown - LotM Vol. 1.epub", target=100),
    "omniscient-readers-viewpoint": dict(code="ORV", title="Omniscient Reader's Viewpoint", epub="Omniscient Reader's Viewpoint - Sing-shong (singsyong).epub", target=100),
}
RAW_NAMES = {"reverend-insanity-c1-c500(1).epub": "reverend-insanity-c1-c500.epub"}  # name ChatGPT expects -> name in data/raw
START_PROGRESS = {"reverend-insanity": 35, "lord-of-the-mysteries": 3, "omniscient-readers-viewpoint": 3}
PHASE1_TARGET = 35  # LotM and ORV first reach this; RI is already there
BATCH = 5


def now():
    import datetime
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- planning

def next_batch(progress, batch=BATCH):
    """(novel_id, first, last) or None. Phase 1: LotM/ORV alternate to 35 (LotM first on a tie).
    Phase 2: whichever of RI/LotM/ORV is furthest behind, ties RI, LotM, ORV, to 100."""
    order = ["reverend-insanity", "lord-of-the-mysteries", "omniscient-readers-viewpoint"]
    if min(progress["lord-of-the-mysteries"], progress["omniscient-readers-viewpoint"]) < PHASE1_TARGET:
        pool, cap = ["lord-of-the-mysteries", "omniscient-readers-viewpoint"], PHASE1_TARGET
        pick = min(pool, key=lambda n: (progress[n], pool.index(n)))
    else:
        cap = 100
        pool = [n for n in order if progress[n] < cap]
        if not pool:
            return None
        pick = min(pool, key=lambda n: (progress[n], order.index(n)))
    a = progress[pick] + 1
    return pick, a, min(a + batch - 1, cap)


MAX_SUBREQ_PER_CHAT = 2  # a chat that needed this many "more" requests is long enough to degrade (HALTED x3, 2026-12-12)


def decide(event, subreqs_in_chat=0, fresh_tried=False):
    """Pure policy: 'continue' | 'fresh' | 'halt'. Deep into a long chat ChatGPT stops attaching ZIPs (ORV 4-8 twice,
    7-11), which a fresh chat with the latest verified ZIP re-uploaded cured by hand each time; one automatic fresh
    attempt replaces that, and only a failure of the fresh attempt halts."""
    if event == "no_zip":
        return "halt" if fresh_tried else "fresh"
    if event == "more":
        return "fresh" if subreqs_in_chat >= MAX_SUBREQ_PER_CHAT else "continue"
    raise ValueError(event)


def render(section, **kw):
    """Fill one section (PROMPT, FIX, MORE, CONTINUE) of frontier_gold_prompt.md."""
    parts = re.split(r"^---(PROMPT|FIX|MORE|CONTINUE)---\s*$", PROMPT_FILE.read_text(), flags=re.M)
    text = dict(zip(parts[1::2], parts[2::2]))[section].strip()
    for k, v in kw.items():
        text = text.replace(f"<<{k}>>", str(v))
    assert "<<" not in text, f"unfilled placeholder in {section}: {re.findall('<<[A-Z_]+>>', text)}"
    return text


def out_zip_name(progress):
    return "EchoTales_cumulative_RI{:03d}_LOTM{:03d}_ORV{:03d}.zip".format(
        progress["reverend-insanity"], progress["lord-of-the-mysteries"], progress["omniscient-readers-viewpoint"])


def batch_text(section, batch, progress, zip_name, **extra):
    nid, a, b = batch
    after = dict(progress, **{nid: b})
    return render(section, ZIP_NAME=zip_name, NOVEL_ID=nid, NOVEL_TITLE=NOVELS[nid]["title"], A=a, B=b,
                  OUT_ZIP=out_zip_name(after),
                  EPUB_LIST="\n".join(f"- {v['epub']}" for v in NOVELS.values()),
                  CHECKPOINTS=", ".join(f"{NOVELS[n]['code']} chapter {progress[n] + 1}" for n in NOVELS), **extra)


# ---------------------------------------------------------------- zip handling and local checks

def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_extract(zip_path, dest, max_bytes=400 << 20):
    """Extract a downloaded archive: no absolute or parent-relative member, bounded total size."""
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        if sum(i.file_size for i in infos) > max_bytes:
            raise ValueError("zip too large when extracted")
        for i in infos:
            parts = Path(i.filename).parts
            if i.filename.startswith("/") or ".." in parts:
                raise ValueError(f"unsafe member {i.filename!r}")
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        z.extractall(dest)
    return dest


def ensure_tools():
    """Owner-reviewed scripts that replace the zip's own copies; verify_cumulative.py reads EPUBs from $EPUB_DIR."""
    tools = GOLD / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    for name in ("verify_cumulative.py", "import_studio.py", "source_index.py"):
        dst = tools / name
        if not dst.exists():
            src = PINNED / name
            text = src.read_text(encoding="utf-8")
            if name == "verify_cumulative.py":
                assert "Path('/mnt/data')" in text
                text = text.replace("Path('/mnt/data')", "Path(__import__('os').environ['EPUB_DIR'])")
            dst.write_text(text, encoding="utf-8")
    return tools


def ensure_uploads():
    """Symlinks named exactly as source_index.py expects, so an upload reaches ChatGPT under the right file name."""
    UPLOADS.mkdir(parents=True, exist_ok=True)
    for v in NOVELS.values():
        link, real = UPLOADS / v["epub"], REPO / "data" / "raw" / RAW_NAMES.get(v["epub"], v["epub"])
        assert real.exists(), f"missing source EPUB {real}"
        if not link.is_symlink():
            link.symlink_to(real)
    return UPLOADS


def studio_db(nid, upto):
    """DB holding chapters 1..upto for evidence checks. The shared data/db/<novel>.db is never touched: the LotM and ORV
    ones stop at chapter 40, so beyond that a separate DB in the Studio's out-dir is ingested (no LLM, offsets
    identical to the shared DB's on chapters 1-40, checked 2026-12-12) and the Studio server prefers it."""
    from_path = REPO / "data" / "db" / f"{nid}.db"
    own = STUDIO_DIR / "db" / f"{nid}.db"
    for db in (own, from_path):
        if db.exists() and max_chapter(db, nid) >= upto:
            return db
    own.parent.mkdir(parents=True, exist_ok=True)
    rc, out, err = run([str(VENV_PY), "-m", "echotales.pipeline.cli", "--db", str(own), "ingest", "--novel", nid,
                        "--chapters", f"1-{max(upto, 100)}"], REPO,
                       {"PYTHONPATH": ":".join(str(REPO / "packages" / p / "src") for p in ("core", "pipeline"))})
    assert rc == 0 and max_chapter(own, nid) >= upto, f"ingest for {nid} up to {upto} failed: {(err or out)[-300:]}"
    return own


def max_chapter(db, nid):
    import sqlite3
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return c.execute("select max(number) from chapter where novel_id=?", (nid,)).fetchone()[0] or 0
    except sqlite3.Error:
        return 0
    finally:
        c.close()


def read_rows(xdir, novel):
    p = Path(xdir) / "data" / f"{novel}-contextual.jsonl"
    return p.read_text(encoding="utf-8").splitlines() if p.exists() else []


def rows_preserved(prev_dir, new_dir):
    """Earlier rows must survive verbatim (the zip is cumulative). Returns the novels that lost or changed rows."""
    lost = []
    for n in NOVELS:
        new = set(read_rows(new_dir, n))
        if any(line not in new for line in read_rows(prev_dir, n)):
            lost.append(n)
    return lost


def run(cmd, cwd, env=None, timeout=900):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env={**os.environ, **(env or {})})
    return p.returncode, p.stdout, p.stderr


def check_zip(zip_path, prev_dir, batch=None, prev_progress=None, work=None):
    """Local verification of a returned cumulative ZIP. Returns dict(ok, errors, progress, new_rows, xdir, ...)."""
    work = Path(work or GOLD / "extracted")
    xdir = work / Path(zip_path).stem
    errors = []
    try:
        safe_extract(zip_path, xdir)
    except Exception as e:  # bad zip, traversal, bomb
        return dict(ok=False, errors=[f"extract: {e}"], progress=None, xdir=str(xdir))
    root = xdir
    if not (root / "data").is_dir():  # tolerate one wrapping folder
        subs = [d for d in xdir.iterdir() if d.is_dir() and (d / "data").is_dir()]
        if len(subs) == 1:
            root = subs[0]
    if not (root / "data").is_dir():
        return dict(ok=False, errors=["layout: no data/ directory at the zip root"], progress=None, xdir=str(xdir))
    tools = ensure_tools()
    differs = [n for n in ("verify_cumulative.py", "import_studio.py", "source_index.py")
               if (root / n).exists() and sha256(root / n) != sha256(PINNED / n) and n != "verify_cumulative.py"]
    for f in tools.iterdir():
        shutil.copy2(f, root / f.name)
    rc, out, err = run([str(VENV_PY), "verify_cumulative.py"], root, {"EPUB_DIR": str(ensure_uploads())})
    progress, counts = None, {}
    try:
        res = json.loads(out)
        progress = {n: int(res["novels"][n]["next_chapter"]) - 1 for n in NOVELS}
        counts = {n: res["novels"][n].get("contextual_layers", {}) for n in NOVELS}
        if res["errors"]:
            errors.append(f"verify_cumulative: {res['errors']} errors, e.g. {res['error_examples'][:5]}")
    except Exception:
        errors.append(f"verify_cumulative did not produce a report (rc={rc}): {(err or out)[-600:]}")
    lost = rows_preserved(prev_dir, root)
    if lost:
        errors.append(f"earlier rows changed or missing (must be kept byte-for-byte) in: {lost}")
    new_rows, deltas = 0, {}
    if progress and prev_progress:
        # Import whatever grew, not just the requested range: a model that drafted past the range must not
        # have those chapters counted as covered yet missing from the Studio.
        deltas = {n: (prev_progress[n] + 1, progress[n]) for n in NOVELS if progress[n] > prev_progress[n]}
        if batch and batch[0] not in deltas:
            errors.append(f"no new chapters for {batch[0]}: contextual chapters stop at {progress[batch[0]]}, wanted {batch[1]}-{batch[2]}")
        for n in NOVELS:
            if progress[n] < prev_progress[n]:
                errors.append(f"{n} lost chapters: {prev_progress[n]} -> {progress[n]}")
        for n, (a, b) in deltas.items():
            new_rows += sum(1 for line in read_rows(root, n) if a <= json.loads(line)["evidence_chapter"] <= b)
            cmd = [str(VENV_PY), "import_studio.py", "--repo", str(REPO), "--novel", n,
                   "--db", str(studio_db(n, b)), "--out-dir", str(GOLD / "preflight_scratch"), "--check-only"]
            for c in range(a, b + 1):
                cmd += ["--chapter", str(c)]
            rc, out, err = run(cmd, root)
            if rc != 0 or "preflight_passed_no_write" not in out:
                errors.append(f"import_studio.py --check-only failed for {n} (rc={rc}): {(out or err)[-700:]}")
    return dict(ok=not errors, errors=errors, progress=progress, counts=counts, new_rows=new_rows, deltas=deltas, xdir=str(root),
                zip_scripts_differ_from_pinned=differs)


def import_new(root, nid, a, b, zip_sha, run_id):
    """Import chapters a..b of one novel as machine_candidate into the Studio (set owner_gpt62). Returns the importer report."""
    rows = [line for line in read_rows(root, nid) if a <= json.loads(line)["evidence_chapter"] <= b]
    tmp = REPO / "data" / "scratch" / f"frontier_gold_import_{nid}_{a}_{b}.jsonl"
    tmp.write_text("\n".join(rows) + "\n", encoding="utf-8")
    cmd = [str(VENV_PY), "scripts/review/annotation_studio/import_candidates.py", "--novel", nid, "--candidates", str(tmp),
           "--db", str(studio_db(nid, b)), "--out-dir", str(STUDIO_DIR), "--candidate-set", CANDIDATE_SET,
           "--source-sha256", zip_sha, "--run-id", run_id, "--supersede-chapters", f"{a}-{b}"]
    rc, out, err = run(cmd, REPO, {"PYTHONPATH": ":".join(str(REPO / "packages" / p / "src") for p in ("core", "pipeline"))})
    tmp.unlink(missing_ok=True)  # holds evidence quotes; the Studio candidate file is the durable copy
    try:
        rep = json.loads(out)
    except Exception:
        return dict(failed=True, detail=(err or out)[-600:])
    rep["failed"] = rc != 0 or bool(rep.get("malformed") or rep.get("evidence_ok_false") or rep.get("evidence_unverifiable"))
    return rep


# ---------------------------------------------------------------- browser loop

def make_runner_class():
    sys.path.insert(0, str(Path(__file__).parent))
    from frontier_chatgpt_driver import Run  # needs playwright: only the real run imports it

    class GoldRun(Run):
        def md(s, name, line):
            with open(s.out / name, "a") as f:
                f.write(f"- {now()} {line}\n")

        def ensure_chat_page(s):
            if "chatgpt.com/c/" not in s.pg.url:
                s.goto(s.st.get("cur_url") or s.st["chat_urls"][-1])

        def zip_links(s):
            """.zip names in the assistant turns after the last user message. ChatGPT shows the file as a card or a
            role=link span (never an <a>), and long names are truncated in the card, so the turn's text is searched."""
            return s.pg.evaluate("""()=>{const u=[...document.querySelectorAll('[data-content-search-unit-key]')];let k=-1;
              u.forEach((e,i)=>{if(e.getAttribute('data-content-search-unit-key').endsWith(':user'))k=i});
              const out=[];for(const e of u.slice(k+1)){const m=(e.innerText||'').match(/[\\w.()\\-]+\\.zip/g);if(m)out.push(...m)}return out}""")

        def fetch_zip(s, tag):
            names = s.zip_links()
            if not names:
                return None
            name = ([n for n in names if n.lower().startswith("echotales_cumulative")] or names)[-1]
            (GOLD / "zips").mkdir(parents=True, exist_ok=True)
            dst = GOLD / "zips" / f"{tag}__{name}"
            # Clicking the file-name span of the card does nothing in the b002_ORV_4-8 chat (3x120 s timeouts, 2026-12-12);
            # the card's role=link "Download ... ZIP" span is what fires the download, so it is tried first.
            def targets():
                main = s.pg.locator("main")
                yield main.get_by_role("link", name=re.compile(r"download", re.I)).last
                yield main.locator("[role=link]").filter(has_text=re.compile(r"\.zip|download", re.I)).last
                yield main.get_by_text(re.compile(re.escape(name))).last  # innermost element showing the name
                yield main.get_by_role("button", name=re.compile(r"download", re.I)).last
            for attempt in range(4):  # save_as hit ENOENT once on a temp artifact the browser had already dropped (2026-12-12)
                for loc in targets():
                    if loc.count() == 0:
                        continue
                    s.pace()
                    got = []
                    s.pg.context.on("page", got.append)  # a download can open as a popup; expect_download on the context-level event covers it
                    try:
                        loc.scroll_into_view_if_needed(timeout=5000)
                        with s.pg.context.expect_event("download", timeout=40000) as d:
                            loc.click()
                        d.value.save_as(str(dst))
                        if dst.exists() and zipfile.is_zipfile(dst):
                            return dst
                    except Exception as e:
                        s.say(f"download attempt {attempt + 1} failed: {type(e).__name__}: {str(e)[:120]}")
                    finally:
                        s.pg.context.remove_listener("page", got.append)
            raise RuntimeError(f"could not download {name}")

        def finish_wait(s):
            """exchange() returns after one 25 min wait; a long drafting turn can take hours, keep waiting while busy."""
            t0 = time.time()
            while s.busy() and time.time() - t0 < 4 * 3600:
                s.check_block()
                s.wait_done(1500)

        def send_and_collect(s, key, text, files=None):
            r = s.exchange(text, key, files)
            s.finish_wait()
            s.check_block()
            return r

        def go(s):
            st = s.st
            if "gold_progress" not in st:
                zdst = GOLD / "zips" / START_ZIP.name
                zdst.parent.mkdir(parents=True, exist_ok=True)
                if not zdst.exists():
                    assert sha256(START_ZIP) == START_SHA, "owner zip changed"
                    shutil.copy2(START_ZIP, zdst)
                st.update(gold_progress=dict(START_PROGRESS), gold_zip=str(zdst), gold_root=str(PINNED), gold_zip_sha=START_SHA,
                          batches_done=0, chat_batches=0)
                s.save()
            while True:
                batch = tuple(st["cur_batch"]) if st.get("cur_batch") else next_batch(st["gold_progress"])
                if batch is None:
                    st["end"] = now(); s.save(); s.say("ALL DONE (RI, LotM, ORV all at 100)"); return
                if s.a.max_batches is not None and st["batches_done"] >= s.a.max_batches:
                    s.say(f"--max-batches {s.a.max_batches} reached"); return
                st["cur_batch"] = list(batch); s.save()
                s.run_batch(batch)
                st["cur_batch"] = None; s.save()
                time.sleep(random.uniform(0, 20))

        def zip_name(s):
            return Path(s.st["gold_zip"]).name.split("__")[-1]

        def run_batch(s, batch):
            st, nid = s.st, batch[0]
            idx = st["batches_done"] + 1
            tag = f"b{idx:03d}_{NOVELS[nid]['code']}_{batch[1]}-{batch[2]}"
            s.say(f"batch {tag}")
            need_chat = not st["chat_urls"] or st["chat_batches"] >= s.a.batches_per_chat
            key = f"g{idx:03d}"
            c = st["ch"].get(key, {})
            if not c.get("awaiting") and key not in st["ch"]:
                if need_chat:
                    s.goto("https://chatgpt.com/")
                    link = ensure_uploads() / s.zip_name()  # upload under the clean name the prompt quotes
                    link.unlink(missing_ok=True); link.symlink_to(Path(st["gold_zip"]).resolve())
                    files = [link] + [UPLOADS / v["epub"] for v in NOVELS.values()]
                    st["chat_batches"] = 0; st["subreqs"] = 0
                else:
                    s.ensure_chat_page(); files = None
                s.send_and_collect(key, batch_text("PROMPT", batch, st["gold_progress"], s.zip_name()), files)
                if need_chat:
                    st["chat_urls"].append(s.pg.url)
            else:  # resume: a send is pending or finished; never resend
                s.ensure_chat_page()
                if c.get("awaiting"):
                    s.send_and_collect(key, "(resume)", None)
            st["cur_url"] = s.pg.url; s.save()
            s.finish_batch(key, batch, tag)
            # A clean prefix is what the prompt allows; ask in the same chat for the rest (each turn may cover only one or two chapters) instead
            # of leaving the range to a later round, because the chat already holds the chapters' context.
            for more in range(1, 6):
                if st["gold_progress"][nid] >= batch[2]:
                    break
                sub = (nid, st["gold_progress"][nid] + 1, batch[2])
                s.md("RETRIES.md", f"{tag}: ZIP covers only up to {st['gold_progress'][nid]}; asked to continue with {sub[1]}-{sub[2]} (request {more})")
                st["retries"] += 1
                if decide("more", st.get("subreqs", 0)) == "fresh":
                    s.md("RETRIES.md", f"{tag}: {st.get('subreqs', 0)} sub-requests in this chat; starting a fresh chat for {sub[1]}-{sub[2]}")
                    s.fresh_chat_send(f"{key}more{more}F", sub, f"{tag}_more{more}F")
                    s.finish_batch(f"{key}more{more}F", sub, f"{tag}_more{more}F", fresh_tried=True)
                else:
                    st["subreqs"] = st.get("subreqs", 0) + 1; s.save()
                    s.send_and_collect(f"{key}more{more}", batch_text("MORE", sub, st["gold_progress"], s.zip_name()), None)
                    s.finish_batch(f"{key}more{more}", sub, f"{tag}_more{more}")
            st["batches_done"] += 1; st["chat_batches"] += 1; st["cur_batch"] = None; s.save()  # one save: a crash cannot repeat an imported batch

        def fresh_chat_send(s, key, batch, tag):
            """Start one new chat (latest verified ZIP + EPUBs re-uploaded, as need_chat does) and ask `batch` again from gold_progress.
            Safety: a key already in the transcript state is awaited, never resent."""
            st = s.st
            c = st["ch"].get(key, {})
            if key in st["ch"] and not c.get("awaiting"):
                s.ensure_chat_page(); return
            if c.get("awaiting"):
                s.ensure_chat_page(); s.send_and_collect(key, "(resume)", None); return
            s.goto("https://chatgpt.com/")
            link = ensure_uploads() / s.zip_name()
            link.unlink(missing_ok=True); link.symlink_to(Path(st["gold_zip"]).resolve())
            files = [link] + [UPLOADS / v["epub"] for v in NOVELS.values()]
            st["chat_batches"] = 0; st["subreqs"] = 0; s.save()
            s.send_and_collect(key, batch_text("PROMPT", batch, st["gold_progress"], s.zip_name()), files)
            st["chat_urls"].append(s.pg.url); st["cur_url"] = s.pg.url; s.save()

        def finish_batch(s, key, batch, tag, fresh_tried=False):
            """Download the returned ZIP, check and import it; one reminder if no ZIP, one fix request if checks fail.
            No ZIP after the reminder or the fix: one automatic fresh chat (decide), then HALT only if that also fails."""
            st = s.st
            zp = s.fetch_zip(tag)
            if zp is None:
                s.md("RETRIES.md", f"{tag}: no ZIP link in the reply; asked once to finish and return the ZIP")
                st["retries"] += 1
                s.send_and_collect(key + "cont", batch_text("CONTINUE", batch, st["gold_progress"], s.zip_name()), None)
                zp = s.fetch_zip(tag + "_cont")
            if zp is None and s._no_zip_retry(key, batch, tag, fresh_tried, "reminder"):
                return
            result = s.process(zp, batch, tag) if zp else dict(ok=False, errors=["no ZIP returned after one reminder"])
            if not result["ok"] and zp:
                s.md("FAILURES.md", f"{tag}: {json.dumps(result['errors'])[:1500]}; zip kept at {zp}")
                s.md("RETRIES.md", f"{tag}: asked once to fix the failed checks")
                st["retries"] += 1; s.save()
                errs = "\n".join(f"- {e}" for e in result["errors"])[:3000]
                s.send_and_collect(key + "fix", batch_text("FIX", batch, st["gold_progress"], s.zip_name(), ERRORS=errs), None)
                zp = s.fetch_zip(tag + "_fix")
                if zp is None and s._no_zip_retry(key, batch, tag, fresh_tried, "fix"):
                    return
                result = s.process(zp, batch, tag + "_fix") if zp else dict(ok=False, errors=["no ZIP returned for the fix"])
            if not result["ok"]:
                s.md("FAILURES.md", f"{tag}: still failing after one fix request: {json.dumps(result['errors'])[:1500]}")
                (s.out / "HALTED.md").write_text(f"{now()} batch {tag} failed twice; loop stopped so a broken ZIP is not built on. See FAILURES.md and zips/.\n")
                s.say("HALTED"); sys.exit(4)

        def _no_zip_retry(s, key, batch, tag, fresh_tried, where):
            """True when a fresh chat took over and finished the batch; False means fall through to the HALT path."""
            if decide("no_zip", fresh_tried=fresh_tried) != "fresh":
                return False
            fb = (batch[0], s.st["gold_progress"][batch[0]] + 1, batch[2])  # re-ask only what is still missing
            s.md("RETRIES.md", f"{tag}: no ZIP after the {where}; starting ONE fresh chat and re-asking {fb[1]}-{fb[2]}")
            s.st["retries"] += 1
            s.fresh_chat_send(key + "F", fb, tag + "_F")
            s.finish_batch(key + "F", fb, tag + "_F", fresh_tried=True)
            return True

        def process(s, zp, batch, tag):
            """Check, then import. On success this ZIP becomes the base for the next batch."""
            st = s.st
            res = check_zip(zp, st["gold_root"], batch, st["gold_progress"])
            if not res["ok"]:
                return res
            sha, reports = sha256(zp), {}
            for n, (a, b) in res["deltas"].items():
                reports[n] = import_new(res["xdir"], n, a, b, sha, f"frontier_gpt_{tag}")
                if reports[n].get("failed"):
                    res["ok"] = False; res["errors"] = [f"studio import {n}: {json.dumps(reports[n])[:600]}"]
                    return res
            old = st["gold_root"]
            st.update(gold_progress=res["progress"], gold_zip=str(zp), gold_root=res["xdir"], gold_zip_sha=sha)
            if old != res["xdir"] and Path(old).is_relative_to(GOLD / "extracted"):
                shutil.rmtree(old, ignore_errors=True)  # only the superseded extraction; the zips stay
            with open(GOLD / "batches.jsonl", "a") as f:
                f.write(json.dumps(dict(ts=now(), tag=tag, batch=batch, zip=str(zp), sha256=sha, progress=res["progress"],
                                        new_rows=res["new_rows"], imports={n: {k: r.get(k) for k in ("imported", "by_layer", "already_present", "evidence_ok_true")} for n, r in reports.items()},
                                        zip_scripts_differ_from_pinned=res["zip_scripts_differ_from_pinned"])) + "\n")
            s.save()
            s.say(f"batch {tag} imported: {sum(r.get('imported', 0) for r in reports.values())} new candidates, progress {res['progress']}")
            return res

    return GoldRun


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--batches-per-chat", type=int, default=4)
    ap.add_argument("--max-batches", type=int, default=None, help="stop after this many batches (the first live test uses 1)")
    ap.add_argument("--plan", action="store_true", help="print the batch order from the current state and exit")
    ap.add_argument("--check-zip", help="run the local checks (no import) on a ZIP against the owner's unpacked checkpoint")
    a = ap.parse_args()
    a.out, a.chat_url, a.novel = str(GOLD), None, "GOLD"
    if a.plan:
        sf = GOLD / "state.json"
        prog, seq = dict((json.loads(sf.read_text()) if sf.exists() else {}).get("gold_progress", START_PROGRESS)), []
        while (b := next_batch(prog)) and len(seq) < 80:
            seq.append(f"{NOVELS[b[0]]['code']} {b[1]}-{b[2]}"); prog[b[0]] = b[2]
        print(len(seq), "batches:", ", ".join(seq)); return
    if a.check_zip:
        r = check_zip(Path(a.check_zip), PINNED, None, None, GOLD / "extracted_check")
        print(json.dumps({k: r.get(k) for k in ("ok", "errors", "progress", "zip_scripts_differ_from_pinned")}, indent=1)); return
    from playwright.sync_api import sync_playwright
    GoldRun = make_runner_class()
    GOLD.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        # A closed tab or dropped CDP link must not lose state: reopen and resume from state.json
        # (a pending send is awaited, never resent). BLOCKED (3) and HALTED (4) exits are not retried.
        for attempt in range(5):
            try:
                GoldRun(a, pw).go(); break
            except SystemExit:
                raise
            except Exception as e:
                print(now(), "GOLD", f"driver error {type(e).__name__}: {str(e)[:200]}; reopening tab ({attempt + 1}/5)", flush=True)
                time.sleep(60)


if __name__ == "__main__":
    main()
