"""K3 genre generalization driver: induce a profile per genre from text, storyboard through two arms, render, score.

Diagnostic only, no pipeline edits. Held-out genres (dracula, wotw) are refused unless `--final` is passed, which
is only done after the dev results are committed. Subcommands are resumable; LLM steps are file hand-offs
(prompt file written here, answer file written by a Sonnet sub-agent, validated here) because ollama is off limits.

  texts | induce-prompt | induce-check            step 1: profile induced from text only
  wb-prompt | wb-build | plan-prompt | plan-build  arm A: our compiler path (library called with seams)
  direct-check                                     arm B: profile-driven direct prompts
  render | judge-sheets | judge-apply | report     step 2-4
Run from the repo root:  python -m scripts.diagnostic.part_k3 <subcommand> --genre pnp
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from scripts.diagnostic import genre_leak as gl
from scripts.diagnostic import k3_lib as k
from scripts.diagnostic.common import OUT, ROOT
from scripts.diagnostic.genre_profile import MAX_QUOTE, PROMPT, GenreProfile, validate_profile

K3 = OUT / "K3"
TEXTS = ROOT / "data/scratch/diagnostic/texts"
GOLD = OUT / "K2/gold"


def gdir(g: str) -> Path:
    d = K3 / g
    d.mkdir(parents=True, exist_ok=True)
    return d


def wdir(g: str) -> Path:
    """Work files (prompts embed source text, raw model answers, images) live in the ignored scratch tree, never in git."""
    d = ROOT / "data/scratch/diagnostic/K3" / g
    d.mkdir(parents=True, exist_ok=True)
    return d


def guard(g: str, final: bool) -> None:
    if g not in k.GENRES:
        sys.exit(f"unknown genre {g}")
    if k.GENRES[g]["held_out"] and not final:
        sys.exit(f"{g} is HELD-OUT: refused without --final (final evaluation only, no tuning)")


def load_gold(g: str) -> dict:
    return json.loads((GOLD / k.GENRES[g]["gold"]).read_text(encoding="utf-8"))


def _source_excerpt(g: str) -> str:
    """The induction input: the K2 scene plus its surrounding chapter text, so the profile sees more than the scene alone."""
    raw = lambda n: (TEXTS / n).read_text(encoding="utf-8")  # noqa: E731
    if g == "pnp":
        t = raw("pnp.txt")
        i = t.find("CHAPTER III.")
        i = t.find("CHAPTER III.", i + 1) if t.count("CHAPTER III.") > 1 else i
        return t[i : t.find("CHAPTER IV.", i)]
    if g == "sherlock":
        t = raw("sherlock.txt")
        i = t.find("To Sherlock Holmes she is always")
        j = t.find("Quite so! You have not observed", i)
        return t[i : j + 700]
    if g == "alice":
        t = raw("alice.txt")
        i = [m.start() for m in re.finditer(r"CHAPTER I\.", t)][-1]
        return t[i : t.find("CHAPTER II.", i)]
    # Held-out excerpts are fixed once, before any held-out result exists, to the same shape as the dev ones: the K2
    # scene plus its chapter context (about 1000 to 1100 words), never a size picked after seeing a profile.
    if g == "dracula":
        t = raw("dracula.txt")
        scene = json.loads(raw("scene_dracula.json"))
        i = t.find(scene[0][:60])
        j = t.find(scene[-1][-60:]) + 500
        start = t.find("\n\n", i - 5800) + 2
        return t[start:j]
    if g == "wotw":
        t = raw("wotw.txt")
        i = t.rfind("THE CYLINDER OPENS.")
        j = t.rfind("\n\n\n\n", i, t.find("THE HEAT-RAY", i + 10))
        return t[i:j]
    raise KeyError(g)


def cmd_texts(a: argparse.Namespace) -> None:
    guard(a.genre, a.final)
    text = k.join_paragraph_lines(k.normalize_source(_source_excerpt(a.genre)))
    p = gdir(a.genre) / "00_source.md"
    p.write_text(text, encoding="utf-8")
    print(p, len(text.split()), "words")


def cmd_induce_prompt(a: argparse.Namespace) -> None:
    """Write the exact K1 prompt (genre_profile.PROMPT) with the excerpt and, on a retry, the validator's feedback."""
    guard(a.genre, a.final)
    d, w = gdir(a.genre), wdir(a.genre)
    fb = ""
    if a.retry and (w / "profile_violations.txt").exists():
        fb = (
            "A previous answer was rejected for: "
            + (w / "profile_violations.txt").read_text()
            + "\n"
        )
    prompt = PROMPT.format(
        mq=MAX_QUOTE, feedback=fb, excerpts=(d / "00_source.md").read_text(encoding="utf-8")
    )
    (w / "induce_prompt.txt").write_text(prompt, encoding="utf-8")
    print(w / "induce_prompt.txt", len(prompt.split()), "words")


def cmd_induce_check(a: argparse.Namespace) -> None:
    guard(a.genre, a.final)
    d, w = gdir(a.genre), wdir(a.genre)
    raw = (w / "profile_raw.json").read_text(encoding="utf-8")
    m = re.search(r"\{.*\}", raw, re.S)
    errs: list[str] = []
    try:
        data = json.loads(m.group(0)) if m else {}
        data.setdefault("novel_id", a.genre)
        data["induced_by"] = a.induced_by
        prof = GenreProfile.model_validate(data)
        errs = validate_profile(prof, [(d / "00_source.md").read_text(encoding="utf-8")])
    except Exception as e:
        errs = [str(e)[:600]]
    log = (
        d / "induce_log.jsonl"
    )  # committed: one line per attempt, the record that the validator gated the profile
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"attempt_file": "profile_raw.json", "violations": errs}) + "\n")
    if errs:
        (w / "profile_violations.txt").write_text("; ".join(errs[:12]), encoding="utf-8")
        print("REJECTED", len(errs), errs[:6])
        sys.exit(1)
    OUT.joinpath(f"K3_profile_{a.genre}.json").write_text(
        prof.model_dump_json(indent=1), encoding="utf-8"
    )
    (w / "profile_violations.txt").unlink(missing_ok=True)
    print(f"ACCEPTED -> data/diagnostic/K3_profile_{a.genre}.json")


# ---- step 2: arm A (our compiler path as a library) and arm B (profile-driven direct prompts) ----------------------------

# Planner-prompt examples typed into auto_panel_engine for RI/ORV. They are the way a hardcode can reach a new genre through the
# planner LLM rather than through a compiler constant, so a plan or prompt that repeats one is a leak with that source.
PLANNER_EXAMPLES = (
    "subway train car",
    "dormitory",
    "ancestral hall",
    "thumb-sized",
    "palm-sized",
    "toddler-sized",
)
SHOTS = 6
SEEDS = (0, 1)
SIZE = (
    768,
    960,
)  # the compiler's own default aspect, applied to every arm so size is not a variable


def _eng():
    from scripts.ceiling import auto_panel_engine as eng

    return eng


def load_ctx(g: str) -> dict:
    gold = load_gold(g)
    text = k.join_paragraph_lines(
        k.normalize_source((gdir(g) / "00_source.md").read_text(encoding="utf-8"))
    )
    quotes = []

    def walk(o: object) -> None:
        if isinstance(o, dict):
            ev = o.get("evidence")
            if isinstance(ev, dict) and isinstance(ev.get("block_index"), int) and ev.get("quote"):
                quotes.append((ev["block_index"], ev["quote"]))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(gold)
    scene = text
    for _, q in sorted(quotes):
        i = text.lower().find(k.normalize_source(q).lower())
        if i >= 0:
            scene = text[text.rfind("\n\n", 0, i) + 2 :]
            break
    return {
        "gold": gold,
        "scene": scene,
        "profile": GenreProfile.model_validate_json(
            OUT.joinpath(f"K3_profile_{g}.json").read_text()
        ),
    }


def traits_for(gold: dict) -> dict:
    return _eng().extract_canon_cast_traits(None, str(gold["novel_id"]), None, gold)


def cmd_bible_prompt(a: argparse.Namespace) -> None:
    """Capture the exact world-bible prompt the compiler would send to ollama (ollama itself is off limits)."""
    guard(a.genre, a.final)
    ctx, w, eng = load_ctx(a.genre), wdir(a.genre), _eng()

    class _Stop(Exception):
        pass

    def fake(prompt: str, **_kw: object) -> dict:
        (w / "wb_prompt.txt").write_text(prompt, encoding="utf-8")
        raise _Stop

    eng._ollama_json = fake
    try:
        eng.extract_world_bible_from_data(str(ctx["gold"]["novel_id"]), [ctx["gold"]], ctx["scene"])
    except _Stop:
        print(w / "wb_prompt.txt")


def _bibles(g: str, ctx: dict) -> tuple[object, object]:
    """A0 = the bible exactly as the compiler builds it; A1 = the same bible plus the profile's style lead and leak terms."""
    import dataclasses

    w, eng = wdir(g), _eng()
    raw = json.loads(
        re.search(r"\{.*\}", (w / "wb_raw.json").read_text(encoding="utf-8"), re.S).group(0)
    )
    eng._ollama_json = lambda *_a, **_kw: raw
    wb0 = eng.extract_world_bible_from_data(
        str(ctx["gold"]["novel_id"]), [ctx["gold"]], ctx["scene"]
    )
    prof = ctx["profile"]
    wb1 = dataclasses.replace(
        wb0,
        style_lead=k.style_lead_from_profile(prof),
        world_forbidden_props=tuple(
            dict.fromkeys([*wb0.world_forbidden_props, *k.leak_terms(prof)])
        ),
    )
    return wb0, wb1


def cmd_bible_build(a: argparse.Namespace) -> None:
    import dataclasses

    guard(a.genre, a.final)
    ctx = load_ctx(a.genre)
    wb0, wb1 = _bibles(a.genre, ctx)
    (gdir(a.genre) / "wb.json").write_text(
        json.dumps({"A0": dataclasses.asdict(wb0), "A1": dataclasses.asdict(wb1)}, indent=1),
        encoding="utf-8",
    )
    print("A0 genre_label:", wb0.genre_label, "| props:", wb0.world_forbidden_props)


def cmd_plan_prompt(a: argparse.Namespace) -> None:
    """Dump the exact planner prompt (ECHOTALES_PLAN_DUMP seam) built from the A0 bible; DUMP_ONLY skips the LLM call."""
    guard(a.genre, a.final)
    ctx, w = load_ctx(a.genre), wdir(a.genre)
    wb0, _ = _bibles(a.genre, ctx)
    os.environ["ECHOTALES_PLAN_DUMP"] = str(w / "plan")
    os.environ["ECHOTALES_PLAN_DUMP_ONLY"] = "1"
    _eng().plan_autonomous_panels(
        ctx["gold"], wb0, traits_for(ctx["gold"]), ctx["scene"], max_panels=SHOTS
    )
    print(w / "plan" / f"{ctx['gold']['scene_id']}.prompt.txt")


def _plan_extras(g: str, gold: dict) -> dict[str, dict]:
    raw = json.loads((wdir(g) / "plan" / f"{gold['scene_id']}.json").read_text(encoding="utf-8"))
    return {
        str(p.get("panel_id") or f"{gold['scene_id']}_p{i:02d}"): {
            "cast": p.get("cast"),
            "expected_people": p.get("expected_people"),
        }
        for i, p in enumerate(raw.get("panels", [])[:SHOTS], 1)
    }


def cmd_compile(a: argparse.Namespace) -> None:
    """Arm A: the planner output goes through the real planner post-processing and compile_autonomous_prompt, once per bible."""
    import dataclasses

    from scripts.ceiling.world_director import WORLD_STYLE_LEAD

    guard(a.genre, a.final)
    ctx, w, eng = load_ctx(a.genre), wdir(a.genre), _eng()
    gold = ctx["gold"]
    wb0, wb1 = _bibles(a.genre, ctx)
    os.environ.pop("ECHOTALES_PLAN_DUMP", None)
    os.environ.pop("ECHOTALES_PLAN_DUMP_ONLY", None)
    os.environ["ECHOTALES_PLAN_FROM"] = str(w / "plan")
    traits = traits_for(gold)
    panels = eng.plan_autonomous_panels(gold, wb0, traits, ctx["scene"], max_panels=SHOTS)
    extras = _plan_extras(a.genre, gold)
    forb = tuple(
        str(m.get("item", "")).strip()
        for m in gold.get("must_not_show", [])
        if str(m.get("item", "")).strip()
    )
    consts = {
        "WORLD_STYLE_LEAD": WORLD_STYLE_LEAD,
        "default_shot_framing": "Medium dramatic webtoon shot",
        "colour_anchor_clause": "Natural colouring unchanged by the coloured light",
    }
    gold_ids = [n["entity_id"] for n in gold["participants"]["named"]] + [
        x.get("group_id") for x in gold["participants"].get("groups", [])
    ]
    rows = []
    for i, p in enumerate(panels, 1):
        ex = extras.get(p.panel_id, {})
        row = {
            "shot": i,
            "panel_id": p.panel_id,
            "cast": ex.get("cast"),
            "expected_people": ex.get("expected_people"),
            "spec": dataclasses.asdict(p),
        }
        for arm, wb in (("A0", wb0), ("A1", wb1)):
            pr = eng.compile_autonomous_prompt(p, wb, traits, forbidden_items=forb)
            row[arm] = pr
            row[arm + "_constants"] = k.constants_in_prompt(pr, consts)
            row[arm + "_text_leak"] = gl.count_leaks(pr, ctx["profile"]).hits
            row[arm + "_planner_examples"] = [e for e in PLANNER_EXAMPLES if k._contains(pr, e)]
        rows.append(row)
    errs = k.validate_shot_meta(
        [{"cast": r["cast"], "expected_people": r["expected_people"]} for r in rows],
        [i for i in gold_ids if i],
        SHOTS,
    )
    (gdir(a.genre) / "arm_A.json").write_text(
        json.dumps({"rows": rows, "shot_meta_errors": errs}, indent=1), encoding="utf-8"
    )
    print(len(rows), "panels; meta errors:", errs)


def direct_brief(g: str, ctx: dict) -> str:
    gold, prof = ctx["gold"], ctx["profile"]
    vs = prof.visual_style
    cast = []
    for n in gold["participants"]["named"]:
        if n.get("referenced_only"):
            continue
        cast.append(
            f"- {n['entity_id']} ({n['label']}): {n.get('role_in_scene', '')}; stated looks: {', '.join(n.get('appearance_cues', [])) or 'none stated'}"
        )
    for x in gold["participants"].get("groups", []):
        cast.append(f"- {x.get('group_id')}: {x.get('description', x.get('label', ''))}")
    loc = gold["location"]
    return (
        "You are directing 6 single-image shots for a visual adaptation of ONE scene. Output ONLY a JSON list of exactly 6 objects "
        '{"shot_id": "s1".."s6", "cast": [entity ids from the cast list that are visible], "expected_people": int (people visible; -1 if a crowd), '
        '"prompt": str}. Write the list to the file named at the end.\n\n'
        "Rules for every prompt: one single frame (no panels, no montage); about 70-110 words; plain positive wording only, "
        "never negations (the image model has no negative prompt); no speech bubbles, no captions, no readable writing; "
        "draw only the people, clothes and objects the scene text or cast list supports and invent no extra people; "
        "dress people in the period clothes the world implies; keep the setting stated below; cover the beats in order; "
        "vary the framing (wide, medium, close-up). Start each prompt with the style sentence below, then the subject and action.\n\n"
        f"STYLE SENTENCE (use verbatim at the start of every prompt): {k.style_lead_from_profile(prof)}\n"
        f"Genre: {', '.join(x.value for x in prof.genres)}. Format convention: {vs.format_convention.value}\n"
        f"Out-of-genre things that must not appear (never name them in a prompt): {', '.join(k.leak_terms(prof))}\n\n"
        f"SETTING: {loc['name']}; {', '.join(loc.get('visual_details', []))}; {loc.get('lighting_weather', '')}\n"
        f"CAST:\n"
        + "\n".join(cast)
        + "\n\nBEATS:\n"
        + "\n".join(f"{i}. {b['summary']}" for i, b in enumerate(gold["beats"], 1))
        + "\n\nMUST NOT BE SHOWN (do not draw; do not name): "
        + "; ".join(m["item"] for m in gold.get("must_not_show", []))
        + "\n\n"
        f"SCENE TEXT:\n{ctx['scene'][:4500]}\n"
    )


def cmd_direct_brief(a: argparse.Namespace) -> None:
    guard(a.genre, a.final)
    ctx, w = load_ctx(a.genre), wdir(a.genre)
    (w / "direct_brief.txt").write_text(direct_brief(a.genre, ctx), encoding="utf-8")
    print(w / "direct_brief.txt")


def cmd_direct_check(a: argparse.Namespace) -> None:
    guard(a.genre, a.final)
    ctx, w = load_ctx(a.genre), wdir(a.genre)
    gold = ctx["gold"]
    rows = json.loads(
        re.search(r"\[.*\]", (w / "direct_raw.json").read_text(encoding="utf-8"), re.S).group(0)
    )
    ids = [n["entity_id"] for n in gold["participants"]["named"]] + [
        x.get("group_id") for x in gold["participants"].get("groups", [])
    ]
    errs = k.validate_shot_meta(rows, [i for i in ids if i], SHOTS)
    for r in rows:
        r["text_leak"] = gl.count_leaks(r["prompt"], ctx["profile"]).hits
        r["constants"] = {}
    (gdir(a.genre) / "arm_B.json").write_text(
        json.dumps({"rows": rows, "shot_meta_errors": errs}, indent=1), encoding="utf-8"
    )
    print(len(rows), "shots; meta errors:", errs)


def seed_for(shot: int, k_: int) -> int:
    """Same seed for the same shot in every arm, so the arm (prompt) is the only thing that differs between paired images."""
    return 4242 + 17 * shot + 1000 * k_


def image_plan(g: str) -> list[dict]:
    """Every image of a genre: A0 once (the hardcode probe), A1 and B at two seeds."""
    d = gdir(g)
    out = []
    for arm, rows in (
        ("A0", json.loads((d / "arm_A.json").read_text())["rows"]),
        ("A1", json.loads((d / "arm_A.json").read_text())["rows"]),
        ("B", json.loads((d / "arm_B.json").read_text())["rows"]),
    ):
        for i, r in enumerate(rows, 1):
            prompt = r["prompt"] if arm == "B" else r[arm]
            for k_ in SEEDS[: 1 if arm == "A0" else 2]:
                out.append(
                    {
                        "arm": arm,
                        "shot": i,
                        "k": k_,
                        "seed": seed_for(i, k_),
                        "prompt": prompt,
                        "path": wdir(g) / "img" / f"{arm}_k{k_}_s{i}.png",
                        "cast": r.get("cast"),
                        "expected_people": r.get("expected_people"),
                    }
                )
    return out


def cmd_render(a: argparse.Namespace) -> None:
    """One t2i batch over every genre given: the frozen Z-Image-Turbo renderer (part_d's runner), no face detailer.

    The detailer is skipped on purpose: part_d.detail_prompt and its anchor faces are RI-only, so applying it to new genres
    would measure RI hardcodes in the post-process, not the prompt path. Recorded as a deviation, not a result.
    """
    from scripts.ceiling.zimage_runner import RenderJob, render_t2i_batch
    from scripts.diagnostic.part_d import gpu_step

    jobs = []
    for g in a.genres:
        guard(g, a.final)
        (wdir(g) / "img").mkdir(parents=True, exist_ok=True)
        jobs += [
            RenderJob(
                prompt=x["prompt"],
                out_path=x["path"],
                width=SIZE[0],
                height=SIZE[1],
                seed=x["seed"],
            )
            for x in image_plan(g)
        ]
    gpu_step(f"k3 t2i {'+'.join(a.genres)} n={len(jobs)}", render_t2i_batch, jobs)


def cmd_sheets(a: argparse.Namespace) -> None:
    """Blind judging sheets: shuffled ids, 3x2 cells, no arm shown. The id->arm map stays unread until judgments are written."""
    import random

    from PIL import Image, ImageDraw

    from scripts.diagnostic.part_d import font

    guard(a.genre, a.final)
    plan = image_plan(a.genre)
    order = list(range(len(plan)))
    random.Random(f"k3-{a.genre}").shuffle(order)
    bmap, key = {}, []
    cell = (448, 560)
    sheets = []
    for n, idx in enumerate(order, 1):
        bid = f"{a.genre[:2]}{n:02d}"
        x = plan[idx]
        bmap[bid] = {
            "arm": x["arm"],
            "shot": x["shot"],
            "k": x["k"],
            "path": str(x["path"].relative_to(ROOT)),
        }
        key.append(f"{bid}: shot cast={x['cast']} expected_people={x['expected_people']}")
    ids = list(bmap)
    for si in range(0, len(ids), 6):
        sheet = Image.new("RGB", (cell[0] * 3, cell[1] * 2), (20, 20, 20))
        dr = ImageDraw.Draw(sheet)
        for j, bid in enumerate(ids[si : si + 6]):
            im = Image.open(ROOT / bmap[bid]["path"]).convert("RGB").resize(cell)
            ox, oy = (j % 3) * cell[0], (j // 3) * cell[1]
            sheet.paste(im, (ox, oy))
            dr.rectangle([ox, oy, ox + 64, oy + 26], fill=(0, 0, 0))
            dr.text((ox + 6, oy + 4), bid, fill=(255, 255, 0), font=font(18))
        sp = wdir(a.genre) / "sheets" / f"sheet_{si // 6 + 1}.png"
        sp.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(sp)
        sheets.append(sp)
    (wdir(a.genre) / "blind_map.json").write_text(json.dumps(bmap, indent=1), encoding="utf-8")
    (wdir(a.genre) / "blind_key.txt").write_text("\n".join(key), encoding="utf-8")
    print(len(ids), "images,", len(sheets), "sheets in", sheets[0].parent)


def cmd_judge_apply(a: argparse.Namespace) -> None:
    """Decode blind ids to arms only now, after the judgments are written, and store the joined rows.

    Judgments are authored against shuffled ids so the judge cannot know the arm; this is the only place the map is read.
    """
    guard(a.genre, a.final)
    raw = json.loads((wdir(a.genre) / "judgments_blind.json").read_text())
    bmap = json.loads((wdir(a.genre) / "blind_map.json").read_text())
    plan = {(x["arm"], x["shot"], x["k"]): x for x in image_plan(a.genre)}
    rows = []
    for bid, j in raw.items():
        m = bmap[bid]
        x = plan[(m["arm"], m["shot"], m["k"])]
        rows.append(
            {"id": bid, "arm": m["arm"], "shot": m["shot"], "k": m["k"], "prompt": x["prompt"], **j}
        )
    (gdir(a.genre) / "judgments.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(a.genre, len(rows), "judged rows joined")


def _leak_sources(row: dict, a_rows: list[dict]) -> list[str]:
    """Where a leaked item entered: the prompt text, a named compiler constant, or the renderer prior (prompt never said it)."""
    out = []
    consts = {}
    if row["arm"] == "A0":
        consts = json.loads(json.dumps(a_rows[row["shot"] - 1].get("A0_constants", {})))
    for term in row.get("leak_items", []):
        in_prompt = bool(k.attribute_leak(term, {"prompt": row["prompt"]}))
        tag = ",".join(consts)
        if in_prompt:
            out.append(
                f"{term}: prompt text" + (f" (compiler constant {tag} also present)" if tag else "")
            )
        else:
            # Not named by the prompt, so the renderer drew it unprompted; the constant is context, not proven cause.
            out.append(
                f"{term}: renderer prior, not in prompt"
                + (f" (rendered under compiler constant {tag})" if tag else "")
            )
    return out


def cmd_report(a: argparse.Namespace) -> None:
    lines = []
    for g in a.genres:
        guard(g, a.final)
        rows = json.loads((gdir(g) / "judgments.json").read_text())
        a_rows = json.loads((gdir(g) / "arm_A.json").read_text())["rows"]
        lines.append(f"### {g}")
        lines.append("| arm | images | " + " | ".join(k.CHECKS) + " | overall |")
        lines.append("|---|---|" + "---|" * (len(k.CHECKS) + 1))
        for arm in ("A0", "A1", "B"):
            rs = [r for r in rows if r["arm"] == arm]
            pr = k.pass_rates(rs)
            lines.append(
                f"| {arm} | {len(rs)} | "
                + " | ".join(pr[c].text for c in k.CHECKS)
                + f" | {pr['overall'].text} |"
            )
        leaks = [
            f"- {r['arm']} shot {r['shot']} k{r['k']}: {x}"
            for r in rows
            for x in _leak_sources(r, a_rows)
        ]
        lines += ["", "leaks:", *(leaks or ["- none"]), ""]
    out = "\n".join(lines)
    print(out)
    (OUT / f"K3_report_{'_'.join(a.genres)}.md").write_text(out, encoding="utf-8")


def cmd_regress_ri(a: argparse.Namespace) -> None:
    """Re-score the stored RI ch1 C4 comparison (14 shots, compiler vs direct) under the K3 metric set.

    Visual judgments are the existing C4 ones (single judge, blind to arm at the time), mapped to K3 checks:
    extra_person -> cast, attire -> attire, must_not_show -> must_not_show. Tags expression/action/shot have no K3 check
    and are not counted. setting/leak/style were not judged in C4, so they are None (not applicable), never a pass.
    """
    prompts = json.loads((OUT / "C4_prompts.json").read_text())
    judg = json.loads((OUT / "C4_judgments.json").read_text())
    prof = GenreProfile.model_validate_json((OUT / "K1_genre_profile_ri.json").read_text())
    lines = [
        "| arm | shots | prompts with a leak term | cast | attire | must_not_show | overall |",
        "|---|---|---|---|---|---|---|",
    ]
    for arm in ("compiled", "direct"):
        ps = [prompts[sid][arm] for sid in prompts]
        text = gl.aggregate_text(ps, prof)
        rows = []
        for tags in judg.values():
            t = tags[arm]
            rows.append(
                {
                    "cast": "extra_person" not in t,
                    "attire": "attire" not in t,
                    "must_not_show": "must_not_show" not in t,
                }
            )
        pr = k.pass_rates(rows)
        lines.append(
            f"| {arm} | {len(rows)} | {text['prompts_with_leak']}/{text['denominator_prompts']} ({text['status']}) | {pr['cast'].text} | {pr['attire'].text} | {pr['must_not_show'].text} | {pr['overall'].text} |"
        )
    out = "\n".join(lines)
    print(out)
    (OUT / "K3_regress_ri.md").write_text(out + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in (
        "texts",
        "induce-prompt",
        "induce-check",
        "bible-prompt",
        "bible-build",
        "plan-prompt",
        "compile",
        "direct-brief",
        "direct-check",
    ):
        p = sub.add_parser(name)
        p.add_argument("--genre", required=True)
        p.add_argument("--final", action="store_true")
        p.add_argument("--retry", action="store_true")
        p.add_argument("--induced-by", default="claude-sonnet-5-5 (sub-agent, effort medium)")
    p = sub.add_parser("render")
    p.add_argument("--genres", nargs="+", required=True)
    p.add_argument("--final", action="store_true")
    p = sub.add_parser("sheets")
    p.add_argument("--genre", required=True)
    p.add_argument("--final", action="store_true")
    p = sub.add_parser("judge-apply")
    p.add_argument("--genre", required=True)
    p.add_argument("--final", action="store_true")
    sub.add_parser("regress-ri")
    p = sub.add_parser("report")
    p.add_argument("--genres", nargs="+", required=True)
    p.add_argument("--final", action="store_true")
    a = ap.parse_args()
    globals()["cmd_" + a.cmd.replace("-", "_")](a)


if __name__ == "__main__":
    main()
