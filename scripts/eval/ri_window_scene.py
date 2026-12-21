"""Private RI window scene with one camera and exact protected background pixels.

Authored shot direction and a preselected character image are manual inputs.
Pixel preservation does not certify anatomy, identity or artistic acceptance.
"""

import hashlib
import json
from pathlib import Path

from echotales.pipeline.adaptation import _render
from echotales.pipeline.runtime.model_lock import require_model_lock
from echotales.pipeline.runtime.render_pool import render_stage
from PIL import Image, ImageChops, ImageDraw
from ri_reviewed_plan import ROOT

WIDTH, HEIGHT = 1024, 576
STYLE = "Single continuous illustration, Chinese cultivation fantasy manhua, crisp ink and muted night colors. No lettering, no panel divisions. "
SET = (
    "Interior of a modest ancient Chinese timber bedroom at night. A wide wooden lattice window fills the RIGHT half. "
    "Outside, dark mountain ridges and an ancient village with scattered warm amber lights in fine rain. "
    "Plain dark timber floor and wall in the LEFT half, space for one standing person. Blue moonlight, subtle amber rim light. "
    "No modern suits, no modern metal window frames, no electric fixtures. "
)
CHARACTER = Path(
    "data/scratch/full_chapter_acceptance_2026-12-18/private_readthrough/pickups/young.png"
)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    accepted = json.loads((ROOT / "acceptance.json").read_text())
    if accepted["status"] != "passed":
        raise ValueError("Requires the reviewed RI source plan")
    require_model_lock("foreground_matte")
    out = ROOT / "window_scene"
    out.mkdir(exist_ok=False)
    plate = out / "plate.png"
    prompt = STYLE + SET + "Empty room, no people, no silhouettes or reflections of people."
    request = dict(
        panel_id="room",
        prompt=prompt,
        protected={"scene": SET},
        width=WIDTH,
        height=HEIGHT,
        output_path=str(plate),
        seed=76291,
        references=[],
    )
    receipts, gpu = _render([request], "klein")
    (out / "plate_receipt.json").write_text(
        json.dumps(dict(request=request, receipts=receipts, gpu=gpu), indent=2)
    )
    # Generated plate must be visually reviewed before scene dispatch.
    (out / "READY_FOR_LOCAL_REVIEW").write_text(
        "Inspect the empty plate and confirm the right half is the intended window.\n"
    )
    print(plate, flush=True)


def render_actions():
    out = ROOT / "window_scene"
    plate = out / "plate.png"
    if not (out / "plate_review.json").is_file():
        raise ValueError("Private scene plate has not been visually inspected")
    review = json.loads((out / "plate_review.json").read_text())
    if review.get("plate_sha256") != sha(plate) or review.get("accepted") is not True:
        raise ValueError("Plate review mismatch")
    mask = Image.new("L", (WIDTH, HEIGHT), 0)
    ImageDraw.Draw(mask).rectangle((16, 24, 540, 575), fill=255)
    mask_path = out / "editable.png"
    mask.save(mask_path)
    model = require_model_lock("foreground_matte")
    locked = dict(
        set_id="ri-young-bedroom",
        view_id="fixed-front",
        width=WIDTH,
        height=HEIGHT,
        plate={"path": str(plate), "sha256": sha(plate)},
        editable_mask={"path": str(mask_path), "sha256": sha(mask_path)},
        protected_regions=[{"name": "window-and-village", "box": [576, 0, 1024, 576]}],
        foreground_extractor={
            "model_id": model["model_id"],
            "checkpoint_sha256": model["files"]["isnetis.onnx"],
        },
    )
    actions = [
        ("standing", 80, "stands quietly looking right toward the window"),
        (
            "palm",
            83,
            "raises his right palm at chest height and studies it, fingers naturally open",
        ),
        ("eyes_closed", 84, "closes his eyes and sighs softly, both arms lowered"),
    ]
    requests = []
    for i, (name, _block, action) in enumerate(actions):
        scene = SET + (
            "Only one young Chinese boy, long straight black hair, plain ivory hanfu. "
            "Use the FIRST reference for his appearance and the SECOND for the room and fixed camera. "
            "He stands entirely in the LEFT half, centered at x=300, with his whole body visible. He "
            + action
            + ". "
            "Preserve the window on the right and its village view. No floating heads or additional people."
        )
        prompt = STYLE + scene
        requests.append(
            dict(
                panel_id=name,
                prompt=prompt,
                protected={"scene": scene},
                width=WIDTH,
                height=HEIGHT,
                output_path=str(out / (name + ".png")),
                seed=76300 + i,
                references=[str(CHARACTER), str(plate)],
                locked_background=locked,
            )
        )
    with render_stage(tuple(r["prompt"] for r in requests)):
        receipts, gpu = _render(requests, "klein")
    region = (576, 0, 1024, 576)
    with Image.open(plate) as source:
        reference = source.convert("RGB").crop(region)
    audit = []
    for receipt, (_, block, _) in zip(receipts, actions, strict=True):
        with Image.open(receipt["output_path"]) as source:
            changed = sum(
                pixel != (0, 0, 0)
                for pixel in ImageChops.difference(
                    source.convert("RGB").crop(region), reference
                ).getdata()
            )
        if changed:
            raise ValueError("Protected window pixels changed")
        audit.append(
            dict(panel_id=receipt["panel_id"], source_block=block, protected_changed_pixels=changed)
        )
    (out / "report.json").write_text(
        json.dumps(
            dict(
                status="rendered",
                requests=requests,
                receipts=receipts,
                gpu=gpu,
                audit=audit,
                character_reference_sha256=sha(CHARACTER),
                semantic_verification="unverified",
                limitations=[
                    "Manually authored view and mask",
                    "Selected prior character art",
                    "One fixed camera, no verified alternate angles",
                    "No independent ballots",
                ],
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--actions", action="store_true")
    args = parser.parse_args()
    render_actions() if args.actions else main()
