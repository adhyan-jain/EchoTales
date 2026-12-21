"""Offline single-subject anchored face detail for the Z-Image renderer."""
from __future__ import annotations

import base64
import io
import logging
from functools import lru_cache

log = logging.getLogger(__name__)
_warned_no_detector = False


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
            log.warning('anchor detectors unavailable (%s); speaker tails are suppressed rather than guessed', exc)
        return None


def safe_detect_faces(image):
    return _safe(detect_faces, image)


def safe_detect_persons(image):
    return _safe(detect_persons, image)


def detect_panel_boxes(image):
    """Faces and persons for lettering; `single_subject` keeps the strict detectors because it must fail loudly."""
    return {'faces': safe_detect_faces(image), 'persons': safe_detect_persons(image)}


def single_subject(reference, image):
    """Resolve a face only when both the reference and subject are unambiguous."""
    ref_faces, faces, persons = detect_faces(reference), detect_faces(image), detect_persons(image)
    if len(ref_faces) != 1 or len(faces) != 1 or len(persons) != 1:
        raise ValueError(f'anchor reference was not consumed: expected one face in each image and one generated person, found {len(ref_faces)} reference faces, {len(faces)} generated faces and {len(persons)} generated persons')
    face, person = faces[0], persons[0]
    center = ((face[0] + face[2]) / 2, (face[1] + face[3]) / 2)
    if not (person[0] <= center[0] <= person[2] and person[1] <= center[1] <= person[3]):
        raise ValueError('anchor reference was not consumed: face does not map to the detected person')
    return ref_faces[0], face


def detail_face(image, reference, face, ref_face, refine):
    """Blend a detected reference face into a crop, refine, then feather it back."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter

    x0, y0, x1, y1 = face
    cx, cy = (x0+x1)/2, (y0+y1)/2
    half = max(32, x1-x0, y1-y0)*0.95
    box = (max(0, round(cx-half)), max(0, round(cy-half)), min(image.width, round(cx+half)), min(image.height, round(cy+half)))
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
    ImageDraw.Draw(mask).ellipse((int(tw*.14), int(th*.12), int(tw*.86), int(th*.88)), fill=int(255*.44))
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


def anchored_worker_class():
    """Create a worker that keeps the normal staged encoder and GPU-resident pipeline."""
    import os

    from echotales.pipeline.workers_zimage import (
        GUIDANCE,
        LocalZImageWorker,
        _verify_component,
        lora_args,
    )

    class AnchoredWorker(LocalZImageWorker):
        def _encode(self, requests, sections=None):
            embeds, plans = super()._encode(requests, sections)
            self._anchor_embeds = embeds
            return embeds, plans

        def generate_many(self, requests, sections=None, **kwargs):
            import torch
            from diffusers import ZImageImg2ImgPipeline
            from PIL import Image

            responses = super().generate_many(requests, sections, **kwargs)
            pipe = self._pipe
            for idx, (request, response) in enumerate(zip(requests, responses, strict=True)):
                if not request.reference_images_b64:
                    continue
                reference = Image.open(io.BytesIO(base64.b64decode(request.reference_images_b64[0], validate=True))).convert('RGB')
                image = Image.open(io.BytesIO(response.image_bytes)).convert('RGB')
                ref_face, face = single_subject(reference, image)
                group = tuple((str(a), str(p), float(w)) for a, p, w in request.lora_adapters)
                self._apply_adapter_group(pipe, lora_args(os.environ), group)
                _verify_component(pipe.transformer, 'transformer')
                _verify_component(pipe.vae, 'VAE')
                i2i = ZImageImg2ImgPipeline(scheduler=pipe.scheduler, vae=pipe.vae, text_encoder=None, tokenizer=None, transformer=pipe.transformer)
                def refine(crop, *, pipeline=i2i, embedding=self._anchor_embeds[idx], seed=request.seed):
                    return pipeline(prompt_embeds=[embedding.cuda()], image=crop, strength=.42,
                               height=crop.height, width=crop.width, num_inference_steps=12,
                               guidance_scale=GUIDANCE, generator=torch.Generator('cuda').manual_seed(seed)).images[0]
                result = detail_face(image, reference, face, ref_face, refine)
                buf = io.BytesIO()
                result.save(buf, format='PNG')
                response.image_b64 = base64.b64encode(buf.getvalue()).decode('ascii')
                response.conditioned = True
                response.conditioning_source = '+'.join(filter(None, (response.conditioning_source, 'anchor_face')))
            return responses
    return AnchoredWorker
