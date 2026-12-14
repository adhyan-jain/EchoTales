#!/usr/bin/env python3
"""Render one synthetic scenery image inside a monitored GPU session."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from echotales.pipeline.render.engine import render_batch
from echotales.pipeline.runtime.admission import gpu_session, verify_models


def write_report(path: Path, report: dict) -> None:
    fd, name = tempfile.mkstemp(prefix='.render-admission-', suffix='.json', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(report, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', choices=('zimage', 'klein'), required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--prompt', default='A quiet mountain lake beneath a clear blue sky, with pine trees along the shore.')
    parser.add_argument('--required-clause', action='append', default=[])
    parser.add_argument('--seed', type=int, default=17)
    parser.add_argument('--reference', action='append', type=Path, default=[])
    args = parser.parse_args()
    if not args.prompt.strip() or not 0 <= args.seed < 2**32:
        parser.error('nonempty prompt and uint32 seed required')
    if any(not clause.strip() or clause not in args.prompt for clause in args.required_clause):
        parser.error('required clauses must be nonempty and occur in the prompt')
    if args.reference and args.backend != 'klein':
        parser.error('this probe supports reference conditioning only with klein')
    if any(not reference.is_file() for reference in args.reference):
        parser.error('all reference paths must name existing files')
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report = {'backend': args.backend, 'status': 'running'}
    path = args.output_dir / 'render_admission.json'
    write_report(path, report)
    try:
        started = time.monotonic()
        verification = verify_models()
        report['verification_seconds'] = round(time.monotonic() - started, 3)
        report['verification'] = verification
        key = 'z-image-turbo' if args.backend == 'zimage' else 'flux2-klein-4b-q4km'
        if not verification['models'][key]['ok']:
            raise RuntimeError(f'model verification failed: {key}')
        request = {'panel_id': 'synthetic-admission', 'prompt': args.prompt,
                   'protected': {f'clause_{i}': clause for i, clause in enumerate(args.required_clause)} or {'prompt': args.prompt},
                   'output_path': str(args.output_dir / 'scenery.png'), 'seed': args.seed,
                   'width': 512, 'height': 512, 'references': [str(p.resolve()) for p in args.reference]}
        report['request'] = request
        report['reference_sha256'] = [hashlib.sha256(p.read_bytes()).hexdigest() for p in args.reference]
        with gpu_session() as measurements:
            import torch
            torch.cuda.reset_peak_memory_stats()
            started = time.monotonic()
            try:
                report['receipts'] = render_batch([request], backend=args.backend)
                torch.cuda.synchronize()
            finally:
                report['cold_render_seconds'] = round(time.monotonic() - started, 3)
                report['allocator_peak_bytes'] = torch.cuda.max_memory_allocated()
                report['device_measurements'] = measurements
        report['device_measurements'] = dict(measurements)
        report['status'] = 'completed'
        return 0
    except Exception as exc:
        report['status'] = 'failed'
        report['error'] = f'{type(exc).__name__}: {exc}'
        return 1
    finally:
        write_report(path, report)


if __name__ == '__main__':
    raise SystemExit(main())
