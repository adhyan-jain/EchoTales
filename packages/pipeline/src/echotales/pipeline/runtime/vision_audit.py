"""Isolated, GPU-only factual visual checks for accepted adaptation images."""
from __future__ import annotations

import hashlib
import multiprocessing
import os
import socket
import subprocess
import time
from contextlib import suppress
from pathlib import Path

from echotales.worker_budget import admit

MODEL = "granite3.2-vision:2b"
DIGEST = "3be41a661804ad72cd08269816c5a145f1df6479ad07e2b3a7e29dba575d2669"
QUANTIZATION = "Q4_K_M"
HANDSHAKE_TIMEOUT_SECONDS = 60
AUDIT_TIMEOUT_SECONDS = 900
WORKER_CLEANUP_TIMEOUT_SECONDS = 30


def verify_model_tags(models):
    matches = [
        row for row in models
        if row.get("name") == MODEL
        and row.get("digest") == DIGEST
        and row.get("details", {}).get("quantization_level") == QUANTIZATION
    ]
    if len(matches) != 1:
        raise RuntimeError("pinned local vision model is unavailable")


def verify_gpu_residency(models):
    if (
        len(models) != 1
        or models[0].get("digest") != DIGEST
        or not models[0].get("size")
        or models[0].get("size_vram", 0) < models[0]["size"]
    ):
        raise RuntimeError("vision model is not fully resident on the GPU")


def _isolated_worker(items, connection):
    server = None
    try:
        import httpx
        from echotales.pipeline.keyframes import qa
        from echotales.pipeline.runtime.admission import gpu_session

        with gpu_session() as measurements:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            host = f"http://127.0.0.1:{port}"
            env = {key: value for key, value in os.environ.items() if "proxy" not in key.lower()}
            env.update(OLLAMA_HOST=f"127.0.0.1:{port}", OLLAMA_NO_CLOUD="1", OLLAMA_NUM_PARALLEL="1", OLLAMA_MAX_LOADED_MODELS="1")
            server = subprocess.Popen(
                ["ollama", "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            connection.send(("server_pid", server.pid))
            rows = []
            with httpx.Client(trust_env=False, timeout=180) as http:
                for _ in range(100):
                    if server.poll() is not None:
                        raise RuntimeError("isolated vision server exited during startup")
                    try:
                        response = http.get(host + "/api/tags", timeout=1)
                        response.raise_for_status()
                        break
                    except httpx.HTTPError:
                        time.sleep(0.1)
                else:
                    raise RuntimeError("isolated vision server failed to start")
                verify_model_tags(response.json().get("models", []))
                response = http.post(host + "/api/generate", json={
                    "model": MODEL,
                    "prompt": "Reply with the word ready.",
                    "stream": False,
                    "keep_alive": "10m",
                    "options": {"num_gpu": 999, "num_predict": 4, "temperature": 0},
                })
                response.raise_for_status()
                running = http.get(host + "/api/ps")
                running.raise_for_status()
                verify_gpu_residency(running.json().get("models", []))

                vlm = qa.OllamaVLM(MODEL, host=host, gpu_only=True)
                for item in items:
                    admit(timeout_seconds=30)
                    state = http.get(host + "/api/ps")
                    state.raise_for_status()
                    verify_gpu_residency(state.json().get("models", []))
                    answer = vlm.look(item["path"])
                    state = http.get(host + "/api/ps")
                    state.raise_for_status()
                    verify_gpu_residency(state.json().get("models", []))
                    if answer is None:
                        rows.append({"panel_id": item["panel_id"], "status": "abstained",
                                     "reason": "vision response unavailable", "evidence": item["evidence"]})
                        continue
                    expectation = qa.PanelExpectation(**item["expectation"])
                    verdict = qa.judge(answer, expectation)
                    rows.append({
                        "panel_id": item["panel_id"],
                        "status": "checklist_pass" if verdict.passed else "checklist_mismatch",
                        "failed_checks": list(verdict.failed),
                        "answer": {
                            "people": answer.people,
                            "main_person_visible": answer.lead_visible,
                            "hair_colour": answer.hair_colour,
                            "outfit_colour": answer.outfit_colour,
                        },
                        "expectation": item["expectation"],
                        "evidence": item["evidence"],
                        "identity_verified": False,
                    })
                vlm.unload()
            connection.send(("ok", rows, measurements))
    except BaseException as exc:
        with suppress(Exception):
            connection.send(("error", f"{type(exc).__name__}: {exc}", None))
    finally:
        if server is not None:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
        connection.close()


def _stop_worker(process, server_pid):
    from echotales.pipeline.storyboard.production import _terminate_ollama_group

    if process.is_alive():
        _terminate_ollama_group(server_pid)
        process.join(timeout=WORKER_CLEANUP_TIMEOUT_SECONDS)
    if process.is_alive():
        process.terminate()
        process.join(timeout=5)
    if process.is_alive():
        process.kill()
        process.join(timeout=5)
    if not process.is_alive() and process.exitcode not in (None, 0):
        _terminate_ollama_group(server_pid)


def run_vision_audit(items, *, timeout_seconds=AUDIT_TIMEOUT_SECONDS):
    """Inspect images locally; return an explicit skip or an auditable narrow checklist result."""
    if not items:
        return {"status": "skipped", "reason": "no source-backed visual expectations"}
    if not isinstance(timeout_seconds, (int, float)) or isinstance(timeout_seconds, bool) or timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    image_hashes = {
        item["panel_id"]: hashlib.sha256(Path(item["path"]).read_bytes()).hexdigest()
        for item in items
    }
    admit()
    ctx = multiprocessing.get_context("spawn")
    receiver, sender = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_isolated_worker, args=(items, sender))
    process.start()
    sender.close()
    server_pid = None
    try:
        if not receiver.poll(HANDSHAKE_TIMEOUT_SECONDS):
            raise RuntimeError("isolated vision worker startup timed out")
        first = receiver.recv()
        if first[0] == "server_pid":
            server_pid = first[1]
            if not isinstance(server_pid, int) or isinstance(server_pid, bool) or server_pid <= 1:
                raise RuntimeError("isolated vision worker reported an invalid server PID")
            if not receiver.poll(timeout_seconds):
                raise RuntimeError(f"vision audit timed out after {timeout_seconds:g} seconds")
            result = receiver.recv()
        else:
            result = first
        process.join(timeout=WORKER_CLEANUP_TIMEOUT_SECONDS)
        if process.is_alive():
            raise RuntimeError("vision worker did not shut down after returning a result")
        if result[0] != "ok" or process.exitcode:
            raise RuntimeError(result[1] if result[0] == "error" else f"vision worker exited {process.exitcode}")
        paths = {item["panel_id"]: item["path"] for item in items}
        for row in result[1]:
            try:
                from echotales.pipeline.render.anchor import detect_persons
                from PIL import Image

                path = Path(paths[row["panel_id"]])
                raw = path.read_bytes()
                image_hash = hashlib.sha256(raw).hexdigest()
                if image_hash != image_hashes[row["panel_id"]]:
                    panel_id = row["panel_id"]
                    row.clear()
                    row.update(panel_id=panel_id,
                               status="abstained", reason="image changed during visual audit")
                    continue
                row["image_sha256"] = image_hash
                import io
                with Image.open(io.BytesIO(raw)) as image:
                    boxes = detect_persons(image.convert("RGB"))
                row["person_detector"] = {
                    "status": "observed_unverified", "count": len(boxes), "boxes": boxes,
                    "image_sha256": hashlib.sha256(raw).hexdigest(),
                    "model": "deepghs/anime_person_detection/person_detect_v1.3_s/model.onnx",
                    "backend": "CPUExecutionProvider", "threshold": 0.35,
                    "identity_verified": False, "automatic_correction_authorized": False,
                }
            except Exception as exc:
                if "image_sha256" not in row:
                    panel_id = row["panel_id"]
                    row.clear()
                    row.update(panel_id=panel_id, status="abstained",
                               reason="image integrity could not be verified after audit")
                row["person_detector"] = {"status": "unavailable", "reason": f"{type(exc).__name__}: {exc}"}
        return {"status": "checked", "model": MODEL, "digest": DIGEST,
                "calibration_status": "failed_multi_person_sentinel",
                "automatic_correction_authorized": False,
                "limitation": "Under-counted people on all three two-foreground-person manhwa probes; checklist results require independent verification.",
                "quantization": QUANTIZATION, "rows": result[1], "gpu_session": result[2]}
    except EOFError as exc:
        raise RuntimeError("vision worker exited without an audit result") from exc
    finally:
        receiver.close()
        _stop_worker(process, server_pid)
