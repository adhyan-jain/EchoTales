"""Plan files into pictures: one style line, one tool, one fixed seed per picture and try."""

from __future__ import annotations

import argparse
import json
import sys
import zlib
from pathlib import Path

import passages

STYLE = "Rough grey storyboard sketch, loose pencil lines over flat grey tones, simple shading, black and white only."
CLOSING = "One continuous frame, no text, no speech bubbles."
SIZES = {"wide": (1216, 704), "square": (960, 960), "tall": (832, 1216), "strip": (1216, 512)}
# The shipped route's sentences for its own views, and the same kind of sentence for the director's other patterns.
VIEWS = {
    "mouth": "Extreme close crop: only the mouth and chin fill the frame.",
    "hand_or_object": "Tight insert shot: only the hands or the one object fill the frame.",
    "from_behind": "Seen from behind, looking at what they see.",
    "silhouette": "A dark silhouette against a pale background.",
    "small_figure_in_wide_place": "Very wide view, one small figure in a large place.",
    "over_shoulder": "Seen over one shoulder, looking at what they see.",
    "two_people_waist": "Medium shot from the waist up, two people fill the frame.",
    "reaction_of_someone_else": "Close on the face of someone who is watching.",
    "aftermath": "The place after it has happened, still and quiet.",
    "looking_down_from_above": "High angle looking down from above.",
    "looking_up": "Low angle from the ground, looking steeply up.",
}


def prompt_of(picture: dict, people: dict[str, str]) -> str:
    from echotales.pipeline.storyboard import comic

    view = picture["view"]
    line = (comic._VIEW_LINE | VIEWS).get(view.replace(" ", "_"), view[:1].upper() + view[1:] + ".")
    parts = [STYLE, line, picture["draw"], *(people[name] for name in picture["people"]), CLOSING]
    return " ".join(p if p.endswith((".", "!", "?")) else p + "." for p in (x.strip() for x in parts) if p)


def seed_of(scene: str, n: int, attempt: int) -> int:
    return zlib.crc32(f"{scene}:{n}".encode()) % 100_000 * 10 + attempt


def requests_for(plan: dict, attempt: int, only: int | None, count, limit: int) -> list[dict]:
    """The pictures of one plan still to be drawn. A prompt over the limit stops the run; it is never cut."""
    scene, version = plan["scene"], plan["version"]
    out = []
    for picture in plan["pictures"]:
        n = picture["n"]
        path = passages.HERE / "images" / f"{scene}.{version}" / f"p{n}_t{attempt}.png"
        if picture.get("card") or (only and n != only) or path.is_file():
            continue
        prompt = prompt_of(picture, plan["people"])
        if (tokens := count(prompt)) > limit:
            raise SystemExit(f"{scene}.{version} picture {n}: prompt is {tokens} tokens, limit {limit}")
        width, height = SIZES[picture["shape"]]
        out.append({"panel_id": f"{scene}.{version}-p{n}-t{attempt}", "prompt": prompt, "protected": {},
                    "seed": seed_of(scene, n, attempt), "width": width, "height": height, "references": [],
                    "anchor": False, "output_path": str(path)})
    return out


def plan_files(names: list[str]) -> list[Path]:
    """The named `scene.version` plans, or every plan there is."""
    folder = passages.HERE / "plans"
    if names:
        return [folder / f"{name}.json" for name in names]
    return [p for scene in passages.SCENES for version in ("text", "director", "best")
            if (p := folder / f"{scene}.{version}.json").is_file()]


def redraw_jobs() -> list[tuple[dict, int, int | None]]:
    path = passages.HERE / "redraws.json"
    if not path.is_file():
        raise SystemExit(f"missing {path}")
    redraws = json.loads(path.read_text())
    picks_path = passages.HERE / "picks.json"
    picks = json.loads(picks_path.read_text()) if picks_path.is_file() else {}
    jobs = []
    for name, pictures in redraws.items():
        picked = picks.get(name, {})
        pending = [(attempt, int(n)) for n, rejected in pictures.items() if n not in picked
                   for attempt in range(1, 5) if attempt not in rejected]
        if pending:
            (plan_path,) = plan_files([name])
            plan = json.loads(plan_path.read_text())
            jobs.extend((plan, attempt, n) for attempt, n in pending)
    return sorted(jobs, key=lambda job: job[1])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plans", nargs="*", help="scene.version; default: every plan")
    parser.add_argument("--only", help="scene.version:n, one picture")
    parser.add_argument("--try", dest="attempt", type=int)
    parser.add_argument("--redraws", action="store_true", help="draw all remaining tries for rejected pictures")
    args = parser.parse_args(argv)
    if args.redraws:
        if args.plans or args.only is not None or args.attempt is not None:
            parser.error("--redraws cannot be combined with plan names, --only or --try")
        jobs = redraw_jobs()
    else:
        name, _, number = (args.only or "").partition(":")
        attempt = 1 if args.attempt is None else args.attempt
        jobs = [(json.loads(path.read_text()), attempt, int(number or 0) or None)
                for path in plan_files([name] if name else args.plans)]
    from echotales.pipeline import adaptation
    from echotales.pipeline.runtime import render_pool

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from comic_pictures_run import when_gpu_free

    count, limit = adaptation._zimage_token_counter(), adaptation._prompt_token_limit("zimage")
    # Every prompt is checked before the first picture is drawn.
    requests = [r for plan, attempt, only in jobs for r in requests_for(plan, attempt, only, count, limit)]
    print(f"{len(requests)} pictures to draw", flush=True)
    for start in range(0, len(requests), 8):
        part = requests[start:start + 8]
        for request in part:
            Path(request["output_path"]).parent.mkdir(parents=True, exist_ok=True)

        def once(part=part):
            with render_pool.render_stage():
                render_pool.render(part, "zimage")

        when_gpu_free(once)
        if missing := [r["panel_id"] for r in part if not Path(r["output_path"]).is_file()]:
            raise SystemExit(f"no picture for {', '.join(missing)}")
        print(f"drawn {start + len(part)} of {len(requests)}", flush=True)


if __name__ == "__main__":
    main()
