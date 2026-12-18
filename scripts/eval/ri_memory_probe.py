"""Re-render two short batches from private RI receipts and compare output hashes."""
import argparse
import json
import threading
import time
from contextlib import nullcontext
from pathlib import Path

from echotales.pipeline.adaptation import _render
from echotales.pipeline.runtime.render_pool import render_stage
from echotales.worker_budget import admit
from ri_chapter_run import OUT


def sample(stop, rows):
    import psutil
    parent = psutil.Process()
    while not stop.is_set():
        rss = {}
        for proc in [parent, *parent.children(recursive=True)]:
            try:
                rss[proc.pid] = proc.memory_info().rss // 1024
            except psutil.NoSuchProcess:
                continue
        rows.append(dict(rss_kib=rss, available_kib=psutil.virtual_memory().available//1024,
                         psi=Path('/proc/pressure/memory').read_text()))
        stop.wait(.5)


def main():
    admit()
    base = OUT/'novels/RI/adaptations/ch1/v2'
    manifest = json.loads((base/'manifest.json').read_text())
    if manifest['source_verification'] != 'verified' or manifest['status'] != 'complete':
        raise ValueError('Requires a completed verified private run')
    with (base/'attempts.jsonl').open() as f:
        attempts = [json.loads(next(f)) for _ in range(5)]
    parser = argparse.ArgumentParser()
    parser.add_argument('--compare', action='store_true', help='Also measure fresh processes under the current compiler limit')
    options = parser.parse_args()
    trial = OUT / 'memory' / f'probe-{time.time_ns()}'
    for label in (('isolated', 'bounded') if options.compare else ('bounded',)):
        folder = trial/label
        folder.mkdir(parents=True,exist_ok=True)
        requests = [dict(a['request'],output_path=str(folder/f'{i}.png')) for i,a in enumerate(attempts)]
        rows = []
        stop = threading.Event()
        monitor = threading.Thread(target=sample,args=(stop,rows),daemon=True)
        monitor.start()
        start = time.monotonic()
        hashes = []
        try:
            with (render_stage(tuple(r['prompt'] for r in requests)) if label!='isolated' else nullcontext()):
                for batch in (requests[:3],requests[3:]):
                    receipts, _ = _render(batch,'klein')
                    hashes.extend(r['sha256'] for r in receipts)
        finally:
            stop.set()
            monitor.join()
            report = dict(seconds=time.monotonic()-start, hashes=hashes,
                          match=hashes==[a['receipt']['sha256'] for a in attempts],
                          peak_rss_mib=max(sum(r['rss_kib'].values()) for r in rows)//1024,
                          min_available_mib=min(r['available_kib'] for r in rows)//1024)
            print(label,report,flush=True)
            (folder/'profile.json').write_text(json.dumps(dict(report,samples=rows),indent=2))
        if not report['match']:
            raise ValueError('Image drift')


if __name__ == '__main__':
    main()
