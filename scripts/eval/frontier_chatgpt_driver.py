#!/usr/bin/env python
"""Resumable driver for the frontier-baseline run: one novel, one dedicated tab.

Why this exists: the owner's ChatGPT Plus account is the frontier baseline for
the EchoTales manhwa adaptation. A single chapter takes ~20 page turns, so the
run is automated and every step is written to disk (state.json) so a crash or a
usage-limit sleep resumes without resending anything.

Rules baked in (owner, 2026-12-11): normal UI only, 0-20 s random pacing before
every action, one chat per 5 chapters, stop (BLOCKED.md) on any captcha or
verification, wait out usage limits, never resend silently (RETRIES.md).
Novel-derived output stays gitignored under data/eval/frontier_chatgpt/<CODE>/.
"""
import argparse, base64, datetime, json, random, re, sys, time
from pathlib import Path
try:
    from playwright.sync_api import sync_playwright
except ImportError:  # Allow importing pure helpers in test envs without Playwright
    sync_playwright = None  # type: ignore[assignment]

CDP = "http://127.0.0.1:9222"
ASSIST = '[data-content-search-unit-key$=":assistant"]'
SEND = "form button[aria-label='Send'], [data-testid='send-button']"
STOP = "[data-testid='stop-button'], button[aria-label*='Stop']"
BLOCK = re.compile(r"(unusual activity|verify (that )?you are (a )?human|are you a human|captcha|suspicious activity|confirm you.re human)", re.I)
LIMIT = re.compile(r"(reached (the|our|your) .{0,50}limit|usage limit|too many requests|come back (later|in|after)|limit (resets|will reset)|hit the .{0,25}limit|can.t (create|generate) (any )?more images|image generation limit|try again (in|after|later)|not enough usage|usage available|available after \d)", re.I)
M1 = ("I'm benchmarking manhwa adaptation. Use the attached EPUB of {title}. We will adapt chapters {rng} into a full-colour vertical webtoon (manhwa), one chapter at a time, faithful to the text. For each chapter I will ask for these deliverables in order:\n"
      "A) Knowledge: one JSON block with characters present (name, aliases, gender, age, appearance, clothing, state at chapter end, what they know), relationships, locations and key events in order, each with a short evidence quote.\n"
      "B) Storyboard: one JSON block with scenes and numbered panels (shot type, characters in frame, action and pose, expression, setting, time of day, dialogue lines with speaker, narration boxes, SFX).\n"
      "C) Character design sheets for the main characters (images).\n"
      "D) The finished pages as images, with several panels per page, lettered with the dialogue and narration from B, in reading order, consistent with the design sheets. Produce as many pages as the chapter needs.\n"
      "E) If you can, a zip of all page images for the chapter.\n"
      "Reply 'ready' now. Don't start yet.")
MAX_CONT_CHARS = 8000
CONT = ("\nThis is a continuation of an earlier chat. The attached images are the canonical character design sheets; keep every character consistent with them. "
        "Continuity summary of the previous chapter's knowledge JSON:\n{summary}")
CONT_TRUNCATED = ("\nThis is a continuation of an earlier chat. The attached images are the canonical character design sheets; keep every character consistent with them. "
                  "Continuity summary of the previous chapter's knowledge JSON (truncated):\n{summary}")
COMPACT = "Chapter {n}: do A and B as compact JSON (under 6,000 characters total), then start D pages (C only for new main characters). Go."


def _record_loss(stage: str, **kwargs):
    try:
        from echotales.core.loss_audit import record_interstage_loss
    except ImportError:
        return None
    return record_interstage_loss(stage, **kwargs)


def extract_continuity_summary(txt: str, max_chars: int = MAX_CONT_CHARS) -> tuple[str, bool]:
    """Extract Deliverable A (first JSON object) cleanly without blind 1500-char slicing."""
    m = re.search(r"\{", txt or "")
    if not m:
        return "", False
    try:
        obj, _ = json.JSONDecoder().raw_decode(txt, m.start())
    except json.JSONDecodeError:
        raw = txt[m.start():]
        out = raw[:max_chars]
        _record_loss(
            "frontier_chatgpt_driver.cont",
            dropped_fields=["last_A_json_parse"],
            reason=f"Deliverable A JSON incomplete/unparseable; raw slice kept ({len(out)}/{len(raw)} chars)",
            kind="truncation",
            context={"raw_chars": len(raw), "kept_chars": len(out), "max_chars": max_chars},
        )
        return out, True
    if not isinstance(obj, dict):
        raw = txt[m.start():]
        out = raw[:max_chars]
        _record_loss(
            "frontier_chatgpt_driver.cont",
            dropped_fields=["last_A_json_parse"],
            reason=f"Deliverable A JSON root was {type(obj).__name__}, expected dict",
            kind="fallback",
            context={"raw_chars": len(raw), "kept_chars": len(out), "max_chars": max_chars},
        )
        return out, True
    compact = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    if len(compact) <= max_chars:
        return compact, False
    _record_loss(
        "frontier_chatgpt_driver.cont",
        dropped_fields=["last_A_tail"],
        reason=f"Deliverable A JSON exceeded max_chars={max_chars} ({len(compact)} chars)",
        kind="truncation",
        context={"raw_chars": len(compact), "max_chars": max_chars},
    )
    return compact[:max_chars], True


def format_continuation_prompt(last_a: str, *, truncated: bool | None = None) -> str:
    """Format CONT header, marking '(truncated)' only when last_A was actually cut."""
    if not last_a:
        return ""
    if truncated is None:
        try:
            json.loads(last_a)
            truncated = False
        except Exception:
            truncated = True
    tpl = CONT_TRUNCATED if truncated else CONT
    return tpl.format(summary=last_a)


def now(): return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


class Run:
    def __init__(s, a, pw):
        s.a, s.out = a, Path(a.out)
        s.out.mkdir(parents=True, exist_ok=True)
        s.sf = s.out / "state.json"
        s.st = json.loads(s.sf.read_text()) if s.sf.exists() else {}
        for k, v in dict(seen=[], sent=0, chat_no=-1, chat_urls=[], ch={}, last_A="", limits=[], retries=0, start=now()).items():
            s.st.setdefault(k, v)
        if a.chat_url and not s.st["chat_urls"]:
            s.st["chat_urls"], s.st["chat_no"], s.st["setup_done"] = [a.chat_url], 0, True
        s.b = pw.chromium.connect_over_cdp(CDP)
        s.ctx = s.b.contexts[0]
        s.pg = s.find_tab() or s.ctx.new_page()  # one tab per novel for the whole run (owner: dozens of tabs slow the laptop)
        s.save()

    def find_tab(s):
        want = [u for u in (s.st["chat_urls"][-1:] + [s.st.get("cur_url")]) if u]
        hits = [pg for pg in s.ctx.pages if any(pg.url.split("?")[0] == u.split("?")[0] for u in want)]
        for extra in hits[1:]:  # leftovers of earlier drivers on this same chat; never touches other URLs
            try: extra.close()
            except Exception: pass
        return hits[0] if hits else None

    # ---- bookkeeping
    def save(s):
        s.sf.write_text(json.dumps(s.st))
        meta = {k: s.st[k] for k in ("start", "sent", "chat_urls", "limits", "retries")}
        meta.update(novel=s.a.novel, updated=now(), not_before=s.st.get("not_before"), invalid_no_images=[k for k, v in s.st["ch"].items() if v.get("invalid_no_images")], chapters={k: {x: v[x] for x in ("phase", "pages", "images", "zip") if x in v} for k, v in s.st["ch"].items()})
        (s.out / "meta.json").write_text(json.dumps(meta, indent=1))

    def log(s, row):
        with open(s.out / "transcript.jsonl", "a") as f: f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def say(s, m): print(now(), s.a.novel, m, flush=True)

    def pace(s): time.sleep(random.uniform(0, 20))

    def model(s):
        try: return s.pg.locator("button[aria-label='Select ChatGPT model']").first.inner_text(timeout=2000)
        except Exception: return None

    # ---- guards
    def check_block(s):
        txt = s.pg.evaluate("[...document.querySelectorAll('[role=dialog],[role=alert],iframe[src*=captcha],iframe[src*=challenge]')].map(e=>e.innerText||e.src).join(' ')")
        body = s.pg.evaluate("document.title+' '+(document.querySelector('main')?.innerText||'').slice(-1500)")
        if BLOCK.search(txt or "") or BLOCK.search(body) or "challenge" in s.pg.url:
            s.pg.screenshot(path=str(s.out / "BLOCKED.png"))
            (s.out / "BLOCKED.md").write_text(f"{now()} verification or unusual-activity check detected on {s.pg.url}. Driver stopped, nothing bypassed.\nSee BLOCKED.png.\n")
            s.say("BLOCKED"); sys.exit(3)

    def parse_wait(s, txt):
        m = re.search(r"in (\d+)\s*(minute|hour|min|hr)", txt, re.I)
        if m: return int(m.group(1)) * (3600 if m.group(2).lower().startswith("h") else 60) + 120
        m = re.search(r"(\d{1,2}):(\d{2})\s*([AP]M)?", txt, re.I)
        if m:
            h, mi = int(m.group(1)), int(m.group(2))
            if m.group(3):
                h = h % 12 + (12 if m.group(3).upper() == "PM" else 0)
            t = datetime.datetime.now().replace(hour=h % 24, minute=mi, second=0)
            if t < datetime.datetime.now(): t += datetime.timedelta(days=1)
            return int((t - datetime.datetime.now()).total_seconds()) + 120
        return 3600

    # ---- page primitives
    def goto(s, url):
        s.pg.goto(url); time.sleep(5); s.check_block()

    def busy(s): return s.pg.locator(STOP).count() > 0

    def wait_done(s, timeout=1500):
        t0, last, stable = time.time(), None, 0
        while time.time() - t0 < timeout:
            time.sleep(3)
            sig = s.pg.evaluate("[document.body.innerText.length, document.images.length]")
            stable = 0 if (s.busy() or sig != last or time.time() - t0 < 25) else stable + 1
            last = sig
            if stable >= 8: return True
        return False

    def send(s, text, files=None):
        s.pace()
        if files:
            s.pg.locator("input[aria-label='Attach files']").set_input_files([str(f) for f in files])
            time.sleep(8)
        box = s.pg.locator("div.ProseMirror[contenteditable=true]").first
        box.click(); s.pg.keyboard.insert_text(text); time.sleep(random.uniform(1, 3))
        btn = s.pg.locator(SEND).first
        for _ in range(90):  # uploads keep Send disabled until finished
            if s.pg.locator(SEND).count() and btn.is_enabled(): break
            time.sleep(2)
        else:
            s.pg.screenshot(path=str(s.out / "nosend.png")); raise RuntimeError("send button never enabled")
        t = now(); btn.click(); s.st["sent"] += 1; time.sleep(5)
        return t

    def harvest(s, chdir):
        s.pg.evaluate("""()=>{for(const e of document.querySelectorAll('main *')){if(e.scrollHeight>e.clientHeight+200&&/auto|scroll/.test(getComputedStyle(e).overflowY))e.scrollTop=e.scrollHeight}}""")
        time.sleep(3)
        res = s.pg.evaluate("""()=>{const u=[...document.querySelectorAll('[data-content-search-unit-key]')];let k=-1;u.forEach((e,i)=>{if(e.getAttribute('data-content-search-unit-key').endsWith(':user'))k=i});
          const lu=k>=0?u[k]:null;
          const imgs=[...document.querySelectorAll('main img')].filter(i=>i.naturalWidth>=256&&!/avatar|profile/i.test(i.src)&&(!lu||(lu.compareDocumentPosition(i)&Node.DOCUMENT_POSITION_FOLLOWING))).map(i=>i.src);
          const links=[...document.querySelectorAll('main a')].map(a=>a.href+' | '+a.innerText.trim().slice(0,60)).filter(x=>/sandbox:|download|\\.zip/i.test(x));
          return {user:k>=0, txt:u.slice(k+1).map(e=>e.innerText).join('\\n'), imgs, links}}""")
        if not res["user"]:
            res["txt"], res["imgs"] = "[WARN user message not rendered]\n" + res["txt"][:2000], []
        chdir.mkdir(parents=True, exist_ok=True)
        saved = []
        for src in res["imgs"]:
            if src in s.st["seen"]: continue
            d = s.pg.evaluate("""async(u)=>{const r=await fetch(u,{credentials:'include'});const b=new Uint8Array(await r.arrayBuffer());let s='';for(let i=0;i<b.length;i+=32768)s+=String.fromCharCode.apply(null,b.subarray(i,i+32768));return [btoa(s), r.headers.get('content-type')]}""", src)
            ext = {"image/png": "png", "image/webp": "webp", "image/jpeg": "jpg"}.get(d[1].split(";")[0], "bin")
            fp = chdir / f"img_{len(list(chdir.glob('img_*'))) + 1:03d}.{ext}"
            fp.write_bytes(base64.b64decode(d[0])); saved.append(fp.name); s.st["seen"].append(src)
        res["saved"] = saved
        return res

    def exchange(s, text, ch, files=None):
        """Send once, wait, harvest. Resumes (no resend) if a send is already pending; limit => wait and log a retry."""
        c = s.st["ch"].setdefault(str(ch), {"phase": "start", "pages": 0, "images": 0, "noimg": 0})
        chdir = s.out / f"ch{ch}"
        while True:
            if not c.get("awaiting"):
                t = s.send(text, files)
                s.log(dict(role="user", text=text, files=[str(f) for f in (files or [])], ts=t, model=s.model(), url=s.pg.url, ch=ch))
                c["awaiting"] = True; s.st["cur_url"] = s.pg.url; s.save()
            ok = s.wait_done()
            s.check_block()
            r = s.harvest(chdir)
            s.log(dict(role="assistant", text=r["txt"], ts=now(), model=s.model(), url=s.pg.url, ch=ch, images=r["saved"], links=r["links"], wait_completed=ok))
            c["awaiting"] = False; c["images"] += len(r["saved"]); s.save()
            if len(r["txt"]) < 900 and LIMIT.search(r["txt"]) and not r["saved"]:
                wait = s.parse_wait(r["txt"])
                s.st["limits"].append(dict(ts=now(), ch=ch, wait_s=wait, msg=r["txt"][:300])); s.save()
                s.say(f"limit event, sleeping {wait}s")
                time.sleep(wait)
                with open(s.out / "RETRIES.md", "a") as f: f.write(f"- {now()} ch{ch}: resent after limit wait: {text[:80]!r}\n")
                s.st["retries"] += 1; s.save()
                continue
            return r

    # ---- flow
    def new_chat(s, n, files):
        c0 = s.st["ch"].get(f"setup{n}", {})
        if c0.get("awaiting") and s.st.get("cur_url"):  # resume a pending M1 without resending
            s.goto(s.st["cur_url"]); files = None
        else:
            s.goto("https://chatgpt.com/")
        hi = min(n + 4, s.a.last)
        text = M1.format(title=s.a.title, rng=f"{n} to {hi}")
        if s.st["last_A"]: text += format_continuation_prompt(s.st["last_A"], truncated=s.st.get("last_A_truncated"))
        c = s.st["ch"].setdefault(f"setup{n}", {"phase": "start", "pages": 0, "images": 0, "noimg": 0})
        r = s.exchange(text, f"setup{n}", files)
        if s.pg.url not in s.st["chat_urls"]: s.st["chat_urls"].append(s.pg.url)
        s.st["setup_done"] = True; s.save()

    def refs(s):
        spec = s.a.refs.split(",") if s.a.refs else sorted((s.out / "ch1").glob("img_*"))[:5]
        return [p if isinstance(p, Path) else s.out / p for p in spec if (p if isinstance(p, Path) else s.out / p).exists()]

    def chapter(s, n):
        c = s.st["ch"].setdefault(str(n), {"phase": "start", "pages": 0, "images": 0, "noimg": 0})
        if c["phase"] == "done": return
        if c["phase"] == "start":
            r = s.exchange(COMPACT.format(n=n), n)
            summary, truncated = extract_continuity_summary(r["txt"])
            if summary:
                s.st["last_A"] = summary
                s.st["last_A_truncated"] = truncated
            c["phase"] = "pages"; s.after_page(c, r); s.save()
        while c["phase"] == "pages":
            if c["pages"] >= 25 or c["noimg"] >= 4 or c.get("complete"):
                c["phase"] = "E"; c["end_reason"] = "cap" if c["pages"] >= 25 else ("stalled" if c["noimg"] >= 4 else "complete"); s.save(); break
            # A redo chapter (state "redo": images were blocked by the plan's image cap, so its first
            # attempt is invalid_no_images) must name its chapter: the chat's latest A/B is a later chapter's.
            txt = (f"Chapter {n}: image generation is available again. Continue with the next page of "
                   f"Chapter {n}, starting from the first page not yet generated.") if c.get("redo") and c["pages"] == 0 else "Next page."
            r = s.exchange(txt, n)
            s.after_page(c, r); s.save()
        if c["phase"] == "E":
            r = s.exchange(f"Chapter {n}: deliverable E.", n)
            s.grab_zip(n, r)
            c["phase"] = "done"; s.save()

    def after_page(s, c, r):
        c["pages"] += 1
        c["noimg"] = 0 if r["saved"] else c["noimg"] + 1
        low = r["txt"].lower()
        m = re.search(r"pages?\s*(?:\d+\s*[\u2013-]\s*)?(\d+)\s*/\s*(\d+)", low)
        if (m and m.group(1) == m.group(2)) or re.search(r"chapter \d+[^.\n]{0,40}\b(is )?(complete|finished)|all (\d+ )?pages (are )?(complete|done|finished)", low):
            c["complete"] = True

    def grab_zip(s, n, r):
        chdir = s.out / f"ch{n}"
        if not re.search(r"\.zip|sandbox:|download", r["txt"] + " ".join(r["links"]), re.I):
            s.st["ch"][str(n)]["zip"] = "none offered"; return
        loc = s.pg.locator(f"main a:has-text('.zip'), main button:has-text('.zip'), main a[href*='sandbox:']").last
        try:
            s.pace()
            with s.pg.expect_download(timeout=60000) as d: loc.click()
            fp = chdir / (d.value.suggested_filename or f"ch{n}.zip"); d.value.save_as(str(fp))
            s.st["ch"][str(n)]["zip"] = fp.name
        except Exception as e:
            s.st["ch"][str(n)]["zip"] = f"click failed: {type(e).__name__}"

    def go(s):
        # Redo pass first: chapters whose image phase was blocked by the cap re-run inside the chat that holds
        # their knowledge/storyboard (never a fresh chat, never a resend of the compact message).
        for n in sorted(int(k) for k, v in s.st["ch"].items() if k.isdigit() and v.get("redo") and v.get("phase") != "done"):
            urls = s.st["chat_urls"]
            if urls: s.goto(urls[min((n - 1) // 5, len(urls) - 1)])
            s.chapter(n)
            s.say(f"redo chapter {n} done: {s.st['ch'][str(n)]}")
        for n in range(s.a.first, s.a.last + 1):
            if s.st["ch"].get(str(n), {}).get("phase") == "done": continue
            cn = (n - 1) // 5
            if s.st["chat_no"] != cn:
                s.st["chat_no"] = cn; s.save()
                s.new_chat(n, [s.a.epub] + ([] if cn == 0 else s.refs()))
            elif s.pg.url == "about:blank" or "chatgpt.com/c/" not in s.pg.url:
                s.goto(s.st["chat_urls"][-1] if s.st["chat_urls"] else s.st.get("cur_url") or "https://chatgpt.com/")
            s.chapter(n)
            s.say(f"chapter {n} done: {s.st['ch'][str(n)]}")
        s.st["end"] = now(); s.save(); s.say("ALL DONE")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--novel", required=True); ap.add_argument("--epub", required=True); ap.add_argument("--title", required=True)
    ap.add_argument("--chapters", default="1-20"); ap.add_argument("--out", required=True)
    ap.add_argument("--chat-url", help="existing chat to keep for chapters 1-5 (resume)")
    ap.add_argument("--refs", help="comma list of design-sheet images relative to --out (default: first 5 of ch1)")
    a = ap.parse_args()
    a.first, a.last = map(int, a.chapters.split("-"))
    if sync_playwright is None:
        raise RuntimeError("playwright is required to run frontier_chatgpt_driver")
    nb = (json.loads((Path(a.out) / "state.json").read_text()).get("not_before") if (Path(a.out) / "state.json").exists() else None)
    while nb and datetime.datetime.fromisoformat(nb) > datetime.datetime.now(datetime.datetime.fromisoformat(nb).tzinfo):
        # Image cap reset time ("more will be available after 11:30 PM", browser tz): do not poke the chat before it.
        time.sleep(300)
    with sync_playwright() as pw:
        # A closed tab or dropped CDP link must not lose state: reopen a tab and resume from
        # state.json (a pending send is awaited, never resent). Verification stops (exit 3) are not retried.
        for attempt in range(5):
            try:
                Run(a, pw).go(); break
            except SystemExit: raise
            except Exception as e:
                print(now(), a.novel, f"driver error {type(e).__name__}: {str(e)[:200]}; reopening tab ({attempt + 1}/5)", flush=True)
                time.sleep(60)


if __name__ == "__main__":  # importable so frontier_gold_driver.py can reuse Run's CDP helpers
    main()
