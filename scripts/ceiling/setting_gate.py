"""Zero-shot CLIP setting gate (time_of_day + interior/exterior) and embedding duplicate detector."""

from __future__ import annotations

import gc
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

CLIP_MODEL_ID = "openai/clip-vit-large-patch14"
DEFAULT_DUPLICATE_THRESHOLD = 0.90

_TIME_PROMPTS: tuple[tuple[str, str], ...] = (
    ("day", "bright midday daylight scene under a daytime sky"),
    ("afternoon", "bright warm afternoon sunlight"),
    ("sunset", "golden-orange and crimson sunset light"),
    ("night", "nocturnal night scene with a dark night sky, moon, or glowing night lanterns"),
)

_SPACE_PROMPTS: tuple[tuple[str, str], ...] = (
    ("interior", "indoors inside a building, room, wooden hall, corridor, or study with walls or window frame"),
    ("exterior", "outdoors in the open air on a rocky mountain cliff, street, courtyard, or under open sky"),
)

_INTERIOR_RE = re.compile(
    r"\b(?:room|hall|corridor|bedroom|study|chamber|garret|office|basement|interior|cabin|temple|house|inn|tavern|cave)\b",
    re.I,
)
_EXTERIOR_RE = re.compile(
    r"\b(?:cliff|mountain|street|road|forest|field|courtyard|plaza|park|river|sea|garden|balcony|rooftop|outdoor|exterior|village)\b",
    re.I,
)
_ABSTRACT_RE = re.compile(r"\b(?:inset|thought_inset|abstract|void|dream)\b", re.I)

_CLIP_CACHE: dict[str, Any] = {}


def normalize_time_bucket(time_of_day: str | None) -> str:
    t = (time_of_day or "").strip().lower()
    if t in ("morning", "midday", "day", "noon"):
        return "day"
    if t in ("afternoon", "late_afternoon"):
        return "afternoon"
    if t in ("sunset", "dusk", "evening"):
        return "sunset"
    if t in ("night", "midnight"):
        return "night"
    return "night"


def classify_expected_space(location_id: str | None) -> str:
    loc = (location_id or "").strip().replace("_", " ")
    if not loc:
        return "unknown"
    if _ABSTRACT_RE.search(loc):
        return "abstract"
    if _INTERIOR_RE.search(loc):
        return "interior"
    if _EXTERIOR_RE.search(loc):
        return "exterior"
    return "unknown"


def _get_clip():
    if "model" not in _CLIP_CACHE:
        import torch
        from transformers import CLIPModel, CLIPProcessor

        device = "cuda" if torch.cuda.is_available() else "cpu"
        dtype = torch.float16 if device == "cuda" else torch.float32
        proc = CLIPProcessor.from_pretrained(CLIP_MODEL_ID, local_files_only=True)
        model = CLIPModel.from_pretrained(CLIP_MODEL_ID, torch_dtype=dtype, local_files_only=True).to(device)
        model.eval()
        _CLIP_CACHE["proc"] = proc
        _CLIP_CACHE["model"] = model
        _CLIP_CACHE["device"] = device
    return _CLIP_CACHE["model"], _CLIP_CACHE["proc"], _CLIP_CACHE["device"]


def unload_setting_model() -> None:
    if _CLIP_CACHE:
        _CLIP_CACHE.clear()
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass


def _score_zero_shot(image_path: str | Path, labels_and_prompts: tuple[tuple[str, str], ...]) -> dict[str, float]:
    import torch

    model, proc, device = _get_clip()
    texts = [p for _, p in labels_and_prompts]
    with Image.open(image_path) as im:
        rgb = im.convert("RGB")
        inputs = proc(text=texts, images=rgb, return_tensors="pt", padding=True).to(device)
    with torch.inference_mode():
        out = model(**inputs)
        probs = out.logits_per_image.softmax(dim=-1)[0].detach().cpu().tolist()
    return {lbl: float(pr) for (lbl, _), pr in zip(labels_and_prompts, probs, strict=True)}


def score_time_of_day(image_path: str | Path) -> dict[str, float]:
    return _score_zero_shot(image_path, _TIME_PROMPTS)


def score_interior_exterior(image_path: str | Path) -> dict[str, float]:
    return _score_zero_shot(image_path, _SPACE_PROMPTS)


def embed_clip_image(image_path: str | Path) -> np.ndarray:
    import torch

    model, proc, device = _get_clip()
    with Image.open(image_path) as im:
        rgb = im.convert("RGB")
        inputs = proc(images=rgb, return_tensors="pt").to(device)
    with torch.inference_mode():
        feat = model.get_image_features(**inputs)
        if not isinstance(feat, torch.Tensor):
            feat = feat.pooler_output
        vec = feat[0].detach().float().cpu().numpy()
    norm = float(np.linalg.norm(vec))
    return vec / max(norm, 1e-8)


@dataclass(slots=True)
class SettingCheck:
    sentinel_id: str
    expected_time: str
    predicted_time: str
    time_prob: float
    expected_space: str
    predicted_space: str
    space_prob: float
    passed: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "sentinel_id": self.sentinel_id,
            "expected_time": self.expected_time,
            "predicted_time": self.predicted_time,
            "time_prob": round(self.time_prob, 3),
            "expected_space": self.expected_space,
            "predicted_space": self.predicted_space,
            "space_prob": round(self.space_prob, 3),
            "passed": self.passed,
            "detail": self.detail,
        }


def _time_matches(expected: str, predicted: str, probs: dict[str, float]) -> bool:
    if expected == predicted:
        return True
    # Afternoon and sunset/day share warm outdoor light; allow adjacent warm outdoor bucket if
    # expected bucket still has reasonable mass and night is not dominant.
    if expected == "afternoon" and predicted in ("day", "sunset") and probs.get("night", 0.0) < 0.35:
        return probs.get("afternoon", 0.0) >= 0.18 or probs.get(predicted, 0.0) < 0.70
    if expected == "sunset" and predicted == "afternoon" and probs.get("night", 0.0) < 0.40:
        return probs.get("sunset", 0.0) >= 0.10 or probs.get("afternoon", 0.0) >= 0.40
    return False


def evaluate_image_setting(
    state: Any,
    image_path: str | Path,
    *,
    time_probs_fn: Callable[[str | Path], dict[str, float]] = score_time_of_day,
    space_probs_fn: Callable[[str | Path], dict[str, float]] = score_interior_exterior,
) -> SettingCheck:
    """Verify rendered image agrees with state.time_of_day and interior/exterior expectation."""
    sid = getattr(state, "sentinel_id", "") or Path(image_path).stem
    exp_time = normalize_time_bucket(getattr(state, "time_of_day", None))
    exp_space = classify_expected_space(getattr(state, "location_id", None))

    t_probs = time_probs_fn(image_path)
    pred_time = max(t_probs, key=lambda k: t_probs[k])
    s_probs = space_probs_fn(image_path)
    pred_space = max(s_probs, key=lambda k: s_probs[k])

    # For interior or abstract scenes, night vs warm indoor lamp light can read as sunset/afternoon,
    # so only fail time_of_day on interior scenes if a night scene looks brightly sunlit daytime,
    # or on exterior scenes when time_of_day disagrees (e.g. afternoon cliff -> night town).
    if exp_space == "abstract":
        time_ok = True
        space_ok = True
    elif exp_space == "interior":
        time_ok = not (exp_time == "night" and pred_time == "day" and t_probs.get("day", 0.0) > 0.60)
        space_ok = pred_space == exp_space
    else:
        time_ok = _time_matches(exp_time, pred_time, t_probs)
        space_ok = exp_space == "unknown" or pred_space == exp_space

    passed = time_ok and space_ok
    detail = (
        f"time={pred_time}({t_probs.get(pred_time, 0.0):.2f}, exp={exp_time}), "
        f"space={pred_space}({s_probs.get(pred_space, 0.0):.2f}, exp={exp_space})"
    )
    return SettingCheck(
        sentinel_id=sid,
        expected_time=exp_time,
        predicted_time=pred_time,
        time_prob=t_probs.get(exp_time, 0.0),
        expected_space=exp_space,
        predicted_space=pred_space,
        space_prob=s_probs.get(exp_space, 0.0) if exp_space in s_probs else 1.0,
        passed=passed,
        detail=detail,
    )


def find_near_duplicates(
    image_paths: list[Path],
    *,
    threshold: float = DEFAULT_DUPLICATE_THRESHOLD,
    embed_fn: Callable[[Path], np.ndarray] = embed_clip_image,
) -> list[tuple[Path, Path, float]]:
    """Return (later_path, earlier_path, cosine_sim) for any panel >= threshold against an earlier panel."""
    embs: list[tuple[Path, np.ndarray]] = []
    dups: list[tuple[Path, Path, float]] = []
    for p in image_paths:
        vec = embed_fn(p)
        best_sim = -1.0
        best_prev: Path | None = None
        for prev_p, prev_vec in embs:
            sim = float(np.dot(vec, prev_vec))
            if sim > best_sim:
                best_sim = sim
                best_prev = prev_p
        if best_prev is not None and best_sim >= threshold:
            dups.append((p, best_prev, round(best_sim, 4)))
        embs.append((p, vec))
    return dups
