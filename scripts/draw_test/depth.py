"""A shot's boxes as a depth layout guide, built on the shipped mannequin renderer (head and torso only).

plan_spatial and blocking_from_panel place people in fixed left/centre/right slots and cannot take a box, so the
blocking is built here. Not in the guide: arms, raised fists, swords, front against back (the two look alike in depth).
"""

from __future__ import annotations

import math
import tempfile

import common  # first: it puts this branch's packages on the path
import numpy as np
from echotales.pipeline.storyboard.blocking_3d import (
    ActorBlock3D,
    BlockingSpec3D,
    render_blocking_maps,
)
from PIL import Image, ImageDraw

# Profiles are turned 60, not 90: the mannequin has no body depth, and at 90 its torso was thinner than its head.
YAW = {"viewer": 0, "down": 0, "away": 180, "left": -60, "right": 60,
       "three quarters left": -45, "three quarters right": 45}
_TOP, _FEET, _FACE, _HEAD, _WAIST = 1.80, 0.0, 0.24, 0.45, 0.85  # metres: figure height, and how much a close box holds
_Z, _EYE = 2.5, 1.38  # one mid distance so every figure has contrast over the background; the renderer's eye height
# At this focal length the renderer's head radius (120/z px) is 0.12 m on the figure at any distance.
_FOCAL = 1000.0
_LEG = int(255 - _Z / 6.5 * 210) - 12  # the renderer's torso grey at _Z


def holds(draw: str, entry: dict, width: int, height: int) -> float:
    """Metres of the body, from the top of the head, that the box stands for. The boxes of close shots are not whole
    bodies: the shot's words say which, or a box that is wide for a person and runs off the bottom."""
    words = draw.lower()
    x0, y0, x1, y1 = entry["box"]
    if entry["pose"] == "face":
        return _FACE
    if words.startswith("close on his face"):
        return _HEAD
    wide_bust = y1 > 1 and (x1 - x0) * width > 0.6 * (y1 - y0) * height
    if words.startswith("waist-up") or "over the shoulder" in words or wide_bust:
        return _WAIST
    return _TOP - _FEET


def figure(entry: dict, draw: str, width: int, height: int) -> np.ndarray:
    """One person, head top at the top of the box. Drawn on a canvas sized so the renderer sees them at _Z metres,
    then resized: its head radius and near limit are in fixed pixels, so big and tiny figures break otherwise."""
    x0, y0, x1, y1 = entry["box"]
    portion = holds(draw, entry, width, height)
    per_metre = (y1 - y0) * height / portion
    scale = _FOCAL / (_Z * per_metre)
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    per = _FOCAL / _Z
    actor = ActorBlock3D(entry["who"], x=((x0 + x1) / 2 - 0.5) * w / per, z_depth=_Z,
                         y_ground=_EYE - _TOP + (0.52 - y0) * h / per, yaw_deg=YAW[entry["facing"]])
    with tempfile.TemporaryDirectory() as tmp:
        path, _ = render_blocking_maps(BlockingSpec3D("p", w, h, focal_length=_FOCAL, actors=[actor]), tmp)
        image = Image.open(path).resize((width, height), Image.Resampling.BILINEAR)
    if portion == _TOP - _FEET and "sitting" not in entry["pose"]:
        # The renderer paints nothing below the hips, which left the lower half of a full figure's box empty.
        pen, mid = ImageDraw.Draw(image), (x0 + x1) / 2 * width
        turn = abs(math.cos(math.radians(YAW[entry["facing"]])))
        for side in (-1, 1):
            pen.line([(mid + side * 0.12 * turn * per_metre, y0 * height + (_TOP - 0.96) * per_metre),
                      (mid + side * 0.14 * turn * per_metre, y1 * height)],
                     fill=_LEG, width=max(2, round(0.16 * per_metre)))
    return np.asarray(image)


def guide(shot: dict) -> Image.Image:
    width, height = common.SIZES[shot["shape"]]
    layers = [figure(entry, shot["draw"], width, height) for entry in shot["boxes"]]
    return Image.fromarray(np.maximum.reduce(layers)).convert("RGB")


def contact_sheet() -> None:
    """Every boxed shot's guide with its boxes outlined in red, to check by eye."""
    cells = []
    for scene in common.SCENES:
        for shot in common.load(scene)["shots"]:
            if not shot["boxes"]:
                continue
            image = guide(shot)
            pen = ImageDraw.Draw(image)
            for entry in shot["boxes"]:
                x0, y0, x1, y1 = entry["box"]
                pen.rectangle([x0 * image.width, y0 * image.height, x1 * image.width, y1 * image.height],
                              outline=(255, 0, 0), width=6)
            image.thumbnail((380, 380))
            cell = Image.new("RGB", (400, 420), "white")
            cell.paste(image, ((400 - image.width) // 2, 40))
            label = ImageDraw.Draw(cell)
            label.text((6, 4), f"{scene} {shot['n']} {shot['shape']}", fill="black")
            label.text((6, 20), "; ".join(f"{b['who']}: {b['facing']}" for b in shot["boxes"])[:62], fill="black")
            cells.append(cell)
    sheet = Image.new("RGB", (400 * 6, 420 * math.ceil(len(cells) / 6)), "black")
    for i, cell in enumerate(cells):
        sheet.paste(cell, (400 * (i % 6) + 1, 420 * (i // 6) + 1))
    sheet.save(common.HERE / "depth_contact.png")
    print(f"{len(cells)} guides in {common.HERE / 'depth_contact.png'}")


if __name__ == "__main__":
    contact_sheet()
