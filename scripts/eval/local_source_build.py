"""Rebuild one complete source chapter with the admitted local 8B model.

Run inside a MemorySwapMax=0 scope. Creates a fresh scratch DB; never locks
canon or overwrites a source DB. It uses the normal CLI's complete build path
and the existing local provider-override seam, not a fabricated build stamp.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

import httpx
from echotales.pipeline.cli import main as cli_main
from echotales.pipeline.llm.base import clear_provider_override, register_provider_override
from echotales.pipeline.llm.ollama import OllamaProvider
from echotales.pipeline.runtime.admission import gpu_session
from echotales.pipeline.runtime.model_lock import require_model_lock
from echotales.pipeline.storyboard.production import DIGEST, MODEL, _terminate_ollama_group
from echotales.worker_budget import admit


def _stop_server(server):
    _terminate_ollama_group(server.pid)
    try:
        server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait(timeout=5)


def run(novel: str, chapter: int, db: Path, sources: Path, trace_path: Path) -> int:
    if db.exists():
        raise ValueError('fresh scratch database required; existing data preserved')
    canonical_root = Path('data/db').resolve()
    if db.resolve().is_relative_to(canonical_root):
        raise ValueError('source rebuild must use a scratch database')
    db.parent.mkdir(parents=True, exist_ok=True)
    require_model_lock('production_director')
    server = None
    provider = None
    trace = {'novel': novel, 'chapter': chapter, 'model': MODEL, 'digest': DIGEST,
             'calls': [], 'status': 'running', 'db': str(db)}
    try:
        with gpu_session() as measurements, ExitStack() as cleanup:
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            host = f'http://127.0.0.1:{port}'
            env = {k: v for k, v in os.environ.items() if 'proxy' not in k.lower()}
            env.update(OLLAMA_HOST=f'127.0.0.1:{port}', OLLAMA_NO_CLOUD='1', OLLAMA_NUM_PARALLEL="1", OLLAMA_MAX_LOADED_MODELS='1')
            admit()
            server = subprocess.Popen(['ollama', 'serve'], env=env, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, start_new_session=True)
            cleanup.callback(_stop_server, server)
            with httpx.Client(timeout=180, trust_env=False) as http:
                for _ in range(100):
                    try:
                        response = http.get(host + '/api/tags', timeout=1)
                        response.raise_for_status()
                        break
                    except httpx.HTTPError:
                        if server.poll() is not None:
                            raise RuntimeError('isolated model server exited') from None
                        time.sleep(0.1)
                else:
                    raise RuntimeError('isolated server startup timed out')
                models = response.json().get('models', [])
                if len([m for m in models if m.get('name') == MODEL and m.get('digest') == DIGEST
                        and m.get('details', {}).get('quantization_level') == 'Q4_K_M']) != 1:
                    raise RuntimeError('pinned 8B model unavailable')
                response = http.post(host + '/api/generate', json={
                    'model': MODEL, 'keep_alive': '10m', 'options': {'num_gpu': 999, 'num_ctx': 8192}})
                response.raise_for_status()

                def residency():
                    response = http.get(host + '/api/ps')
                    response.raise_for_status()
                    loaded = response.json().get('models', [])
                    if (len(loaded) != 1 or loaded[0].get('digest') != DIGEST
                            or not loaded[0].get('size') or loaded[0].get('size_vram', 0) < loaded[0]['size']):
                        raise RuntimeError('model is not fully GPU resident')
                    return loaded

                residency()

                class GuardedClient(httpx.Client):
                    def post(self, url, **kwargs):
                        if url != host + '/api/generate':
                            raise RuntimeError('unexpected inference endpoint')
                        before = residency()
                        body = kwargs['json']
                        if body.get('model') != MODEL:
                            raise RuntimeError('unexpected inference model')
                        body['options'].update(num_gpu=999, num_ctx=8192)
                        body['keep_alive'] = '10m'
                        response = super().post(url, **kwargs)
                        response.raise_for_status()
                        result = response.json()
                        after = residency()
                        trace['calls'].append({'before': before, 'after': after,
                                               'prompt_tokens': result.get('prompt_eval_count'),
                                               'completion_tokens': result.get('eval_count'),
                                               'done_reason': result.get('done_reason')})
                        if result.get('done_reason') == 'length' or result.get('prompt_eval_count', 0) >= 8192:
                            raise RuntimeError('local source-build inference truncated')
                        return response

                provider = OllamaProvider(MODEL, host=host, num_ctx=8192)
                provider._client.close()
                provider._client = GuardedClient(timeout=180, trust_env=False)
                register_provider_override(provider)
                code = cli_main(['--db', str(db), 'run', '--novel', novel,
                                 '--chapters', str(chapter), '--sources', str(sources), '--ner', 'llm'])
                if code:
                    raise RuntimeError(f'normal source build failed with exit {code}')
            trace['device'] = measurements
        trace['status'] = 'complete'
        return 0
    except Exception as exc:
        trace.update(status='failed', error=f'{type(exc).__name__}: {exc}')
        raise
    finally:
        clear_provider_override()
        if provider is not None:
            provider._client.close()
        if server is not None and server.poll() is None:
            _stop_server(server)
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        trace_path.write_text(json.dumps(trace, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--novel', required=True)
    parser.add_argument('--chapter', type=int, default=1)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--sources', type=Path, default=Path('data/sources.toml'))
    args = parser.parse_args()
    return run(args.novel, args.chapter, args.db, args.sources, args.db.with_suffix('.build-trace.json'))


if __name__ == '__main__':
    raise SystemExit(main())
