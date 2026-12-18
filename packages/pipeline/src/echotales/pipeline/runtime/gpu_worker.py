"""Run compiled image batches in an admitted, zero-swap GPU child process.

The HTTP server and CLI can call the compiled renderer from long-lived Python
processes. ``gpu_session`` deliberately terminates its process on a device-wide
limit violation, so model loads and sampling run in a dedicated child instead.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from echotales.pipeline.runtime.admission import AdmissionError, zero_swap_active

_TIMEOUT_SECONDS = 3600


def _json_value(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: _json_value(getattr(value, field.name))
            for field in dataclasses.fields(value)
        }
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"GPU request contains unsupported value {type(value).__name__}")


def _request_from_json(raw: dict[str, Any]) -> Any:
    from echotales.pipeline.render.panels import PanelImageRequest

    values = dict(raw)
    for name in ("out_path", "init_image", "location_plate", "control_image"):
        if values.get(name) is not None:
            values[name] = Path(values[name])
    values["reference_images"] = [Path(path) for path in values.get("reference_images", [])]
    values["lora_adapters"] = [
        (str(alias), Path(path), float(weight))
        for alias, path, weight in values.get("lora_adapters", [])
    ]
    return PanelImageRequest(**values)


def run_compiled_batch(
    requests: list[Any],
    sections_list: list[list[tuple[str, str]]],
    model_key: str,
    *,
    greyscale: bool,
) -> tuple[list[int], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Run a batch under GPU admission; return failed indexes, stats, receipt metadata and device measurements."""
    if not requests:
        return [], [], [], []
    if len(requests) != len(sections_list):
        raise ValueError("requests and section lists must have equal length")

    from echotales.worker_budget import admit
    admit()
    payload = {
        "requests": [_json_value(request) for request in requests],
        "sections": _json_value(sections_list),
        "model_key": model_key,
        "greyscale": bool(greyscale),
    }
    command = [sys.executable, "-m", "echotales.pipeline.runtime.gpu_worker"]
    if not zero_swap_active():
        systemd_run = shutil.which("systemd-run")
        if systemd_run is None:
            raise AdmissionError(
                "GPU rendering requires a cgroup v2 zero-swap scope and systemd-run is unavailable; "
                "no model was loaded"
            )
        command = [systemd_run, "--user", "--scope", "-p", "MemorySwapMax=0", "--", *command]

    try:
        result = subprocess.run(
            command,
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"admitted GPU worker timed out after {_TIMEOUT_SECONDS}s") from exc
    except OSError as exc:
        raise RuntimeError(f"could not start admitted GPU worker: {exc}") from exc

    if result.returncode != 0:
        raise AdmissionError(
            f"admitted GPU worker exited with status {result.returncode}; "
            f"stderr: {(result.stderr or '').strip()[-1200:]}"
        )
    try:
        result_json = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError("admitted GPU worker returned invalid JSON") from exc
    if not isinstance(result_json, dict) or result_json.get("ok") is not True:
        detail = (
            result_json.get("error", "unknown GPU worker error")
            if isinstance(result_json, dict)
            else "invalid response"
        )
        raise AdmissionError(f"admitted GPU worker refused the batch: {detail}")

    failed = result_json.get("failed_indexes")
    stats = result_json.get("stats")
    metadata = result_json.get("request_metadata")
    measurements = result_json.get("gpu_sessions")
    if (
        not isinstance(failed, list)
        or any(not isinstance(index, int) or not 0 <= index < len(requests) for index in failed)
        or not isinstance(stats, list)
        or not isinstance(metadata, list)
        or len(metadata) != len(requests)
        or not isinstance(measurements, list)
    ):
        raise RuntimeError("admitted GPU worker returned an invalid result contract")
    return failed, stats, metadata, measurements


def _child_main() -> int:
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            raise ValueError("request must be an object")
        requests = [_request_from_json(row) for row in payload["requests"]]
        sections = [[(str(label), str(text)) for label, text in row] for row in payload["sections"]]
        model_key = str(payload["model_key"])
        greyscale = bool(payload["greyscale"])

        from echotales.pipeline.render.compiled_route import (
            _generate_compiled_batch_inline,
            worker_for,
        )
        from echotales.pipeline.runtime.admission import gpu_session

        worker = worker_for(model_key)
        stats_before = len(getattr(worker, "stats", []))
        # Model backends occasionally print progress to stdout. Keep the
        # parent's JSON result channel machine-readable.
        with gpu_session() as measurement, contextlib.redirect_stdout(sys.stderr):
            failed_requests = _generate_compiled_batch_inline(
                requests, sections, model_key, greyscale=greyscale
            )
        failed_paths = {str(row.out_path) for row in failed_requests}
        failed_indexes = [
            index for index, row in enumerate(requests) if str(row.out_path) in failed_paths
        ]
        stats = [
            {
                **row,
                "gpu_session_peak_vram_mib": measurement.get("peak_vram_mib"),
                "gpu_session_baseline_vram_mib": measurement.get("baseline_vram_mib"),
                "gpu_session_total_vram_mib": measurement.get("total_vram_mib"),
                "zero_swap_cgroup": True,
            }
            for row in getattr(worker, "stats", [])[stats_before:]
        ]
        metadata = [
            {
                "last_conditioned": bool(getattr(row, "last_conditioned", False)),
                "last_conditioning_source": str(getattr(row, "last_conditioning_source", "") or ""),
            }
            for row in requests
        ]
        json.dump(
            {
                "ok": True,
                "failed_indexes": failed_indexes,
                "stats": stats,
                "request_metadata": metadata,
                "gpu_sessions": [measurement],
            },
            sys.stdout,
            ensure_ascii=False,
        )
        sys.stdout.write("\n")
        return 0
    except BaseException as exc:
        # Keep stdout machine-readable and avoid echoing request/story text.
        json.dump({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, sys.stdout)
        sys.stdout.write("\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(_child_main())
