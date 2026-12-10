"""Phase 5 Calibrated Coarse VLM QA & Repair Gate (`max_retries = 2`, `accuracy >= 0.80`).

Never judges fine facial similarity (that belongs to calibrated `face_eval.py`). Instead audits ONLY
coarse visual defects (`wrong_gender`, `wrong_emotion`, `prop_error`, `bad_crop`, `dead_void`), enables
automated repair STRICTLY on categories scoring >= 80% accuracy on `data/gold/qa/ch1_panel_labels.csv`,
caps automated re-renders at `max_retries = 2`, and writes persistent failures to `qa_manual_review.json`.
"""

from __future__ import annotations

import csv
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from echotales.pipeline.keyframes import qa
from PIL import Image

log = logging.getLogger(__name__)

COARSE_CATEGORIES = ("wrong_gender", "wrong_emotion", "prop_error", "bad_crop", "dead_void")
DEFAULT_ACCURACY_GATE = 0.80
MAX_RETRIES = 2


@dataclass(slots=True)
class CoarsePanelLabel:
    panel_id: str
    image_path: str
    expected_gender: str
    expected_emotion: str
    forbidden_props: str
    wrong_gender: int
    wrong_emotion: int
    prop_error: int
    bad_crop: int
    dead_void: int
    notes: str = ""


def load_panel_labels(csv_path: str | Path) -> list[CoarsePanelLabel]:
    rows: list[CoarsePanelLabel] = []
    with Path(csv_path).open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            rows.append(
                CoarsePanelLabel(
                    panel_id=r["panel_id"],
                    image_path=r["image_path"],
                    expected_gender=r.get("expected_gender", ""),
                    expected_emotion=r.get("expected_emotion", ""),
                    forbidden_props=r.get("forbidden_props", ""),
                    wrong_gender=int(r.get("wrong_gender", 0)),
                    wrong_emotion=int(r.get("wrong_emotion", 0)),
                    prop_error=int(r.get("prop_error", 0)),
                    bad_crop=int(r.get("bad_crop", 0)),
                    dead_void=int(r.get("dead_void", 0)),
                    notes=r.get("notes", ""),
                )
            )
    return rows


def check_dead_void_fast(image_path: str | Path, *, band_px: int = 300, std_floor: float = 3.0) -> bool:
    """Fast deterministic detector for vertical blank voids >= 300 px (used for `dead_void` & crop sanity)."""
    with Image.open(image_path) as raw:
        gray = np.asarray(raw.convert("L"), dtype=np.float32)
    row_stds = gray.std(axis=1)
    run = 0
    for s in row_stds:
        if s < std_floor:
            run += 1
            if run >= band_px:
                return True
        else:
            run = 0
    return False


def _vlm_binary_answer(vlm: Any, image_path: str | Path, question: str) -> bool | None:
    """Query `OllamaVLM` (or fake VLM in tests) with yes/no prompt safely."""
    try:
        ask = getattr(vlm, "ask_yes_no", None) or getattr(vlm, "ask", None)
        if ask is not None:
            ans = ask(Path(image_path), question)
        elif hasattr(vlm, "host") and hasattr(vlm, "model") and hasattr(vlm, "_encode"):
            import httpx

            body = {
                "model": vlm.model,
                "stream": False,
                "keep_alive": "10m",
                "messages": [{"role": "user", "content": question, "images": [vlm._encode(Path(image_path))]}],
                "options": {"temperature": 0, "num_predict": 8},
            }
            resp = httpx.post(f"{vlm.host}/api/chat", json=body, timeout=float(getattr(vlm, "timeout", 60.0)))
            resp.raise_for_status()
            ans = resp.json()["message"]["content"]
        else:
            return None
        if isinstance(ans, bool):
            return ans
        low = str(ans).strip().lower()
        if "yes" in low or low.startswith("y"):
            return True
        if "no" in low or low.startswith("n"):
            return False
    except Exception as exc:
        log.debug("VLM coarse query error on %s: %s", image_path, exc)
    return None


def predict_coarse_defects(
    image_path: str | Path,
    *,
    expected_gender: str = "",
    expected_emotion: str = "",
    forbidden_props: str = "",
    vlm: Any | None = None,
) -> dict[str, int]:
    """Predict binary defect flags `{cat: 0|1}` using deterministic void check + optional VLM coarse checks."""
    pred = {c: 0 for c in COARSE_CATEGORIES}
    pred["dead_void"] = int(check_dead_void_fast(image_path))
    if vlm is None:
        return pred

    # Fast path for batched JSON VLM query on real OllamaVLM (1 call per image instead of 4)
    if hasattr(vlm, "host") and hasattr(vlm, "model") and hasattr(vlm, "_encode"):
        try:
            import httpx

            prompt = (
                "Inspect this comic panel strictly for coarse visual defects and reply ONLY with JSON:\n"
                f"{{\"gender_match\": bool (expected speaker gender: '{expected_gender or 'any'}'), "
                f"\"emotion_match\": bool (expected expression: '{expected_emotion or 'any'}'), "
                f"\"forbidden_prop_visible\": bool (is '{forbidden_props or 'none'}' drawn?), "
                "\"head_badly_cropped\": bool}}\n"
            )
            body = {
                "model": vlm.model,
                "stream": False,
                "format": "json",
                "keep_alive": "5m",
                "messages": [{"role": "user", "content": prompt, "images": [vlm._encode(Path(image_path))]}],
                "options": {"temperature": 0, "num_predict": 48, "num_ctx": 1024, "num_gpu": 99},
            }
            resp = httpx.post(f"{vlm.host}/api/chat", json=body, timeout=float(getattr(vlm, "timeout", 45.0)))
            resp.raise_for_status()
            data = json.loads(resp.json()["message"]["content"])
            if expected_gender in ("male", "female") and data.get("gender_match") is False:
                pred["wrong_gender"] = 1
            if expected_emotion and data.get("emotion_match") is False:
                pred["wrong_emotion"] = 1
            if forbidden_props and data.get("forbidden_prop_visible") is True:
                pred["prop_error"] = 1
            if data.get("head_badly_cropped") is True:
                pred["bad_crop"] = 1
            return pred
        except Exception as exc:
            log.debug("Batched VLM query failed on %s: %s", image_path, exc)
            return pred

    if expected_gender in ("male", "female"):
        ans = _vlm_binary_answer(
            vlm, image_path, f"Is the main foreground speaker visually {expected_gender}? Answer yes or no."
        )
        if ans is False:
            pred["wrong_gender"] = 1

    if expected_emotion:
        ans = _vlm_binary_answer(
            vlm, image_path, f"Does the character's expression match '{expected_emotion}' (not blank)? Answer yes or no."
        )
        if ans is False:
            pred["wrong_emotion"] = 1

    if forbidden_props:
        ans = _vlm_binary_answer(
            vlm, image_path, f"Is a glowing/physical {forbidden_props} visibly drawn in the frame? Answer yes or no."
        )
        if ans is True:
            pred["prop_error"] = 1

    ans_crop = _vlm_binary_answer(
        vlm, image_path, "Is the top of the main character's head badly cut off by the panel border? Answer yes or no."
    )
    if ans_crop is True:
        pred["bad_crop"] = 1

    return pred


def calibrate_vlm_on_labels(
    labels_csv: str | Path,
    *,
    vlm: Any | None = None,
    accuracy_gate: float = DEFAULT_ACCURACY_GATE,
    out_report_path: str | Path | None = None,
) -> dict[str, Any]:
    """Benchmark coarse defect accuracy on hand-labeled rows; enable repair ONLY on categories >= `accuracy_gate`."""
    rows = load_panel_labels(labels_csv)
    if not rows:
        raise ValueError(f"Empty label set: {labels_csv}")

    if vlm is None:
        model = qa.pick_vision_model(qa.OllamaVLM.installed(), "")
        vlm = qa.OllamaVLM(model) if model else None

    preds = [
        predict_coarse_defects(
            r.image_path,
            expected_gender=r.expected_gender,
            expected_emotion=r.expected_emotion,
            forbidden_props=r.forbidden_props,
            vlm=vlm,
        )
        for r in rows
    ]

    per_cat: dict[str, dict[str, Any]] = {}
    enabled: list[str] = []
    for cat in COARSE_CATEGORIES:
        gt = [int(getattr(r, cat)) for r in rows]
        pr = [int(p[cat]) for p in preds]
        correct = sum(1 for a, b in zip(gt, pr, strict=True) if a == b)
        acc = round(correct / len(rows), 4)
        tp = sum(1 for a, b in zip(gt, pr, strict=True) if a == 1 and b == 1)
        fp = sum(1 for a, b in zip(gt, pr, strict=True) if a == 0 and b == 1)
        fn = sum(1 for a, b in zip(gt, pr, strict=True) if a == 1 and b == 0)
        n_pos = sum(gt)
        recall = round(tp / n_pos, 4) if n_pos > 0 else 1.0
        # Never enable a blind classifier that scores high accuracy merely by predicting 0 on positives
        is_enabled = acc >= accuracy_gate and (cat == "dead_void" or (vlm is not None and (n_pos == 0 or tp > 0)))
        if is_enabled:
            enabled.append(cat)
        per_cat[cat] = {
            "accuracy": acc,
            "recall_on_defects": recall,
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "enabled_for_repair": is_enabled,
        }

    report = {
        "label_count": len(rows),
        "vlm_model": getattr(vlm, "model", None) or "deterministic_only",
        "accuracy_gate": accuracy_gate,
        "enabled_categories": enabled,
        "categories": per_cat,
    }
    if out_report_path is not None:
        op = Path(out_report_path)
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def run_calibrated_qa_repair(
    panels_meta: list[dict[str, Any]],
    *,
    enabled_categories: list[str] | tuple[str, ...],
    rerender_fn: Callable[[dict[str, Any], int, list[str]], Path] | None = None,
    vlm: Any | None = None,
    max_retries: int = MAX_RETRIES,
    manual_review_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run enabled coarse checks with hard cap `max_retries <= 2`, logging unresolved panels to `qa_manual_review.json`."""
    cap = min(max(0, max_retries), MAX_RETRIES)
    enabled_set = set(enabled_categories) & set(COARSE_CATEGORIES)
    manual_review: list[dict[str, Any]] = []
    repaired = 0
    passed = 0

    for item in panels_meta:
        img_p = Path(item["image_path"])
        if not img_p.exists():
            continue
        defects: list[str] = []
        attempts = 0
        for attempt in range(cap + 1):
            attempts = attempt
            pred = predict_coarse_defects(
                img_p,
                expected_gender=item.get("expected_gender", ""),
                expected_emotion=item.get("expected_emotion", ""),
                forbidden_props=item.get("forbidden_props", ""),
                vlm=vlm,
            )
            defects = [c for c, flag in pred.items() if flag == 1 and c in enabled_set]
            if not defects:
                passed += 1
                if attempt > 0:
                    repaired += 1
                break
            if attempt >= cap or rerender_fn is None:
                manual_review.append({
                    "panel_id": item.get("panel_id", img_p.stem),
                    "image_path": str(img_p),
                    "remaining_defects": defects,
                    "attempts": attempts,
                })
                break
            img_p = rerender_fn(item, attempt + 1, defects)

    if manual_review_path is not None:
        mp = Path(manual_review_path)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps({"manual_review": manual_review, "max_retries": cap}, indent=2), encoding="utf-8")

    return {
        "checked": len(panels_meta),
        "passed": passed,
        "repaired": repaired,
        "manual_review_count": len(manual_review),
        "max_retries": cap,
        "enabled_categories": sorted(enabled_set),
    }
