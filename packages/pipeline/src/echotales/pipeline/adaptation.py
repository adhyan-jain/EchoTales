"""Resumable storyboard adaptation using the unified rendering contract."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from contextlib import suppress
from itertools import pairwise
from pathlib import Path

from echotales.pipeline import paths
from echotales.pipeline.persistence import atomic_write as _atomic_write
from echotales.pipeline.render.anchor import PERFORMER_PORTRAIT
from echotales.pipeline.runtime.render_pool import (
    prepare_render,
    release_render,
    render,
    render_stage,
)
from echotales.pipeline.runtime.render_pool import stop_worker as _stop_gpu_worker
from echotales.pipeline.storyboard.sequence import plan_sequence
from echotales.worker_budget import admit


def _prompt_token_limit(backend: str) -> int:
    """Usable prompt tokens per backend: headroom under 512 for klein/zimage/stub, CLIP-75 otherwise (Spec 12)."""
    from echotales.pipeline.persona.prompt import CLIP_TOKEN_LIMIT

    return 440 if backend in ("klein", "zimage", "stub") else CLIP_TOKEN_LIMIT - 2


def _render_dimensions(backend, aspect, state):
    from echotales.pipeline.workers_local import fit_size

    if state["locked_background"]:
        return state["width"], state["height"]
    # 1280x704 and 704x1280 on Z-Image peaked at 7,175 MiB of 8,188 and hold more detail.
    if backend == "zimage":
        dimensions = {"16:9": (1280, 704), "9:16": (704, 1280), "2:3": (768, 1152)}
    else:
        dimensions = {"16:9": (1024, 576), "9:16": (576, 1024), "2:3": (512, 768)}
    return fit_size(*dimensions[aspect])


def _zimage_token_counter(root=None):
    from echotales.pipeline.render.coverage import chat_template_tokens
    from echotales.pipeline.workers_zimage import MAX_TOKENS, load_tokenizer

    tokenizer = load_tokenizer(Path(root) if root else None)
    headroom = MAX_TOKENS - _prompt_token_limit("zimage")

    def count(prompt):
        raw = len(tokenizer(prompt, add_special_tokens=False, truncation=False)["input_ids"])
        # Keep the 440-token content budget and account for the real wrapper before dispatch.
        return max(raw, chat_template_tokens(tokenizer, prompt, thinking=True) - headroom)

    return count


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _known_names(board, store) -> set[str]:
    """Collect character names from board cast and store selves for caption grounding."""
    names: set[str] = set()
    for seg in board.segments:
        for member in seg.present_cast:
            if isinstance(member.name, str) and member.name.strip():
                names.add(member.name.strip())
    for panel in board.panels:
        for member in panel.cast:
            if isinstance(member.name, str) and member.name.strip():
                names.add(member.name.strip())
    if store is not None and hasattr(store, "all_selves"):
        for entity in store.all_selves(board.novel_id):
            label = getattr(entity, "canonical_label", "")
            if isinstance(label, str) and label.strip():
                names.add(label.strip())
    return names


def _n_blocks_by_chapter(board, store) -> dict[float, int]:
    """Fetch block counts for chapters referenced by board segments."""
    out: dict[float, int] = {}
    if store is None or not hasattr(store, "get_chapter"):
        return out
    for ch_num in {seg.chapter for seg in board.segments}:
        chapter = store.get_chapter(board.novel_id, ch_num)
        if chapter is not None and getattr(chapter, "blocks", None):
            out[ch_num] = len(chapter.blocks)
    return out


def _has_narration_captions(board) -> bool:
    """True when any narration letter already carries display_text or display_omit."""
    from echotales.pipeline.storyboard.schema import LetterKind

    return any(
        letter.kind == LetterKind.NARRATION and (letter.display_text is not None or letter.display_omit)
        for panel in board.panels
        for letter in panel.letters
    )


def _narrated_positions(board):
    # A recovered board already contains these positions. Hash its final positions so CLI recovery
    # and adaptation agree regardless of which call assigned them.
    return {
        seg.segment_id: {"story_pos": seg.story_pos, "story_pos_source": seg.story_pos_source}
        for seg in board.segments if seg.story_pos_source == "narrated_in_place"
    }


def _chapter_source_blocks(chapter):
    return {block.index: block.text for block in chapter.blocks if block.block_type.is_story_content} if chapter else {}


def _group_office_labels(board, store, chapter, visible_cast):
    from echotales.core.enums import TargetKind
    from echotales.core.store import normalize_office_type
    from echotales.pipeline.bible.references import resolve_panel_coordinates
    from echotales.pipeline.resolve.office_proposals import _OfficeEntities
    from echotales.pipeline.storyboard.group_evidence import group_office_candidates

    lookup = getattr(store, "get_promoted_office_holders", None)
    if not callable(lookup) or chapter is None or int(board.chapter) != board.chapter:
        return {}

    labels = {}
    entities = None
    for panel, segment, entity_id, owner, role in group_office_candidates(board, _chapter_source_blocks(chapter)):
        visible = visible_cast[panel.panel_id]
        if visible is not None and entity_id not in visible:
            continue
        coords = resolve_panel_coordinates(board, segment, panel, chapter)
        if coords is None:
            continue
        position, cutoff, _ = coords
        if entities is None:
            entities = _OfficeEntities(store, board.novel_id)
        factions = entities.matches(owner, TargetKind.ORGANIZATION, position, cutoff)
        if len(factions) == 1 and lookup(
            board.novel_id, next(iter(factions)), normalize_office_type(role),
            position=position, knowledge_pos=cutoff, group_only=True,
        ):
            # Office membership warrants the collective label. Presence and references come from the board.
            labels.setdefault(panel.panel_id, {})[entity_id] = f"the {owner} {role}"
    return labels


def _cast_roster(board, data_root, source_key):
    from echotales.pipeline.render.cast_roster import load_cast_roster

    return load_cast_roster(paths.novel_root(board.novel_id, data_root=data_root)
                            / "render_facts" / f"ch{board.chapter:g}.cast.json", source_key)


def _adaptation_digest(board, *, data_root, source_key, quality, backend, source_metadata,
                       rendering_dependency, caption_receipts_digest=None, world_profile_digest=None,
                       style_override_hash=None, store=None, chapter=None):
    """One cache identity shared by CLI recovery and actual adaptation."""
    from echotales.pipeline.render.continuity import plan_continuity

    continuity = plan_continuity(
        board, paths.novel_root(board.novel_id, data_root=data_root) / "continuity" / f"ch{board.chapter:g}.json"
    )
    from echotales.pipeline.render.facts import plan_render_facts

    visible_cast = {pid: row['visible_cast'] for pid, row in continuity['panels'].items()}
    facts = plan_render_facts(
        board, paths.novel_root(board.novel_id, data_root=data_root) / 'render_facts' / f'ch{board.chapter:g}.json',
        source_key, visible_cast,
    )
    if facts['sha256']:
        continuity['render_facts'] = facts
        for panel_id, clauses in facts['panels'].items():
            continuity['panels'][panel_id]['protected'].update(clauses)
    # Include caption receipts digest even when stub mode keeps text unchanged so resume
    # never mixes captioned and uncaptioned runs; include narrated-in-place digest so
    # chapter block-count changes invalidate stale reference caches.
    office_labels = _group_office_labels(board, store, chapter, visible_cast)
    _, roster_hash = _cast_roster(board, data_root, source_key)
    digest = _digest({"rendering_dependency": rendering_dependency, "schema": 1,
                      "board": board.model_dump(mode="json"), "source": source_key,
                      "quality": quality, "backend": backend, "source_metadata": source_metadata,
                      "continuity": continuity, "caption_receipts_digest": caption_receipts_digest,
                      "story_pos_digest": _digest(_narrated_positions(board)),
                      "world_profile_digest": world_profile_digest, "style_override_hash": style_override_hash,
                      "group_office_labels": office_labels,
                      **({"cast_roster": roster_hash} if roster_hash else {})})
    return digest, continuity, office_labels



def _render_dependency_digest(backend, integrity=None):
    """Invalidate cached pixels when executable rendering code or model pins change."""
    from echotales.pipeline.render.engine import renderer_spec

    package = Path(__file__).parent
    files = [Path(__file__), package / "storyboard/sequence.py", package / "storyboard/scene_objects.py"]
    files.append(package / "storyboard/group_evidence.py")
    files.extend(sorted(package.glob("workers*.py")))
    files.extend(sorted((package / "render").glob("*.py")))
    files.extend(sorted((package / "bible").glob("*.py")))
    files.append(package / "persona/prompt.py")
    files.extend(sorted((package / "runtime").glob("*.py")))
    payload = {
        "backend": renderer_spec(backend),
        "code": {str(path.relative_to(package)): hashlib.sha256(path.read_bytes()).hexdigest()
                 for path in files},
    }
    # Plan-only saves a receipt placeholder without hashing model pins. CLI resume must use
    # the same dependency identity when loading that placeholder from disk.
    if integrity is not None and integrity.get("status") != "not_checked" and backend != "stub":
        root = Path(integrity["root"]) if integrity.get("root") else None
        if root is not None and (root / "manifest.json").is_file():
            manifest = json.loads((root / "manifest.json").read_text())
            payload["model_files"] = sorted(
                (row["path"], row["sha256"]) for row in manifest["files"]
            )
        else:
            # Z-Image admission checks these immutable pins directly.
            from echotales.pipeline.runtime.admission import Z_HASHES

            payload["model_files"] = Z_HASHES if backend == "zimage" else {}
    return _digest(payload)


def _write(path, value):
    _atomic_write(path, json.dumps(value, indent=2, ensure_ascii=False))


def _write_text(path, value):
    _atomic_write(path, value)


def verify_source(board, store, data_root, source_metadata=None):
    """Require the director's cached source fingerprint to match the current store."""
    if store is None:
        raise ValueError("source verification requires a chapter store")
    from echotales.pipeline.storyboard.director import _stage_scenes, cache_key
    from echotales.pipeline.storyboard.inputs import load_chapter

    if source_metadata is None:
        path = paths.storyboard_path(board.novel_id, board.chapter, data_root=data_root)
        meta_path = path.with_suffix(".meta.json")
        if not path.is_file() or not meta_path.is_file():
            raise ValueError("missing cached storyboard or source metadata")
        from echotales.pipeline.storyboard.schema import Storyboard

        cached = Storyboard.model_validate_json(path.read_text(encoding="utf-8"))
        if cached != board:
            raise ValueError("storyboard differs from verified cached storyboard")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    else:
        meta = source_metadata
        if meta.get("model") != board.model_id:
            raise ValueError("storyboard model does not match source metadata")
    inp = load_chapter(store, board.novel_id, board.chapter)
    if not inp.blocks or meta.get("cache_key") != cache_key(
        inp, meta.get("model", ""), _stage_scenes(store, inp, None)
    ):
        raise ValueError("storyboard source is missing or stale")
    from echotales.pipeline.storyboard.source_validation import source_link_failures

    failures = source_link_failures(board, inp)
    if failures:
        raise ValueError("storyboard source verification failed: " + "; ".join(failures))
    return meta["cache_key"]


def automatic_cache_rejection(board, metadata):
    """Explain why an automatically selected Qwen storyboard cannot be reused."""
    from echotales.pipeline.storyboard.production import DIGEST, MODEL
    from echotales.pipeline.storyboard.prompts import BEHAVIOR_VERSION

    model = str(board.model_id or '').lower()
    if model.startswith('qwen') and (
        not isinstance(metadata, dict)
        or metadata.get('model') != MODEL
        or metadata.get('model_digest') != DIGEST
        or metadata.get('quantization') != 'Q4_K_M'
        or metadata.get('production_safe') is not True
        or metadata.get('behavior_version') != BEHAVIOR_VERSION
    ):
        return 'automatic Qwen storyboard lacks the current production-safe behavior and checkpoint markers'
    return None


def _automatic_candidate_safe(candidate, store, data_root):
    from echotales.pipeline.storyboard.schema import Storyboard

    try:
        board = Storyboard.model_validate_json((candidate / 'storyboard.json').read_text(encoding='utf-8'))
        metadata = json.loads((candidate / 'storyboard.meta.json').read_text(encoding='utf-8'))
        if automatic_cache_rejection(board, metadata) is not None:
            return False
        verify_source(board, store, data_root, metadata)
        return True
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _render(requests, backend):
    from echotales.pipeline.render.engine import render_batch

    if backend == "stub":
        return render_batch(requests, backend=backend), None
    if not requests:
        return [], None
    return render(requests, backend)


def _embedding_worker(image_paths, connection):
    try:
        from echotales.pipeline.render.feedback import embed_batch
        from echotales.pipeline.runtime.admission import gpu_session

        with gpu_session() as measurements:
            features = embed_batch(image_paths)
        connection.send(("ok", features, measurements))
    except Exception as exc:
        message = str(exc)
        # Only explicitly missing local model files are optional. Resource,
        # placement, admission and malformed output errors must fail the run.
        missing = message == "CLIP config is not available in the local cache" or (
            isinstance(exc, OSError)
            and ("local_files_only" in message or "couldn't find" in message.lower())
            and "out of memory" not in message.lower()
        )
        connection.send(("missing" if missing else "error", message, None))
    finally:
        connection.close()


def _embed(image_paths):
    import multiprocessing

    if not image_paths:
        return [], None, None
    release_render()
    admit()
    ctx = multiprocessing.get_context("spawn")
    receiver, sender = ctx.Pipe(duplex=False)
    worker = ctx.Process(target=_embedding_worker, args=(image_paths, sender))
    worker.start()
    sender.close()
    try:
        try:
            if not receiver.poll(1800):
                worker.terminate()
                raise RuntimeError("embedding worker timed out")
            status, value, measurements = receiver.recv()
        except EOFError as exc:
            raise RuntimeError("embedding worker exited without a result") from exc
    finally:
        receiver.close()
        _stop_gpu_worker(worker)
    if worker.exitcode != 0:
        raise RuntimeError(f"embedding worker failed (exit {worker.exitcode})")
    if status == "missing":
        return [], None, value
    if status != "ok":
        raise RuntimeError(f"embedding worker failed: {value}")
    return value, measurements, None


def _valid_feature(feature, digest):
    import math

    if not isinstance(feature, dict) or feature.get("image_sha256") != digest:
        return False
    vector = feature.get("vector")
    return (
        isinstance(feature.get("model"), str)
        and bool(feature["model"])
        and isinstance(feature.get("revision"), str)
        and bool(feature["revision"])
        and isinstance(vector, list)
        and bool(vector)
        and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for v in vector
        )
        and any(v != 0 for v in vector)
    )


def _version_candidates(base):
    candidates = [
        p
        for p in base.glob("v*")
        if re.fullmatch(r"v[0-9]+(?:_[A-Za-z0-9._-]+)?", p.name)
    ]
    return sorted(candidates, key=lambda p: int(p.name[1:].split("_", 1)[0]), reverse=True)


_CONCEALED_FACE = re.compile(
    r"\b(?:back(?:s|wards)?|rear(?:[- ]facing| view)?|turned away|facing away|faceless|mask(?:ed)?|"
    r"hood(?:ed)?|silhouette|obscur(?:ed|es)|hidden|conceal(?:ed)?)\b", re.I,
)
_OFF_CAMERA = re.compile(r"\b(?:off[- ]?(?:camera|screen)|out(?:side)? (?:of )?(?:the )?(?:frame|shot|view))\b", re.I)


def _face_anchor_skip_reason(panel, quality, backend):
    from echotales.pipeline.storyboard.schema import Shape

    if backend != "zimage":
        return "backend_does_not_use_zimage_anchor"
    if quality != "high":
        return "anchor_requires_high_quality"
    if panel.withheld:
        return "identity_withheld"
    if panel.shape == Shape.TEXT_ONLY:
        return "text_only"
    if panel.invented or not panel.cast or any(member.invented for member in panel.cast):
        return "requires_known_visible_cast"
    if len({member.entity_id for member in panel.cast}) != len(panel.cast):
        return "ambiguous_visible_cast"
    if _CONCEALED_FACE.search(" ".join((panel.visual, panel.camera_axis, panel.camera_pitch))):
        return "face_may_be_concealed"
    return None


def _plan_face_anchors(
    panel, entry, reference_info, spatial, *, quality, backend, token_counter=None, absent=None, performers=None,
    facts=None,
):
    """Carry visible identities through detector assignment, even if only one has a reference.

    V3 detailed faces in wide and medium shots. RI chapter 1 shipped zero
    anchor applications across 64 panels, so shot labels and face words
    cannot gate a face the detector can actually identify.
    """
    if reason := _face_anchor_skip_reason(panel, quality, backend):
        return {"applied": False, "reason": reason, "conditioning_mode": "prompt_only"}

    slots = {actor["entity_id"]: actor["position"] for actor in spatial["blocking"]["actors"]
             if actor["position_source"] == "visual"}
    actors = []
    for i, member in enumerate(panel.cast):
        # The board can predate a body split; only the disclosure-scoped audit
        # can authorize a different body for this actor's approved face.
        persona_id = next((event["to"] for event in reference_info.get("audit", [])
                           if event.get("reason") == "persona_repinned"
                           and event.get("self_id") == member.entity_id
                           and event.get("from") == member.persona_id), member.persona_id)
        actor = {"index": i, "self_id": member.entity_id, "persona_id": persona_id,
                 "position": slots.get(member.entity_id)}
        if performer := (performers or {}).get(member.entity_id):
            actors.append(actor | performer)
            continue
        eligible = [ref for ref in reference_info.get("face_anchors", [])
                    if ref["self_id"] == member.entity_id
                    and (persona_id is None or ref["persona_id"] == persona_id)]
        if len(eligible) == 1:
            ref = eligible[0]
            actor.update({key: ref[key] for key in ("persona_id", "asset_id", "path", "sha256", "source_type")})
            actor["prompt"] = _face_prompt(panel, member, entry, reference_info, ref["traits"], token_counter, absent=absent,
                                           facts=(facts or {}).get(member.entity_id, ()))
        actors.append(actor)
    planned = any(actor.get("prompt") for actor in actors)
    reason = "no_approved_reference"
    if planned:
        reason = ("approved_scoped_faces" if any(a.get("path") and a.get("source_type") != PERFORMER_PORTRAIT
                                                for a in actors) else PERFORMER_PORTRAIT)
    return {"planned": planned, "actors": actors, "reason": reason,
            "conditioning_mode": "zimage_face_anchors" if planned else "prompt_only"}


def _expressive(performer, expression):
    """The portrait keeps identity neutral; the panel's crop is redrawn with this beat's own expression, or every
    refined face would return to the portrait's blank look."""
    return performer | {"prompt": f"{performer['prompt']}, {expression}"} if expression else performer


_BODY_PART = re.compile(r"\b(eyes?|hands?|palms?|fists?|fingers?|lips?|mouth|forehead|brows?|feet|foot|wrists?)\b", re.I)
_CLOSEUP = re.compile(r"\b(?:extreme[- ]close|close(?:[- ]up)?|insert)\b", re.I)
_BODY_SUBJECT = re.compile(
    r"^\s*(?:(?:extreme[- ]|tight )?close[- ]up(?: of)?\s+)?"
    r"(?:(?:the|a|an|his|her|their|its|one|\w+(?:'s|’s))\s+)*"
    r"(eyes?|hands?|palms?|fists?|fingers?|lips?|mouth|forehead|brows?|feet|foot|wrists?)\b",
    re.I,
)
_DRESSED_PERSON = re.compile(r"\b(?:robes?|cloth\w*|fabric|folds|embroider\w*|sash\w*|crowns?|hair|faces?|facial|skin|"
                             r"proportions|figures?|anatomy|costumes?|garments?|dress\w*|suits?|coats?|uniforms?|wear\w*)\b", re.I)


def _object_lead(lead):
    """A style lead describes people and their clothes; led by it, 5 of 5 RI ch1 object close-ups drew a whole person."""
    kept = [clause.strip() for clause in re.split(r"[,;:.]", lead) if clause.strip() and not _DRESSED_PERSON.search(clause)]
    return ", ".join(kept)


def _object_shot(visual):
    part = _BODY_PART.search(re.split(r"[,.;]", visual, maxsplit=1)[0])
    subject = f"a person's {part[1].casefold()}" if part else "one object"
    return f"extreme close-up of {subject} alone, filling the whole frame, the background a soft blur"


def _is_body_part_closeup(purpose, shot: str, visual: str) -> bool:
    """Body-part close-ups carry no place clause or the renderer paints the street across the face or skin."""
    if _BODY_SUBJECT.search(shot):
        return True
    lead = re.split(r"[,.;]", visual, maxsplit=1)[0]
    is_close = getattr(purpose, "value", purpose) == "insert" or bool(_CLOSEUP.search(shot))
    return is_close and bool(_BODY_SUBJECT.search(lead))


PLATE_CONTROL_SCALE = 0.38


def _place_plate_key(place: str, lighting: str) -> tuple[str, str, str] | None:
    """Key a chapter background plate by normalized place and light so lighting shifts never share one plate."""
    p = " ".join((place or "").split()).casefold()
    if not p:
        return None
    light = " ".join((lighting or "").split()).casefold()
    return p, light, _digest({"place": p, "lighting": light})[:16]


def _plate_time_of_day(lighting: str) -> str:
    low = (lighting or "").casefold()
    if any(w in low for w in ("night", "lantern", "candle", "moon", "lamp", "torch", "dark")):
        return "night"
    if any(w in low for w in ("dusk", "dawn", "sunset", "sunrise", "twilight", "amber")):
        return "dusk"
    return "day"


def _plate_depth_b64(plate_path: Path) -> str | None:
    """Return a base64 grayscale depth map for an empty plate when local Depth Anything weights exist."""
    import base64
    import io

    import numpy as np
    from echotales.pipeline.comic.parallax import DEPTH_WEIGHTS, DepthAnythingSmall
    from PIL import Image

    if not DEPTH_WEIGHTS.is_dir():
        return None
    depth = DepthAnythingSmall().depth(Image.open(plate_path).convert("RGB"))
    png = io.BytesIO()
    Image.fromarray((np.clip(depth, 0.0, 1.0) * 255).astype(np.uint8), mode="L").save(png, format="PNG")
    return base64.b64encode(png.getvalue()).decode("ascii")


def _build_chapter_plates(
    board, render_board, plan, scene_frames, continuity, *, out: Path, backend: str, render, receipt_matches,
):
    """Draw one empty background plate per (place, light) shared by two or more eligible drawn panels."""
    from echotales.core.models import LocationBibleEntry
    from echotales.pipeline.assets.location import build_location_prompt

    groups: dict[str, dict] = {}
    for panel, entry in zip(render_board.panels, plan["panels"], strict=True):
        if panel.shape.value == "text_only":
            continue
        if getattr(panel.purpose, "value", panel.purpose) == "insert" and not panel.cast:
            continue
        shot_text = str(entry.get("shot") or panel.shot.value).replace("_", " ")
        if _is_body_part_closeup(panel.purpose, shot_text, panel.visual):
            continue
        frame = scene_frames.get(panel.panel_id)
        place = (
            frame.place_clause if (frame and frame.place is not None)
            else str(entry.get("protected", {}).get("place") or "")
        ).strip()
        if not place:
            continue
        lighting = str(entry.get("lighting") or "").strip()
        key_parts = _place_plate_key(place, lighting)
        if key_parts is None:
            continue
        _, _, key_hash = key_parts
        group = groups.setdefault(key_hash, {
            "key": key_hash,
            "place": place,
            "lighting": lighting,
            "panels": [],
            "size": _render_dimensions(backend, entry["aspect_ratio"], continuity["panels"][panel.panel_id]),
        })
        group["panels"].append(panel.panel_id)

    shared = {k: g for k, g in groups.items() if len(g["panels"]) >= 2}
    if not shared:
        return {}, {}

    plate_dir = out / "location_plates"
    plate_dir.mkdir(parents=True, exist_ok=True)
    requests = []
    ordered_keys = []
    for key_hash in sorted(shared):
        group = shared[key_hash]
        loc = LocationBibleEntry(
            location_id=f"ch{board.chapter:g}:{key_hash}",
            canonical_name=group["place"],
            description=group["lighting"],
        )
        prompt = build_location_prompt(loc, time_of_day=_plate_time_of_day(group["lighting"]))
        width, height = group["size"]
        path = plate_dir / f"{key_hash}.png"
        seed = int(_digest({"plate": key_hash, "prompt": prompt})[:8], 16)
        requests.append({
            "panel_id": f"plate:{key_hash}",
            "prompt": prompt,
            "protected": {"location": group["place"]},
            "output_path": str(path),
            "width": width,
            "height": height,
            "seed": seed,
            "references": [],
            "anchor": False,
        })
        ordered_keys.append(key_hash)

    receipts, _ = render(requests, backend)
    plates: dict[str, dict] = {}
    panel_plates: dict[str, dict] = {}
    for key_hash, req, receipt in zip(ordered_keys, requests, receipts, strict=True):
        path = Path(req["output_path"])
        if not path.is_file() or not receipt_matches(receipt, req, backend):
            continue
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        group = shared[key_hash]
        record = {
            "key": key_hash,
            "place": group["place"],
            "lighting": group["lighting"],
            "path": str(path),
            "sha256": sha,
            "panels": list(group["panels"]),
            "depth_b64": _plate_depth_b64(path),
        }
        plates[key_hash] = record
        for pid in group["panels"]:
            panel_plates[pid] = record
    return plates, panel_plates


_NATURAL_HAIR_SHADES = {
    "red": "dark auburn-red",
    "crimson": "deep muted crimson",
    "blue": "dark slate-blue",
    "green": "dark muted olive-green",
    "purple": "dark muted plum",
    "violet": "dark muted violet",
    "pink": "muted dusty rose",
    "orange": "muted copper-ginger",
    "yellow": "muted dark honey-blonde",
    "cyan": "dark muted teal",
    "teal": "dark muted teal",
}
_HAIR_GLOW = re.compile(r"\b(?:glow\w*|luminescen\w*|neon|radiat\w*|flam(?:e|es|ing)|blaz(?:e|es|ing))\b", re.I)
_HAIR_MODIFIER = r"(?:dark|deep|muted|pale|soft|dull|auburn|chestnut|copper|russet|slate|olive|plum|dusty|ash|faded|bright)"
_HAIR_COLOURS = "|".join(_NATURAL_HAIR_SHADES)
_HAIR_NOUN = re.compile(
    rf"(?<!-)\b(?<!\w)(?P<colour>{_HAIR_COLOURS})(?P<sep>\s+|-)?"
    rf"(?P<noun>hair(?:ed)?|beard|moustaches?|mustaches?|braids?|locks)\b",
    re.I,
)
_HAIR_FIELD = re.compile(
    rf"\b(hair(?:[ _]colou?r)?\s*:\s*)(?P<colour>{_HAIR_COLOURS})\b",
    re.I,
)


def _natural_hair_colour(text: str, source_text: str = "") -> str:
    """Word bare vivid hair colours as natural shades so diffusion does not draw them neon unless the text glows."""
    if not text or _HAIR_GLOW.search(text) or _HAIR_GLOW.search(source_text):
        return text

    def replace_noun(match: re.Match[str]) -> str:
        before = text[:match.start()]
        if re.search(rf"\b{_HAIR_MODIFIER}[\s-]+$", before, re.I):
            return match.group(0)
        shade = _NATURAL_HAIR_SHADES[match["colour"].casefold()]
        sep = match["sep"] or " "
        return f"{shade}{sep}{match['noun']}"

    def replace_field(match: re.Match[str]) -> str:
        return f"{match.group(1)}{_NATURAL_HAIR_SHADES[match['colour'].casefold()]}"

    return _HAIR_FIELD.sub(replace_field, _HAIR_NOUN.sub(replace_noun, text))


_EYE_GLOW_REAL = re.compile(
    r"\b(?:glow\w*|luminescen\w*|radiat\w*|emits?\s+light|lit\s+from\s+within|pale\s+fire)\b",
    re.I,
)
_EYE_FIGURATIVE = re.compile(
    r"\b(?:(?:gleam|shin|glint)(?:ing)\s+(?:(?:\w+\s+){0,1})?eyes?|eyes?\s+(?:(?:gleam|shin|glint)(?:s|ed|ing)?|shine[sd]?))\b",
    re.I,
)


def _natural_eye_gaze(text: str, source_text: str = "") -> str:
    """Turn figurative gleaming/shining eyes into a sharp, lit gaze unless the text states a real glow."""
    if not text or _EYE_GLOW_REAL.search(text) or _EYE_GLOW_REAL.search(source_text):
        return text
    return _EYE_FIGURATIVE.sub("a sharp, lit gaze", text)


_KOWTOW = re.compile(r"\b(?:a\s+deep\s+)?kowtow(?:s|ed|ing)?\b", re.I)


def _explicit_kowtow(text: str) -> str:
    """Spell out kowtow as kneeling with the forehead pressed to the floor so diffusion never draws a standing bow."""
    if not text or not _KOWTOW.search(text):
        return text
    return _KOWTOW.sub("kneeling with the forehead pressed to the floor", text)


def _name_once(protected: dict, label: str, keys: set[str]) -> None:
    """One person is named once: RI ch1 p033 named one man four ways and Z-Image drew him twice."""
    name = re.escape(label)
    if re.search(rf"(?<!\w){name}(?!\w)", protected.get("actor_action") or protected.get("visual", ""), re.I):
        protected.pop("cast", None)
        protected.pop("visibility", None)
    for key in keys & protected.keys():
        protected[key] = re.sub(rf"^(?:the )?{name}(?::\s*|\s+)", "", protected[key], flags=re.I)


def _face_prompt(panel, member, entry, reference_info, traits, token_counter, *, absent=None, facts=()):
    """A crop gets its own portrait description and the same scene-local medium and lighting."""
    from echotales.pipeline.bible.world_style import NEUTRAL_STYLE_ANCHOR
    from echotales.pipeline.persona.prompt import fit_tiers_to_budget

    style = reference_info.get("world_style", {})
    peers = {other.name for other in panel.cast if other.entity_id != member.entity_id and other.name}
    blocked = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(name) for name in sorted(peers)) + r")(?!\w)", re.I) if peers else None

    def admissible(text):
        return (isinstance(text, str) and text.strip() and (not blocked or not blocked.search(text))
                and (not absent or not absent.search(text))
                and text.strip().casefold() not in {"unknown", "unspecified", "unclear"})

    framing = "close-up portrait, one face"
    lead = style.get("lead") or NEUTRAL_STYLE_ANCHOR
    if not admissible(lead):
        lead = NEUTRAL_STYLE_ANCHOR
    features = [f"{key.replace('_', ' ')}: {traits[key]}"
                for key in ("age", "age_band", "presentation", "face_shape", "facial_hair",
                            "distinguishing_features", "eye_shape", "eye_color", "skin_tone",
                            "hair_style", "hair_color") if admissible(traits.get(key))
                # "adult" is what a body gets when nobody stated an age; it aged RI's reborn fifteen-year-old.
                and traits[key].strip().casefold() != "adult"]
    features = [_natural_hair_colour(f) for f in (*(fact for fact in facts if admissible(fact)), *features)]
    expression = entry.get("acting") if len(panel.cast) == 1 else ""
    if not expression and member.name:
        # Shared acting is panel-level. Accept an expression in a two-shot only
        # when the visual attributes it directly to this actor.
        match = re.search(rf"\b{re.escape(member.name)}\s+(smiles|frowns|scowls|grimaces|grins|laughs|weeps|cries)\b", panel.visual, re.I)
        expression = match.group(1) if match else ""
    lighting = entry.get("lighting")
    budget = _prompt_token_limit("zimage")
    measure = token_counter or (lambda text: len(text.split()))
    # A very long style override can consume the budget before framing.
    treatment = [light for light in (lighting,) if admissible(light)]
    if measure(", ".join([lead, *treatment, framing])) > budget:
        lead = NEUTRAL_STYLE_ANCHOR
    return fit_tiers_to_budget(
        [[lead, *treatment, framing], features, [expression] if admissible(expression) else []],
        limit=budget, token_counter=measure,
    )


_BACKGROUND_PEOPLE = re.compile(
    r"\b(?:crowd|mob|throng|onlookers|bystanders|passersby|background (?:figures|people))\b", re.I,
)
_UNNAMED_PERSON = re.compile(
    r"\b(?:a|an) ((?:unidentified |unnamed )?(?:figure|person|man|woman|child|visitor|onlooker|bystander|guard|stranger))\b", re.I,
)


def _unnamed_wardrobe_subject(visual, *, has_cast):
    # A scene without a projected cast can still show people needing period dress.
    for group in _BACKGROUND_PEOPLE.finditer(visual):
        if not re.search(r"\b(?:no|without(?: an?)?)\s+$", visual[:group.start()], re.I):
            label = group.group().casefold()
            return label, "wears" if label in {"crowd", "mob", "throng"} else "wear"
    if (not has_cast and (individual := _UNNAMED_PERSON.search(visual))
            and not re.search(r"\bwithout\s+$", visual[:individual.start()], re.I)):
        return individual[1].casefold(), "wears"
    return "", ""


def _attired_labels(clauses, labels):
    from echotales.pipeline.bible.world_style import _ACCESSORY, _GARMENT

    # A reviewed fact can carry continuity without a wardrobe tag or entity ID.
    # Attribute nearby clothing to its wearer so one actor's coat does not suppress another's default.
    names = sorted({label.casefold() for label in labels if label}, key=len, reverse=True)
    if not names:
        return set()
    actor = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, names)) + r")(?!\w)", re.I)
    clothing = re.compile(
        rf"{_GARMENT.pattern}|{_ACCESSORY.pattern}|\b(?:wears?|wearing|wore|worn|dressed|clad|outfitted)\b", re.I,
    )
    attired = set()
    for clause in clauses:
        for sentence in re.split(r"[.!?;\n]", clause):
            mentions = list(actor.finditer(sentence))
            for cue in clothing.finditer(sentence):
                if not mentions:
                    break
                before = [match for match in mentions if match.end() <= cue.start()]
                if before:
                    attired.add(before[-1].group().casefold())
                    for left, right in reversed(list(pairwise(before))):
                        if not re.fullmatch(r"[\s,]*(?:and\s+)?", sentence[left.end():right.start()], re.I):
                            break
                        attired.add(left.group().casefold())
                elif not any(cue.start() < match.end() and match.start() < cue.end() for match in mentions):
                    attired.add(mentions[0].group().casefold())
    return attired


def _actor_wardrobe(panel, labels, reference_info, reviewed, prompt_clauses, unnamed_subject, armed=None, described=()):
    from echotales.pipeline.render.subjects import is_anonymous

    # The matched 2026-12-21 render sent a continuity robe and a second default
    # for the same wearer. Check the assembled clauses before adding period dress.
    style = reference_info.get("world_style", {})
    attested = reference_info.get("attire", {})
    approved = {row["entity_id"] for row in reviewed.values() if row["kind"] == "wardrobe"}
    defaults = style.get("wardrobe_defaults", ())
    accessories = style.get("accessory_defaults", ())
    aliases = {member.entity_id: {member.name.casefold(), labels[member.entity_id].casefold()} for member in panel.cast}
    cast_names = set().union(*aliases.values())
    unnamed, verb = unnamed_subject
    dressed = _attired_labels(prompt_clauses, cast_names | {unnamed})
    clauses = {}
    for member in panel.cast:
        actor = member.entity_id
        # Someone whose clothes the cast already describes must not get the period default on top of them.
        if actor in approved or actor in described:
            continue
        if actor in (armed or {}):
            clauses[f"wardrobe_{actor}"] = f"{labels[actor]} {armed[actor]}"
            continue
        if actor in attested:
            clauses[f"attire_{actor}"] = f"{labels[actor]}: attire: {attested[actor]}"
        elif aliases[actor].isdisjoint(dressed):
            items = defaults
            if len(panel.cast) == 1 and (member.invented or is_anonymous(actor)):
                items = [*defaults, *accessories]
            if items:
                clauses[f"wardrobe_{actor}"] = f"{labels[actor]} wears {', '.join(items)}"
    # "The crowd" of a group the cast already dresses is that group: RI ch1 p001-p003 put silk robes and jade crowns
    # over the besiegers' armour this way.
    if unnamed and not armed and not described and unnamed not in cast_names | dressed and (defaults or accessories):
        clauses["wardrobe_background"] = f"{unnamed} {verb} {', '.join([*defaults, *accessories])}"
    return clauses


def _klein_scoped_references(panel, reference_info):
    """Select scoped character-sheet references for Klein, supporting multi-actor panels."""
    refs = list(reference_info.get("references", []))
    if panel.withheld:
        return [], {"applied": False, "reason": "identity_withheld", "conditioning_mode": "prompt_only"}
    if not refs or not panel.cast:
        return [], {"applied": False, "reason": "no_scoped_references", "conditioning_mode": "prompt_only"}
    hashes = reference_info.get("reference_hashes", {})
    provenance = reference_info.get("provenance", [])
    cast_ids = {m.entity_id for m in panel.cast if not m.invented}
    if not cast_ids:
        return [], {"applied": False, "reason": "no_known_cast", "conditioning_mode": "prompt_only"}
    if provenance:
        selected: list[str] = []
        selected_meta: list[dict] = []
        seen_actors: set[str] = set()
        for entry in provenance:
            sid = entry.get("self_id")
            ref_path = entry.get("path") or entry.get("reference")
            if sid in cast_ids and sid not in seen_actors and ref_path in refs and hashes.get(ref_path):
                selected.append(ref_path)
                selected_meta.append({"self_id": sid, "path": ref_path, "sha256": hashes[ref_path]})
                seen_actors.add(sid)
        if not selected:
            return [], {"applied": False, "reason": "references_not_scoped_to_cast", "conditioning_mode": "prompt_only"}
        return selected, {
            "applied": True,
            "reason": "scoped_character_references",
            "conditioning_mode": "klein_scoped_character_refs",
            "references": selected_meta,
        }
    return [], {
        "applied": False,
        "reason": "missing_reference_provenance",
        "conditioning_mode": "prompt_only",
    }


def _klein_references_valid(receipt, anchor):
    if anchor.get("conditioning_mode") != "klein_scoped_character_refs":
        return True
    refs = [{"path": ref["path"], "sha256": ref["sha256"]} for ref in anchor["references"]]
    plate = receipt.get("background_preservation", {}).get("plate")
    if plate and plate not in refs:
        refs.append(plate)
    return receipt.get("conditioning", {}).get("references") == refs


def _face_receipt_digest(receipt):
    # Binds the indexed outcome to the stored image so edited cached boxes
    # or skip reasons cannot be replayed as if they came from the worker.
    conditioning = receipt.get("conditioning")
    faces = conditioning.get("face_anchors") if isinstance(conditioning, dict) else None
    return _digest([receipt.get("sha256"), faces]) if faces else None


def _cached_face_receipt_valid(cached, request):
    digest = cached.get("face_receipt_digest")
    return not request.get("face_anchors") or (
        digest is not None and digest == _face_receipt_digest(cached.get("receipt", {}))
    )


def _retry_request_matches(planned, executed, backend=None):
    """Accept only the one bounded retry adaptation may apply to a planned request."""
    mutable = {"prompt", "seed"}
    if any(planned.get(key) != executed.get(key) for key in planned.keys() | executed.keys() if key not in mutable):
        return False
    prompt = executed.get("prompt")
    original_prompt = planned.get("prompt")
    prompt_ok = prompt == original_prompt or (
        backend != "zimage" and not planned.get("locked_background")
        and prompt == original_prompt + ". distinct composition and camera framing from previous panels"
    )
    seed = executed.get("seed")
    seed_ok = seed == planned.get("seed") or seed == (planned.get("seed", -2) + 1) % (2**32)
    return prompt_ok and seed_ok


def _receipt_matches_request(receipt, request, backend=None):
    from echotales.pipeline.render.continuity import background_receipt

    if receipt.get("background_preservation") != background_receipt(request.get("locked_background")):
        return False
    extractor = (request.get("locked_background") or {}).get("foreground_extractor")
    if extractor:
        actual = receipt.get("foreground_extraction", {})
        if (actual.get("checkpoint_sha256") != extractor.get("checkpoint_sha256")
                or actual.get("model_id") != extractor.get("model_id")
                or actual.get("backend") != "CPUExecutionProvider"
                or not re.fullmatch(r"[0-9a-f]{64}", str(actual.get("alpha_sha256", "")))):
            return False
    matches = (
        receipt.get("panel_id") == request.get("panel_id")
        and receipt.get("output_path") == request.get("output_path")
        and receipt.get("prompt") == request.get("prompt")
        and receipt.get("seed") == request.get("seed")
        and receipt.get("protected_coverage") == {key: True for key in request.get("protected", {})}
    )
    if not matches:
        return False
    if backend == "zimage":
        from echotales.pipeline.render.engine import face_conditioning_valid

        if not face_conditioning_valid(request, receipt.get("conditioning", {})):
            return False
        try:
            if any(hashlib.sha256(Path(a["path"]).read_bytes()).hexdigest() != a["sha256"]
                   for a in request.get("face_anchors", []) if a.get("path")):
                return False
        except OSError:
            return False
    if backend == "klein":
        try:
            references = [{"path": path, "sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest()}
                          for path in request.get("references", [])]
        except OSError:
            return False
        conditioning = receipt.get("conditioning", {})
        if (conditioning.get("references", []) != references
                or (references and conditioning.get("applied") is not True)):
            return False
    renderer = receipt.get("renderer")
    if backend is not None:
        from echotales.pipeline.render.engine import renderer_spec

        if renderer != renderer_spec(backend):
            return False
    execution = receipt.get("execution")
    prompt = request.get("prompt", "")
    duration = execution.get("generation_seconds") if isinstance(execution, dict) else None
    if (not isinstance(renderer, dict) or not renderer.get("backend")
            or not isinstance(execution, dict)
            or not isinstance(prompt, str)
            or execution.get("prompt_characters") != len(prompt)
            or type(duration) not in (int, float)):
        return False
    for field, source in (("control_image_b64", "controlnet"), ("location_plate_b64", "location_plate")):
        if request.get(field):
            conditioning = receipt.get("conditioning", {})
            if conditioning.get("applied") is not True or source not in conditioning.get("source", ""):
                return False
    return True


def _execution_digest(plan_digest, request, reference_hashes):
    return _digest({
        "planned_request_digest": plan_digest,
        "request": {key: value for key, value in request.items() if key != "output_path"},
        "reference_hashes": reference_hashes,
    })


def _narrative_render_cues(panel, modalities=()):
    """Compile declared narrative layer/treatment into explicit, bounded renderer instructions."""
    from echotales.pipeline.storyboard.schema import Layer, Purpose

    layer_cues = {
        Layer.PRESENT: "depict the present-time story scene",
        Layer.PAST: "depict a flashback at its stated past story time, visually distinguish it from present events",
        Layer.MEMORY: "depict a subjective memory or recollection, not a verified present event",
        Layer.LORE: "illustrate narrated historical or world context, not a live present-time event",
        Layer.IMAGINED: "depict an explicitly imagined representation, not a literal event",
        Layer.DREAM: "depict subjective dream imagery, not a literal or verified event",
    }
    purpose_cues = {
        Purpose.SYMBOLIC: "use visibly symbolic or metaphorical imagery; do not add literal plot events or unsupported labels",
        Purpose.MONTAGE: "use a montage of only the source-linked events; do not invent additional events",
    }
    cues = [layer_cues[panel.layer]]
    modalities = set(modalities)
    if panel.purpose in purpose_cues:
        cues.append(purpose_cues[panel.purpose])
    modality_cues = {
        "reported": "treat this as an attributed report or rumour, not confirmed present action",
        "hypothetical": "visibly distinguish this possibility from factual events; do not show it as having happened",
        "hypothesis": "visibly distinguish this imagined possibility from factual events; do not show it as having happened",
        "abstract_mechanics": "use a clear symbolic visualization of only the stated mechanism; invent no components, values, or labels",
        "strategy": "make only the stated strategic relationships visually legible; add no unstated actors or alliances",
        "history": "illustrate only the stated historical context and distinguish it from present action",
        "parallel_cut": "make the parallel scene transition legible while preserving its stated place and time",
        "crosscut": "make the cross-cut legible while preserving the established scene order",
        "diagram": "do not generate precise labels, numbers, or relationship graphs; keep source explanations in compositor-rendered lettering",
    }
    cues.extend(modality_cues[mode] for mode in sorted(modalities) if mode in modality_cues)
    if panel.beat == "foreshadow":
        cues.append("emphasize only the source-attested clue as foreshadowing; do not depict its future outcome")
    elif panel.beat == "curiosity":
        cues.append("emphasize the source-attested unresolved clue without inventing an explanation")
    if panel.match_cut_anchor:
        cues.append(f"carry this graphic-match motif across the cut: {panel.match_cut_anchor}")
    return cues


def _vision_audit_items(board, design, images):
    """Create narrow factual checks only from present cast and attested appearance facts."""
    from echotales.pipeline.keyframes.qa import colour_family
    from echotales.pipeline.storyboard.schema import Shape

    concepts = {
        (row.get("panel_id"), row.get("self_id")): row
        for row in design.get("concepts", [])
        if isinstance(row, dict)
    }
    items = []
    for panel in board.panels:
        image = images.get(panel.panel_id)
        if panel.shape == Shape.TEXT_ONLY or not image or not Path(image).is_file() or not panel.cast:
            continue
        expected = {"people": len(panel.cast), "people_at_least": True}
        evidence = {"source_blocks": list(panel.source_blocks),
                    "cast_entities": [member.entity_id for member in panel.cast]}
        if len(panel.cast) == 1 and not panel.withheld and not panel.cast[0].invented:
            expected["lead"] = "foreground character visible; identity not checked"
            row = concepts.get((panel.panel_id, panel.cast[0].entity_id), {})
            grounded = row.get("grounded_traits", {})
            for trait, field in (("hair", "hair_colour"), ("outfit", "outfit_colour")):
                item = grounded.get(trait, {}) if isinstance(grounded, dict) else {}
                value = item.get("value") if isinstance(item, dict) else None
                source_id = item.get("source_fact_id") if isinstance(item, dict) else None
                if isinstance(value, str) and colour_family(value) and source_id is not None:
                    expected[field] = value
                    evidence[field] = {"source_fact_id": source_id, "self_id": panel.cast[0].entity_id}
        items.append({"panel_id": panel.panel_id, "path": str(image),
                      "expectation": expected, "evidence": evidence})
    return items


def _run_factual_visual_audit(items):
    from echotales.pipeline.runtime.vision_audit import run_vision_audit

    return run_vision_audit(items)


def _check_pending_adaptation_reviews(store, corrections_path=None):
    """Do not render from a locked graph while source/dialogue corrections wait unapplied."""
    from echotales.pipeline.corrections import CorrectionLog

    path = corrections_path or Path("data/corrections") / f"{Path(store.path).stem}.jsonl"
    pending = CorrectionLog(path).summary()["pending_actionable"]
    if pending:
        raise ValueError(
            f"{pending} review decision(s) are unapplied; apply them, rebuild and lock canon before rendering"
        )


@render_stage()
def adapt_board(
    board,
    *,
    data_root,
    quality="standard",
    backend="stub",
    fmt="both",
    resume=False,
    plan_only=False,
    store=None,
    source_metadata=None,
    automatic=False,
    corrections_path=None,
    out_suffix=None,
    captions=False,
    staging=False,
    run_style=None,
    world_profile_client=None,
    enable_control=False,
):
    if (
        quality not in ("preview", "standard", "high")
        or backend not in ("stub", "zimage", "klein")
        or fmt not in ("both", "comic", "webtoon")
    ):
        raise ValueError("invalid quality, backend or format")
    if out_suffix is not None and (
        not isinstance(out_suffix, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", out_suffix)
        or ".." in out_suffix
    ):
        raise ValueError("unsafe out_suffix")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", board.novel_id) or board.novel_id in (".", ".."):
        raise ValueError("unsafe novel ID")
    ids = [p.panel_id for p in board.panels]
    if (
        not ids
        or len(ids) != len(set(ids))
        or any(not re.fullmatch(r"[A-Za-z0-9_.:-]+", x) or x in (".", "..") for x in ids)
    ):
        raise ValueError("empty, unsafe, or duplicate panel IDs")
    if store is None and (backend == "stub" or plan_only):
        source_key = "unverified"
    else:
        source_key = verify_source(board, store, data_root, source_metadata)
    from echotales.pipeline.storyboard.story_contract import enforce_story_contract

    enforce_story_contract(board, data_root)
    if automatic:
        metadata = source_metadata
        if metadata is None and store is not None:
            path = paths.storyboard_path(board.novel_id, board.chapter, data_root=data_root)
            metadata = json.loads(path.with_suffix('.meta.json').read_text(encoding='utf-8'))
        rejection = automatic_cache_rejection(board, metadata)
        if rejection:
            raise ValueError(rejection)
    renderer_integrity = None
    if backend != "stub" and not plan_only:
        from echotales.pipeline.review_gate import staleness_reason, unlocked_reason

        reason = staleness_reason(store, board.novel_id) or unlocked_reason(store, board.novel_id)
        if reason:
            raise ValueError(str(reason))
        _check_pending_adaptation_reviews(store, corrections_path)
        from echotales.pipeline.runtime.admission import verify_models
        from echotales.pipeline.runtime.model_lock import require_model_lock

        require_model_lock(backend)
        verification = verify_models()
        model = "z-image-turbo" if backend == "zimage" else "flux2-klein-4b-q4km"
        if not verification["models"][model]["ok"]:
            raise ValueError(
                f"model verification failed: {verification['models'][model]['errors']}"
            )
        renderer_integrity = verification["models"][model]
    from echotales.pipeline.bible.references import assign_narrated_in_place_positions

    board = assign_narrated_in_place_positions(board, _n_blocks_by_chapter(board, store))
    story_pos_assignments = _narrated_positions(board)
    get_chapter = getattr(store, "get_chapter", None)
    # Plan-only callers can supply a minimal store without a chapter reader.
    chapter = get_chapter(board.novel_id, board.chapter) if callable(get_chapter) else None
    source_blocks = _chapter_source_blocks(chapter)
    caption_receipts = None
    caption_receipts_digest = None
    staging_receipts = None
    want_captions = captions and not _has_narration_captions(board)
    if staging or want_captions:
        from echotales.pipeline.llm.client import ModelClient
        from echotales.pipeline.llm.tasks import Task, profile_for
        from echotales.pipeline.storyboard.captions import write_captions
        from echotales.pipeline.storyboard.checkpoints import CheckpointClient
        from echotales.pipeline.storyboard.staging import stage_board

        # Both passes run and unload before any image worker starts so the
        # two models never share the 8 GB GPU (director-first / compute.py rule).
        release_render()
        llm = ModelClient(store=store)
        # A resumed run must get the same words back: a changed board changes the digest and redraws the chapter.
        saved = CheckpointClient(
            llm, paths.asset_dir(board.novel_id, "adaptations", data_root=data_root) / "llm_cache",
            source_key=source_key, model_digest=profile_for(Task.CAPTION).ollama_model,
        )
        try:
            names = _known_names(board, store)
            if staging:
                from echotales.pipeline.knowledge.glossary import load_glossary

                glossary = load_glossary(store, board.novel_id) if store is not None and hasattr(store, "conn") else None
                board, staging_receipts = stage_board(
                    board, saved, source_blocks=source_blocks, known_names=names, glossary=glossary,
                )
            if want_captions:
                board, caption_receipts = write_captions(board, saved, known_names=names)
        finally:
            unload = getattr(llm, "unload", None)
            if callable(unload):
                unload()
        if caption_receipts is not None:
            caption_receipts_digest = _digest(caption_receipts)
    get_override = getattr(store, "get_style_override", None)
    override = get_override(board.novel_id) if callable(get_override) else None
    if run_style:
        # The store holds only styles the owner approved, so a style someone else picks stays with the run it was picked for.
        override = {"text": run_style, "version": None, "hash": hashlib.sha256(run_style.encode("utf-8")).hexdigest()}
    world_profile = None
    if override is None:
        from echotales.pipeline.bible.world_profile import load_or_induce_world_profile

        # The profile and captions run before diffusion so the models do not share the 8 GB GPU.
        may_induce = backend != "stub" and not plan_only
        world_profile = load_or_induce_world_profile(
            store, board.novel_id, through_chapter=board.chapter, allow_inference=may_induce,
            client=world_profile_client if may_induce else None, before_inference=release_render,
        )
    rendering_dependency = _render_dependency_digest(backend, renderer_integrity)
    from echotales.pipeline.render.continuity import apply_continuity
    from echotales.pipeline.render.expressions import face_seen, plan_faces, speaking_face
    from echotales.pipeline.render.performer_slots import (
        armed_groups,
        assign_group_casts,
        assign_performer_slots,
        group_clause,
        group_shot,
        slot_clause,
    )
    from echotales.pipeline.render.subjects import is_anonymous, project_subject
    from echotales.pipeline.storyboard.schema import Purpose

    roster, _ = _cast_roster(board, data_root, source_key)
    digest, continuity, office_labels = _adaptation_digest(
        board, data_root=data_root, source_key=source_key, quality=quality, backend=backend,
        source_metadata=source_metadata, rendering_dependency=rendering_dependency,
        caption_receipts_digest=caption_receipts_digest, world_profile_digest=world_profile.digest if world_profile else None,
        style_override_hash=override["hash"] if override else None, store=store, chapter=chapter,
    )
    render_board = board.model_copy(deep=True)
    from echotales.pipeline.storyboard.group_evidence import project_groups
    from echotales.pipeline.storyboard.scene_objects import (
        frame_text,
        orientation_clause,
        plural_subject,
        project_scene,
        visual_text,
    )

    scene_projection = {pid: (objects, absent, place, old_heads, frame)
                        for pid, objects, absent, place, old_heads, frame in project_scene(render_board, source_blocks)}
    scene_frames = {pid: row[4] for pid, row in scene_projection.items()}
    reviewed_rules = dict(continuity.get("render_facts", {}).get("metadata", {}))
    subjects = {}
    # RI ch1 v10 p001-p003 and p023: one reviewed role owned four turns and drew one cloned crowd.
    board_segments = {segment.segment_id: segment for segment in render_board.segments}
    performer_slots = assign_performer_slots(render_board.panels, source_blocks, board_segments, roster)
    lead_faces = plan_faces(render_board.panels)
    armed = armed_groups(render_board.panels, source_blocks, board_segments)
    turns = {panel.panel_id: index for index, panel in enumerate(render_board.panels)}
    slotted = set()
    for panel in render_board.panels:
        state = continuity["panels"][panel.panel_id]
        visible = state["visible_cast"]
        if visible is not None:
            panel.cast = [member for member in panel.cast if member.entity_id in visible]
        _, absent, _, old_heads, _ = scene_projection[panel.panel_id]
        panel.visual = visual_text(panel.visual, absent, old_heads)
        source = source_blocks.get(min(panel.source_blocks), "") if panel.source_blocks else ""
        subject = project_subject(panel, source, fixed_view=bool(state["locked_background"]), visibility_bound=visible is not None)
        subjects[panel.panel_id] = subject
        if solo := subject.get("solo"):
            panel.cast = [member for member in panel.cast if member.entity_id == solo]
            panel.visual = subject["subject"] + " speaking"
            # Recompute the eligible facts before building references and wardrobe.
            scoped = reviewed_rules.get(panel.panel_id, {})
            reviewed_rules[panel.panel_id] = {key: row for key, row in scoped.items() if row["entity_id"] in (None, solo)}
        elif (slot := performer_slots.get(panel.panel_id)) and any(m.entity_id == slot.role_id for m in panel.cast):
            # speaker_id and lettering stay the role; only the drawn speaker is separated from the crowd.
            clause = slot_clause(slot, panel.emotion, turns[panel.panel_id])
            bare = f"{slot.role_name} speaks".casefold()
            panel.visual = clause if panel.visual.strip().casefold() in ("", bare) else f"{panel.visual.rstrip('. ')}. {clause}"
            slotted.add(panel.panel_id)
    group_projection = project_groups(render_board, source_blocks)
    # After the loop: a panel narrowed to one speaker or to its visible cast must not list people it no longer shows.
    group_casts = assign_group_casts(render_board.panels, source_blocks, board_segments, performer_slots, roster)
    group_counts: dict[str, int] = {}
    group_occurrences: dict[str, int] = {}
    for panel in render_board.panels:
        if gc := group_casts.get(panel.panel_id):
            occ = group_counts.get(gc.role_name, 0)
            group_occurrences[panel.panel_id] = occ
            group_counts[gc.role_name] = occ + 1
    subject_shots = {pid: row["shots"] for pid, row in subjects.items() if row.get("shots")}
    base = (
        paths.asset_dir(board.novel_id, "adaptations", data_root=data_root) / f"ch{board.chapter:g}"
    )
    out = None
    previous_manifests = []
    if resume and base.exists():
        for candidate in _version_candidates(base):
            try:
                if automatic and not _automatic_candidate_safe(candidate, store, data_root):
                    continue
                previous = json.loads((candidate / "manifest.json").read_text(encoding="utf-8"))
                if previous.get("backend") == backend and previous.get("source_key") == source_key:
                    previous_manifests.append(previous)
            except (OSError, ValueError):
                continue
    if resume and base.exists():
        for candidate in _version_candidates(base):
            try:
                if automatic and not _automatic_candidate_safe(candidate, store, data_root):
                    continue
                existing = json.loads((candidate / "manifest.json").read_text())
                if existing.get("digest") == digest:
                    out = candidate
                    break
            except (OSError, ValueError):
                continue
    if out is None:
        version_name = paths.next_version(base)
        out = base / (f"{version_name}_{out_suffix}" if out_suffix else version_name)
    manifest_path = out / "manifest.json"
    manifest = {
        "version": 1,
        "digest": digest,
        "backend": backend,
        "source_key": source_key,
        "status": "planning",
        "panels": {},
        "visual_verification": "unverified",
        "source_verification": "unverified" if source_key == "unverified" else "verified",
        "renderer_integrity": renderer_integrity or {"status": "not_checked"},
    }
    if resume and manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
    manifest["style_source"] = (
        "run_choice" if run_style else "owner_override" if override else
        {"accepted": "induced_profile", "partial": "partial_profile", "fallback": "neutral"}[world_profile.status]
    )
    if override:
        manifest["style_override"] = {"version": override["version"], "hash": override["hash"]}
        manifest.pop("world_profile", None)
    else:
        manifest["world_profile"] = world_profile.manifest()
    if renderer_integrity is not None:
        manifest["renderer_integrity"] = renderer_integrity
    if story_pos_assignments:
        manifest["story_pos_assignments"] = story_pos_assignments
    if caption_receipts is not None:
        _write(out / "captions.json", caption_receipts)
        manifest["captions"] = "captions.json"
        manifest["captions_digest"] = caption_receipts_digest
    if staging_receipts is not None:
        _write(out / "staging.json", staging_receipts)
        manifest["staging"] = "staging.json"
    from echotales.pipeline.bible.design import build_design_plan
    from echotales.pipeline.render.spatial import plan_spatial

    design = build_design_plan(
        store, render_board, data_root=data_root, quality=quality, world_profile=world_profile,
        style_override=override["text"] if override else None,
        reviewed_rules=reviewed_rules, source_blocks=source_blocks, frames=scene_frames,
        include_face_anchors=backend == "zimage" and quality == "high",
    )
    _write(out / "continuity.json", continuity)
    manifest["continuity_plan"] = "continuity.json"
    manifest["continuity_summary"] = {
        key: continuity[key] for key in ("background_locked", "unconstrained", "semantic_verification")
    }
    _write(out / "design.json", design)
    from echotales.pipeline.storyboard.visual_timeline import build_arc_visual_memory

    prior_timelines: list[Path] = []
    adaptations_root = out.parent.parent
    if adaptations_root.is_dir():
        for ch_dir in sorted(adaptations_root.glob("ch*")):
            try:
                ch_num = float(ch_dir.name[2:])
            except ValueError:
                continue
            if ch_num >= board.chapter:
                continue
            for v_dir in _version_candidates(ch_dir):
                tl_path = v_dir / "visual_timeline.json"
                if tl_path.is_file():
                    prior_timelines.append(tl_path)
                    break
    arc_memory = build_arc_visual_memory(prior_timelines, up_to_chapter=board.chapter)
    manifest["arc_memory_summary"] = {
        "prior_chapters": [c for c in arc_memory["chapters"] if c < board.chapter],
        "prior_panel_count": len(arc_memory["records"]),
        "digest": arc_memory["digest"],
    }
    # Mocked design plans in safety tests may omit world_style metadata.
    grounded_lighting = {
        pid: info.get("world_style", {}).get("lighting", "")
        for pid, info in design["panels"].items()
    }
    plan = plan_sequence(
        board, quality="fast" if quality == "preview" else quality, arc_memory=arc_memory,
        grounded_lighting=grounded_lighting, subject_shots=subject_shots,
    )
    apply_continuity(plan, continuity)
    _write(out / "storyboard.json", board.model_dump(mode="json"))
    if source_metadata is not None:
        _write(out / "storyboard.meta.json", source_metadata)
    _write(out / "sequence.json", plan)
    if source_metadata is None and source_key != "unverified":
        source_path = paths.storyboard_path(board.novel_id, board.chapter, data_root=data_root)
        _write(
            out / "storyboard.meta.json",
            json.loads(source_path.with_suffix(".meta.json").read_text(encoding="utf-8")),
        )
    if plan_only:
        spatial_plans = {}
        for panel, entry in zip(render_board.panels, plan["panels"], strict=True):
            state = continuity["panels"][panel.panel_id]
            width, height = _render_dimensions(backend, entry["aspect_ratio"], state)
            spatial_plans[panel.panel_id] = plan_spatial(
                board,
                panel,
                entry,
                width=width,
                height=height,
                backend=backend,
                # Structural maps remain an evaluated research capability. The
                # one paired local sentinel changed a full-body shot to a close
                # crop, so production remains prompt-only pending broader review.
                enable_control=enable_control,
            )
            manifest.setdefault("anchors", {})[panel.panel_id] = _plan_face_anchors(
                panel, entry, design["panels"][panel.panel_id], spatial_plans[panel.panel_id],
                quality=quality, backend=backend,
            )
        _write(out / "spatial.json", spatial_plans)
    manifest.update(design_plan="design.json", spatial_plan="spatial.json")
    _write(manifest_path, manifest)
    if plan_only:
        return {
            "out_dir": str(out),
            "manifest": str(manifest_path),
            "plan": plan,
            "status": "planned",
            "visual_verification": "unverified",
            "source_verification": "unverified" if source_key == "unverified" else "verified",
        }
    if quality == "high" and backend == "klein":
        from echotales.pipeline.bible.design_sheets import generate_design_sheets

        sheet_result = generate_design_sheets(
            store, render_board, design, data_root=data_root, run_dir=out, backend=backend, render=_render
        )
        sheets = sheet_result["sheets"]
        manifest["design_sheets"] = sheets
        if sheet_result["measurements"] is not None:
            manifest.setdefault("design_sheet_gpu_sessions", []).append(
                sheet_result["measurements"]
            )
        _write(manifest_path, manifest)
        if sheets:
            extra_manifests = []
            for sheet in sheets:
                manifest_file = Path(sheet["manifest_path"]).resolve()
                image_file = Path(sheet["image_path"]).resolve()
                if not manifest_file.is_relative_to(
                    (out / "design_sheets").resolve()
                ) or not image_file.is_relative_to((out / "design_sheets").resolve()):
                    raise ValueError("design sheet escapes the current run")
                if hashlib.sha256(image_file.read_bytes()).hexdigest() != sheet["sha256"]:
                    raise ValueError("design sheet changed after rendering")
                extra_manifests.append(json.loads(manifest_file.read_text(encoding="utf-8")))
            design = build_design_plan(
                store, render_board, data_root=data_root, quality=quality, extra_manifests=extra_manifests,
                world_profile=world_profile, style_override=override["text"] if override else None,
                reviewed_rules=reviewed_rules, source_blocks=source_blocks, frames=scene_frames,
                # The rebuild after sheet generation must keep face anchors, or high quality (the only
                # mode that makes sheets) silently loses every anchor the first plan assigned.
                include_face_anchors=backend == "zimage" and quality == "high",
            )
            _write(out / "design.json", design)
    from echotales.pipeline.pages.adapt_export import export_adaptation
    from echotales.pipeline.render.feedback import correction_decision, observe_panel
    from echotales.pipeline.render.plan import PanelPlan

    observations, images, projections, chosen = [], {}, [], []
    embedding_enabled = quality == "high" and backend != "stub"
    embedding_cache = {}
    if embedding_enabled:
        for previous in [*reversed(previous_manifests), manifest]:
            for image_hash, feature in previous.get("embeddings", {}).items():
                if _valid_feature(feature, image_hash):
                    embedding_cache[image_hash] = feature
    feature_history = []
    feature_panel_ids = []
    embedding_missing = None
    manifest["embedding_status"] = "pending" if embedding_enabled else "disabled"
    spatial_plans = {}
    token_counter = _zimage_token_counter(renderer_integrity.get("root")) if backend == "zimage" else None
    performer_keys = {}
    performer_refs = {}
    held_roles = {}
    if backend == "zimage" and quality == "high":
        from echotales.pipeline.render.performer_portraits import (
            generate_performer_portraits,
            portrait_prompt,
        )

        def cast_reference(role_id, person, panel):
            from echotales.pipeline.render.performer_slots import PerformerSlot

            lead = design["panels"][panel.panel_id].get("world_style", {}).get("lead")
            slot = PerformerSlot("", role_id, "", 0, "", person.age, person.look)
            return {"self_id": role_id, "persona_id": person.id, "asset_id": person.id,
                    "source_type": PERFORMER_PORTRAIT, "path": person.portrait, "sha256": person.sha256,
                    "prompt": portrait_prompt(lead, slot, token_counter=token_counter, limit=_prompt_token_limit(backend))}

        jobs = {}
        for original, panel in zip(board.panels, render_board.panels, strict=True):
            slot = performer_slots.get(panel.panel_id)
            if (slot is None or all(member.entity_id != slot.role_id for member in panel.cast)
                    or _face_anchor_skip_reason(panel, quality, backend)):
                continue
            state = continuity["panels"][panel.panel_id]
            # Subject projection can replace the original visual, and a locked view can override its camera.
            view = " ".join((original.visual, panel.visual, panel.camera_axis, panel.camera_pitch,
                             state.get("camera_axis", ""), state.get("camera_pitch", ""),
                             state["protected"].get("set_camera", "")))
            if _CONCEALED_FACE.search(view) or _OFF_CAMERA.search(view):
                continue
            key = (board.novel_id, board.chapter, slot.role_id, slot.span_id)
            performer_keys[panel.panel_id] = key
            if slot.person:
                person = next(p for p in roster[slot.role_id].members if p.id == slot.person)
                performer_refs[key] = cast_reference(slot.role_id, person, panel)
            elif key not in jobs:
                lead = design["panels"][panel.panel_id].get("world_style", {}).get("lead")
                jobs[key] = portrait_prompt(lead, slot, token_counter=token_counter, limit=_prompt_token_limit(backend))

        def render_portraits(requests, backend):
            try:
                return _render(requests, backend)
            except (OSError, RuntimeError, ValueError):
                # A failed pool exchange can leave an exited worker behind. The panels get a fresh worker.
                with suppress(RuntimeError):
                    release_render()
                raise

        if jobs:
            portraits, measurements = generate_performer_portraits(
                jobs, out=out, rendering_dependency=rendering_dependency,
                render=render_portraits, receipt_matches=_receipt_matches_request,
            )
            manifest["performer_portraits"] = portraits
            if measurements:
                manifest.setdefault("performer_portrait_gpu_sessions", []).extend(measurements)
            for token, row in portraits.items():
                if row["status"] == "ready":
                    identity = row["identity"]
                    key = (identity["novel_id"], identity["chapter"], identity["role_id"], identity["source_span_id"])
                    performer_refs[key] = {
                        "self_id": identity["role_id"], "persona_id": token, "asset_id": token,
                        "source_type": PERFORMER_PORTRAIT,
                        **{field: row[field] for field in ("path", "sha256", "prompt")},
                    }
            _write(manifest_path, manifest)
        # An office held by one person ("the clan head") is that person in every panel, speaking or not.
        for role_id, role in roster.items():
            if len(role.members) == 1:
                for panel in render_board.panels:
                    if any(member.entity_id == role_id for member in panel.cast):
                        held_roles.setdefault(panel.panel_id, {})[role_id] = cast_reference(role_id, role.members[0], panel)
    chapter_plates, panel_plates = {}, {}
    if enable_control and backend == "zimage":
        def render_plates(requests, plate_backend):
            try:
                return _render(requests, plate_backend)
            except (OSError, RuntimeError, ValueError):
                with suppress(RuntimeError):
                    release_render()
                raise

        chapter_plates, panel_plates = _build_chapter_plates(
            board, render_board, plan, scene_frames, continuity,
            out=out, backend=backend, render=render_plates, receipt_matches=_receipt_matches_request,
        )
        if chapter_plates:
            manifest["location_plates"] = {
                k: {f: v for f, v in row.items() if f != "depth_b64"}
                for k, row in chapter_plates.items()
            }
            _write(manifest_path, manifest)
    chapter_budget = {
        "preview": 0,
        "standard": max(1, len(board.panels) // 3),
        "high": max(1, len(board.panels)),
    }[quality]
    history_path = out / "attempts.jsonl"
    history = history_path.read_text(encoding="utf-8") if history_path.exists() else ""
    corrections_used = sum(
        1 for item in manifest.get("panels", {}).values() if item.get("refinement")
    )
    for start in range(0, len(board.panels), 3):
        plan = plan_sequence(
            board,
            quality="fast" if quality == "preview" else quality,
            observations=tuple(observations),
            arc_memory=arc_memory,
            grounded_lighting=grounded_lighting,
            subject_shots=subject_shots,
        )
        apply_continuity(plan, continuity)
        requests = []
        all_requests = {}
        def inputs(panel, entry):
            from echotales.pipeline.bible.world_style import (
                _FALLBACK_ELSEWHERE,
                _FALLBACK_LIGHT,
                NEUTRAL_STYLE_ANCHOR,
                project_panel_light_text,
            )
            from echotales.pipeline.persona.prompt import fit_tiers_to_budget

            # IDs, source linkage and letters are recorded separately, never sent to diffusion.
            protected = {
                k: v
                for k, v in entry["protected"].items()
                if k in ("visual", "place", "story_time") and v.strip()
            }
            objects, absent, _, old_heads, frame = scene_projection[panel.panel_id]
            subject = subjects[panel.panel_id]
            if subject.get("solo") or panel.panel_id in slotted:
                protected["visual"] = panel.visual
            if action := subject.get("actor_action"):
                protected["actor_action"] = action
                if re.search(r"\b(?:stands?|standing|upright|sitting|sits?)\b", protected.get("visual", ""), re.I):
                    protected.pop("visual", None)
            # Extractive boards use the source line as visual; lettering is never a diffusion prompt.
            for letter in panel.letters:
                if (
                    letter.kind.value in ("speech", "shout", "whisper", "dread", "thought", "memory")
                    and letter.text
                    and "visual" in protected
                    and letter.text in protected["visual"]
                ):
                    protected["visual"] = protected["visual"].replace(letter.text, "").strip()
            source = source_blocks.get(min(panel.source_blocks), "") if panel.source_blocks else ""
            reviewed = reviewed_rules.get(panel.panel_id, {})
            evidence = " ".join([source, *(row["clause"] for row in reviewed.values() if row["kind"] == "setting")])
            if protected.get("visual"):
                protected["visual"] = project_panel_light_text(
                    protected["visual"], evidence, withheld=panel.withheld, frame=frame)
            if not protected.get("visual"):
                protected.pop("visual", None)
            group_labels = office_labels.get(panel.panel_id, {})
            labels = {
                member.entity_id: group_labels.get(member.entity_id) or member.name or member.entity_id
                for member in panel.cast
            }
            described = subject.get("solo") or subject.get("speaker")
            if described:
                labels[described] = subject["subject"]
            if panel.cast and not panel.withheld:
                protected["cast"] = "present characters: " + ", ".join(labels.values())
                # Z-Image draws words, not instructions, and a group counts as one listed member here.
                if len(panel.cast) > 1 and backend != "zimage":
                    protected["cast_count"] = (
                        f"at least {len(panel.cast)} distinct present characters; "
                        "preserve every listed character in the composition"
                    )
            protected["shot"] = f"{entry['shot'].replace('_', ' ')} shot"
            state = continuity["panels"][panel.panel_id]
            protected.update(state["protected"])
            crowd_visual = protected.get("visual", "") if state["visible_cast"] is None else ""
            unnamed_subject = _unnamed_wardrobe_subject(crowd_visual, has_cast=bool(panel.cast))
            for key, row in continuity.get("render_facts", {}).get("metadata", {}).get(panel.panel_id, {}).items():
                if key not in reviewed or (row["kind"] == "wardrobe" and row["entity_id"] is None
                                           and not _attired_labels([row["clause"]], [*labels.values(), unnamed_subject[0]])):
                    protected.pop(key, None)
            if backend == "klein" and state["locked_background"]:
                protected["reference_roles"] = (
                    "Use the final reference for the fixed room and camera; preceding references specify character appearance, not pose"
                )
            if state["visible_cast"] is not None:
                protected["visibility"] = (
                    "Only these scene participants appear in frame: "
                    + (", ".join(labels.values()) or "none")
                    + ". Other dialogue speakers remain off camera"
                )
            narrative_cues = _narrative_render_cues(panel, entry.get("modalities", ()))
            if backend == "zimage":
                # V1 removed collages by dropping "no montage"/"present events" instructions.
                # Keep reviewed facts, story time and intentional montage in the prompt projection.
                protected.pop("single_frame", None)
                layer = {
                    "memory": "subjective recollection",
                    "lore": "illustrated historical context",
                    "imagined": "imagined imagery",
                    "dream": "dream imagery",
                }.get(panel.layer.value)
                if layer:
                    protected["layer"] = layer
            else:
                protected["layer"] = narrative_cues[0]
            # "Use a clear symbolic visualization of only the stated mechanism" is addressed to a reader. A model
            # without guidance spends its tokens on it, so only a planned symbol or montage keeps its wording.
            treatment_cues = [] if backend == "zimage" and panel.purpose not in (
                Purpose.SYMBOLIC, Purpose.MONTAGE) else narrative_cues[1:]
            if treatment_cues:
                protected["adaptation_treatment"] = ". ".join(treatment_cues)
            if panel.withheld:
                protected["concealment"] = "conceal the identity"
            reference_info = design["panels"][panel.panel_id]
            if not panel.withheld:
                for key, value in reference_info.get("design_clauses", {}).items():
                    if key in labels:
                        protected[key] = f"{labels[key]}: {value}"
            for key, value in (
                ("acting", entry["acting"]),
                ("lighting", entry["lighting"]),
                ("directing_rationale", "" if backend == "zimage" else entry.get("shot_reason", panel.shot_reason)),
                ("match_cut_anchor", panel.match_cut_anchor),
                ("camera_axis", state.get("camera_axis", panel.camera_axis)),
                ("camera_pitch", state.get("camera_pitch", panel.camera_pitch)),
            ):
                if value and value.strip():
                    protected[key] = value
            drawn_group = None if subject.get("actor_action") or subject.get("solo") else group_casts.get(panel.panel_id)
            # One feeling word gave every face in the frame the same scowl. Each person's own expression replaces it.
            expression = lead_faces.get(panel.panel_id, "")
            leads = [m for m in panel.cast if not is_anonymous(m.entity_id)]
            if expression and entry["acting"] == panel.emotion:
                protected.pop("acting", None)
                if len(leads) == 1:
                    protected["acting"] = f"{labels[leads[0].entity_id]}: {expression}"
                elif leads or not (drawn_group or panel.panel_id in slotted):
                    protected["acting"] = panel.emotion if leads else expression
            else:
                expression = ""
            action = _explicit_kowtow(protected.get("visual", ""))
            if action != protected.get("visual", ""):
                protected["visual"] = action
            if "actor_action" in protected:
                protected["actor_action"] = _explicit_kowtow(protected["actor_action"])
            if protected.get("acting") and not face_seen(protected["acting"], action):
                protected.pop("acting")
                expression = ""
                entry = entry | {"acting": ""}
            if not panel.cast:
                # RI ch1 p031i and p070i asked for a "calm grave face" on incense and on an open hand.
                protected.pop("acting", None)
            if drawn_group and (shot := group_shot(drawn_group, entry["shot"], occurrence=group_occurrences.get(panel.panel_id))):
                protected["shot"] = shot
            width, height = _render_dimensions(backend, entry["aspect_ratio"], state)
            spatial = plan_spatial(
                board,
                panel,
                entry,
                width=width,
                height=height,
                backend=backend,
                enable_control=enable_control,
            )
            if backend == "klein":
                klein_refs, anchor = _klein_scoped_references(panel, reference_info)
            else:
                klein_refs = []
                performers = dict(held_roles.get(panel.panel_id, {}))
                if speaker := performer_refs.get(performer_keys.get(panel.panel_id)):
                    slot = performer_slots[panel.panel_id]
                    performers[speaker["self_id"]] = _expressive(
                        speaker, speaking_face(panel.emotion, slot.line, turns[panel.panel_id] + slot.ordinal % 6))
                if len(leads) == 1 and leads[0].entity_id in performers:
                    performers[leads[0].entity_id] = _expressive(performers[leads[0].entity_id], expression)
                anchor = _plan_face_anchors(
                    panel, entry | ({"acting": expression} if expression else {}), reference_info, spatial, quality=quality,
                    backend=backend, token_counter=token_counter, absent=absent, performers=performers,
                    facts={member.entity_id: [row["clause"] for row in reviewed.values()
                                              if row["entity_id"] == member.entity_id and row["kind"] == "fact"]
                           for member in panel.cast},
                )
            protected.update(spatial["protected"])
            if panel.withheld:
                # Withheld identities can also appear in free-form visual and camera text.
                names = {
                    value
                    for member in panel.cast
                    for value in (member.name, member.entity_id, member.persona_id)
                    if value
                }
                for key, value in list(protected.items()):
                    for name in sorted(names, key=len, reverse=True):
                        value = re.sub(
                            r"(?<!\w)" + re.escape(name) + r"(?!\w)",
                            "concealed figure",
                            value,
                            flags=re.IGNORECASE,
                        )
                    protected[key] = value
            world_style = reference_info.get("world_style", {})
            world_lead = world_style.get("lead", NEUTRAL_STYLE_ANCHOR)
            world_setting = world_style.get("setting", "")
            raw_props = world_style.get("props") or []
            props_clause = (
                ", ".join(str(prop) for prop in raw_props if prop)
                if isinstance(raw_props, (list, tuple))
                else str(raw_props)
            )
            # The frame owns the place: a segment place that a later entry replaced, or that the walls
            # contradict, is never dispatched next to lighting resolved from the same text.
            if frame.place is not None:
                protected.pop("place", None)
                if place_clause := frame.place_clause:
                    protected["place"] = place_clause
            if weather_clause := frame.weather_clause:
                protected["weather"] = weather_clause
            if orientation := orientation_clause(
                    frame, panel.visual, group=len(panel.cast) > 1 or plural_subject(panel.visual)):
                protected["orientation"] = orientation
            protected = {key: clean for key, value in protected.items()
                         if (clean := value if key in {"lighting", "weather", "orientation"} else frame_text(value, frame))}
            world_setting = frame_text(world_setting, frame)
            props_clause = frame_text(props_clause, frame)
            wardrobe = {} if panel.withheld else _actor_wardrobe(
                panel, labels, reference_info, reviewed,
                # A group the text dresses ("the Gu Yue clan elders wear loose white ceremonial garments") must not
                # also get the style's default robes and crowns: RI ch1 elders got both once the reviewed rule went.
                [*protected.values(), world_lead, world_setting, props_clause, *group_projection.get(panel.panel_id, ())],
                unnamed_subject, armed=armed.get(panel.panel_id),
                described={member.entity_id for member in panel.cast
                           if (member.entity_id in roster and roster[member.entity_id].garment)
                           or ((drawn_group or panel.panel_id in slotted) and member.entity_id in armed.get(panel.panel_id, {}))},
            )
            protected.update(wardrobe)
            for member in panel.cast:
                role = roster.get(member.entity_id)
                if role and len(role.members) == 1 and not panel.withheld:
                    person = role.members[0]
                    protected[f"reviewed_cast_{member.entity_id}"] = f"{labels[member.entity_id]}: " + ", ".join(
                        filter(None, (person.age, person.look, f"in {role.garment}" if role.garment else "")))
            if absent or old_heads:
                protected = {key: clean for key, value in protected.items()
                             if (clean := visual_text(value, absent, old_heads))}
                world_lead = visual_text(world_lead, absent) or NEUTRAL_STYLE_ANCHOR
                world_setting = visual_text(world_setting, absent, old_heads)
                props_clause = visual_text(props_clause, absent, old_heads)
            # Scene obligations need their own budget slots: visual can be
            # replaced during subject and lighting projection.
            object_keys = [f"scene_object_{index}" for index in range(len(objects))]
            protected.update(zip(object_keys, objects, strict=True))
            groups = [
                clause for clause in group_projection.get(panel.panel_id, ())
                if not absent or not absent.search(clause)
            ]
            group_keys = [f"group_wardrobe_{index}" for index in range(len(groups))]
            protected.update(zip(group_keys, groups, strict=True))
            # A kneeling or prostrate group hides its faces, and a solo panel shows one speaker without the group.
            if drawn_group:
                garment = next((found[1] for clause in groups if (found := re.search(r"\bwears? (.+)", clause))), "")
                groups.append(group_clause(drawn_group, garment=garment))
                group_keys.append("group_cast")
                protected["group_cast"] = groups[-1]
            scene_detail_keys = {*object_keys, *group_keys}
            if backend == "zimage" and len(panel.cast) == 1 and not panel.withheld and not groups:
                _name_once(protected, labels[panel.cast[0].entity_id],
                           {"acting", "visibility", panel.cast[0].entity_id, *wardrobe,
                            *(k for k in protected if k.startswith("reviewed_"))})
            design_keys = set(reference_info.get("design_clauses") or {}) if not panel.withheld else set()
            scene_keys = ("shot", "cast", "cast_count", "actor_action", "orientation", "place", "weather", "visual")
            object_alone = backend == "zimage" and panel.purpose == Purpose.INSERT and not panel.cast
            if object_alone:
                # The room's other props and the crowd's clothes each pulled the camera back from the one thing.
                for key in (*wardrobe, *object_keys, *group_keys):
                    protected.pop(key, None)
                objects, groups, world_setting, props_clause = [], [], "", ""
                world_lead = _object_lead(world_lead)
                protected["shot"] = _object_shot(protected.get("visual", ""))
            if _is_body_part_closeup(panel.purpose, protected.get("shot", ""), protected.get("visual", "")):
                protected.pop("place", None)
            if not protected.get("lighting"):
                # Drawn panels skipped by scene_lighting_map (withheld/imagined/dream) or stripped by visual_text
                # still need a neutral fallback light so the raw style lead does not wash the frame one flat colour.
                protected["lighting"] = _FALLBACK_LIGHT.get(frame.scope, _FALLBACK_ELSEWHERE)
            source_text = " ".join(source_blocks.get(b, "") for b in panel.source_blocks)
            protected = {
                k: _explicit_kowtow(_natural_eye_gaze(_natural_hair_colour(v, source_text), source_text))
                for k, v in protected.items()
            }
            groups = [
                _explicit_kowtow(_natural_eye_gaze(_natural_hair_colour(g, source_text), source_text))
                for g in groups
            ]
            # The V3 medium leads before framing or scene text.
            tier1 = [
                *([world_lead] if world_lead else []),
                *([protected["lighting"]] if backend == "zimage" and "lighting" in protected else []),
                *(protected[k] for k in scene_keys[:-1] if k in protected),
                *([world_setting] if world_setting else []),
            ]
            if object_alone:
                tier1 = [protected[k] for k in ("shot", "visual") if k in protected] + [world_lead] + [
                    protected[k] for k in ("lighting", "place", "weather") if k in protected]
            appearance = [protected[k] for k in sorted(design_keys) if k in protected]
            scoped_wardrobe = [protected[key] for key in wardrobe if key in protected]
            props = [props_clause] if props_clause else []
            reviewed = [v for k, v in protected.items() if k.startswith("reviewed_")]
            if backend == "zimage":
                # V2/V3 needed colour and period dress without losing the shot, cast or action.
                # Rationale and spatial extras share the space left after the essential treatment
                # and a capped appearance tier for all visible characters.
                essential = ("story_time", *(() if object_alone else ("visual",)), "concealment", "visibility", "layer",
                             "adaptation_treatment", "match_cut_anchor")
                tier1.extend(protected[k] for k in essential if k in protected)
                tier1.extend([*groups, *objects])
                tier1.extend(reviewed)
                assigned = {*scene_keys, *essential, *design_keys, *wardrobe, *scene_detail_keys,
                            "lighting", "directing_rationale"}
                optional = [
                    *props,
                    *(v for k, v in protected.items() if k not in assigned and not k.startswith("reviewed_")),
                    protected.get("directing_rationale", ""),
                ]
                tiers = [tier1, [*scoped_wardrobe, *appearance], optional]
            else:
                tier1.extend([protected.get("visual", ""), *groups, *objects, "no text, no lettering"])
                tier2_keys = ("acting", "lighting", "concealment", "visibility", "reference_roles")
                tier3_keys = (
                    "story_time", "layer", "adaptation_treatment", "directing_rationale",
                    "match_cut_anchor", "camera_axis", "camera_pitch",
                )
                assigned = {*scene_keys, *design_keys, *wardrobe, *scene_detail_keys, *tier2_keys, *tier3_keys}
                tier2 = [
                    *scoped_wardrobe, *appearance, *(protected[k] for k in tier2_keys if k in protected), *props,
                    *(v for k, v in protected.items()
                      if k not in assigned and (k == "single_frame" or k.startswith("reviewed_"))),
                ]
                tier3 = [
                    *(protected[k] for k in tier3_keys if k in protected),
                    *(v for k, v in protected.items()
                      if k not in assigned and k != "single_frame" and not k.startswith("reviewed_")),
                ]
                tiers = [tier1, tier2, tier3]
            prompt = fit_tiers_to_budget(
                tiers, limit=_prompt_token_limit(backend), token_counter=token_counter,
                tier_caps={1: 96} if token_counter is not None else None,
            )
            # Keep protected_coverage honest: never assert clauses dropped by token budgeting.
            protected = {k: v for k, v in protected.items() if v in prompt}
            return prompt, protected, width, height, spatial, state, anchor, reference_info, klein_refs

        for i in range(start, min(start + 3, len(board.panels))):
            panel, entry = render_board.panels[i], plan["panels"][i]
            chosen.append(entry)
            if panel.shape.value == "text_only":
                digest = _digest({
                    "type": "compositor_text_panel",
                    "source": source_key,
                    "panel": panel.model_dump(mode="json"),
                })
                images[panel.panel_id] = None
                manifest["panels"][panel.panel_id] = {
                    "status": "composed_only",
                    "request_digest": digest,
                    "executed_request_digest": digest,
                    "source_span_ids": [
                        letter.source_span_id for letter in panel.letters if letter.source_span_id
                    ],
                }
                blocks = panel.source_blocks
                projections.append(PanelPlan(
                    novel_id=board.novel_id,
                    chapter=board.chapter,
                    panel_seq=i,
                    panel_id=panel.panel_id,
                    scene_index=0,
                    segment_id=panel.segment_id,
                    slot_kind="scene",
                    lead_block=blocks[0] if blocks else -1,
                    block_indexes=blocks,
                    cast=[
                        {"self_id": m.entity_id, "persona_id": m.persona_id, "label": m.name}
                        for m in panel.cast
                    ],
                    cast_source="present" if panel.cast else "none",
                    location=entry["protected"].get("place", ""),
                    prompt="",
                    engine="compositor",
                    width=1,
                    height=1,
                    seed=0,
                    image_path="",
                    execution_digest=digest,
                    cache_key=digest,
                    provenance="composed",
                ).model_dump(mode="json"))
                continue
            prompt, protected, width, height, spatial, state, anchor, reference_info, klein_refs = inputs(panel, entry)
            manifest.setdefault("anchors", {})[panel.panel_id] = anchor
            _write(manifest_path, manifest)
            spatial_plans[panel.panel_id] = spatial
            _write(out / "spatial.json", spatial_plans)
            seed_material = {
                "panel_id": panel.panel_id,
                "prompt": prompt,
                "width": width,
                "height": height,
                "quality": quality,
                "backend": backend,
                "source_key": source_key,
                "history": [o.get("descriptor", {}).get("sha256") for o in observations],
            }
            seed = int(_digest(seed_material)[:8], 16)
            path = out / "images" / f"{i:04d}.png"
            request = {
                "panel_id": panel.panel_id,
                "prompt": prompt,
                "protected": protected,
                "output_path": str(path),
                "width": width,
                "height": height,
                "seed": seed,
                "references": klein_refs,
                "anchor": False,
            }
            if anchor.get("planned"):
                request["face_anchors"] = anchor["actors"]
            world_negative = str(reference_info.get("world_style", {}).get("negative", "") or "").strip()
            world_negative = visual_text(world_negative, scene_projection[panel.panel_id][1])
            if world_negative and backend == "zimage":
                # Threaded for v3 parity and cache identity; note Z-Image-Turbo
                # runs CFG-free (GUIDANCE=0.0) so denoise does not consume negatives today.
                request["negative_prompt"] = world_negative
            if state["locked_background"]:
                request["locked_background"] = state["locked_background"]
                if backend == "klein":
                    plate_path = state["locked_background"]["plate"]["path"]
                    if plate_path not in request["references"]:
                        request["references"].append(plate_path)
                if backend == "zimage" and (not anchor.get("planned") or anchor["reason"] == PERFORMER_PORTRAIT):
                    import base64

                    request["location_plate_b64"] = base64.b64encode(
                        Path(state["locked_background"]["plate"]["path"]).read_bytes()
                    ).decode("ascii")
            elif enable_control and backend == "zimage":
                if spatial.get("conditioning"):
                    request.update(spatial["conditioning"])
                elif plate := panel_plates.get(panel.panel_id):
                    spatial["location_plate"] = {
                        "key": plate["key"], "path": plate["path"], "sha256": plate["sha256"],
                    }
                    _write(out / "spatial.json", spatial_plans)
                    if plate.get("depth_b64"):
                        request["control_image_b64"] = plate["depth_b64"]
                        request["control_scale"] = PLATE_CONTROL_SCALE
                    else:
                        import base64

                        request["location_plate_b64"] = base64.b64encode(
                            Path(plate["path"]).read_bytes()
                        ).decode("ascii")
                        request["location_strength"] = 0.78
            all_requests[panel.panel_id] = request
            reference_hashes = {
                path: hashlib.sha256(Path(path).read_bytes()).hexdigest()
                for path in request["references"]
            }
            for face in request.get("face_anchors", []):
                if face.get("path"):
                    actual = hashlib.sha256(Path(face["path"]).read_bytes()).hexdigest()
                    if actual != face["sha256"]:
                        raise ValueError("approved reference hash changed before rendering")
                    reference_hashes[face["path"]] = actual
            key = _digest(
                {
                    "request": {k: v for k, v in request.items() if k != "output_path"},
                    "reference_hashes": reference_hashes,
                    "context": seed_material,
                    "rendering_dependency": rendering_dependency,
                    "world_profile_digest": world_profile.digest if world_profile else None,
                    "style_override_hash": override["hash"] if override else None,
                    **({"face_anchor_plan": anchor} if backend == "zimage" and quality == "high" else {}),
                }
            )
            if backend == "klein":
                for ref in anchor.get("references", []):
                    if ref.get("sha256") and reference_hashes.get(ref["path"]) != ref["sha256"]:
                        raise ValueError("approved reference hash changed before rendering")
            old = manifest["panels"].get(panel.panel_id, {})
            manifest.setdefault("references", {})[panel.panel_id] = reference_info
            executed = old.get("executed_request")
            if not isinstance(executed, dict):
                # Read legacy receipts only when they exactly match the original dispatch.
                executed = request if _receipt_matches_request(old.get("receipt", {}), request, backend) else None
            valid = (
                resume
                and old.get("request_digest") == key
                and executed is not None
                and _retry_request_matches(request, executed, backend)
                and _receipt_matches_request(old.get("receipt", {}), executed, backend)
                and _klein_references_valid(old.get("receipt", {}), anchor)
                and _cached_face_receipt_valid(old, request)
                and old.get("receipt", {}).get("sha256") == old.get("sha256")
                and path.is_file()
                and hashlib.sha256(path.read_bytes()).hexdigest() == old.get("sha256")
            )
            if resume and not valid:
                for previous in previous_manifests:
                    cached = previous.get("panels", {}).get(panel.panel_id, {})
                    receipt = cached.get("receipt", {})
                    cached_path = Path(receipt.get("output_path", ""))
                    if (
                        cached.get("request_digest") == key
                        and cached_path.is_file()
                        and hashlib.sha256(cached_path.read_bytes()).hexdigest()
                        == cached.get("sha256")
                        and _klein_references_valid(receipt, anchor)
                        and _cached_face_receipt_valid(cached, request)
                        and receipt.get("sha256") == cached.get("sha256")
                        and _receipt_matches_request(receipt, dict(request, output_path=str(cached_path)), backend)
                        and receipt.get("prompt") == prompt
                        and receipt.get("seed") == seed
                        and receipt.get("protected_coverage") == {k: True for k in protected}
                    ):
                        path.parent.mkdir(parents=True, exist_ok=True)
                        if cached_path != path:
                            shutil.copyfile(cached_path, path)
                        old = dict(cached, receipt=dict(receipt, output_path=str(path)))
                        executed = request
                        manifest["panels"][panel.panel_id] = old
                        history += (
                            json.dumps(
                                {"request": request, "receipt": old["receipt"], "reused": True},
                                ensure_ascii=False,
                            )
                            + "\n"
                        )
                        _write_text(history_path, history)
                        valid = True
                        break
            if not valid:
                requests.append(request)
                dispatch_prompt, dispatch_seed = prompt, seed
            else:
                dispatch_prompt = executed["prompt"]
                dispatch_seed = executed["seed"]
            images[panel.panel_id] = path
            blocks = panel.source_blocks
            dispatch_request = dict(request, prompt=dispatch_prompt, seed=dispatch_seed)
            dispatch_digest = _execution_digest(key, dispatch_request, reference_hashes)
            projections.append(
                PanelPlan(
                    novel_id=board.novel_id,
                    chapter=board.chapter,
                    panel_seq=i,
                    panel_id=panel.panel_id,
                    scene_index=0,
                    segment_id=panel.segment_id,
                    slot_kind="scene",
                    lead_block=blocks[0] if blocks else -1,
                    block_indexes=blocks,
                    cast=[
                        {"self_id": m.entity_id, "persona_id": m.persona_id, "label": m.name}
                        for m in panel.cast
                    ],
                    cast_source="present" if panel.cast else "none",
                    location=entry["protected"].get("place", ""),
                    prompt=dispatch_prompt,
                    engine=backend,
                    width=width,
                    height=height,
                    seed=dispatch_seed,
                    image_path=str(path.relative_to(out)),
                    execution_digest=dispatch_digest,
                    cache_key=key,
                    provenance="generated",
                ).model_dump(mode="json")
            )
        if requests and backend == "klein" and quality == "preview":
            # Forecast prompt text only. Replan every batch as before and reuse
            # an embedding only for an exact match, never a predicted seed.
            prepare_render(lambda plan=plan, start=start: tuple(
                inputs(p, plan["panels"][j])[0]
                for j, p in enumerate(render_board.panels)
                if j >= start and p.shape.value != "text_only"
            ))
        receipts, measurements = _render(requests, backend) if requests else ([], None)
        if measurements is not None:
            manifest.setdefault("gpu_sessions", []).append(measurements)
        if len(receipts) != len(requests):
            raise RuntimeError("renderer returned an unexpected number of receipts")
        for request, receipt in zip(requests, receipts, strict=True):
            if receipt["panel_id"] != request["panel_id"]:
                raise RuntimeError("renderer returned mismatched panel ID")
            actual = hashlib.sha256(Path(request["output_path"]).read_bytes()).hexdigest()
            if (
                receipt["sha256"] != actual
                or not _receipt_matches_request(receipt, request, backend)
                or not _klein_references_valid(receipt, manifest["anchors"][request["panel_id"]])
                or receipt.get("prompt") != request["prompt"]
                or receipt.get("seed") != request["seed"]
                or receipt.get("protected_coverage") != {key: True for key in request["protected"]}
            ):
                raise RuntimeError("renderer receipt mismatch")
            history += (
                json.dumps({"request": request, "receipt": receipt}, ensure_ascii=False) + "\n"
            )
            _write_text(history_path, history)
            projection = next(p for p in projections if p["panel_id"] == request["panel_id"])
            manifest["panels"][request["panel_id"]] = {
                "request_digest": projection["cache_key"],
                "executed_request_digest": projection["execution_digest"],
                "sha256": actual,
                "receipt": receipt,
                "executed_request": request,
                **({"face_receipt_digest": _face_receipt_digest(receipt)} if request.get("face_anchors") else {}),
            }
        for panel in board.panels[start : start + 3]:
            if panel.shape.value == "text_only":
                continue
            observation = observe_panel(images[panel.panel_id], panel.panel_id, observations.copy())
            entry = next(item for item in chosen if item["panel_id"] == panel.panel_id)
            decision = correction_decision(
                observation,
                intentional_repetition=entry["repeat_intent"],
                attempts=0,
                max_attempts=1,
            )
            if decision.get("action") == "rerender" and corrections_used < chapter_budget:
                # Retry once with a new seed while retaining every protected clause.
                original = all_requests.get(panel.panel_id)
                if original is not None:
                    retry = dict(original, seed=(original["seed"] + 1) % (2**32))
                    if (backend != "zimage" and decision["reason"] == "unintentional_duplicate"
                            and not original.get("locked_background")):
                        retry["prompt"] += (
                            ". distinct composition and camera framing from previous panels"
                        )
                    retry_receipts, retry_measurements = _render([retry], backend)
                    if retry_measurements is not None:
                        manifest.setdefault("gpu_sessions", []).append(retry_measurements)
                    receipt = retry_receipts[0]
                    actual = hashlib.sha256(images[panel.panel_id].read_bytes()).hexdigest()
                    if (
                        receipt["panel_id"] != panel.panel_id
                        or not _receipt_matches_request(receipt, retry, backend)
                        or not _klein_references_valid(receipt, manifest["anchors"][panel.panel_id])
                        or receipt["sha256"] != actual
                        or receipt.get("prompt") != retry["prompt"]
                        or receipt.get("seed") != retry["seed"]
                        or receipt.get("protected_coverage")
                        != {key: True for key in retry["protected"]}
                    ):
                        raise RuntimeError("renderer retry receipt mismatch")
                    history += (
                        json.dumps(
                            {"request": retry, "receipt": receipt, "decision": decision},
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    _write_text(history_path, history)
                    manifest["panels"][panel.panel_id].update(
                        sha256=actual, receipt=receipt, executed_request=retry, refinement=decision
                    )
                    if retry.get("face_anchors"):
                        manifest["panels"][panel.panel_id]["face_receipt_digest"] = _face_receipt_digest(receipt)
                    corrections_used += 1
                    projection = next(p for p in projections if p["panel_id"] == panel.panel_id)
                    projection.update(seed=retry["seed"], prompt=retry["prompt"])
                    retry_digest = _execution_digest(
                        projection["cache_key"], retry,
                        {ref: hashlib.sha256(Path(ref).read_bytes()).hexdigest() for ref in
                         [*retry["references"], *(a["path"] for a in retry.get("face_anchors", []) if a.get("path"))]},
                    )
                    projection["execution_digest"] = retry_digest
                    manifest["panels"][panel.panel_id]["executed_request_digest"] = retry_digest
                    observation = observe_panel(
                        images[panel.panel_id], panel.panel_id, observations.copy()
                    )
            observation["planned_shot"] = next(
                item["shot"] for item in chosen if item["panel_id"] == panel.panel_id
            )
            observations.append(observation)
            if observation.get("duplicates"):
                manifest.setdefault("unverified_repetition", []).append(panel.panel_id)
            if observation.get("hard_defects"):
                manifest.update(
                    status="failed",
                    observations=observations,
                    error=f"unresolved image defect in {panel.panel_id}",
                )
                _write(manifest_path, manifest)
                raise RuntimeError(manifest["error"])
        if embedding_enabled:
            from echotales.pipeline.render.feedback import visual_neighbors

            batch_ids = {panel.panel_id for panel in board.panels[start : start + 3]}
            batch_observations = [o for o in observations if o.get("panel_id") in batch_ids]
            missing_paths = {}
            for observation in batch_observations:
                digest = observation["descriptor"]["sha256"]
                if digest not in embedding_cache:
                    missing_paths.setdefault(digest, str(images[observation["panel_id"]]))
            if missing_paths and embedding_missing is None:
                features, measurements, embedding_missing = _embed(list(missing_paths.values()))
                if measurements is not None:
                    manifest.setdefault("embedding_gpu_sessions", []).append(measurements)
                if embedding_missing is None:
                    if len(features) != len(missing_paths):
                        raise RuntimeError(
                            "embedding worker returned an unexpected number of features"
                        )
                    for digest, feature in zip(missing_paths, features, strict=True):
                        if not _valid_feature(feature, digest):
                            raise RuntimeError("embedding worker returned an invalid feature")
                        embedding_cache[digest] = feature
            for observation in batch_observations:
                digest = observation["descriptor"]["sha256"]
                feature = embedding_cache.get(digest)
                if feature is None:
                    observation["visual_similarity"] = {
                        "status": "unverified",
                        "reason": embedding_missing,
                    }
                    continue
                neighbor = visual_neighbors(feature, feature_history)
                previous_index = neighbor.get("previous_index")
                observation["visual_similarity"] = {
                    **neighbor,
                    "previous_panel_id": feature_panel_ids[previous_index]
                    if previous_index is not None
                    else None,
                    "status": "unverified",
                    "model": feature["model"],
                    "revision": feature["revision"],
                }
                feature_history.append(feature)
                feature_panel_ids.append(observation["panel_id"])
            manifest["embeddings"] = embedding_cache
            manifest["embedding_status"] = (
                "unverified_missing_weights" if embedding_missing else "available_unverified"
            )
            if embedding_missing:
                manifest["embedding_warning"] = embedding_missing
        manifest["observations"] = observations
        manifest["status"] = "rendering"
        _write(manifest_path, manifest)
    release_render()
    plan["panels"] = chosen
    _write(out / "spatial.json", spatial_plans)
    if source_metadata is not None:
        _write(out / "storyboard.json", board.model_dump(mode="json"))
        _write(out / "storyboard.meta.json", source_metadata)
    _write(out / "sequence.json", plan)
    _write_text(
        out / "panel_plan.jsonl",
        "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in projections),
    )
    from echotales.pipeline.render.continuity import audit_continuity

    continuity_audit = audit_continuity(continuity, images)
    _write(out / "continuity_audit.json", continuity_audit)
    manifest["continuity_audit"] = "continuity_audit.json"
    manifest["background_preservation_status"] = continuity_audit["status"]
    _write(manifest_path, manifest)
    if continuity_audit["critical_failures"]:
        raise ValueError("background continuity failed; export withheld; inspect continuity_audit.json")
    exports = export_adaptation(board, plan, images, out, fmt)
    # Export receipts attest only to the exact source-linked letters actually placed.
    letters = {(item["panel_id"], item["index"]): item for item in exports["letters"]}
    lettering = []
    for panel in board.panels:
        spans = [
            letter.source_span_id
            for index, letter in enumerate(panel.letters)
            if letter.source_span_id
            and (item := letters.get((panel.panel_id, index)))
            and item.get("text") == letter.text
            and item.get("kind") == letter.kind.value
        ]
        # Report shortened/omitted display text separately from exact evidence matching.
        display_entries = [
            {
                "index": index,
                "kind": letter.kind.value,
                "display_text": (
                    item.get("display_text")
                    if (item := letters.get((panel.panel_id, index))) and item.get("display_text") is not None
                    else (letter.display_text or letter.text)
                ),
                "omitted": bool(
                    (item := letters.get((panel.panel_id, index))).get("omitted", letter.display_omit)
                    if item
                    else letter.display_omit
                ),
            }
            for index, letter in enumerate(panel.letters)
        ]
        lettering.append({
            "panel_id": panel.panel_id,
            "accepted": True,
            "lettered_span_ids": spans,
            "display_text": display_entries,
        })
    audience_plan = plan_sequence(
        board,
        quality="fast" if quality == "preview" else quality,
        observations=tuple(observations + lettering),
        arc_memory=arc_memory,
    )
    for entry, audience in zip(plan["panels"], audience_plan["panels"], strict=True):
        entry["audience"] = audience["audience"]
    if backend == "stub":
        visual_audit = {"status": "skipped", "reason": "stub renderer output is not an artwork candidate"}
    else:
        audit_items = _vision_audit_items(render_board, design, images)
        try:
            visual_audit = _run_factual_visual_audit(audit_items)
        except Exception as exc:
            visual_audit = {"status": "unavailable", "reason": f"{type(exc).__name__}: {exc}"}
    manifest["factual_visual_audit_status"] = visual_audit["status"]
    manifest["factual_visual_audit"] = visual_audit
    rows = visual_audit.get("rows", [])
    row_by_panel = {row["panel_id"]: row for row in rows if isinstance(row, dict) and row.get("panel_id")}
    for panel_id, row in row_by_panel.items():
        image_path = images.get(panel_id)
        if image_path and Path(image_path).is_file():
            row["image_sha256"] = hashlib.sha256(Path(image_path).read_bytes()).hexdigest()
    for observation in observations:
        row = row_by_panel.get(observation.get("panel_id"))
        if row:
            observation["factual_visual_check"] = row
    for entry in plan["panels"]:
        row = row_by_panel.get(entry["panel_id"])
        if row:
            entry["realized_factual_visual_check"] = row
    manifest["observations"] = observations
    _write(manifest_path, manifest)
    _write(out / "sequence.json", plan)
    _write(out / "lettering_receipts.json", lettering)
    from echotales.pipeline.storyboard.visual_timeline import (
        build_visual_timeline,
    )

    _write(out / "visual_timeline.json", build_visual_timeline(board, manifest, plan, lettering))
    manifest.update(
        status="complete",
        exports=exports,
        design_plan="design.json",
        spatial_plan="spatial.json",
        lettering_receipts="lettering_receipts.json",
        visual_timeline="visual_timeline.json",
        visual_timeline_sha256=hashlib.sha256((out / "visual_timeline.json").read_bytes()).hexdigest(),
    )
    _write(manifest_path, manifest)
    return {
        "out_dir": str(out),
        "manifest": str(manifest_path),
        "status": "complete",
        "exports": exports,
        "visual_verification": "unverified",
        "factual_visual_audit_status": visual_audit["status"],
        "source_verification": "unverified" if source_key == "unverified" else "verified",
    }
