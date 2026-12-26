"""Run-local face references for anonymous speakers in high-quality Z-Image renders."""

import hashlib
import io
import json
import logging
import re
from pathlib import Path

from echotales.pipeline.bible.world_style import NEUTRAL_STYLE_ANCHOR
from echotales.pipeline.persistence import atomic_write
from PIL import Image

from . import anchor

_SIZE = (512, 512)
# "older" alone left v13's portrait with a smooth face and black hair; the age has to be drawn, not named.
_AGE_LOOK = {"older": "elderly, deeply wrinkled face, grey hair", "young": "young, smooth youthful face",
             "middle-aged": "middle-aged, lined face"}
# A cast member's age carries "man" or "woman" and missed the table above, which left faces too young. No hair colour
# here: these are described people, and an old one may have red hair.
_AGE_WITH_NOUN = re.compile(r"(older|old|elderly|middle-aged|young)(,?)\s+(.+)", re.I)
_AGE_DRAWN = {"old": ("elderly", "deeply wrinkled face"), "older": ("elderly", "deeply wrinkled face"),
              "elderly": ("elderly", "deeply wrinkled face"), "middle-aged": ("middle-aged", "lined face"),
              "young": ("young", "smooth youthful face")}
_NEGATION = re.compile(r"\b(?:no|not|never|without|avoid|exclude)\b|n['’]t\b", re.I)
log = logging.getLogger(__name__)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _drawn_age(age):
    if compound := _AGE_WITH_NOUN.fullmatch(age):
        word, face = _AGE_DRAWN[compound[1].lower()]
        return f"{word}{compound[2]} {compound[3]}, {face}"
    return _AGE_LOOK.get(age, age)


def portrait_prompt(lead, slot, *, token_counter, limit):
    # Z-Image is CFG-free. Keep positive style clauses and only the slot's attested cues and its casting look.
    lead = lead or NEUTRAL_STYLE_ANCHOR
    if _NEGATION.search(lead):
        lead = ", ".join(
            clause.strip() for clause in re.split(r"[,;.!?]", lead)
            if clause.strip() and not _NEGATION.search(clause)
        ) or NEUTRAL_STYLE_ANCHOR
    subject = ", ".join(filter(None, ("close-up portrait, one centered face", _drawn_age(slot.age),
                                       slot.look, slot.cue)))
    prompt = f"{lead.rstrip(' .')}, {subject}"
    return prompt if token_counter(prompt) <= limit else f"{NEUTRAL_STYLE_ANCHOR.rstrip('.')}, {subject}"


def _request(directory, token, prompt, seed):
    return {
        "panel_id": token, "prompt": prompt, "seed": seed, "width": _SIZE[0], "height": _SIZE[1],
        "output_path": str(directory / f"{token.removeprefix('performer:')}-{seed:08x}.png"),
        "protected": {}, "references": [], "anchor": False,
    }


def _candidate(request, receipt, receipt_matches):
    path = Path(request["output_path"])
    if not isinstance(receipt, dict) or not receipt_matches(receipt, request, "zimage"):
        return None
    try:
        pixels = path.read_bytes()
    except OSError:
        return None
    sha256 = hashlib.sha256(pixels).hexdigest()
    return (sha256, pixels) if receipt.get("sha256") == sha256 else None


def _candidates(batch, dependency, render, receipt_matches, measurements):
    """Read validated cached candidates and dispatch misses as one render batch."""
    results, missing = {}, []
    for identity, request in batch:
        token = request["panel_id"]
        sidecar = Path(request["output_path"]).with_suffix(".json")
        expected = {"identity": identity, "prompt": request["prompt"], "seed": request["seed"],
                    "rendering_dependency": dependency}
        try:
            cached = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = None
        if isinstance(cached, dict) and all(cached.get(key) == value for key, value in expected.items()):
            receipt = cached.get("receipt")
            candidate = _candidate(request, receipt, receipt_matches)
            if candidate and cached.get("sha256") == candidate[0] and cached.get("receipt_digest") == _digest(receipt):
                results[token] = (candidate, None)
                continue
        missing.append((request, sidecar, expected))

    if not missing:
        return results
    try:
        receipts, measurement = render([request for request, _, _ in missing], "zimage")
    except (OSError, RuntimeError, ValueError) as exc:
        log.warning("performer portrait rendering failed: %s", exc)
        results.update((request["panel_id"], (None, "portrait_render_failed")) for request, _, _ in missing)
        return results
    if measurement is not None:
        measurements.append(measurement)
    if len(receipts) != len(missing):
        receipts = [None] * len(missing)
    for (request, sidecar, expected), receipt in zip(missing, receipts, strict=True):
        candidate = _candidate(request, receipt, receipt_matches)
        if candidate is not None:
            atomic_write(sidecar, json.dumps(dict(expected, sha256=candidate[0], receipt=receipt,
                                                  receipt_digest=_digest(receipt)), indent=2))
        results[request["panel_id"]] = (candidate, None if candidate else "portrait_receipt_mismatch")
    return results


def _screen(pixels, accepted, alike=None):
    from echotales.pipeline.pages import face_eval
    from numpy import isfinite

    try:
        with Image.open(io.BytesIO(pixels)) as raw:
            if raw.size != _SIZE:
                return None, "invalid_portrait_image"
            image = raw.convert("RGB")
    except (OSError, ValueError):
        return None, "invalid_portrait_image"
    try:
        faces = anchor.safe_detect_faces(image)
    except Exception as exc:
        log.warning("performer face detection failed: %s", exc)
        faces = None
    if faces is None:
        return None, "face_detector_unavailable"
    if len(faces) != 1:
        return None, "portrait_face_count"
    try:
        embedding = face_eval.embed_face(image.crop(faces[0]), "ccip", device="cpu", local_only=True)
        scores = [face_eval.pair_similarity(embedding, other, "ccip", local_only=True) for other in accepted]
    except Exception as exc:
        log.warning("performer CCIP screening failed: %s", exc)
        return None, "ccip_unavailable"
    if not isfinite(embedding).all() or not isfinite(scores).all():
        return None, "ccip_invalid_score"
    if any(score >= (alike or 1 - face_eval._CCIP_DEFAULT_DIST_THRESHOLD) for score in scores):
        return embedding, "portrait_lookalike"
    return embedding, None


def generate_performer_portraits(jobs, *, out, rendering_dependency, render, receipt_matches, known=(), alike=None):
    """Screen in identity order so panel order cannot decide which lookalike survives.

    `known` are portraits approved earlier: a new face must not look like one of them either.
    `alike` sets another lookalike score and keeps the second try when both are refused for it. The default refused 10
    of 12 people of one opening scene, an old woman as a middle-aged man among them (0.94; two pictures of one person
    score 0.95 to 0.98 in this style, 2026-12-24), and who has no portrait gets a new face in every picture.
    """
    directory = out / "performer_portraits"
    batch = []
    for (novel, chapter, role, span), prompt in sorted(jobs.items()):
        identity = {"novel_id": novel, "chapter": chapter, "role_id": role, "source_span_id": span}
        digest = _digest(identity)
        # Two panels of one group drew the same face with text and scene seeds alone.
        # Give each source turn its own portrait stream, independent of panel composition and history.
        batch.append((identity, _request(directory, f"performer:{digest}", prompt, int(digest[:8], 16))))
    accepted, results, measurements = [], {}, []
    for path in known:
        try:
            embedding, reason = _screen(Path(path).read_bytes(), [])
        except OSError:
            embedding, reason = None, "unreadable"
        if reason is None:
            accepted.append(embedding)
        else:
            log.warning("approved portrait left out of lookalike screening: %s (%s)", path, reason)
    for start in range(0, len(batch), 3):
        chunk = batch[start:start + 3]
        candidates = _candidates(chunk, rendering_dependency, render, receipt_matches, measurements)
        for identity, request in chunk:
            token = request["panel_id"]
            candidate, reason = candidates[token]
            attempts = []
            for attempt in range(2):
                if candidate:
                    sha256, pixels = candidate
                    embedding, reason = _screen(pixels, accepted, alike)
                attempts.append({"seed": request["seed"], "reason": reason})
                if reason is None or (alike and attempt and reason == "portrait_lookalike"):
                    accepted.append(embedding)
                    results[token] = dict(identity=identity, attempts=attempts, status="ready", sha256=sha256,
                                          path=request["output_path"], prompt=request["prompt"])
                    break
                if attempt or reason not in {"portrait_lookalike", "portrait_face_count"}:
                    results[token] = dict(identity=identity, attempts=attempts, status="unresolved", reason=reason)
                    break
                seed = int(_digest([token, "retry"])[:8], 16)
                if seed == request["seed"]:
                    seed = (seed + 1) % 2**32
                request = _request(directory, token, request["prompt"], seed)
                candidate, reason = _candidates(
                    [(identity, request)], rendering_dependency, render, receipt_matches, measurements,
                )[token]
    return results, measurements
