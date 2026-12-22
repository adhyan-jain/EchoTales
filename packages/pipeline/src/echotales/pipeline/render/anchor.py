"""Offline identity-scoped face detailing for the Z-Image renderer."""
from __future__ import annotations

import base64
import hashlib
import io
import logging
from functools import lru_cache
from itertools import pairwise

log = logging.getLogger(__name__)
_warned_no_detector = False
PERFORMER_PORTRAIT = "performer_portrait"


@lru_cache(maxsize=4)
def _load_session(repo, filename):
    """One ONNX session per detector: rebuilding it for every panel re-read the model from disk each call."""
    import onnxruntime as ort
    from huggingface_hub import hf_hub_download

    path = hf_hub_download(repo, filename, local_files_only=True)
    return ort.InferenceSession(path, providers=['CPUExecutionProvider'])


def _detect(image, repo, filename, threshold):
    """Return non-overlapping boxes using a locally cached detector."""
    import numpy as np
    from PIL import Image

    session = _load_session(repo, filename)
    arr = (np.asarray(image.resize((640, 640), Image.Resampling.BILINEAR), dtype=np.float32) / 255).transpose(2, 0, 1)[None]
    out = session.run(None, {'images': arr})[0][0]
    preds = out if out.shape[0] == 5 else out.T
    w, h = image.size
    candidates = []
    for idx in np.where(preds[4] >= threshold)[0]:
        cx, cy, bw, bh = (float(v) for v in preds[:4, idx])
        box = (max(0, int((cx-bw/2)*w/640)), max(0, int((cy-bh/2)*h/640)),
               min(w, int((cx+bw/2)*w/640)), min(h, int((cy+bh/2)*h/640)))
        if box[2]-box[0] > 16 and box[3]-box[1] > 16:
            candidates.append((float(preds[4, idx]), box))
    def iou(a, b):
        inter = max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))
        return inter / max(1, (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1])-inter)
    kept = []
    for _, box in sorted(candidates, reverse=True):
        if all(iou(box, other) < 0.45 for other in kept):
            kept.append(box)
    return kept


def detect_faces(image):
    return _detect(image, 'deepghs/anime_face_detection', 'face_detect_v1.4_s/model.onnx', 0.307)


def detect_persons(image):
    return _detect(image, 'deepghs/anime_person_detection', 'person_detect_v1.3_s/model.onnx', 0.35)


def _safe(detector, image):
    """None means the detector is unavailable; [] means it ran and found nothing, which lettering must tell apart."""
    global _warned_no_detector
    try:
        return detector(image)
    except (ImportError, OSError, RuntimeError) as exc:
        if not _warned_no_detector:
            _warned_no_detector = True
            log.warning('anchor detectors unavailable (%s); skipping face refinement and suppressing speaker tails', exc)
        return None


def safe_detect_faces(image):
    return _safe(detect_faces, image)


def safe_detect_persons(image):
    return _safe(detect_persons, image)


def detect_panel_boxes(image):
    return {'faces': safe_detect_faces(image), 'persons': safe_detect_persons(image)}


def _horizontal_order(boxes):
    # Equal centres and horizontally overlapping faces cannot establish screen order.
    ordered = sorted(boxes, key=lambda b: b[0] + b[2])
    return ordered if all(a[2] <= b[0] for a, b in pairwise(ordered)) else []


def map_faces_to_cast(actors, faces, persons):
    """Map the full cast or abstain, since detector rank once attached tails to bystanders."""
    from .spatial import order_explicit_slots

    if not actors or faces is None or persons is None:
        return {}
    if len(actors) == 1 and len(faces) > 1 and actors[0].get("source_type") == PERFORMER_PORTRAIT:
        from .subjects import is_anonymous

        if not is_anonymous(actors[0]["self_id"]):
            return {}
        # A group counted as one actor, so the old equal-count rule abstained on its crowd.
        # Twice the area is about 40% larger per side for similar boxes, beyond a small detector variation.
        def area(box):
            return (box[2] - box[0]) * (box[3] - box[1])

        face, *others = sorted(faces, key=area, reverse=True)
        if area(face) < 2 * area(others[0]):
            return {}
        # Clipping to the detected extent preserves every possible overlap with another face.
        crop = _crop_box(face, max(box[2] for box in faces), max(box[3] for box in faces))
        if any(_overlaps(crop, other) for other in others):
            return {}
        faces = [face]
    elif len(actors) != len(faces) or len(faces) != len(persons):
        return {}
    owners = {}
    for face in faces:
        cx, cy = (face[0] + face[2]) / 2, (face[1] + face[3]) / 2
        containing = [p for p in persons if p[0] <= cx <= p[2] and p[1] <= cy <= p[3]]
        if len(containing) != 1:
            return {}
        person = containing[0]
        if any((face[0] < person[0], face[1] < person[1], face[2] > person[2], face[3] > person[3])):
            return {}
        owners[face] = person
    if len(set(owners.values())) != len(actors):
        return {}
    if len(actors) == 1:
        return {actors[0]['index']: faces[0]}
    indices = order_explicit_slots([(a['index'], a.get('position')) for a in actors])
    ordered = _horizontal_order(faces)
    person_centres = [owners[f][0] + owners[f][2] for f in ordered]
    if not indices or not ordered or any(a >= b for a, b in pairwise(person_centres)):
        return {}
    return dict(zip(indices, ordered, strict=True))


def _crop_box(face, width, height):
    x0, y0, x1, y1 = face
    cx, cy = (x0+x1)/2, (y0+y1)/2
    half = max(32, x1-x0, y1-y0)*0.95
    return (max(0, round(cx-half)), max(0, round(cy-half)), min(width, round(cx+half)), min(height, round(cy+half)))


def _overlaps(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def detail_face(image, reference, face, ref_face, refine):
    """Restore the v3 crop and feathering used by the sentinels in run_v3_sentinels.py."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter

    box = _crop_box(face, *image.size)
    cw, ch = box[2]-box[0], box[3]-box[1]
    if min(cw, ch) < 32:
        raise ValueError('anchor face crop is too small')
    scale = 896 / max(cw, ch)
    size = (max(256, round(cw*scale)//16*16), max(256, round(ch*scale)//16*16))
    crop = image.crop(box).resize(size, Image.Resampling.LANCZOS)
    ax0, ay0, ax1, ay1 = ref_face
    px, py = max(8, int((ax1-ax0)*0.28)), max(8, int((ay1-ay0)*0.28))
    ref = reference.crop((max(0, ax0-px), max(0, ay0-py), min(reference.width, ax1+px), min(reference.height, ay1+py)))
    tx0, ty0, tx1, ty1 = int(size[0]*.2), int(size[1]*.2), int(size[0]*.8), int(size[1]*.8)
    tw, th = tx1-tx0, ty1-ty0
    src = np.asarray(ref.resize((tw, th), Image.Resampling.LANCZOS), dtype=np.float32)
    dst = np.asarray(crop.crop((tx0, ty0, tx1, ty1)), dtype=np.float32)
    sm, ss = src.mean((0, 1)), np.maximum(src.std((0, 1)), 1e-3)
    matched = np.clip((src-sm)*np.clip(dst.std((0, 1))/ss, .55, 1.8)+dst.mean((0, 1)), 0, 255).astype(np.uint8)
    mask = Image.new('L', (tw, th))
    ImageDraw.Draw(mask).ellipse((int(tw*.14), int(th*.12), int(tw*.86), int(th*.88)), fill=int(255*.52))
    mask = mask.filter(ImageFilter.GaussianBlur(max(6, int(min(tw, th)*.12))))
    crop.paste(Image.fromarray(matched), (tx0, ty0), mask)
    refined = refine(crop).resize((cw, ch), Image.Resampling.LANCZOS)
    mask = Image.new('L', (cw, ch))
    mx, my = max(4, int(cw*.08)), max(4, int(ch*.08))
    ImageDraw.Draw(mask).ellipse((mx, my, cw-mx, ch-my), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(max(8, int(min(cw, ch)*.09))))
    result = image.copy()
    result.paste(refined, box[:2], mask)
    return result


_RECEIPT_FIELDS = ('index', 'self_id', 'persona_id', 'asset_id', 'sha256')
_UNMAPPED = frozenset({'detectors_unavailable', 'uncertain_face_mapping'})
_FACE_SKIPS = frozenset({'overlapping_regions', 'unusable_crop', 'reference_face_unavailable'})


def face_receipt_identity(actor):
    prompt = actor.get('prompt')
    return {**{key: actor.get(key) for key in _RECEIPT_FIELDS},
            'prompt_digest': hashlib.sha256(prompt.encode()).hexdigest() if prompt else None}


def _face_seed(seed, index):
    # V3 offset the scene seed by 500; cast indices give each face its own stream.
    return (seed + 500 + index) % 2**32


def refine_panel_faces(image, actors, refine, *, seed):
    """Abstain before refinement if a bystander or neighbouring crop could receive a cast identity."""
    from PIL import Image

    boxes = detect_panel_boxes(image)
    mapped = map_faces_to_cast(actors, boxes['faces'], boxes['persons'])
    regions = {index: _crop_box(face, *image.size) for index, face in mapped.items()}
    receipts = []
    for actor in actors:
        index = actor['index']
        face = mapped.get(index)
        region = regions.get(index)
        receipt = dict(face_receipt_identity(actor), box=list(face) if face else None, status='skipped', seed=None)
        if face is None:
            reason = ('detectors_unavailable' if None in boxes.values() else 'uncertain_face_mapping')
        elif not actor.get('image_b64'):
            reason = 'no_approved_reference'
        elif (min(face[2] - face[0], face[3] - face[1]) < 17
              or min(region[2] - region[0], region[3] - region[1]) < 32):
            reason = 'unusable_crop'
        elif any(_overlaps(region, other) for key, other in regions.items() if key != index):
            reason = 'overlapping_regions'
        else:
            content = base64.b64decode(actor['image_b64'], validate=True)
            if hashlib.sha256(content).hexdigest() != actor['sha256']:
                raise ValueError('approved reference hash changed before refinement')
            try:
                with Image.open(io.BytesIO(content)) as raw:
                    reference = raw.convert('RGB')
            except OSError:
                reference = None
            ref_faces = safe_detect_faces(reference) if reference is not None else None
            if not ref_faces or len(ref_faces) != 1:
                reason = 'reference_face_unavailable'
            else:
                face_seed = _face_seed(seed, index)
                image = detail_face(image, reference, face, ref_faces[0],
                                    lambda crop, actor=actor, face_seed=face_seed: refine(crop, actor, face_seed))
                reason = 'refined'
                receipt.update(status='applied', seed=face_seed)
        receipts.append(dict(receipt, reason=reason))
    return image, receipts


def face_receipts_valid(actors, receipts, width, height, seed):
    """Reject old aggregate flags and unverifiable success claims before publication or reuse."""
    from .spatial import order_explicit_slots

    if not isinstance(receipts, list) or len(actors) != len(receipts):
        return False
    regions = {}
    applied = set()
    for actor, receipt in zip(actors, receipts, strict=True):
        expected = face_receipt_identity(actor)
        if (not isinstance(receipt, dict) or receipt.keys() != expected.keys() | {'box', 'status', 'reason', 'seed'}
                or any(receipt[k] != v for k, v in expected.items())):
            return False
        box, status, reason = receipt.get('box'), receipt.get('status'), receipt.get('reason')
        has_reference = bool(actor.get('prompt'))
        if status == 'skipped' and receipt['seed'] is not None:
            return False
        if box is None:
            if status != 'skipped' or reason not in _UNMAPPED:
                return False
            continue
        if (not isinstance(box, list) or len(box) != 4 or any(type(v) is not int for v in box)
                or not (0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height)):
            return False
        regions[actor['index']] = _crop_box(box, width, height)
        if status == 'applied' and has_reference and reason == 'refined':
            x0, y0, x1, y1 = regions[actor['index']]
            if (min(box[2] - box[0], box[3] - box[1]) < 17 or min(x1 - x0, y1 - y0) < 32
                    or type(receipt['seed']) is not int or receipt['seed'] != _face_seed(seed, actor['index'])):
                return False
            applied.add(actor['index'])
        elif status != 'skipped' or (reason not in _FACE_SKIPS if has_reference else reason != 'no_approved_reference'):
            return False
    # Mapping is all-or-nothing, even when some actors have no reference.
    if regions and len(regions) != len(actors):
        return False
    if len(regions) > 1:
        order = order_explicit_slots([(a['index'], a.get('position')) for a in actors])
        mapped = dict(zip((a['index'] for a in actors), (r['box'] for r in receipts), strict=True))
        if not order or [mapped[i] for i in order] != _horizontal_order(list(mapped.values())):
            return False
    return all(not _overlaps(regions[i], box) for i in applied for j, box in regions.items() if i != j)


def refine_zimage_faces(pipe, image, actors, embeddings, seed):
    """Use the same resident transformer and VAE as the scene with per-face embeddings."""
    import torch
    from diffusers import ZImageImg2ImgPipeline
    from echotales.pipeline.workers_zimage import GUIDANCE, _verify_component

    i2i = None

    def refine(crop, actor, face_seed):
        nonlocal i2i
        if i2i is None:
            _verify_component(pipe.transformer, 'transformer')
            _verify_component(pipe.vae, 'VAE')
            i2i = ZImageImg2ImgPipeline(scheduler=pipe.scheduler, vae=pipe.vae, text_encoder=None,
                                       tokenizer=None, transformer=pipe.transformer)
        return i2i(prompt_embeds=[embeddings[actor['index']].cuda()], image=crop, strength=.45,
                   height=crop.height, width=crop.width, num_inference_steps=12,
                   guidance_scale=GUIDANCE, generator=torch.Generator('cuda').manual_seed(face_seed)).images[0]

    return refine_panel_faces(image, actors, refine, seed=seed)
