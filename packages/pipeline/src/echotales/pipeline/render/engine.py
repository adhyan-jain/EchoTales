"""Unified, explicit dispatch for packaged image renderers."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import tempfile
from pathlib import Path

from echotales.pipeline.workers_contract import ImageWorkerRequest

from ._png import write_solid_png
from .semantic_compiler import validate_prompt


def renderer_spec(backend: str) -> dict:
    """Return the declared checkpoint and inference contract for a renderer.

    This describes configured identity and settings; runtime integrity still
    comes from the adaptation preflight and GPU placement receipts.
    """
    from echotales.pipeline import runtime_policy

    runtime_policy.require_provider_allowed("image", backend)
    if backend == 'stub':
        return {'backend': 'stub', 'model_id': None, 'identity_status': 'no_model'}
    if backend == 'zimage':
        from echotales.pipeline.runtime.admission import Z_HASHES
        from echotales.pipeline.workers_zimage import (
            ENCODER_FILE,
            GUIDANCE,
            MAX_TOKENS,
            MODEL_ID,
            STEPS,
            TRANSFORMER_FILE,
        )
        return {
            'backend': backend, 'model_id': MODEL_ID, 'identity_status': 'declared_pinned_files',
            'components': [
                {'name': 'transformer', 'file': TRANSFORMER_FILE, 'sha256': Z_HASHES[TRANSFORMER_FILE], 'quantization': 'Q4_K_M'},
                {'name': 'text_encoder', 'model_id': 'Qwen3-4B', 'file': ENCODER_FILE, 'sha256': Z_HASHES[ENCODER_FILE], 'quantization': 'Q4_K_M'},
            ],
            'inference': {'steps': STEPS, 'guidance_scale': GUIDANCE, 'max_template_tokens': MAX_TOKENS},
        }
    if backend == 'klein':
        from echotales.pipeline.runtime.admission import KLEIN_REVISIONS
        return {
            'backend': backend, 'model_id': 'black-forest-labs/FLUX.2-klein-4B',
            'identity_status': 'declared_pinned_revisions', 'quantization': 'Q4_K_M',
            'components': [{'repo': repo, 'revision': revision} for repo, revision in sorted(KLEIN_REVISIONS.items())],
            'inference': {'steps': 4, 'guidance_scale': 1.0, 'max_template_tokens': 512},
        }
    raise ValueError(f'unknown renderer backend: {backend}')


def face_anchor_references(actors, receipts):
    return [{'path': a['path'], 'sha256': r['sha256']}
            for a, r in zip(actors, receipts, strict=True) if r['status'] == 'applied']


def face_conditioning_valid(row, conditioning):
    if not isinstance(conditioning, dict):
        return False
    actors = row.get('face_anchors', [])
    receipts = conditioning.get('face_anchors', [])
    source = conditioning.get('source', '')
    if not isinstance(source, str):
        return False
    if not actors:
        return (receipts == [] and conditioning.get('anchor', 'disabled') == 'disabled'
                and 'anchor_face' not in source.split('+'))
    from .anchor import face_receipts_valid

    if not face_receipts_valid(actors, receipts, row['width'], row['height'], row['seed']):
        return False
    refs = face_anchor_references(actors, receipts)
    return (conditioning.get('references') == refs and ('anchor_face' in source.split('+')) == bool(refs)
            and conditioning.get('anchor') == ('applied' if refs else 'skipped')
            and (not refs or conditioning.get('applied') is True))


def _prepare_face_anchors(actors):
    # An index binds a face prompt to exact approved bytes independently of detector order.
    prepared = []
    identities = set()
    for index, actor in enumerate(actors):
        if (not isinstance(actor, dict) or type(actor.get('index')) is not int or actor['index'] != index
                or not isinstance(actor.get('self_id'), str) or not actor['self_id']
                or actor['self_id'] in identities or actor.get('position') not in ('left', 'center', 'right', None)):
            raise ValueError('face_anchors require distinct indexed cast identities')
        identities.add(actor['self_id'])
        fields = ('path', 'sha256', 'prompt', 'persona_id', 'asset_id', 'source_type')
        if any(k in actor for k in ('path', 'sha256', 'prompt', 'asset_id', 'source_type')):
            if (not all(isinstance(actor.get(k), str) and actor[k].strip() for k in fields)
                    or not re.fullmatch(r'[0-9a-f]{64}', actor['sha256'])):
                raise ValueError('face_anchors require a scoped reference, SHA-256 and face prompt')
            content = Path(actor['path']).read_bytes()
            if hashlib.sha256(content).hexdigest() != actor['sha256']:
                raise ValueError('approved reference hash changed before rendering')
            prepared.append(dict(actor, image_b64=base64.b64encode(content).decode('ascii')))
        else:
            prepared.append({k: actor.get(k) for k in ('index', 'self_id', 'persona_id', 'position')})
    return prepared


def render_batch(requests: list[dict], *, backend: str, klein=None) -> list[dict]:
    from echotales.pipeline import runtime_policy
    from echotales.pipeline.render.continuity import (
        background_receipt,
        composite_locked_background,
        prepare_locked_background,
    )

    runtime_policy.require_provider_allowed("image", backend)
    if backend != 'stub':
        from echotales.pipeline.runtime.model_lock import require_model_lock

        require_model_lock(backend)
    if backend not in {'stub', 'zimage', 'klein'}:
        raise ValueError(f'unknown renderer backend: {backend}')
    prepared = []
    backgrounds = []
    for row in requests:
        prompt = row['prompt']
        coverage = validate_prompt(prompt, row['protected'])
        refs = row['references']
        if not isinstance(refs, list) or any(not isinstance(p, str) for p in refs):
            raise ValueError('references must be a list of paths')
        if row.get('control_image') is not None:
            raise ValueError('use control_image_b64 for control images')
        actors = row.get('face_anchors', [])
        if not isinstance(actors, list) or (actors and backend != 'zimage'):
            raise ValueError('indexed face_anchors are only supported on zimage')
        if row.get('anchor') or (backend == 'zimage' and refs):
            raise ValueError('zimage face references require indexed face_anchors')
        face_anchors = _prepare_face_anchors(actors)
        if backend == 'stub' and refs:
            raise ValueError('stub cannot consume reference images')
        if backend == 'klein' and any(row.get(k) is not None for k in ('control_image', 'control_image_b64', 'location_plate_b64')):
            raise ValueError('klein does not support control images')
        contents = [Path(path).read_bytes() for path in refs]
        width, height, seed = row['width'], row['height'], row['seed']
        if any(not isinstance(v, int) or isinstance(v, bool) for v in (width, height, seed)) or width <= 0 or height <= 0:
            raise ValueError('width, height and seed must be integers; dimensions must be positive')
        if backend == 'zimage':
            from echotales.pipeline.workers_local import fit_size
            if fit_size(width, height) != (width, height):
                raise ValueError('zimage dimensions would be changed by the worker')
        backgrounds.append(prepare_locked_background(row.get('locked_background'), width, height))
        request = ImageWorkerRequest(prompt=prompt, negative_prompt=row.get('negative_prompt', ''),
                                     width=width, height=height, seed=seed,
                                     reference_images_b64=[base64.b64encode(b).decode('ascii') for b in contents],
                                     control_image_b64=row.get('control_image_b64'), control_scale=row.get('control_scale', 0.65),
                                     location_plate_b64=row.get('location_plate_b64'), location_strength=row.get('location_strength', 0.78),
                                     lora_adapters=row.get('lora_adapters', []), face_anchors=face_anchors)
        prepared.append((row, request, coverage, contents))
    if not prepared:
        return []
    responses = []
    timings = {}
    worker_stats = []
    face_conditioning = {}
    if backend != 'stub':
        if backend == 'zimage':
            from echotales.pipeline.workers_zimage import LocalZImageWorker

            worker = LocalZImageWorker()
        else:
            from echotales.pipeline.workers_klein import LocalKleinWorker
            worker = klein if klein is not None else LocalKleinWorker()
        try:
            responses = worker.generate_many([item[1] for item in prepared])
            worker_stats = list(getattr(worker, 'stats', []))
        finally:
            if worker is not klein and hasattr(worker, 'close'):
                worker.close()
        if backend == 'klein':
            timings = {'encoder_load_seconds': getattr(worker, 'encoder_load_seconds', None),
                       'pipeline_load_seconds': getattr(worker, 'pipeline_load_seconds', None)}
        elif getattr(worker, 'stats', None):
            timings = {'encoder_load_and_encode_seconds': worker.stats[0]['load_encode_s'],
                       'pipeline_load_seconds': worker.stats[0]['load_pipe_s']}
        if len(responses) != len(prepared):
            raise RuntimeError('renderer returned an unexpected number of images')
        for i, ((row, request, _, _), response) in enumerate(zip(prepared, responses, strict=True)):
            if backend == 'zimage':
                from .anchor import face_receipts_valid

                actors, faces = request.face_anchors, response.face_anchors
                if (actors and response.seed != request.seed) or not face_receipts_valid(
                    actors, faces, request.width, request.height, request.seed,
                ):
                    raise RuntimeError('invalid face anchor consumption receipt')
                refs = face_anchor_references(actors, faces)
                conditioning = {'applied': response.conditioned, 'source': response.conditioning_source,
                                'references': refs, 'anchor': 'applied' if refs else 'skipped' if actors else 'disabled'}
                if actors:
                    conditioning['face_anchors'] = faces
                if not face_conditioning_valid(row, conditioning):
                    raise RuntimeError('invalid face anchor conditioning claims')
                face_conditioning[i] = conditioning
            if request.control_image_b64 and 'controlnet' not in response.conditioning_source:
                raise RuntimeError('requested ControlNet conditioning was not applied')
            if request.location_plate_b64 and 'location_plate' not in response.conditioning_source:
                raise RuntimeError('requested location conditioning was not applied')
            if request.lora_adapters and not all('lora:' + str(adapter[0]) in response.conditioning_source for adapter in request.lora_adapters):
                raise RuntimeError('requested LoRA conditioning was not applied')
    receipts = []
    for i, (row, request, coverage, contents) in enumerate(prepared):
        path = Path(row['output_path'])
        path.parent.mkdir(parents=True, exist_ok=True)
        # Publish only complete images; a failed write must preserve an existing
        # accepted asset and must never leave a partial image at its final path.
        fd, temporary = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.png', dir=path.parent)
        staged = Path(temporary)
        try:
            os.close(fd)
            if backend == 'stub':
                colour = tuple(hashlib.sha256(f'{request.prompt}:{request.seed}'.encode()).digest()[:3])
                write_solid_png(staged, request.width, request.height, colour)
                conditioned, source = False, ''
            else:
                response = responses[i]
                staged.write_bytes(response.image_bytes)
                conditioned, source = response.conditioned, response.conditioning_source
            if backgrounds[i] is not None:
                from PIL import Image

                with Image.open(staged) as generated:
                    composed = composite_locked_background(generated, backgrounds[i])
                composed.save(staged, format='PNG')
            with staged.open('rb') as image_file:
                os.fsync(image_file.fileno())
            os.replace(staged, path)
            dir_fd = os.open(path.parent, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        finally:
            staged.unlink(missing_ok=True)
        receipts.append({'panel_id': row['panel_id'], 'prompt': request.prompt, 'protected_coverage': coverage,
                         'output_path': str(path), 'seed': request.seed, 'timings': timings, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                         'renderer': renderer_spec(backend),
                         **({'background_preservation': background_receipt(row['locked_background'])}
                            if row.get('locked_background') else {}),
                         **({'foreground_extraction': backgrounds[i]['foreground_extraction']}
                            if backgrounds[i] is not None and backgrounds[i].get('foreground_extraction') else {}),
                         'execution': {'prompt_characters': len(request.prompt),
                                       'worker': worker_stats[i] if i < len(worker_stats) else None,
                                       'generation_seconds': responses[i].duration_s if backend != 'stub' else 0.0},
                         'conditioning': face_conditioning.get(i, {'applied': conditioned, 'source': source,
                                          'references': [{'path': p, 'sha256': hashlib.sha256(b).hexdigest()}
                                                         for p, b in zip(row['references'], contents, strict=True)] if backend == 'klein' else [],
                                          'anchor': 'disabled'})})
    return receipts
