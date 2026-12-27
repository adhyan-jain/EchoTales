"""Editable novel-wide look and material culture for the comic route."""

import json
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile

from echotales.pipeline import paths
from echotales.pipeline.bible.world_profile import load_or_induce_world_profile
from echotales.pipeline.bible.world_style import _claim_values, _visual_phrase, split_approved_style

_LOOK_FIELDS = ("medium", "line", "shading", "palette")


def sheet_path(root: Path, novel: str) -> Path:
    return paths.novel_root(novel, data_root=root) / "style_sheet.json"


def load(path: Path, *, require_look: bool = False) -> dict:
    try:
        sheet = json.loads(path.read_text())
        if not isinstance(sheet["period"], str) or not sheet["period"].strip():
            raise ValueError("period must be a nonempty phrase")
        for field in ("dress", "buildings", "objects"):
            if not isinstance(sheet.setdefault(field, ""), str):
                raise ValueError(f"{field} must be text")
        look = sheet.get("look", {})
        if isinstance(look, str):
            look = {"medium": look}
        if not isinstance(look, dict):
            raise ValueError("look must be text or an object")
        for field in _LOOK_FIELDS:
            if not isinstance(look.setdefault(field, ""), str):
                raise ValueError(f"look.{field} must be text")
        sheet["look"] = look
        if require_look and not any(look[field].strip(" .\t\r\n") for field in _LOOK_FIELDS):
            raise ValueError("write a look or supply --style-file")
    except FileNotFoundError:
        raise SystemExit(f"No world profile or style sheet. Write {path} with the novel's look and period.") from None
    except (ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f"Invalid style sheet {path}: {exc}") from None
    return sheet


def ensure(path: Path, store, novel: str, client) -> None:
    if path.exists():
        load(path)
        return
    profile = load_or_induce_world_profile(store, novel, allow_inference=True, client=client)
    world = profile.payload.world_setting
    if world is None:
        load(path)
        return
    visual = profile.payload.visual_style
    override = store.get_style_override(novel)
    look = dict(zip(_LOOK_FIELDS, ("painterly webtoon artwork", _visual_phrase(visual, "line_weight"),
                                  _visual_phrase(visual, "shading"), _visual_phrase(visual, "palette")), strict=True))
    if override:
        approved, _ = split_approved_style(override["text"])
        look = dict.fromkeys(_LOOK_FIELDS, "") | {
            "medium": approved.get("lead", approved.get("medium", "")), "palette": approved.get("palette", ""),
        }
    sheet = {
        "look": look,
        "period": world.real_world_analogue.value,
        "dress": ", ".join(_claim_values(world, "dress", limit=3)),
        "buildings": ", ".join(_claim_values(world, "architecture", limit=3)),
        "objects": ", ".join(_claim_values(world, "everyday_objects", limit=3)),
        "made_from": {"world_profile": profile.digest, **({"style_override": override["hash"]} if override else {})},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    # Publish a complete sheet without replacing edits or a sheet another reader just made.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent) as temp:
        json.dump(sheet, temp, ensure_ascii=False, indent=2)
        temp.write("\n")
        temp.flush()
        with suppress(FileExistsError):
            path.hardlink_to(temp.name)


def look_text(sheet: dict) -> str:
    look = ", ".join(sheet["look"][key].rstrip(".") for key in _LOOK_FIELDS if sheet["look"][key])
    return f"{look}." if look else ""


def world_line(sheet: dict) -> str:
    return f"{sheet['period']} setting."
