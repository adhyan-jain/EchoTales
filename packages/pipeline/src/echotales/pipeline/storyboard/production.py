"""Source-backed storyboard generation for adaptation runs."""
from __future__ import annotations

import multiprocessing
import os
import re
import signal
import socket
import subprocess
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

from echotales.pipeline.storyboard.director import _stage_scenes, cache_key
from echotales.pipeline.storyboard.inputs import Scene, load_chapter
from echotales.pipeline.storyboard.prompts import BEHAVIOR_VERSION
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Segment,
    Storyboard,
)
from echotales.pipeline.storyboard.source_validation import (
    repair_missing_narration_blocks,
    repair_missing_panel_anchors,
    repair_source_letters,
    source_failure_summary,
    source_link_failures,
)
from echotales.pipeline.storyboard.survival import preserve_at_risk_narration
from echotales.worker_budget import admit

MODEL = 'qwen3:8b'
DIGEST = '500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41'
SERVER_HANDSHAKE_TIMEOUT_SECONDS = 60
GENERATION_TIMEOUT_SECONDS = 1800
WORKER_CLEANUP_TIMEOUT_SECONDS = 30
PROCESS_TERMINATE_TIMEOUT_SECONDS = 5
OLLAMA_TERMINATE_TIMEOUT_SECONDS = 10


def _ollama_group_alive(server_pid):
    """Validate the reported session leader before signalling its process group."""
    if not isinstance(server_pid, int) or isinstance(server_pid, bool) or server_pid <= 1:
        return False
    try:
        stat = Path(f'/proc/{server_pid}/stat').read_text()
        fields = stat[stat.rfind(')') + 2:].split()
        command = Path(f'/proc/{server_pid}/cmdline').read_bytes().split(b'\0')
        return (
            len(fields) > 2 and int(fields[2]) == server_pid
            and any(b'ollama' in arg.lower() for arg in command)
            and any(arg == b'serve' for arg in command)
        )
    except (OSError, ValueError):
        return False


def _process_group_exists(server_pid):
    try:
        os.killpg(server_pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _terminate_ollama_group(server_pid):
    """Stop only the isolated Ollama session that reported its PID; escalate after a bounded grace period."""
    if not _ollama_group_alive(server_pid):
        return
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(server_pid, signal.SIGTERM)
    deadline = time.monotonic() + OLLAMA_TERMINATE_TIMEOUT_SECONDS
    while time.monotonic() < deadline and _process_group_exists(server_pid):
        time.sleep(0.1)
    if _process_group_exists(server_pid):
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(server_pid, signal.SIGKILL)


def _stop_worker(process, server_pid):
    """Ask Ollama to unblock the worker before escalating; never perform an unbounded join."""
    if process.is_alive():
        _terminate_ollama_group(server_pid)
        process.join(timeout=WORKER_CLEANUP_TIMEOUT_SECONDS)
    elif process.exitcode not in (None, 0):
        # A crash (for example an OOM kill) can orphan the separate Ollama process.
        _terminate_ollama_group(server_pid)
    if process.is_alive():
        process.terminate()
        process.join(timeout=PROCESS_TERMINATE_TIMEOUT_SECONDS)
    if process.is_alive():
        process.kill()
        process.join(timeout=PROCESS_TERMINATE_TIMEOUT_SECONDS)


def extractive_board(store, novel, chapter):
    """Preserve source lines and known speakers; scene and staging are approximate."""
    inp = load_chapter(store, novel, chapter)
    if not inp.lines or not inp.scenes:
        raise ValueError('chapter has no usable source lines')
    roster = {r.entity_id: r for r in inp.roster}
    segments, panels = [], []
    scenes = list(inp.scenes)
    covered = {block for scene in scenes for block in inp.blocks if scene.block_from <= block <= scene.block_to}
    scenes.extend(Scene(block, block, from_graph=False) for block in sorted(set(inp.blocks) - covered))
    scenes.sort(key=lambda scene: scene.block_from)
    emitted_lines = set()
    for n, scene in enumerate(scenes):
        scene_lines = [line for line in inp.lines if scene.block_from <= line.block <= scene.block_to and line.id not in emitted_lines]
        emitted_lines.update(line.id for line in scene_lines)
        speakers = {line.speaker_id for line in scene_lines if line.speaker_id}
        ids = list(dict.fromkeys([*scene.present_ids, *sorted(speakers)]))
        cast = [CastMember(entity_id=i, name=roster[i].name if i in roster else next((line.speaker_name for line in scene_lines if line.speaker_id == i), i), look_id=roster[i].look_id if i in roster else None) for i in ids]
        seg_id = f'{novel}:{chapter:g}:seg{n}'
        segments.append(Segment(segment_id=seg_id, chapter=chapter, block_from=scene.block_from, block_to=scene.block_to, layer=scene.layer, place=scene.place, story_time=scene.story_time, present_cast=cast))
        for line in scene_lines:
            kind = {'speech': LetterKind.SPEECH, 'thought': LetterKind.THOUGHT}.get(line.kind, LetterKind.NARRATION)
            panel_cast = [c for c in cast if c.entity_id == line.speaker_id]
            panels.append(Panel(panel_id=f'{novel}:{chapter:g}:p{len(panels):03d}', segment_id=seg_id, layer=scene.layer, purpose=Purpose.DIALOGUE if kind == LetterKind.SPEECH else Purpose.BEAT, cast=panel_cast, visual=line.text, source_blocks=[line.block], letters=[Letter(kind=kind, text=line.text, speaker_id=line.speaker_id, source_span_id=line.span_id)]))
    board = Storyboard(novel_id=novel, chapter=chapter, model_id='extractive', segments=segments, panels=panels)
    failures = source_link_failures(board, inp)
    if failures:
        raise ValueError('extractive storyboard source verification failed: ' + '; '.join(failures))
    return board, {'model': 'extractive', 'behavior_version': BEHAVIOR_VERSION, 'production_safe': True, 'cache_key': cache_key(inp, 'extractive', _stage_scenes(store, inp, None)), 'limitations': ['Extractive panels use source text as visual descriptions; scene boundaries, staging and cast presence are approximate.']}


# Deliberately small: only an explicit, sentence-initial subject and a physical
# action can justify adding a person. Unknown constructions are left alone.
_PHYSICAL_ACTION = re.compile(
    r"(?:found|brushed|picked up|lifted|carried|placed|opened|closed|walked|ran|stepped|reached|touched|held)\b",
    re.IGNORECASE,
)
_UNSAFE_ACTION_CONTEXT = re.compile(
    r"\b(?:if|unless|would|could|might|may|should|wish(?:ed)?|imagin(?:e|ed|ing)|"
    r"dream(?:ed|ing)?|remember(?:ed|ing)?|recall(?:ed|ing)?|had|used to|formerly|"
    r"once|before|earlier|ago|yesterday|hidden|hiding|concealed|unseen|invisible|"
    r"not|never|without|pretend(?:ed|ing)?|appeared to|seemed to)\b",
    re.IGNORECASE,
)


def _repair_active_subject_coverage(board, inp):
    """Add an extractive action beat only when scene and subject are unambiguous."""
    repairs = []
    roster = {entry.entity_id: entry for entry in inp.roster}
    for segment in board.segments:
        if segment.layer != Layer.PRESENT or len(segment.present_cast) != 1:
            continue
        actor = segment.present_cast[0]
        if actor.invented or actor.entity_id not in roster:
            continue
        entry = roster[actor.entity_id]
        if not entry.name.strip() or sum(r.name.casefold() == entry.name.casefold() for r in inp.roster) != 1:
            continue
        scene_panels = [p for p in board.panels if p.segment_id == segment.segment_id]
        if not scene_panels:
            continue
        for line in inp.lines:
            if line.kind != 'narration' or not line.span_id or not segment.block_from <= line.block <= segment.block_to:
                continue
            scenes = [s for s in inp.scenes if s.block_from <= line.block <= s.block_to]
            if len(scenes) != 1 or scenes[0].layer != Layer.PRESENT or scenes[0].present_ids != [actor.entity_id]:
                continue
            text = line.text.strip()
            if any(mark in text for mark in ('"', "'", '“', '”', '‘', '’', ';', ':', '?', '!')) or _UNSAFE_ACTION_CONTEXT.search(text):
                continue
            match = re.match(
                r'^(?:At (?:dusk|dawn|noon|night|sunrise|sunset),\s*)?' + re.escape(entry.name)
                + r'(?:,\s*with\s+[a-z ]{1,80},)?\s+', text, re.IGNORECASE)
            action = _PHYSICAL_ACTION.match(text, match.end()) if match else None
            if not action:
                continue
            beat_panels = [p for p in board.panels if p.segment_id == segment.segment_id
                           and line.block in p.source_blocks]
            if not beat_panels or any(p.withheld for p in beat_panels):
                continue
            action_word = action.group().lower()
            forms = {'found': r'(?:found|finds?|finding|discover(?:ed|s|ing)?)',
                     'brushed': r'(?:brushed|brush(?:es|ing)?)'}
            verb = forms.get(action_word, re.escape(action_word))
            if any(any(c.entity_id == actor.entity_id for c in p.cast)
                   and re.search(r'\b' + verb + r'\b', p.visual, re.IGNORECASE)
                   for p in beat_panels):
                continue
            panel_id = f'{segment.segment_id}:active-subject'
            used = {p.panel_id for p in board.panels}
            suffix = 1
            while panel_id in used:
                panel_id = f'{segment.segment_id}:active-subject-{suffix}'
                suffix += 1
            panel = Panel(panel_id=panel_id, segment_id=segment.segment_id, layer=segment.layer,
                          purpose=Purpose.BEAT, cast=[actor.model_copy(deep=True)], visual=text,
                          source_blocks=[line.block])
            later = next((i for i, p in enumerate(board.panels)
                          if p.segment_id == segment.segment_id and p.source_blocks
                          and min(p.source_blocks) > line.block), None)
            index = later if later is not None else 1 + max(
                i for i, p in enumerate(board.panels) if p.segment_id == segment.segment_id)
            board.panels.insert(index, panel)
            repairs.append({'panel_id': panel_id, 'segment_id': segment.segment_id,
                            'entity_id': actor.entity_id, 'source_span_id': line.span_id,
                            'source_block': line.block})
    return repairs


def _save_failed_storyboard(board, report, failures, diagnostics, window_scale):
    """Keep rejected local drafts for exact replay; never publish them as accepted."""
    import json
    import uuid

    from echotales.pipeline import paths
    from echotales.pipeline.persistence import atomic_write

    root = paths.asset_dir(board.novel_id, "storyboard_failures", data_root=paths.SCRATCH_DIR)
    target = root / f"ch{board.chapter:g}-{uuid.uuid4().hex}.json"
    atomic_write(target, json.dumps({
        "status": "rejected", "board": board.model_dump(mode="json"),
        "failures": failures, "source_diagnostics": diagnostics,
        "director_report": report.as_dict(), "window_scale": window_scale,
    }, ensure_ascii=False, indent=2))
    return target


@contextmanager
def isolated_qwen(connection, *, model_digest=DIGEST):
    """Keep the pinned reader fully resident and give the parent its server PID for crash cleanup."""
    import httpx
    from echotales.pipeline.llm.client import ModelClient
    from echotales.pipeline.llm.ollama import OllamaProvider

    process = None
    trace = _InferenceTrace()
    try:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        host = f'http://127.0.0.1:{port}'
        env = {k: v for k, v in os.environ.items() if 'proxy' not in k.lower()}
        env.update(OLLAMA_HOST=f'127.0.0.1:{port}', OLLAMA_NO_CLOUD='1', OLLAMA_NUM_PARALLEL="1", OLLAMA_MAX_LOADED_MODELS='1')
        process = subprocess.Popen(['ollama', 'serve'], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        connection.send(('server_pid', process.pid))
        with httpx.Client(trust_env=False, timeout=180) as http:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError('isolated Ollama exited during startup')
                try:
                    response = http.get(host + '/api/tags', timeout=1)
                    response.raise_for_status()
                    break
                except httpx.HTTPError:
                    time.sleep(0.1)
            else:
                raise RuntimeError('isolated Ollama failed to start')
            models = response.json().get('models', [])
            matches = [m for m in models if m.get('name') == MODEL and m.get('digest') == model_digest and m.get('details', {}).get('quantization_level') == 'Q4_K_M']
            if len(matches) != 1:
                raise RuntimeError('pinned qwen3:8b Q4_K_M model is unavailable')
            response = http.post(host + '/api/generate', json={'model': MODEL, 'keep_alive': '10m', 'options': {'num_gpu': 999, 'num_ctx': 8192}})
            response.raise_for_status()
            response = http.get(host + '/api/ps')
            response.raise_for_status()
            running = response.json().get('models', [])
            if len(running) != 1 or running[0].get('digest') != model_digest or not running[0].get('size') or running[0].get('size_vram', 0) < running[0]['size']:
                raise RuntimeError('pinned model is not fully resident on the GPU')

            class GuardedClient(httpx.Client):
                def check_residency(self, phase):
                    try:
                        state = self.get(host + '/api/ps')
                        state.raise_for_status()
                        loaded = state.json().get('models', [])
                        trace.residency_trace.append({'phase': phase, 'models': loaded})
                        if len(loaded) != 1 or loaded[0].get('digest') != model_digest or not loaded[0].get('size') or loaded[0].get('size_vram', 0) < loaded[0]['size']:
                            raise RuntimeError('model GPU residency lost')
                    except Exception:
                        trace.residency_failures.append(True)
                        raise

                def post(self, url, **kwargs):
                    if not url.endswith('/api/generate') or kwargs['json'].get('keep_alive') == 0:
                        return super().post(url, **kwargs)
                    admit(timeout_seconds=60)
                    self.check_residency('before')
                    body = kwargs['json']
                    body['options']['num_gpu'] = 999
                    body['keep_alive'] = '10m'
                    try:
                        response = super().post(url, **kwargs)
                    except Exception:
                        trace.invalid_responses.append('inference request failed')
                        raise
                    finally:
                        self.check_residency('after')
                    if not response.is_success:
                        trace.invalid_responses.append(f'inference HTTP {response.status_code}')
                        return response
                    try:
                        result = response.json()
                    except ValueError:
                        trace.invalid_responses.append('invalid inference response')
                        raise
                    reply = str(result.get('response', '')).strip().lower()
                    if reply.startswith(('i cannot', "i can't", 'i am unable', 'sorry, i')):
                        trace.refusals.append(True)
                    if result.get('done_reason') == 'length' or result.get('prompt_eval_count', 0) >= 8192:
                        trace.truncations.append(True)
                    return response

            provider = OllamaProvider(model=MODEL, host=host)
            provider._client.close()
            provider._client = GuardedClient(timeout=180, trust_env=False)
            client = ModelClient(provider_override=provider)
            try:
                yield client, trace
            finally:
                try:
                    client.unload()
                finally:
                    provider.close()
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=OLLAMA_TERMINATE_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=PROCESS_TERMINATE_TIMEOUT_SECONDS)


@dataclass
class _InferenceTrace:
    truncations: list = field(default_factory=list)
    residency_failures: list = field(default_factory=list)
    residency_trace: list = field(default_factory=list)
    refusals: list = field(default_factory=list)
    invalid_responses: list = field(default_factory=list)


def _worker(db, novel, chapter, connection):
    from echotales.core.store import Store
    from echotales.pipeline.runtime.admission import gpu_session
    from echotales.pipeline.storyboard.director import build_storyboard

    try:
        with (
            gpu_session() as measurements,
            isolated_qwen(connection) as (client_for_worker, trace),
            Store(db) as store,
        ):
            from echotales.pipeline import paths
            from echotales.pipeline.storyboard.checkpoints import CheckpointClient

            initial = load_chapter(store, novel, chapter)
            source_identity = cache_key(initial, MODEL, _stage_scenes(store, initial, None))
            client = CheckpointClient(
                client_for_worker,
                paths.SCRATCH_DIR / "director_call_cache" / source_identity,
                source_key=source_identity, model_digest=DIGEST,
            )
            planning_retries = []
            window_scales = (1.0, 0.5, 0.25) if initial.reviewed_contract else (1.0, 0.5)
            for window_scale in window_scales:
                board, report, inp = build_storyboard(store, client, novel, chapter, say=lambda _: None, scoped_graph=True, production_safe=True, window_scale=window_scale)
                if trace.residency_failures:
                    raise RuntimeError('model GPU residency lost during storyboard generation')
                if trace.truncations:
                    raise RuntimeError('storyboard model response or context was truncated')
                anchor_repairs = repair_missing_panel_anchors(board, inp)
                repairs = _repair_active_subject_coverage(board, inp)
                survival_receipts = preserve_at_risk_narration(board, inp)
                source_repairs = repair_source_letters(board, inp)
                from echotales.pipeline.storyboard.story_contract import (
                    remove_unanchored_establishing,
                )

                removed_establishing = remove_unanchored_establishing(board, inp)
                block_diagnostics = {}
                block_repairs = repair_missing_narration_blocks(board, inp, block_diagnostics)
                from echotales.pipeline.storyboard.story_contract import (
                    repair_reviewed_concealment,
                )

                repair_reviewed_concealment(board, inp)
                failures = source_link_failures(board, inp)
                if inp.reviewed_contract:
                    from echotales.pipeline.storyboard.story_contract import check

                    contract_path = Path(db).parent / 'story_contracts' / novel / f'ch{chapter:g}.json'
                    import json

                    reviewed = check(board.model_dump(mode='json'), json.loads(contract_path.read_text()))
                    failures.extend('reviewed story: ' + json.dumps(error) for error in reviewed['errors'])

                if trace.refusals:
                    failures.append('model refused a request')
                if trace.invalid_responses or report.llm_failures:
                    failures.append('model request or response failed')
                if failures:
                    import json

                    detail = ('; narration repair: ' + json.dumps(block_diagnostics, separators=(',', ':'))
                              if 'missing source block coverage' in failures else '')
                    diagnostic = _save_failed_storyboard(board, report, failures, block_diagnostics, window_scale)
                    recoverable = all(
                        failure == 'missing source block coverage'
                        or failure.startswith('reviewed story: {"kind": "missing_blocks"')
                        for failure in failures
                    )
                    if window_scale != window_scales[-1] and recoverable:
                        planning_retries.append({'reason': 'missing source block coverage',
                                                 'window_scale': window_scale, 'diagnostic': str(diagnostic),
                                                 'llm_calls': report.llm_calls, 'latency_ms': report.latency_ms})
                        continue
                    raise ValueError('storyboard source verification failed: ' + source_failure_summary(failures) + detail
                                     + '; diagnostic: ' + str(diagnostic))
                break
            meta = {
                'model': MODEL,
                'model_digest': DIGEST,
                'quantization': 'Q4_K_M',
                'cache_key': cache_key(inp, MODEL, _stage_scenes(store, inp, None)),
                'director_report': report.as_dict(),
                'window_scale': window_scale, 'planning_retries': planning_retries,
                'removed_unanchored_establishing': removed_establishing,
                'call_checkpoints': {'cache_hits': client.hits, 'live_calls': client.live_calls,
                                     'root': str(client.root)},
            }
            if block_repairs:
                meta['source_block_repairs'] = block_repairs
            if anchor_repairs:
                meta['source_panel_anchor_repairs'] = anchor_repairs
            if source_repairs:
                meta['source_letter_repairs'] = source_repairs
            if survival_receipts and not failures:
                meta['narration_survival'] = survival_receipts
            if repairs and not failures:
                meta['active_subject_repairs'] = repairs
            meta['behavior_version'] = BEHAVIOR_VERSION
            meta['production_safe'] = True
            meta['residency_trace'] = trace.residency_trace
            result_board, result_meta = board.model_dump(mode='json'), meta
        result_meta['gpu_session'] = measurements
        connection.send((result_board, result_meta, None))
    except BaseException as exc:
        connection.send((None, None, str(exc)))
    finally:
        connection.close()


def generate_board(store, novel, chapter, *, deterministic=False,
                   timeout_seconds=GENERATION_TIMEOUT_SECONDS):
    if deterministic:
        return extractive_board(store, novel, chapter)
    if not isinstance(timeout_seconds, (int, float)) or isinstance(timeout_seconds, bool) or timeout_seconds <= 0:
        raise ValueError('timeout_seconds must be positive')
    board, meta = run_isolated_qwen_worker(
        _worker, (str(store.path), novel, chapter), stage='storyboard', timeout_seconds=timeout_seconds,
    )
    return Storyboard.model_validate(board), meta


def run_isolated_qwen_worker(target, args, *, stage, timeout_seconds):
    """Bound the worker and its Ollama child even when GPU admission terminates the worker."""
    from echotales.pipeline.runtime.model_lock import require_model_lock

    require_model_lock("production_director")
    admit(timeout_seconds=60)
    parent, child = multiprocessing.get_context('spawn').Pipe(duplex=False)
    process = multiprocessing.get_context('spawn').Process(target=target, args=(*args, child))
    process.start()
    child.close()
    server_pid = None
    try:
        try:
            if not parent.poll(SERVER_HANDSHAKE_TIMEOUT_SECONDS):
                raise RuntimeError(f'{stage} worker did not start its isolated model server in time')
            first = parent.recv()
            if len(first) == 2 and first[0] == 'server_pid':
                candidate_pid = first[1]
                if not isinstance(candidate_pid, int) or isinstance(candidate_pid, bool) or candidate_pid <= 1:
                    raise RuntimeError(f'{stage} worker reported an invalid model-server PID')
                server_pid = candidate_pid
                if not parent.poll(timeout_seconds):
                    raise RuntimeError(f'{stage} generation timed out after {timeout_seconds:g} seconds')
                first = parent.recv()
            board, meta, error = first
        except EOFError:
            process.join(timeout=0.2)
            raise RuntimeError(f'{stage} worker terminated before completing (exit={process.exitcode}); validated call checkpoints are retained for retry') from None
        process.join(timeout=WORKER_CLEANUP_TIMEOUT_SECONDS)
        if process.is_alive():
            raise RuntimeError(f'{stage} worker did not shut down cleanly after returning a result')
        if error or process.exitcode:
            raise RuntimeError(error or f'{stage} worker exited {process.exitcode}')
        return board, meta
    finally:
        parent.close()
        _stop_worker(process, server_pid)
