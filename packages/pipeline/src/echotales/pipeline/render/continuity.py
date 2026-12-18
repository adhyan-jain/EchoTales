"""Persistent set/view contracts and exact background preservation.

Set descriptions are art direction, not newly established novel facts. A view
is a particular camera setup; a different angle needs its own plate. Only a
declared editable region may change when a plate is locked. Pixel preservation
does not establish that the foreground, perspective or action is correct.
"""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
from typing import Literal

from echotales.pipeline.storyboard.schema import Shot
from PIL import Image, ImageChops
from pydantic import BaseModel, ConfigDict, Field


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Asset(_Contract):
    path: str
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class ProtectedRegion(_Contract):
    name: str = Field(min_length=1)
    box: tuple[int, int, int, int]


class View(_Contract):
    view_id: str = Field(min_length=1)
    camera: str = Field(min_length=1)
    camera_axis: Literal["front", "three_quarter", "profile", "back"] = "front"
    camera_pitch: Literal["eye", "low", "high", "overhead"] = "eye"
    shot: Shot
    plate: Asset
    protected_regions: list[ProtectedRegion] = Field(default_factory=list)


class Set(_Contract):
    set_id: str = Field(min_length=1)
    segment_id: str
    layer: str
    available_from_block: int = Field(ge=0)
    # Never copy later source revelations into these creative decisions.
    art_direction: str = ""
    views: list[View] = Field(min_length=1)


class Binding(_Contract):
    set_id: str
    view_id: str
    editable_mask: Asset
    extract_foreground: bool = False
    # None preserves the board's visibility; [] explicitly means nobody shown.
    visible_cast: list[str] | None = None


class Contract(_Contract):
    version: Literal[1] = 1
    require_locked_backgrounds: bool = False
    sets: list[Set] = Field(default_factory=list)
    panels: dict[str, Binding] = Field(default_factory=dict)


def _asset(asset: Asset, root: Path) -> dict:
    path = (root / asset.path).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("continuity asset escapes its asset directory")
    if hashlib.sha256(path.read_bytes()).hexdigest() != asset.sha256:
        raise ValueError(f"continuity asset hash mismatch: {path.name}")
    return {"path": str(path), "sha256": asset.sha256}


def plan_continuity(board, contract_path: Path) -> dict:
    """Resolve explicit view bindings; never infer unseen room geometry."""
    contract = Contract.model_validate_json(contract_path.read_text()) if contract_path.is_file() else Contract()
    sets = {item.set_id: item for item in contract.sets}
    if len(sets) != len(contract.sets):
        raise ValueError("duplicate continuity set ID")
    segments = {segment.segment_id: segment for segment in board.segments}
    ids = {panel.panel_id for panel in board.panels}
    if contract.panels.keys() - ids:
        raise ValueError("continuity bindings reference unknown panels")
    for item in contract.sets:
        if len({view.view_id for view in item.views}) != len(item.views):
            raise ValueError("duplicate continuity view ID")
        segment = segments.get(item.segment_id)
        if (segment is None or item.layer != segment.layer.value
                or not segment.block_from <= item.available_from_block <= segment.block_to):
            raise ValueError("continuity set has invalid segment, layer or disclosure cutoff")
    panels = {}
    for panel in board.panels:
        binding = contract.panels.get(panel.panel_id)
        row = {"segment_id": panel.segment_id, "layer": panel.layer.value,
               "status": "not_applicable" if panel.shape.value == "text_only" else "unconstrained",
               "semantic_verification": "unverified", "protected": {}, "locked_background": None,
               "visible_cast": None}
        if binding:
            if panel.shape.value == "text_only":
                raise ValueError("a text-only panel cannot consume a set plate")
            item = sets.get(binding.set_id)
            if (item is None or item.segment_id != panel.segment_id or item.layer != panel.layer.value
                    or not panel.source_blocks or min(panel.source_blocks) < item.available_from_block):
                raise ValueError(f"continuity set is outside panel scope: {panel.panel_id}")
            view = next((view for view in item.views if view.view_id == binding.view_id), None)
            if view is None:
                raise ValueError("unknown continuity view")
            if panel.withheld:
                raise ValueError("locked set views require explicit concealment review; withheld panel rejected")
            visible = binding.visible_cast
            known = {member.entity_id for member in panel.cast}
            if visible is not None and (len(visible) != len(set(visible)) or set(visible) - known):
                raise ValueError("visible cast must be a unique subset of scene cast")
            plate = _asset(view.plate, contract_path.parent)
            mask = _asset(binding.editable_mask, contract_path.parent)
            with Image.open(plate["path"]) as image:
                width, height = image.size
            locked = {"plate": plate, "editable_mask": mask, "set_id": item.set_id,
                      "view_id": view.view_id, "width": width, "height": height}
            if view.protected_regions:
                locked["protected_regions"] = [region.model_dump(mode="json") for region in view.protected_regions]
            if binding.extract_foreground:
                from echotales.pipeline.runtime.model_lock import require_model_lock

                model = require_model_lock("foreground_matte")
                locked["foreground_extractor"] = {
                    "model_id": model["model_id"], "checkpoint_sha256": model["files"]["isnetis.onnx"]}
            # Validate all assets and masks before loading any GPU model.
            prepare_locked_background(locked, width, height)
            row.update(status="background_locked", set_id=item.set_id, view_id=view.view_id,
                       shot=view.shot.value, width=width, height=height, visible_cast=visible,
                       camera_axis=view.camera_axis, camera_pitch=view.camera_pitch,
                       protected={"set_camera": view.camera,
                                  **({"set_art_direction": item.art_direction} if item.art_direction else {})},
                       locked_background=locked)
        elif contract.require_locked_backgrounds and row["status"] != "not_applicable":
            raise ValueError(f"missing locked background: {panel.panel_id}")
        panels[panel.panel_id] = row
    return {"version": 1, "contract_sha256": hashlib.sha256(contract_path.read_bytes()).hexdigest()
            if contract_path.is_file() else None, "panels": panels,
            "background_locked": sum(row["status"] == "background_locked" for row in panels.values()),
            "unconstrained": sum(row["status"] == "unconstrained" for row in panels.values()),
            "semantic_verification": "unverified"}


def apply_continuity(plan: dict, continuity: dict) -> None:
    """Freeze declared views across sequence replanning; do not silently reframe a plate."""
    for entry in plan["panels"]:
        state = continuity["panels"][entry["panel_id"]]
        entry["continuity"] = {key: value for key, value in state.items()
                               if key not in {"locked_background", "protected"}}
        if state["status"] == "background_locked":
            entry["shot"] = state["shot"]
            entry["shot_reason"] = "fixed camera view from persistent set contract"
            entry["render_size"] = {"width": state["width"], "height": state["height"]}


def prepare_locked_background(spec: dict | None, width: int, height: int):
    """Pin verified bytes before GPU work; disallow implicit resize or all-edit masks."""
    if spec is None:
        return None
    if spec.get("width") != width or spec.get("height") != height:
        raise ValueError("locked background dimensions differ from the requested view")
    loaded = {}
    if spec.get("foreground_extractor"):
        from echotales.pipeline.runtime.model_lock import require_model_lock

        model = require_model_lock("foreground_matte")
        if spec["foreground_extractor"] != {
            "model_id": model["model_id"], "checkpoint_sha256": model["files"]["isnetis.onnx"]
        }:
            raise ValueError("foreground extractor differs from the frozen request")
        loaded["foreground_extractor"] = spec["foreground_extractor"]
    for key in ("plate", "editable_mask"):
        asset = spec[key]
        content = Path(asset["path"]).read_bytes()
        if hashlib.sha256(content).hexdigest() != asset["sha256"]:
            raise ValueError(f"locked background {key} hash mismatch")
        with Image.open(io.BytesIO(content)) as image:
            image.load()
            if image.size != (width, height):
                raise ValueError("locked background asset dimensions differ")
            if key == "editable_mask":
                histogram = image.histogram()
                if (image.mode != "L" or not histogram[0] or not histogram[255]
                        or any(histogram[1:255])):
                    raise ValueError("editable mask must be binary L with both locked and editable pixels")
                if histogram[0] < width * height * 0.05:
                    raise ValueError("locked background must preserve at least 5% of the view")
            loaded[key] = image.copy()
    for region in spec.get("protected_regions", []):
        x0, y0, x1, y1 = region["box"]
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            raise ValueError("protected region is outside its fixed view")
        if loaded["editable_mask"].crop((x0, y0, x1, y1)).getextrema() != (0, 0):
            raise ValueError(f"editable mask overlaps protected region: {region['name']}")
    return loaded


def composite_locked_background(generated: Image.Image, prepared: dict) -> Image.Image:
    """White mask = generated foreground; black mask = exact persistent plate."""
    if generated.size != prepared["plate"].size:
        raise ValueError("generated image dimensions differ from locked view")
    mask = prepared["editable_mask"]
    if prepared.get("foreground_extractor"):
        from echotales.pipeline.render.matting import extract_foreground

        mask, prepared["foreground_extraction"] = extract_foreground(generated, mask)
    return Image.composite(generated.convert("RGB"), prepared["plate"].convert("RGB"), mask)


def background_receipt(spec: dict | None) -> dict | None:
    if spec is None:
        return None
    return {"set_id": spec["set_id"], "view_id": spec["view_id"],
            "plate": spec["plate"], "editable_mask": spec["editable_mask"],
            "method": "cpu_matte_and_mask_composite" if spec.get("foreground_extractor") else "binary_mask_composite",
            **({"foreground_extractor": spec["foreground_extractor"]} if spec.get("foreground_extractor") else {}),
            **({"protected_regions": spec["protected_regions"]} if spec.get("protected_regions") else {}),
            "semantic_verification": "unverified"}


def audit_continuity(continuity: dict, images: dict) -> dict:
    """Check actual final pixels before export; never label semantics as verified."""
    rows = []
    for panel_id, state in continuity["panels"].items():
        if state["status"] != "background_locked":
            continue
        path = images.get(panel_id)
        if not path or not Path(path).is_file():
            rows.append({"panel_id": panel_id, "status": "failed", "reason": "missing_image"})
            continue
        spec = state["locked_background"]
        prepared = prepare_locked_background(spec, state["width"], state["height"])
        with Image.open(path) as image:
            if image.size != prepared["plate"].size:
                rows.append({"panel_id": panel_id, "status": "failed", "reason": "wrong_dimensions"})
                continue
            difference = ImageChops.difference(image.convert("RGB"), prepared["plate"].convert("RGB"))
            difference = ImageChops.multiply(
                difference, ImageChops.invert(prepared["editable_mask"]).convert("RGB"))
            count = sum(pixel != (0, 0, 0) for pixel in difference.get_flattened_data())
        rows.append({"panel_id": panel_id, "set_id": state["set_id"], "view_id": state["view_id"],
                     "status": "passed" if count == 0 else "failed",
                     "locked_region_mismatched_pixels": count,
                     "image_sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest()})
    failures = [row for row in rows if row["status"] == "failed"]
    return {"status": "failed" if failures else "passed" if rows else "not_checked",
            "scope": "exact locked background pixels only", "rows": rows,
            "critical_failures": failures, "unconstrained_panels": continuity["unconstrained"],
            "semantic_verification": "unverified"}
