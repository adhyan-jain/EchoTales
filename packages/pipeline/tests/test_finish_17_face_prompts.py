"""The staged encoder sees a full scene and an independent prompt per face."""

import sys
from types import SimpleNamespace

import pytest
from echotales.pipeline import workers_zimage
from echotales.pipeline.workers_contract import ImageWorkerRequest


def test_zimage_encodes_faces_in_the_scene_encoder_session(monkeypatch):
    from contextlib import nullcontext

    prompts = []
    encoded = []

    class Tokens(list):
        def cuda(self):
            return self

        @property
        def shape(self):
            return 1, len(self)

    class Tokenizer:
        def apply_chat_template(self, messages, **kwargs):
            return "template " + messages[0]["content"]

        def __call__(self, text, **kwargs):
            ids = Tokens(text.split())
            if "return_tensors" not in kwargs and kwargs.get("truncation") is False:
                return {"input_ids": ids}
            return SimpleNamespace(input_ids=ids)

    class Embedding:
        def __init__(self, words):
            self.words = words

        def to(self, *_):
            return self

        def cpu(self):
            return self

    def encode(*, input_ids, **kwargs):
        words = tuple(input_ids)
        encoded.append(words)
        return SimpleNamespace(hidden_states=[None, [Embedding(words)], None])

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(
        no_grad=nullcontext, bfloat16=object(), cuda=SimpleNamespace(empty_cache=lambda: None),
    ))
    monkeypatch.setattr(workers_zimage, "load_tokenizer", lambda _: Tokenizer())
    worker = workers_zimage.LocalZImageWorker(root=".")

    def load():
        prompts.append("loaded")
        return encode

    monkeypatch.setattr(worker, "_load_encoder", load)
    scene = " ".join(["scene"] * 440)
    row = ImageWorkerRequest(prompt=scene)
    row.face_anchors = [
        {"index": 0, "prompt": "close-up black hair"},
        {"index": 1, "prompt": "close-up silver hair"},
    ]
    scene_embeds, plans, face_embeds = worker._encode([row])
    assert len(scene_embeds[0].words) == plans[0]["template_tokens"] == 441
    assert face_embeds[0][0].words[-2:] == ("black", "hair")
    assert face_embeds[0][1].words[-2:] == ("silver", "hair")
    assert plans[0]["face_template_tokens"] == {"0": 4, "1": 4}
    assert len(encoded) == 3 and prompts == ["loaded"]
    row.face_anchors[1]["prompt"] = " ".join(["face"] * 512)
    with pytest.raises(ValueError, match="513 template tokens"):
        worker._encode([row])
    assert prompts == ["loaded"]
