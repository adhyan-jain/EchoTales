"""Original synthetic window-scene ablation, using only pinned local models.

Seven generations: one empty set plate, three independently generated panels,
and three panels conditioned on that plate and composited through explicit
masks. Matched prompts/seeds/dimensions, but two combined interventions: this
does not isolate img2img from compositing or establish semantic/artistic wins.
Run in the required zero-swap scope. Refuses an existing output directory.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path

import blind_pairs
from echotales.pipeline.adaptation import _render
from echotales.pipeline.persistence import atomic_write
from echotales.pipeline.runtime.model_lock import require_model_lock
from PIL import Image, ImageChops, ImageDraw

WIDTH, HEIGHT = 768, 512
SET = ("manhwa comic art. Fixed frontal medium wide view inside a small timber room at night. "
       "One rectangular wooden window occupies the RIGHT third of the image. "
       "Its crossbar divides four panes. Through it, a dark mountain ridge and three distant amber lights. "
       "Warm dim interior light, blue night outside. Plain floor and wall on the LEFT. "
       "No furniture in the left half. No text, no lettering")
ACTIONS = (
    "stands entirely in the LEFT third of the frame, arms down, looking toward the window on the right",
    "stands entirely in the LEFT third of the frame, raises one hand near the chest, looking toward the window on the right",
    "stands entirely in the LEFT third of the frame, arms down, turns the head toward the camera",
)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def mismatch(image_path, plate_path, mask_path):
    with Image.open(image_path) as image, Image.open(plate_path) as plate, Image.open(mask_path) as mask:
        delta = ImageChops.difference(image.convert("RGB"), plate.convert("RGB"))
        locked = ImageChops.invert(mask).convert("RGB")
        difference = ImageChops.multiply(delta, locked)
        return sum(1 for pixel in difference.convert("RGB").get_flattened_data() if pixel != (0, 0, 0))


def run(out: Path, *, backend="zimage", renderer=None):
    if backend not in {"stub", "zimage"}:
        raise ValueError("this experiment supports stub or zimage")
    renderer = renderer or _render
    if backend != "stub":
        require_model_lock(backend)
    out.mkdir(parents=True, exist_ok=False)
    report = {"status": "running", "backend": backend, "semantic_verification": "unverified",
              "synthetic_original": True, "gpu_sessions": [], "receipts": {}, "pairs": [],
              "comparison": "prompt-only versus plate img2img plus exact masked background composition",
              "limitations": ["one set", "three actions", "one seed per action", "fixed camera only",
                              "mask is authored, not automatically segmented", "two interventions combined",
                              "no independent human judgments", "not a full novel chapter"]}

    def write():
        atomic_write(out / "report.json", json.dumps(report, indent=2))

    def dispatch(rows, label):
        receipts, measurements = renderer(rows, backend)
        report["receipts"][label] = receipts
        if measurements is not None:
            report["gpu_sessions"].append(measurements)
        write()
        return receipts

    def request(ident, prompt, path, seed):
        return {"panel_id": ident, "prompt": prompt, "protected": {"scene": prompt},
                "width": WIDTH, "height": HEIGHT, "seed": seed,
                "output_path": str(path), "references": []}

    write()
    plate_path = out / "plate.png"
    dispatch([request("empty-set", SET + ". Empty room, no people", plate_path, 179)], "plate")
    mask_path = out / "editable_mask.png"
    mask = Image.new("L", (WIDTH, HEIGHT), 0)
    ImageDraw.Draw(mask).rectangle((8, 48, 340, HEIGHT - 1), fill=255)
    mask.save(mask_path)
    spec = {"set_id": "original-window-room", "view_id": "fixed-front",
            "width": WIDTH, "height": HEIGHT,
            "plate": {"path": str(plate_path), "sha256": sha(plate_path)},
            "editable_mask": {"path": str(mask_path), "sha256": sha(mask_path)}}
    baseline, supported = [], []
    for i, action in enumerate(ACTIONS):
        ident = f"shot_{i:02d}"
        prompt = SET + ". One adult with short black hair wearing a blue coat " + action + ". No other people"
        row = request(ident, prompt, out / "prompt_only" / f"{ident}.png", 271 + i)
        baseline.append(row)
        other = dict(row, output_path=str(out / "persistent_set" / f"{ident}.png"), locked_background=spec)
        if backend != "stub":
            other["location_plate_b64"] = base64.b64encode(plate_path.read_bytes()).decode("ascii")
        supported.append(other)
    dispatch(baseline, "prompt_only")
    dispatch(supported, "persistent_set")
    for original, corrected in zip(baseline, supported, strict=True):
        report["pairs"].append({"id": original["panel_id"], "seed": original["seed"],
                                "prompt_only_sha256": sha(original["output_path"]),
                                "persistent_set_sha256": sha(corrected["output_path"]),
                                "prompt_only_locked_region_mismatched_pixels": mismatch(original["output_path"], plate_path, mask_path),
                                "persistent_set_locked_region_mismatched_pixels": mismatch(corrected["output_path"], plate_path, mask_path)})
    report["background_preservation_passed"] = all(
        row["persistent_set_locked_region_mismatched_pixels"] == 0 for row in report["pairs"])
    report["status"] = "complete"
    write()
    ids = out / "ids.txt"
    ids.write_text("".join(row["id"] + "\n" for row in report["pairs"]))
    blind_pairs.build(out / "prompt_only", out / "persistent_set", ids, out / "blind",
                      "prompt_only", "persistent_set", both_orders=True)
    html = ["<!doctype html><meta charset=utf-8><title>Window continuity experiment</title>",
            "<h1>Original synthetic window scene</h1><p>Unblinded engineering inspection. "
            "Background pixel preservation is tested; character, action, seams and art quality need review.</p>",
            '<p>Reusable empty set plate:</p><img width="768" src="plate.png">',
            "<table><tr><th>Prompt only</th><th>Persistent set: img2img + masked composition</th></tr>"]
    for row in report["pairs"]:
        ident = row["id"]
        html.append(f'<tr><td><img width="576" src="prompt_only/{ident}.png"></td>'
                    f'<td><img width="576" src="persistent_set/{ident}.png"></td></tr>')
    html.append("</table><p>See report.json for hashes, sampled device memory and limitations.</p>")
    atomic_write(out / "index.html", "\n".join(html))
    return report


def refine_existing(out: Path):
    """Test a CPU matte on the retained generated figures; no new diffusion calls."""
    from echotales.pipeline.render.matting import extract_foreground

    prior = json.loads((out / "report.json").read_text())
    target = out / "matte_refined"
    if target.is_dir() and any(target.iterdir()):
        raise ValueError("existing matte results preserved; choose a fresh experiment")
    target.mkdir(exist_ok=True)
    rows = []
    for item in prior["pairs"]:
        ident = item["id"]
        generated_path = out / "persistent_set" / f"{ident}.png"
        if sha(generated_path) != item["persistent_set_sha256"]:
            raise ValueError("retained generation hash mismatch")
        with Image.open(generated_path) as image, Image.open(out / "editable_mask.png") as mask:
            alpha, receipt = extract_foreground(image, mask)
            with Image.open(out / "plate.png") as plate:
                composed = Image.composite(image.convert("RGB"), plate.convert("RGB"), alpha)
        composed.save(target / f"{ident}.png")
        alpha.save(target / f"{ident}_alpha.png")
        rows.append({"id": ident, "input_sha256": sha(generated_path),
                     "output_sha256": sha(target / f"{ident}.png"), "foreground_extraction": receipt,
                     "locked_region_mismatched_pixels": mismatch(target / f"{ident}.png", out / "plate.png", out / "editable_mask.png")})
    report = {"status": "complete", "new_diffusion_generations": 0, "rows": rows,
              "semantic_verification": "unverified",
              "limitations": ["derived from the retained rectangular composites, not raw img2img outputs",
                              "matting can alter character edges or omit held props",
                              "no independent judgments", "fixed camera only"]}
    atomic_write(out / "matte_refinement_report.json", json.dumps(report, indent=2))
    html = ["<!doctype html><meta charset=utf-8><title>Window continuity — matte refinement</title>",
            "<h1>Window continuity — three engineering variants</h1>",
            "<p>Original synthetic fixture. Unblinded inspection; no artistic acceptance yet. "
            "The third column reuses the second column's figures with CPU foreground extraction; no new diffusion runs.</p>",
            '<p>Reusable set:</p><img width="576" src="plate.png">',
            "<table><tr><th>Prompt only</th><th>Rectangular composition (rejected seams)</th><th>CPU matte refinement</th></tr>"]
    for row in rows:
        ident = row["id"]
        html.append("<tr>" + "".join(f'<td><img width="460" src="{folder}/{ident}.png"></td>'
                                    for folder in ("prompt_only", "persistent_set", "matte_refined")) + "</tr>")
    html.append("</table><p>Reports: report.json and matte_refinement_report.json. "
                "Exact environment pixels do not prove character identity, action correctness, shadows or perspective.</p>")
    atomic_write(out / "index.html", "\n".join(html))
    return report


def identity_followup(out: Path):
    """Two additional Klein shots: explicit character and set references plus matte."""
    require_model_lock("klein")
    matte = require_model_lock("foreground_matte")
    report = json.loads((out / "matte_refinement_report.json").read_text())
    original = out / "persistent_set/shot_00.png"
    if sha(original) != report["rows"][0]["input_sha256"]:
        raise ValueError("character generation changed")
    target = out / "klein_identity"
    target.mkdir(exist_ok=False)
    with Image.open(original) as image, Image.open(out / "matte_refined/shot_00_alpha.png") as alpha:
        bbox = alpha.getbbox()
        if bbox is None:
            raise ValueError("character reference has no foreground")
        cutout = Image.new("RGB", image.size, (230, 230, 230))
        cutout.paste(image, (0, 0), alpha)
        cutout = cutout.crop(bbox)
        cutout.thumbnail((256, 448), Image.Resampling.LANCZOS)
        sheet = Image.new("RGB", (320, 512), (230, 230, 230))
        sheet.paste(cutout, ((320 - cutout.width) // 2, (512 - cutout.height) // 2))
        sheet.save(target / "character_reference.png")
    plate = out / "plate.png"
    mask = out / "editable_mask.png"
    spec = {"set_id": "original-window-room", "view_id": "fixed-front", "width": WIDTH, "height": HEIGHT,
            "plate": {"path": str(plate), "sha256": sha(plate)},
            "editable_mask": {"path": str(mask), "sha256": sha(mask)},
            "foreground_extractor": {"model_id": matte["model_id"],
                                     "checkpoint_sha256": matte["files"]["isnetis.onnx"]}}
    requests = []
    for index, action in enumerate(ACTIONS[1:], 1):
        prompt = (SET + ". The same adult from reference 1 " + action
                  + ". Preserve the short black hair, face and exact coat/collar design from reference 1, "
                  "without adding a hood. Reference 2 fixes the room and camera. Reference 1 supplies appearance, "
                  "not pose. One person only, entirely left of the window")
        requests.append({"panel_id": f"shot_{index:02d}", "prompt": prompt,
                         "protected": {"directing": prompt}, "width": WIDTH, "height": HEIGHT,
                         "seed": 271 + index, "references": [str(target / "character_reference.png"), str(plate)],
                         "anchor": False, "locked_background": spec,
                         "output_path": str(target / f"shot_{index:02d}.png")})
    result = {"status": "running", "backend": "klein", "requests": requests,
              "semantic_verification": "unverified", "comparison": "exploratory followup; different renderer and conditioning",
              "limitations": ["two new generations", "one reference pose", "no matched Klein baseline",
                              "not an isolated reference effect", "no independent judgments"]}
    atomic_write(target / "report.json", json.dumps(result, indent=2))
    try:
        receipts, measurements = _render(requests, "klein")
        result.update(status="complete", receipts=receipts, gpu_session=measurements,
                      mismatched_background_pixels=[mismatch(request["output_path"], plate, mask) for request in requests])
    except Exception as exc:
        result.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        atomic_write(target / "report.json", json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--backend", choices=("stub", "zimage"), default="zimage")
    parser.add_argument("--refine-existing", action="store_true")
    parser.add_argument("--identity-followup", action="store_true")
    args = parser.parse_args()
    if args.refine_existing and args.identity_followup:
        parser.error("choose one followup at a time")
    result = (identity_followup(args.output.resolve()) if args.identity_followup else
              refine_existing(args.output.resolve()) if args.refine_existing else
              run(args.output.resolve(), backend=args.backend))
    print(json.dumps({key: result[key] for key in ("status", "backend", "background_preservation_passed", "new_diffusion_generations") if key in result}))
