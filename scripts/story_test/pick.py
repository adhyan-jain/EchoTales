"""Choose drawn tries locally, with the plan and drawing method hidden."""

from __future__ import annotations

import argparse
import json
import random
import secrets
import shlex
import sys
from dataclasses import dataclass
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qs

import passages
import sketch
import viewer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "draw_test"))

import common
import draw
from checkout_paths import main_checkout

PYTHON = str(main_checkout() / ".venv" / "bin" / "python")


@dataclass
class Trial:
    group: str
    number: str
    lines: tuple[str, ...]
    images: dict[int, Path]

    def drawn(self) -> dict[int, Path]:
        return {k: path for k, path in self.images.items() if path.is_file()}


def trials_for(mode: str) -> list[Trial]:
    rows = []
    if mode == "sketches":
        for path in sketch.plan_files([]):
            plan = json.loads(path.read_text())
            name = path.stem
            for p in plan["pictures"]:
                if not p.get("card"):
                    images = {k: passages.HERE / "images" / name / f"p{p['n']}_t{k}.png" for k in common.TRIES}
                    rows.append(Trial(name, str(p["n"]), (p["draw"],), images))
    else:
        for scene, _, shot in draw.shots_for(None, None):
            n = shot["n"]
            for way in draw.WAYS:
                images = {k: draw.path_of(way, scene, n, k) for k in common.TRIES}
                rows.append(Trial(way, f"{scene}_{n}", ("Must — " + " · ".join(shot["must"]),
                                                      "Feel — " + shot["feel"]), images))
    random.Random(42).shuffle(rows)
    return rows


def read(path: Path) -> dict:
    return json.loads(path.read_text()) if path.is_file() else {}


def record(path: Path, trial: Trial, choice: int | list[int]) -> None:
    picks = read(path)
    picks.setdefault(trial.group, {})[trial.number] = choice
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
        try:
            json.dump(picks, temp, indent=2)
            temp.write("\n")
            temp.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


class Picker:
    def __init__(self, mode: str):
        self.mode = mode
        self.rows = trials_for(mode)
        self.picks = passages.HERE / "picks.json" if mode == "sketches" else common.HERE / "final_picks.json"
        self.redraws = passages.HERE / "redraws.json"

    def pending(self):
        picks = read(self.picks)
        redraws = read(self.redraws) if self.mode == "sketches" else {}
        for row in self.rows:
            if row.number in picks.get(row.group, {}):
                continue
            drawn = row.drawn()
            if self.mode == "finals":
                if len(drawn) == len(row.images):
                    yield row, drawn
            elif drawn.keys() - redraws.get(row.group, {}).get(row.number, []):
                yield row, drawn

    def save(self, row: Trial, drawn: dict[int, Path], choice: int) -> None:
        if self.mode == "sketches" and choice == 0:
            # Only a newly drawn try should reopen this decision.
            record(self.redraws, row, list(drawn))
        else:
            record(self.picks, row, choice)


def redraw_commands(picker: Picker):
    picks, marks = read(picker.picks), read(picker.redraws)
    for row in picker.rows:
        rejected = marks.get(row.group, {}).get(row.number)
        if rejected is None or row.number in picks.get(row.group, {}):
            continue
        drawn = row.drawn()
        if drawn.keys() - rejected:
            continue
        if free := min(row.images.keys() - drawn.keys() - set(rejected), default=0):
            yield shlex.join([PYTHON, "scripts/story_test/sketch.py", "--only",
                              f"{row.group}:{row.number}", "--try", str(free)])


def tally(picker: Picker) -> str:
    picks = read(picker.picks)
    counts = dict.fromkeys(draw.WAYS, 0)
    for row in picker.rows:
        if picks.get(row.group, {}).get(row.number) in common.TRIES:
            counts[row.group] += 1
    return "\n".join([*(f"{way}: {count}/24" for way, count in counts.items()),
                      "pass" if max(counts.values()) >= 22 else "fail"])


SCRIPT = """
addEventListener("keydown", e => {
  if (e.repeat || e.altKey || e.ctrlKey || e.metaKey) return;
  const key = e.key.toLowerCase();
  const choice = document.getElementById("key-" + key);
  if (choice) { e.preventDefault(); choice.click(); }
});
"""


def page_for(row: Trial, images: dict[int, str], token: str, mode: str, remaining: int) -> str:
    lines = "".join(f"<p>{escape(line)}</p>" for line in row.lines)
    title = "Choose the first acceptable try" if mode == "sketches" else "Choose a usable try"
    action = "Choose" if mode == "sketches" else "Usable"
    none = "None, redraw" if mode == "sketches" else "None usable"
    columns = "".join(
        f'<div class="scroll"><img src="/img/{key}.png" alt="Try {k}">'
        f'<button id="key-{k}" name="choice" value="{k}">{action} {k}</button></div>'
        for k, key in images.items()
    )
    return viewer.page(f"""
<form id="trial" method="post" action="/pick/{token}">
  <div><header><h1>{title}</h1><span class="quiet">{remaining} left</span></header>{lines}</div>
  <div class="columns" style="grid-template-columns:repeat({len(images)},minmax(0,1fr))">{columns}</div>
  <footer><button id="key-n" name="choice" value="0">{none} (N)</button></footer>
</form>
<style>
.columns .scroll {{display:flex;flex-direction:column;align-items:center;gap:10px}}
.columns img {{min-height:0;flex:1;object-fit:contain}}
</style>""", SCRIPT)


def handler(picker: Picker):
    # A single request loop serializes saves and lets stale tabs reload the current picture.
    current = None
    shown = None

    class Handler(BaseHTTPRequestHandler):
        def send(self, body: bytes, kind: str, status: int = 200):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            nonlocal current, shown
            if self.path == "/":
                pending = list(picker.pending())
                if pending:
                    row, drawn = pending[0]
                    if current != (row, drawn):
                        current = row, drawn
                        shown = secrets.token_hex(16), {k: secrets.token_hex(16) for k in drawn}
                    token, images = shown
                    page = page_for(row, images, token, picker.mode, len(pending))
                else:
                    current = shown = None
                    page = viewer.page('<main class="centre"><h1>No tries awaiting a choice.</h1></main>')
                self.send(page.encode(), "text/html; charset=utf-8")
                return
            if shown:
                for k, key in shown[1].items():
                    if self.path == f"/img/{key}.png" and current[1][k].is_file():
                        self.send(current[1][k].read_bytes(), "image/png")
                        return
            self.send_error(404)

        def do_POST(self):
            nonlocal current, shown
            if shown and self.path == f"/pick/{shown[0]}":
                try:
                    size = int(self.headers["Content-Length"])
                    if not 0 < size <= 64:
                        raise ValueError
                    choice = int(parse_qs(self.rfile.read(size).decode())["choice"][0])
                    row, drawn = current
                    if choice != 0 and choice not in drawn:
                        raise ValueError
                    if next(picker.pending(), None) == current:
                        picker.save(row, drawn, choice)
                        current = shown = None
                except (ValueError, KeyError, TypeError):
                    self.send_error(400, "Invalid choice")
                    return
                except OSError as exc:
                    self.log_error("Could not save choice: %s", exc)
                    self.send_error(500, "Could not save choice")
                    return
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()

        def log_request(self, *args):
            pass

    return Handler


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("sketches").add_argument("--redraws", action="store_true", help="print pending redraw commands")
    modes.add_parser("finals").add_argument("--tally", action="store_true", help="count usable shots per way")
    args = parser.parse_args(argv)
    picker = Picker(args.mode)
    if args.mode == "sketches" and args.redraws:
        for command in redraw_commands(picker):
            print(command)
    elif args.mode == "finals" and args.tally:
        print(tally(picker))
    else:
        with HTTPServer(("127.0.0.1", 8778), handler(picker)) as server:
            print("open http://127.0.0.1:8778", flush=True)
            server.serve_forever()


if __name__ == "__main__":
    main()
