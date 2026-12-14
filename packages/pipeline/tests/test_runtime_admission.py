import fcntl
import hashlib
import json
import os

import pytest
from echotales.pipeline.runtime import admission


@pytest.fixture(autouse=True)
def isolate_admission(monkeypatch, tmp_path):
    """Never open the production lease or query the machine in synthetic tests."""
    real_open = os.open
    lock_path = tmp_path / 'gpu.lock'

    def open_isolated(path, flags, mode=0o777, *, dir_fd=None):
        if str(path) == '/tmp/echotales-production-gpu.lock':
            path = lock_path
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(admission.os, 'open', open_isolated)
    monkeypatch.setattr(admission, '_gpu', lambda: (0, 8188))
    monkeypatch.setattr(admission, '_zero_swap', lambda: None)
    monkeypatch.setenv('ECHOTALES_ZIMAGE_DIR', str(tmp_path / 'z'))
    monkeypatch.setenv('ECHOTALES_KLEIN_DIR', str(tmp_path / 'k'))
    return lock_path


def test_manifest_checks_bytes_and_rejects_traversal(tmp_path):
    (tmp_path / 'weight').write_bytes(b'weights')
    record = {'path': 'weight', 'sha256': hashlib.sha256(b'weights').hexdigest()}
    (tmp_path / 'manifest.json').write_text(json.dumps({'files': [record]}))
    assert admission._model(tmp_path, {'weight'}, {})['ok']
    (tmp_path / 'weight').write_bytes(b'changed')
    assert not admission._model(tmp_path, {'weight'}, {})['ok']
    record['path'] = '../outside'
    (tmp_path / 'manifest.json').write_text(json.dumps({'files': [record]}))
    assert not admission._model(tmp_path, set(), {})['ok']


def test_missing_manifests_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setenv('ECHOTALES_ZIMAGE_DIR', str(tmp_path / 'z'))
    monkeypatch.setenv('ECHOTALES_KLEIN_DIR', str(tmp_path / 'k'))
    report = admission.verify_models()
    assert not report['ok']
    assert all(not model['ok'] for model in report['models'].values())
    json.dumps(report)


def test_placement_rejects_cpu_and_offload():
    class Model:
        def __init__(self):
            self.hf_device_map = {'transformer': 'cpu'}
    with pytest.raises(admission.AdmissionError):
        admission.verify_placement(Model())


def test_session_rejects_busy_gpu(monkeypatch):
    monkeypatch.setattr(admission, '_zero_swap', lambda: None)
    monkeypatch.setattr(admission, '_gpu', lambda: (257, 8188))
    with pytest.raises(admission.AdmissionError, match='headroom'), admission.gpu_session():
        pass


def test_session_rejects_held_lease(isolate_admission):
    fd = os.open(isolate_admission, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(admission.AdmissionError, match='lease is held'), admission.gpu_session():
            pass
    finally:
        os.close(fd)
