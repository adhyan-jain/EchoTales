"""One lazy spawn worker per render stage. Keep the GPU lease until teardown."""
from contextlib import contextmanager
from contextvars import ContextVar

from echotales.worker_budget import admit


def _serve(pipe, prompts):
    try:
        from echotales.pipeline.render.engine import render_batch
        from echotales.pipeline.runtime.admission import gpu_session

        with gpu_session() as measurements:
            klein = None
            try:
                while (job := pipe.recv()) is not None:
                    requests, backend = job
                    if backend == "klein" and prompts and klein is None:
                        from echotales.pipeline.runtime.model_lock import require_model_lock
                        from echotales.pipeline.workers_klein import LocalKleinWorker
                        require_model_lock(backend)
                        klein = LocalKleinWorker()
                        klein.prepare(prompts)
                    receipts = render_batch(requests, backend=backend, klein=klein)
                    pipe.send(("ok", receipts, measurements))
                    del requests, job, receipts
            finally:
                if klein is not None:
                    klein.close()
        pipe.send(("closed", None, measurements))
    except Exception as exc:
        pipe.send(("error", str(exc), None))
    finally:
        pipe.close()


def stop_worker(worker, grace=5):
    """Bound cleanup even if a GPU child stops responding during teardown."""
    worker.join(timeout=grace)
    if worker.is_alive():
        worker.terminate()
        worker.join(timeout=5)
    if worker.is_alive():
        worker.kill()
        worker.join(timeout=5)
    if worker.is_alive():
        raise RuntimeError("GPU worker could not be stopped")


class RenderPool:
    def __init__(self, prompts):
        self.prompts = prompts
        self.worker = None

    def exchange(self, job):
        if self.worker is None:
            import multiprocessing
            ctx = multiprocessing.get_context("spawn")
            self.pipe, child = ctx.Pipe()
            worker = ctx.Process(target=_serve, args=(child, self.prompts))
            try:
                worker.start()
                self.worker = worker
            finally:
                child.close()
        try:
            self.pipe.send(job)
            if not self.pipe.poll(60 if job is None else 1800):
                raise RuntimeError("render worker timed out")
            status, value, measurements = self.pipe.recv()
        except (EOFError, BrokenPipeError, ConnectionResetError) as exc:
            raise RuntimeError("render worker exited without a result") from exc
        if status == "error":
            raise RuntimeError(value)
        return value, measurements

    def close(self, *, abort=False):
        if self.worker is None:
            return
        worker = self.worker
        acknowledged = False
        try:
            if not abort:
                self.exchange(None)
                acknowledged = True
        finally:
            self.pipe.close()
            # The RI ch1 v8 run (2026-12-21) died at its first scene's embedding step: under host memory
            # pressure the acknowledged worker took more than 5 s to free the image model, was terminated
            # (exit -15) and the run raised. A worker that answered the shutdown has finished its work.
            stop_worker(worker, grace=60 if acknowledged else 5)
            self.worker = None
        if not abort and worker.exitcode and not (acknowledged and worker.exitcode < 0):
            raise RuntimeError(f"render worker failed (exit {worker.exitcode})")


_current = ContextVar("render_pool", default=None)


@contextmanager
def render_stage(prompts=()):
    pool = RenderPool(prompts)
    token = _current.set(pool)
    try:
        yield pool
    except BaseException:
        pool.close(abort=True)
        raise
    else:
        pool.close()
    finally:
        _current.reset(token)


def prepare_render(prompts):
    pool = _current.get()
    if pool is not None and pool.worker is None:
        pool.prompts = prompts()


def release_render():
    pool = _current.get()
    if pool is not None:
        pool.close()


def render(requests, backend):
    admit()
    pool = _current.get()
    if pool is not None:
        return pool.exchange((requests, backend))
    with render_stage() as pool:
        return pool.exchange((requests, backend))
