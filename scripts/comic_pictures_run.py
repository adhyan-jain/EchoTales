"""Draw and letter one chapter from its scene read and setup: beats, direction, drawing, captions, pages.

Everything lands in adaptations/chN/<version>/ and a stopped run goes on there: directions.json, prompts.json,
images/, storyboard.json, comic/, webtoon/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from echotales.core.store import Store
from echotales.pipeline import adaptation, paths
from echotales.pipeline.knowledge.world_cards import load_cards
from echotales.pipeline.llm.base import LLMRequest
from echotales.pipeline.llm.client import ModelClient
from echotales.pipeline.llm.ollama import PatientOllama
from echotales.pipeline.pages.adapt_export import export_adaptation
from echotales.pipeline.pages.condense import condense_text
from echotales.pipeline.persistence import atomic_write
from echotales.pipeline.render.cast_roster import load_cast_roster
from echotales.pipeline.render.performer_portraits import portrait_prompt
from echotales.pipeline.render.performer_slots import PerformerSlot
from echotales.pipeline.runtime import render_pool
from echotales.pipeline.storyboard import chapter_setup, comic, style_sheet
from echotales.pipeline.storyboard.captions import write_captions
from echotales.pipeline.storyboard.inputs import load_chapter
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Segment,
    Storyboard,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from comic_chapter import MAX_BASELINE_MIB

_KINDS = {"speech": LetterKind.SPEECH, "thought": LetterKind.THOUGHT}
_WIDE, _TALL = (1280, 704), (960, 1088)
_LONG_SPEECH = 26  # words
# Without it the style's own words drew a row of men behind every portrait, all were refused for having several faces,
# and no picture had a face anchor.
_ALONE = "one single person alone, plain empty backdrop"
# What the image workers and the admission guard say when another program holds the card.
_GPU_SHORT = re.compile(r"GPU memory is free|insufficient headroom|GPU lease is held|GPU memory limit exceeded")


def gpu_used_mib() -> int:
    query = ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"]
    return int(subprocess.check_output(query, text=True).split()[0])


def when_gpu_free(job, every: float = 30):
    """Run `job`, waiting as long as it takes for the card. Another program took GPU memory between two parts of a
    chapter and the run exited (2026-12-24). A worker the guard kills mid-picture sends no reason, so a silent death
    is retried only while the card is still busy."""
    waiting = False
    while True:
        while gpu_used_mib() > MAX_BASELINE_MIB:
            if not waiting:
                print("waiting for the GPU: another program holds its memory", flush=True)
                waiting = True
            time.sleep(every)
        try:
            return job()
        except RuntimeError as exc:
            silent = "exited without a result" in str(exc) and gpu_used_mib() > MAX_BASELINE_MIB
            if not (silent or _GPU_SHORT.search(str(exc))):
                raise
            if not waiting:
                print(f"waiting for the GPU: {exc}", flush=True)
                waiting = True
            time.sleep(every)


def _save(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=1))


def _read(path: Path, default):
    return json.loads(path.read_text()) if path.is_file() else default


def run_folder(root: Path, novel: str, chapter: int, suffix: str) -> Path:
    """The version this suffix already has, so a stopped run goes on; else the next number."""
    base = paths.asset_dir(novel, "adaptations", data_root=root) / f"ch{chapter}"
    have = sorted(base.glob(f"v*_{suffix}"), key=lambda p: int(p.name[1:].split("_")[0]))
    return have[-1] if have else base / f"{paths.next_version(base)}_{suffix}"


def direct_pictures(args, inp, contract: dict, pictures: list[dict], out: Path, model: str) -> list[dict]:
    client = PatientOllama(model, num_ctx=4096, timeout=300)

    def ask(system, prompt, schema, temperature, seed):
        request = LLMRequest(stage="comic_direct", system=system, prompt=prompt, temperature=temperature,
                             max_tokens=500, extra={"options": {"seed": seed}})
        return client.complete(request, schema).value

    path = out / "directions.json"
    # The image model needs the whole card, and ollama keeps a model resident for minutes after its last call.
    try:
        return comic.direct(pictures, inp.blocks, contract, ask, _read(path, {}),
                            lambda done: _save(path, done))
    finally:
        client.unload()


def scene_looks(store, inp, contract: dict, cards: list[dict], cast: dict, novel_dir: Path) -> list[tuple[dict, dict]]:
    ids = {r.name: r.entity_id for r in inp.roster}
    roles = {f"{contract['novel_id']}:anon:reviewed:{r.casefold().replace(' ', '_')}": r
             for r in contract["anonymous_roles"]}
    named = {roles[key]: value.model_dump() for key, value in cast.items() if key in roles}

    def sexed(card, age):
        return chapter_setup._with_sex(store, inp.novel_id, card, age, inp.chapter, inp.block_ids[0])

    path = novel_dir / "cast" / "looks.json"  # the casting choices, the same in every later chapter
    registry = _read(path, {})
    attacks, speakers = comic.powers(cards), contract.get("speakers", {})
    out = [comic.looks(scene, inp.chapter, cards, ids, named, contract["anonymous_roles"], sexed, inp.blocks, registry)
           for scene in contract["scenes"]]
    for scene, (people, groups) in zip(contract["scenes"], out, strict=True):
        for group, entry in groups.items():
            made = named.get(group, {}).get("members") or []
            fighting = attacks if comic.hostile(group, scene, inp.blocks, speakers) else []
            crowd = comic.members(group, inp.blocks, scene["end"], entry["garment"], registry, attacks=fighting)
            for k, member in enumerate(made[: len(crowd)]):  # a portrait the setup step already drew stays that person
                crowd[k].update(id=member["id"], age=member["age"], look=member["look"])
            entry["members"] = [m["name"] for m in crowd]
            people.update({m.pop("name"): m for m in crowd})
    comic.keep_dressed(contract["scenes"], out)
    _save(path, registry)
    return out


def _panel_id(chapter: float, picture: dict) -> str:
    """One block can hold two pictures, the rush and the blow."""
    part = f"-{picture['part']}" if picture.get("part") else ""
    return f"ch{chapter:g}-b{picture['blocks'][0]:04d}{part}"


def _screen_position(name: str, description: str) -> str | None:
    # A direction of movement or a position relative to another actor cannot identify a detector box.
    actor = rf"\b{re.escape(name)}\b(?!['’]s\b)"
    side = r"(?:on|at) (?:the )?(left|right)(?:(?: side)? of the (?:frame|picture))?"
    patterns = (rf"{actor}(?: (?:is|stands?|sits?))?,? {side}(?=[,.;!?]|$)",
                rf"(?:^|(?<=[.!?;])\s+){side},\s+{actor}")
    slots = {match[1].lower() for pattern in patterns for match in re.finditer(pattern, description, re.I)}
    return next(iter(slots)) if len(slots) == 1 else None


def requests_for(pictures: list[dict], inp, contract: dict, looks, facts: list[dict], *, style: str, world: str,
                 faces: dict, count, limit: int, lead: str = "", dress: str = "", buildings: str = "",
                 portrait_style: str | None = None) -> list[dict]:
    wide = comic.big_moments(pictures, inp.blocks)
    requests = []
    for n, picture in enumerate(pictures):
        people, groups = looks[picture["scene"]]
        if lead in people and comic.hurt(lead, contract["scenes"][picture["scene"]], inp.blocks, contract.get("speakers", {})):
            people = {**people, lead: {**people[lead], "clothes": f"{people[lead].get('clothes') or 'torn clothes'}, {comic.BLOODIED}"}}
        made = comic.compose(picture, contract["scenes"][picture["scene"]], inp.blocks, people=people, groups=groups,
                             facts=facts, style=style, world=world, count=count, limit=limit, lead=lead,
                             dress=dress, buildings=buildings)
        # A long speech needs a whole row; drawn nearly square, three of them made one page five screens tall.
        spoken = sum(len(inp.blocks[i].split()) for i in picture["blocks"] if str(i) in contract.get("speakers", {}))
        width, height = _WIDE if n in wide or picture["view"] == "eyes" or spoken > _LONG_SPEECH else _TALL
        first, part = picture["blocks"][0], picture.get("part", 0)
        request = {"panel_id": _panel_id(inp.chapter, picture), "prompt": made["prompt"], "protected": {},
                   "seed": int(inp.chapter) * 10000 + first + part * 5000, "width": width, "height": height, "references": [],
                   "anchor": False}
        anchors = []
        for name in made["named"] if picture["view"] in ("face", "waist", "full", "below") else []:
            person = people[name]
            if face := faces.get(person["id"]):
                shown = comic.feeling(picture["picture"], name, person["look"], alone=len(made["named"]) == 1)
                slot = PerformerSlot("", "cast", "", 0, shown, person["age"], person["look"])
                anchors.append({"index": len(anchors), "self_id": name, "persona_id": person["id"],
                                "asset_id": person["id"], "source_type": adaptation.PERFORMER_PORTRAIT, **face,
                                "position": _screen_position(name, picture["picture"]),
                                "prompt": portrait_prompt(portrait_style if portrait_style is not None else comic.unbuilt(style),
                                                          slot, token_counter=count, limit=limit)})
        if anchors:
            request["face_anchors"] = anchors
        requests.append(request)
    return requests


def draw_faces(pictures, looks, *, novel: str, novel_dir: Path, style: str, count, limit: int) -> dict[str, dict]:
    """One approved portrait per person for the whole novel, shared with the setup step's group casts."""
    members = {}
    for picture in pictures:
        people = looks[picture["scene"]][0]
        for name in [n for n in picture["who"] if n in people][:2]:
            person = people[name]
            members.setdefault(person["id"], {"id": person["id"], "age": person["age"],
                                              "look": f"{person['look']}, {_ALONE}"})
    if not members:
        return {}
    drawn = chapter_setup.draw_casts(
        {"named": {"garment": "", "members": list(members.values())}}, novel_id=novel, style=style,
        folder=novel_dir / "cast", render=render_pool.render, receipt_matches=adaptation._receipt_matches_request,
        token_counter=count, limit=limit)
    return {m["id"]: {"path": m["portrait"], "sha256": m["sha256"]}
            for m in drawn.get("named", {}).get("members", [])}


def board_for(pictures: list[dict], inp, contract: dict, looks) -> Storyboard:
    segments = [Segment(segment_id=f"s{n}", chapter=inp.chapter, block_from=s["start"], block_to=s["end"],
                        layer=Layer(s.get("layer", "present")), place=s["set"])
                for n, s in enumerate(contract["scenes"])]
    ids = {r.name: r.entity_id for r in inp.roster}
    big, panels = comic.big_moments(pictures, inp.blocks), []
    for n, picture in enumerate(pictures):
        people, groups = looks[picture["scene"]]
        cast = [CastMember(entity_id=ids.get(name, name), name=name, persona_id="", look_id="", invented=False,
                           look=people[name]["look"], look_source="")
                for name in picture["who"] if name in people]
        letters, said = [], set()
        for line in inp.lines:
            if line.block not in picture["blocks"] or line.block in said:
                continue
            letter = Letter(kind=_KINDS.get(line.kind, LetterKind.NARRATION), text=line.text,
                            speaker_id=line.speaker_id, source_span_id=line.span_id)
            # A split block's picture carries only its own words, once; a jump in time, its short caption.
            if (words := picture.get("letters", {}).get(line.block)) == "":
                continue
            if words:
                letter = letter.model_copy(update={"text": words, "kind": LetterKind.NARRATION})
                said.add(line.block)
            # A group speaks through the particular member shown in the picture.
            if len(cast) == 1 and letter.kind in {LetterKind.SPEECH, LetterKind.THOUGHT}:
                said_by = contract.get("quote_speakers", {}).get(
                    line.span_id or line.id, contract.get("speakers", {}).get(str(line.block)))
                if cast[0].name in groups.get(said_by, {}).get("members", []):
                    letter.speaker_id = cast[0].entity_id
            letters.append(letter)
        scene = contract["scenes"][picture["scene"]]
        first = picture["blocks"][0]
        purpose = (Purpose.ESTABLISHING if first == scene["start"] else Purpose.HERO if n in big
                   else Purpose.DIALOGUE if any(x.kind == LetterKind.SPEECH for x in letters) else Purpose.BEAT)
        panels.append(Panel(panel_id=_panel_id(inp.chapter, picture), segment_id=f"s{picture['scene']}",
                            layer=Layer(scene.get("layer", "present")), purpose=purpose, cast=cast,
                            visual=picture["picture"], source_blocks=picture["blocks"], letters=letters))
    return Storyboard(novel_id=inp.novel_id, chapter=inp.chapter, segments=segments, panels=panels)


def captioned(board: Storyboard, store, out: Path, model: str) -> Storyboard:
    """Short narration captions from the local model, written once per board; the source words stay in `text`."""
    # "6": dropped articles are asked again. "4": whole sentences, and who somebody was. "3": narrator captions. "2": the first runs asked no model at all (the default backend is the stub) and stored every sentence whole.
    key = hashlib.sha256(("6" + board.model_dump_json()).encode()).hexdigest()
    path, record = out / "storyboard.json", out / "storyboard.key"
    if path.is_file() and record.is_file() and record.read_text() == key:
        return Storyboard.model_validate_json(path.read_text())
    record.unlink(missing_ok=True)  # an older board's key must not vouch for this one
    llm = ModelClient(store=store, provider_override=PatientOllama(model, num_ctx=4096, timeout=300))
    known, panels, receipts = adaptation._known_names(board, store), [], []
    try:
        for start in range(0, len(board.panels), 4):  # eight panels at once outgrew the answer's token limit
            part, rows = write_captions(board.model_copy(update={"panels": board.panels[start:start + 4]}), llm,
                                        known_names=known)
            panels += part.panels
            receipts += rows
    finally:
        llm.unload()
    new = board.model_copy(update={"panels": panels})
    _save(out / "captions.json", receipts)
    kept = sum(r["action"] == "kept_exact" for r in receipts)
    print(f"captions: {len(receipts) - kept} of {len(receipts)} narration lines shortened or omitted", flush=True)
    atomic_write(path, new.model_dump_json(indent=1))
    if not any(r["reason"].startswith("llm_error") for r in receipts):  # a failed call is asked again next run
        record.write_text(key)
    return new


def split_balloons(board: Storyboard) -> Storyboard:
    """Every word of a long line stays, in several balloons; a written caption is already short."""
    panels = []
    for panel in board.panels:
        letters = [letter.model_copy(update={"text": text}) for letter in panel.letters
                   for text in ([letter.text] if letter.display_text or letter.display_omit
                                else condense_text(letter.text, target=18, hard_cap=26))]
        panels.append(panel.model_copy(update={"letters": letters}))
    return board.model_copy(update={"panels": panels})


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--novel", required=True)
    parser.add_argument("--chapter", type=int, required=True)
    parser.add_argument("--style-file", type=Path)
    parser.add_argument("--out-suffix", required=True)
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--only-scene", type=int, help="draw only this scene, into the folder the full run reuses")
    parser.add_argument("--shots-only", action="store_true", help="print who each picture shows, ask no model, stop")
    args = parser.parse_args(argv)
    sheet = style_sheet.load(style_sheet.sheet_path(args.root, args.novel), require_look=args.style_file is None)
    style = args.style_file.read_text().strip() if args.style_file else style_sheet.look_text(sheet)
    world = style_sheet.world_line(sheet)
    portrait_style = comic.unbuilt(style) if args.style_file else f"{style} {world}"
    store = Store(args.db)
    inp = load_chapter(store, args.novel, float(args.chapter))
    contract = json.loads(
        (args.db.parent / "story_contracts" / args.novel / f"ch{args.chapter}.json").read_text())
    contract["scenes"] = comic.with_hours(contract["scenes"], inp.blocks)
    novel_dir = paths.novel_root(args.novel, data_root=args.root)
    setting = json.loads((novel_dir / "render_facts" / f"ch{args.chapter}.json").read_text())
    cast, _ = load_cast_roster(novel_dir / "render_facts" / f"ch{args.chapter}.cast.json", setting["source_key"])
    out = run_folder(args.root, args.novel, args.chapter, args.out_suffix)
    print(f"pictures: {out}", flush=True)

    cards = load_cards(store, args.novel)
    looks = scene_looks(store, inp, contract, cards, cast, novel_dir)
    lead = comic.lead_of(cards)
    planned = comic.shots(comic.beats(inp.blocks, contract), inp.blocks, contract, lead, looks)
    listing = comic.shot_list(planned, inp.blocks, contract.get("speakers", {}), lead)
    print(listing, flush=True)
    atomic_write(out / "shots.txt", listing + "\n")
    if args.shots_only:
        return
    if args.only_scene is not None:  # planned over the whole chapter first, so these come out as the full run would
        planned = [p for p in planned if p["scene"] == args.only_scene]
        if not planned:
            raise SystemExit(f"no scene {args.only_scene}; the list above numbers them from s0")
    pictures = when_gpu_free(lambda: direct_pictures(args, inp, contract, planned, out, args.model))
    # The caption model runs before the image model and is unloaded: one GPU.
    board = split_balloons(when_gpu_free(
        lambda: captioned(board_for(pictures, inp, contract, looks), store, out, args.model)))
    count, limit = adaptation._zimage_token_counter(), adaptation._prompt_token_limit("zimage")

    def draw_stage(job):
        # One worker per stage or part: a worker kept alive holds the image model while the next part loads its text
        # encoder on top of it, which crossed the memory limit on the second part of a 45-picture chapter. Leaving the
        # stage on an error also drops a dead worker without asking it anything, so the first error is the one seen.
        def once():
            with render_pool.render_stage():
                return job()

        return when_gpu_free(once)

    faces = draw_stage(lambda: draw_faces(pictures, looks, novel=args.novel, novel_dir=novel_dir, style=portrait_style,
                                          count=count, limit=limit))
    requests = requests_for(pictures, inp, contract, looks, setting["rules"], style=style,
                            world=world, faces=faces, count=count, limit=limit, lead=lead, portrait_style=portrait_style,
                            dress="" if args.style_file else sheet["dress"],
                            buildings="" if args.style_file else sheet["buildings"])
    _save(out / "prompts.json", requests)
    images = comic.draw(requests, out / "images",
                        lambda part: draw_stage(lambda: render_pool.render(part, "zimage")))

    plan = {"pages": comic.pages([p.get("text") or " ".join(inp.blocks[i] for i in p["blocks"]) for p in pictures])}
    export_adaptation(board, plan, images, out, fmt="both")
    print(f"{len(pictures)} pictures on {len(plan['pages'])} pages in {out / 'comic'} and strips in {out / 'webtoon'}",
          flush=True)
    if not (out / "storyboard.key").is_file():
        raise SystemExit("some captions were not written, so the novel's full lines stand there; run again")


if __name__ == "__main__":
    main()
