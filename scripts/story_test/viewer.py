"""Two composed versions side by side, unlabelled: which one makes you want to read on?"""

from __future__ import annotations

import argparse
import collections
import datetime
import json
import random
import re
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import passages

PAIRS = (("text", "best"), ("text", "director"), ("director", "best"))  # asked in this order within a scene
IMAGES: dict[str, str] = {}  # opaque id -> file name, so that nothing sent to the browser names a version


def trials_for(name: str) -> list[dict]:
    """The same scene order and sides every time one person comes back."""
    rng = random.Random(name)
    scenes = list(passages.SCENES)
    rng.shuffle(scenes)
    out = []
    for scene in scenes:
        for pair in PAIRS:
            sides = list(pair)
            rng.shuffle(sides)
            if all((passages.HERE / "composed" / f"{scene}.{v}.png").is_file() for v in pair):
                out.append({"scene": scene, "pair": "/".join(pair), "sides": sides})
    return out


def picks_of(name: str) -> dict[tuple[str, str], dict]:
    """The latest pick of each pair; going back and choosing again replaces the earlier one."""
    path = passages.HERE / "picks" / f"{name}.jsonl"
    lines = path.read_text().splitlines() if path.is_file() else []
    return {(p["scene"], p["pair"]): p for p in map(json.loads, lines)}


def clean(name: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "", name.strip().lower())[:30]


def start(name: str) -> list[dict]:
    picks, out = picks_of(name), []
    for trial in trials_for(name):
        ids = []
        for version in trial["sides"]:
            key = secrets.token_hex(8)
            IMAGES[key] = f"{trial['scene']}.{version}.png"
            ids.append(f"/img/{key}.png")
        row = {"left": ids[0], "right": ids[1], "side": None, "why": ""}
        if pick := picks.get((trial["scene"], trial["pair"])):
            row.update(side=trial["sides"].index(pick["chosen"]), why=pick["why"])
        out.append(row)
    return out


def save(name: str, index: int, side: int, why: str, seconds: float) -> None:
    trial = trials_for(name)[index]
    row = {"time": datetime.datetime.now().isoformat(timespec="seconds"), "scene": trial["scene"],
           "pair": trial["pair"], "sides": trial["sides"], "chosen": trial["sides"][side], "why": why[:500],
           "seconds": round(seconds, 1)}
    path = passages.HERE / "picks" / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as out:
        out.write(json.dumps(row, ensure_ascii=False) + "\n")


def tally() -> str:
    wins: dict[tuple[str, str], collections.Counter] = collections.defaultdict(collections.Counter)
    for path in sorted((passages.HERE / "picks").glob("*.jsonl")):
        for (scene, pair), pick in picks_of(path.stem).items():
            wins[pair, scene][pick["chosen"]] += 1
    lines = []
    for pair in ("/".join(p) for p in PAIRS):
        a, b = pair.split("/")
        lines.append(pair)
        lines += [f"  {scene:6} {a} {wins[pair, scene][a]}  {b} {wins[pair, scene][b]}"
                  for scene in passages.SCENES if (pair, scene) in wins]
    return "\n".join(lines)


STYLE = """
:root{--ground:#18191b;--sheet:#222326;--line:#3a3b3f;--ink:#e8e5de;--quiet:#9a978f;--lamp:#d9a441}
*{box-sizing:border-box;margin:0}
html,body{height:100%}
body{background:var(--ground);color:var(--ink);font:15px/1.5 system-ui,sans-serif}
h1{font:400 clamp(20px,2.2vw,28px)/1.3 "Iowan Old Style","Palatino Linotype",Georgia,serif}
button,input{font:inherit;color:inherit;background:var(--sheet);border:1px solid var(--line);border-radius:6px;padding:9px 16px}
button{cursor:pointer}
button:hover:not(:disabled){border-color:var(--quiet)}
button:disabled{opacity:.4;cursor:default}
button[aria-pressed=true]{border-color:var(--lamp);box-shadow:inset 0 0 0 1px var(--lamp)}
:focus-visible{outline:2px solid var(--lamp);outline-offset:2px}
.centre{height:100%;display:flex;flex-direction:column;justify-content:center;align-items:flex-start;gap:18px;
  max-width:34rem;margin:0 auto;padding:24px}
#trial{height:100%;display:grid;grid-template-rows:auto minmax(0,1fr) auto;gap:12px;padding:14px 20px}
header{display:flex;justify-content:space-between;align-items:baseline;gap:16px}
.quiet{color:var(--quiet)}
.columns{display:grid;grid-template-columns:1fr 1fr;grid-template-rows:minmax(0,1fr);gap:24px}
.column{display:grid;grid-template-columns:3px minmax(0,1fr);gap:8px;min-height:0}
.rail{background:var(--line);border-radius:2px;overflow:hidden}
.rail i{display:block;width:100%;height:0;background:var(--quiet)}
.column.read .rail i{background:var(--lamp)}
.scroll{overflow-y:auto;min-height:0;scrollbar-width:thin;scrollbar-color:var(--line) transparent}
.scroll img{display:block;width:100%;max-width:800px;margin:0 auto}
footer{display:flex;gap:10px;align-items:center;justify-content:center;flex-wrap:wrap}
footer input{width:min(30rem,40vw)}
footer .choose{min-width:9rem}
[hidden]{display:none!important}
"""

SCRIPT = """
const $ = id => document.getElementById(id);
let trials = [], at = 0, name = "", shown = 0, read = [false, false], busy = false;
const post = (url, body) => fetch(url, {method: "POST", body: JSON.stringify(body)}).then(r => {
  if (!r.ok) throw new Error(r.status);
  return r.json();
});

function progress(side) {
  const box = $("s" + side), img = box.firstElementChild;
  if (!img.complete || !img.naturalHeight) return;
  const part = Math.min(1, (box.scrollTop + box.clientHeight) / box.scrollHeight);
  if (box.scrollTop + box.clientHeight >= box.scrollHeight - 4) read[side] = true;
  box.parentElement.classList.toggle("read", read[side]);
  box.previousElementSibling.firstElementChild.style.height = (read[side] ? 100 : part * 100) + "%";
  const open = read[0] && read[1];
  $("c0").disabled = $("c1").disabled = !open;
  $("hint").textContent = open ? "" : "Scroll both to the end to choose.";
}

function show() {
  const t = trials[at];
  read = t.side === null ? [false, false] : [true, true];
  $("count").textContent = (at + 1) + " of " + trials.length;
  $("why").value = t.why;
  $("back").disabled = at === 0;
  [t.left, t.right].forEach((src, side) => {
    const box = $("s" + side);
    box.innerHTML = "";
    const img = new Image();
    img.alt = (side ? "Right" : "Left") + " version";
    img.onload = () => progress(side);
    img.src = src;
    box.append(img);
    box.scrollTop = 0;
    box.parentElement.classList.remove("read");
    box.previousElementSibling.firstElementChild.style.height = "0";
    $("c" + side).setAttribute("aria-pressed", t.side === side);
  });
  $("c0").disabled = $("c1").disabled = t.side === null;
  $("hint").textContent = t.side === null ? "Scroll both to the end to choose." : "";
  shown = Date.now();
}

async function choose(side) {
  if (busy || $("c" + side).disabled) return;
  busy = true;
  const t = trials[at], why = $("why").value;
  try {
    await post("/pick", {name, trial: at, side, why, seconds: (Date.now() - shown) / 1000});
    t.side = side;
    t.why = why;
    if (at + 1 === trials.length) location.href = "/thanks";
    else { at += 1; show(); }
  } catch (e) {
    $("hint").textContent = "That pick was not saved. Check the server is running, then choose again.";
  }
  busy = false;
}

$("start").onsubmit = async e => {
  e.preventDefault();
  const got = await post("/start", {name: $("name").value});
  if (!got.trials.length) { $("empty").textContent = got.message; return; }
  name = got.name;
  trials = got.trials;
  at = trials.findIndex(t => t.side === null);
  if (at < 0) at = trials.length - 1;
  $("hello").hidden = true;
  $("trial").hidden = false;
  show();
};
$("s0").onscroll = () => progress(0);
$("s1").onscroll = () => progress(1);
onresize = () => { if (!$("trial").hidden) { progress(0); progress(1); } };
$("c0").onclick = () => choose(0);
$("c1").onclick = () => choose(1);
$("back").onclick = () => { if (at) { at -= 1; show(); } };
onkeydown = e => {
  if (e.target.tagName === "INPUT" || $("trial").hidden || e.repeat) return;
  if (e.key === "1") choose(0);
  if (e.key === "2") choose(1);
};
"""


def page(body: str, script: str = "") -> str:
    return (f'<!doctype html><html lang="en"><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>Reading test</title>'
            f"<style>{STYLE}</style><body>{body}" + (f"<script>{script}</script>" if script else ""))


PAGE = page("""
<main id="hello" class="centre">
  <h1>Which one makes you want to read on?</h1>
  <p>You will see the same piece of a story told two ways, side by side. Read both to the end, then pick one.
     The pictures are rough sketches: judge the storytelling, not the drawing.</p>
  <form id="start">
    <label for="name">Your first name</label><br>
    <input id="name" required autofocus autocomplete="off"> <button>Start reading</button>
  </form>
  <p id="empty" class="quiet" role="status"></p>
</main>
<main id="trial" hidden>
  <header><h1>Which one makes you want to read on?</h1><span id="count" class="quiet"></span></header>
  <div class="columns">
    <div class="column"><div class="rail"><i></i></div><div class="scroll" id="s0" tabindex="0" aria-label="Left version"></div></div>
    <div class="column"><div class="rail"><i></i></div><div class="scroll" id="s1" tabindex="0" aria-label="Right version"></div></div>
  </div>
  <footer>
    <button id="back">Back</button>
    <button id="c0" class="choose" disabled>Left (1)</button>
    <input id="why" placeholder="Why? (optional)" aria-label="Why (optional)" autocomplete="off">
    <button id="c1" class="choose" disabled>Right (2)</button>
    <span id="hint" class="quiet" role="status" style="width:100%;text-align:center;min-height:1.5em"></span>
  </footer>
</main>""", SCRIPT)

THANKS = page('<main class="centre"><h1>That was the last one.</h1>'
              "<p>Your choices are saved. Thank you for reading.</p></main>")


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: bytes, kind: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/thanks"):
            self._send((PAGE if self.path == "/" else THANKS).encode(), "text/html; charset=utf-8")
        elif name := IMAGES.get(self.path.removeprefix("/img/").removesuffix(".png")):
            self._send((passages.HERE / "composed" / name).read_bytes(), "image/png")
        else:
            self._send(b"not found", "text/plain", 404)

    def do_POST(self):
        try:
            sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            name = clean(sent["name"])
            if not name:
                made = {"name": "", "trials": [], "message": "Type a name using letters or digits."}
            elif self.path == "/start":
                trials = start(name)
                made = {"name": name, "trials": trials, "message": "" if trials else "Nothing is ready to compare yet."}
            elif self.path == "/pick" and sent["side"] in (0, 1) and sent["trial"] >= 0:
                save(name, sent["trial"], sent["side"], str(sent["why"]), float(sent["seconds"]))
                made = {"saved": True}
            else:
                raise ValueError(self.path)
        except (ValueError, KeyError, TypeError, IndexError):
            self._send(b"bad request", "text/plain", 400)
            return
        self._send(json.dumps(made).encode(), "application/json")

    def log_message(self, *args):  # request lines are noise on the owner's terminal
        pass


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tally", action="store_true", help="print wins per pair and scene, then stop")
    args = parser.parse_args(argv)
    if args.tally:
        print(tally())
        return
    print("open http://127.0.0.1:8777", flush=True)
    ThreadingHTTPServer(("127.0.0.1", 8777), Handler).serve_forever()


if __name__ == "__main__":
    main()
