import pytest
from echotales.pipeline.runtime import vision_audit


def tag(digest=None, quant=None):
    return {
        "name": vision_audit.MODEL,
        "digest": digest or vision_audit.DIGEST,
        "details": {"quantization_level": quant or vision_audit.QUANTIZATION},
    }


def test_only_exact_pinned_vision_checkpoint_is_accepted():
    vision_audit.verify_model_tags([tag()])
    with pytest.raises(RuntimeError, match="pinned local vision model"):
        vision_audit.verify_model_tags([tag(digest="0" * 64)])
    with pytest.raises(RuntimeError, match="pinned local vision model"):
        vision_audit.verify_model_tags([tag(quant="Q8_0")])


def test_vision_model_must_be_entirely_resident_on_gpu():
    vision_audit.verify_gpu_residency([{"digest": vision_audit.DIGEST, "size": 100, "size_vram": 100}])
    with pytest.raises(RuntimeError, match="fully resident"):
        vision_audit.verify_gpu_residency([{"digest": vision_audit.DIGEST, "size": 100, "size_vram": 99}])
    with pytest.raises(RuntimeError, match="fully resident"):
        vision_audit.verify_gpu_residency([
            {"digest": vision_audit.DIGEST, "size": 100, "size_vram": 100},
            {"digest": "other", "size": 50, "size_vram": 50},
        ])


def test_empty_vision_audit_is_explicitly_skipped():
    assert vision_audit.run_vision_audit([]) == {
        "status": "skipped", "reason": "no source-backed visual expectations"
    }


@pytest.mark.parametrize("timeout", [0, -1, True, "slow"])
def test_vision_audit_timeout_must_be_positive(timeout):
    with pytest.raises(ValueError, match="timeout_seconds must be positive"):
        vision_audit.run_vision_audit([{}], timeout_seconds=timeout)


def test_changed_image_discards_stale_visual_answer(tmp_path, monkeypatch):
    from types import SimpleNamespace

    path = tmp_path / 'panel.png'
    path.write_bytes(b'before inference')
    row = {'panel_id': 'p', 'status': 'checklist_pass', 'answer': {'people': 2}}

    def receive():
        path.write_bytes(b'changed during inference')
        return ('ok', [row], {})

    receiver = SimpleNamespace(poll=lambda timeout: True, recv=receive, close=lambda: None)
    sender = SimpleNamespace(close=lambda: None)
    process = SimpleNamespace(start=lambda: None, join=lambda **kwargs: None,
                              is_alive=lambda: False, exitcode=0)
    context = SimpleNamespace(Pipe=lambda **kwargs: (receiver, sender),
                              Process=lambda **kwargs: process)
    monkeypatch.setattr(vision_audit.multiprocessing, 'get_context', lambda mode: context)
    monkeypatch.setattr(vision_audit, '_stop_worker', lambda *args: None)
    result = vision_audit.run_vision_audit([{'panel_id': 'p', 'path': str(path)}])
    assert result['rows'] == [{'panel_id': 'p', 'status': 'abstained',
                              'reason': 'image changed during visual audit'}]
    assert result['automatic_correction_authorized'] is False
