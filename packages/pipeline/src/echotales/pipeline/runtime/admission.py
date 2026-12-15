"""Conservative local GPU admission. Monitoring is detection, not a hardware VRAM quota.

The manifest is a local integrity record, not a signature. Protect it independently
from the files it describes. No downloads are performed by this module.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path

MAX_VRAM_MIB = 7680
MAX_BASELINE_MIB = 256
Z_HASHES = {
    'gguf/z-image-turbo-Q4_K_M.gguf': '4ab6bceb1f0b82c9e725f123848018eac662a6fc1d467c019e13e701afb7b55c',
    'te/Qwen3-4B-Q4_K_M.gguf': 'f6f851777709861056efcdad3af01da38b31223a3ba26e61a4f8bf3a2195813a',
    'base/model_index.json': '18a90e1bc117a29a8b7961bb200c86ff0b9704609e87c7171511dc724fcdc9d3',
    'base/tokenizer/tokenizer_config.json': 'd5d09f07b48c3086c508b30d1c9114bd1189145b74e982a265350c923acd8101',
    'base/tokenizer/vocab.json': 'ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910',
    'base/tokenizer/merges.txt': '8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5',
    'base/tokenizer/tokenizer.json': 'aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4',
    'base/transformer/config.json': '06d49d1ae533f825c4704cc616fc8bc7826e9d449dde292cc7a95163c69af24a',
    'base/vae/config.json': 'e80af1e64a71883a9d10c3159d2e493e5934508da57852f6a180ae6ae63b14bd',
    'base/scheduler/scheduler_config.json': '3b979ab0956e4f5e8d02ec409ac6a4ece1555191d15bd10788fdc85fea5d13fc',
    'base/text_encoder/generation_config.json': '2325da0f15bb848e018c5ae071b7943332e9f871d6b60e2ed22ca97d4cb993d2',
    'base/text_encoder/config.json': '8ba006f74fecfaaeb392872a60f4a480e7ec9860153d2e1b769ec81f9a147f8a',
    'base/vae/diffusion_pytorch_model.safetensors': 'f5b59a26851551b67ae1fe58d32e76486e1e812def4696a4bea97f16604d40a3',
}
KLEIN_ENCODER_HASHES = {
    'encoder_bnb4/config.json': 'a976b3bbda4ed9f8c8fd9d0159ee366321ecfe748d8b8d102fe40bbe2af1881c',
    'encoder_bnb4/model-00001-of-00002.safetensors': 'f4143bd5a1c432a1ad2519c8d47b2f9f4a8ee83f5b5dad25fc8206fa3c3bfa0f',
    'encoder_bnb4/model-00002-of-00002.safetensors': 'ec0743e0c1e620507173d5d64e16d2f2ffdcd449071612a9f7c390c972662beb',
    'encoder_bnb4/model.safetensors.index.json': '04b3f33eabcf385b8e59df44fa2bb5e8222df5866dbf2ba207c42b4db42d5cd7',
}
KLEIN_REVISIONS = {
    'black-forest-labs/FLUX.2-klein-4B': 'e7b7dc27f91deacad38e78976d1f2b499d76a294',
    'unsloth/FLUX.2-klein-4B-GGUF': 'a09d5bb51ac4000ccd9643d10e9db3ed14200508',
}

class AdmissionError(RuntimeError):
    """A required admission or integrity check failed."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _model(root: Path, required: set[str], pins: dict[str, str], revisions: dict[str, str] | None = None) -> dict:
    errors: list[str] = []
    checked = []
    try:
        manifest = json.loads((root / 'manifest.json').read_text())
        records = manifest['files']
        if not isinstance(records, list) or not records:
            raise ValueError('files must be a nonempty list')
        paths = set()
        for record in records:
            relative = record['path']
            if not isinstance(relative, str) or Path(relative).is_absolute() or '..' in Path(relative).parts or relative in paths:
                raise ValueError('unsafe or duplicate manifest path')
            paths.add(relative)
            target = (root / relative).resolve(strict=True)
            if not target.is_relative_to(root.resolve()) or not target.is_file():
                raise ValueError('manifest path escapes model directory or is not a file')
            expected = record['sha256']
            if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected):
                raise ValueError('invalid SHA-256')
            if relative in pins and expected != pins[relative]:
                errors.append(f'{relative}: digest is not the pinned digest')
            if revisions is not None:
                repo = record.get('repo')
                expected_prefix = 'base/' if repo == 'black-forest-labs/FLUX.2-klein-4B' else 'gguf/'
                if (repo not in revisions or record.get('revision') != revisions[repo]
                        or not relative.startswith(expected_prefix)
                        or record.get('file') != relative[len(expected_prefix):]):
                    errors.append(f'{relative}: unapproved repository, revision, or file mapping')
            actual = _sha256(target)
            if actual != expected or ('size' in record and target.stat().st_size != record['size']):
                errors.append(f'{relative}: file does not match manifest')
            checked.append(relative)
        for missing in sorted(required - paths):
            errors.append(f'{missing}: missing from manifest')
        # Every loadable local file is covered, including tokenizer and config files.
        for directory in ('base', 'gguf', 'te', 'encoder_bnb4'):
            subtree = root / directory
            if subtree.exists():
                for file in subtree.rglob('*'):
                    if file.is_file() and '.cache' not in file.relative_to(root).parts:
                        relative = file.relative_to(root).as_posix()
                        if (relative not in paths and relative not in KLEIN_ENCODER_HASHES
                                and relative != 'encoder_bnb4/manifest.json'):
                            errors.append(f'{relative}: unmanifested model file')
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        errors.append(f'invalid or missing manifest: {exc}')
    return {'ok': not errors, 'root': str(root), 'checked': checked, 'errors': errors}


def _pinned_files(root: Path, pins: dict[str, str]) -> dict:
    errors: list[str] = []
    checked: list[str] = []
    for name, expected in pins.items():
        try:
            path = (root / name).resolve(strict=True)
            if not path.is_relative_to(root.resolve()) or not path.is_file():
                raise ValueError('path escapes model directory or is not a file')
            if _sha256(path) != expected:
                raise ValueError('digest mismatch')
            checked.append(name)
        except (OSError, ValueError) as exc:
            errors.append(f'{name}: {exc}')
    return {'ok': not errors, 'root': str(root), 'checked': checked, 'errors': errors}


def verify_models() -> dict:
    """Check local model bytes without downloading or accessing project data.

    Klein's upstream manifest is an integrity record, not a signature.
    """
    zroot = Path(os.environ.get('ECHOTALES_ZIMAGE_DIR', '~/.cache/echotales/zimage')).expanduser()
    kroot = Path(os.environ.get('ECHOTALES_KLEIN_DIR', '~/.cache/echotales/flux2-klein-4b')).expanduser()
    z = _pinned_files(zroot, Z_HASHES)
    tokenizer_dir = zroot / 'base/tokenizer'
    if tokenizer_dir.is_dir():
        for path in tokenizer_dir.rglob('*'):
            if path.is_file() and path.relative_to(zroot).as_posix() not in Z_HASHES:
                z['errors'].append(f'{path.relative_to(zroot)}: unpinned tokenizer file')
    z['ok'] = not z['errors']
    required = {'base/model_index.json', 'base/vae/config.json',
                'base/vae/diffusion_pytorch_model.safetensors',
                'base/transformer/config.json', 'base/scheduler/scheduler_config.json',
                'gguf/flux-2-klein-4b-Q4_K_M.gguf'}
    k = _model(kroot, required, {}, KLEIN_REVISIONS)
    if not any(path.startswith('base/tokenizer/') for path in k['checked']):
        k['errors'].append('Klein tokenizer is missing from manifest')
    encoder = _pinned_files(kroot, KLEIN_ENCODER_HASHES)
    k['checked'].extend(encoder['checked'])
    k['errors'].extend(encoder['errors'])
    k['ok'] = not k['errors']
    return {'ok': z['ok'] and k['ok'], 'models': {'z-image-turbo': z, 'flux2-klein-4b-q4km': k}}


def _gpu() -> tuple[int, int]:
    try:
        out = subprocess.run(['nvidia-smi', '--query-gpu=memory.used,memory.total', '--format=csv,noheader,nounits'],
                             capture_output=True, text=True, timeout=3, check=True).stdout.strip().splitlines()
        if len(out) != 1:
            raise ValueError('exactly one GPU is required')
        used, total = (int(s.strip()) for s in out[0].split(','))
        if used < 0 or total <= 0 or used > total:
            raise ValueError('invalid GPU memory values')
        return used, total
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise AdmissionError(f'cannot inspect GPU: {exc}') from exc


def _zero_swap() -> None:
    """Require cgroup v2 swap prohibition; inherited limits may only tighten it."""
    try:
        lines = Path('/proc/self/cgroup').read_text().splitlines()
        group = next(line.split(':', 2)[2] for line in lines if line.startswith('0::'))
        path = (Path('/sys/fs/cgroup') / group.lstrip('/')).resolve()
        root = Path('/sys/fs/cgroup').resolve()
        if not path.is_relative_to(root) or (path / 'memory.swap.max').read_text().strip() != '0':
            raise ValueError('memory.swap.max is not zero')
        if int((path / 'memory.swap.current').read_text().strip()) != 0:
            raise ValueError('cgroup already uses swap')
    except (OSError, StopIteration, ValueError) as exc:
        raise AdmissionError(f'no verified zero-swap cgroup: {exc}') from exc


def zero_swap_active() -> bool:
    """Whether the current process already runs inside a verified zero-swap cgroup."""
    try:
        _zero_swap()
    except AdmissionError:
        return False
    return True


def verify_placement(model) -> None:
    """Reject a loaded model with CPU/disk parameters or Accelerate offload hooks."""
    devices = getattr(model, 'hf_device_map', {}) or {}
    if any(str(d) not in ('cuda', 'cuda:0', '0') and d != 0 for d in devices.values()):
        raise AdmissionError('model device map contains CPU or disk placement')
    if getattr(model, '_hf_hook', None) is not None:
        raise AdmissionError('model has an offload hook')
    try:
        for module in model.modules():
            if getattr(module, '_hf_hook', None) is not None:
                raise AdmissionError('model has an offload hook')
        tensors = list(model.parameters()) + list(model.buffers())
        if not tensors or any(t.device.type != 'cuda' or t.device.index not in (None, 0) for t in tensors):
            raise AdmissionError('model tensors are not exclusively on CUDA device 0')
    except AttributeError as exc:
        raise AdmissionError('cannot verify model placement') from exc


@contextmanager
def gpu_session():
    """Acquire a host-wide cooperative lease and monitor device-wide VRAM.

    Call only inside a dedicated worker subprocess: this guard terminates the
    entire calling process on observed violations or monitoring failure.
    The yielded dictionary reports the highest sampled device-wide usage; a
    transient between samples can be higher. Polling and PyTorch's per-process
    allocator limit do not enforce a hard
    device-wide maximum between samples or constrain other CUDA allocators.
    """
    lock_path = Path('/tmp/echotales-production-gpu.lock')
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise AdmissionError('GPU lease is held') from exc
        _zero_swap()
        used, total = _gpu()
        if used > MAX_BASELINE_MIB or total < MAX_VRAM_MIB:
            raise AdmissionError(f'GPU has insufficient headroom ({used}/{total} MiB)')
        try:
            import torch
            if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
                raise AdmissionError('exactly one CUDA device is required')
            torch.cuda.set_per_process_memory_fraction((MAX_VRAM_MIB - used) / total, 0)
        except (ImportError, RuntimeError, ValueError) as exc:
            raise AdmissionError(f'cannot apply CUDA allocation limit: {exc}') from exc
        measurements = {'peak_vram_mib': used, 'baseline_vram_mib': used, 'total_vram_mib': total}
        stop = threading.Event()
        def monitor():
            while not stop.wait(0.1):
                try:
                    current, _ = _gpu()
                    _zero_swap()
                    measurements['peak_vram_mib'] = max(measurements['peak_vram_mib'], current)
                    if current > MAX_VRAM_MIB:
                        raise AdmissionError('GPU memory limit exceeded')
                except Exception:
                    os._exit(70)
        thread = threading.Thread(target=monitor, daemon=True, name='gpu-admission-monitor')
        thread.start()
        try:
            yield measurements
            current, _ = _gpu()
            measurements['peak_vram_mib'] = max(measurements['peak_vram_mib'], current)
            _zero_swap()
            if current > MAX_VRAM_MIB:
                raise AdmissionError('GPU memory limit exceeded')
        finally:
            stop.set()
            thread.join(timeout=5)
    finally:
        os.close(fd)
