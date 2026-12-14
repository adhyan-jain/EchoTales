import hashlib

import pytest
from echotales.pipeline.render.coverage import check_token_limit
from echotales.pipeline.render.engine import render_batch


def request(path):
    return {'panel_id': 'synthetic', 'prompt': 'A red kite above a hill', 'protected': {'object': 'red kite'},
            'output_path': str(path), 'seed': 4, 'width': 16, 'height': 24, 'references': []}


def test_stub_receipt_and_determinism(tmp_path):
    row = request(tmp_path / 'image.png')
    receipt = render_batch([row], backend='stub')[0]
    assert receipt['protected_coverage'] == {'object': True}
    assert receipt['sha256'] == hashlib.sha256((tmp_path / 'image.png').read_bytes()).hexdigest()
    assert receipt['execution']['prompt_characters'] == len(row['prompt'])
    assert receipt['renderer'] == {'backend': 'stub', 'model_id': None, 'identity_status': 'no_model'}
    assert render_batch([row], backend='stub')[0] == receipt
    assert not receipt['conditioning']['applied']


@pytest.mark.parametrize('failure', ['write', 'sync', 'publish'])
def test_failed_image_publication_preserves_accepted_asset(tmp_path, monkeypatch, failure):
    from echotales.pipeline.render import engine

    path = tmp_path / 'accepted.png'
    previous = b'previous accepted asset'
    path.write_bytes(previous)

    def fail(*args, **kwargs):
        if failure == 'write':
            args[0].write_bytes(b'partial image')
        raise OSError('injected publication failure')

    if failure == 'write':
        monkeypatch.setattr(engine, 'write_solid_png', fail)
    else:
        monkeypatch.setattr(engine.os, 'fsync' if failure == 'sync' else 'replace', fail)
    with pytest.raises(OSError, match='injected publication failure'):
        render_batch([request(path)], backend='stub')
    assert path.read_bytes() == previous
    assert list(tmp_path.iterdir()) == [path]


def test_renderer_specs_capture_pinned_model_identity_and_context_limits():
    from echotales.pipeline.render.engine import renderer_spec

    zimage = renderer_spec('zimage')
    assert zimage['model_id'] == 'Tongyi-MAI/Z-Image-Turbo'
    assert zimage['components'][0]['sha256']
    assert zimage['components'][1]['quantization'] == 'Q4_K_M'
    assert zimage['inference']['max_template_tokens'] == 512
    klein = renderer_spec('klein')
    assert klein['model_id'] == 'black-forest-labs/FLUX.2-klein-4B'
    assert {item['repo'] for item in klein['components']} == {
        'black-forest-labs/FLUX.2-klein-4B', 'unsloth/FLUX.2-klein-4B-GGUF'
    }
    assert klein['inference'] == {'steps': 4, 'guidance_scale': 1.0, 'max_template_tokens': 512}


def test_missing_protected_and_unsupported_reference_fail_before_dispatch(tmp_path):
    row = request(tmp_path / 'image.png')
    row['protected'] = {'object': 'blue kite'}
    with pytest.raises(ValueError, match='protected'):
        render_batch([row], backend='stub')
    row['protected'] = {'object': 'red kite'}
    row['references'] = ['fake.png']
    with pytest.raises(ValueError, match='reference'):
        render_batch([row], backend='zimage')
    assert not (tmp_path / 'image.png').exists()


def test_token_limit_checks_complete_template():
    class Tokenizer:
        def apply_chat_template(self, messages, **kwargs):
            return 'template ' + messages[0]['content']
        def __call__(self, text, **kwargs):
            return {'input_ids': text.split()}
    assert check_token_limit(Tokenizer(), 'red kite', thinking=False, limit=3) == 3
    with pytest.raises(ValueError, match='limit'):
        check_token_limit(Tokenizer(), 'red kite', thinking=False, limit=2)


@pytest.mark.parametrize('module_name', [
    'echotales.pipeline.workers_klein',
    'echotales.pipeline.workers_zimage',
])
def test_component_placement_errors_identify_model(module_name, monkeypatch):
    import importlib

    from echotales.pipeline.runtime.admission import AdmissionError

    module = importlib.import_module(module_name)
    model = object()
    seen = []

    def check(value):
        seen.append(value)
        raise AdmissionError('offload detected')

    monkeypatch.setattr(module, 'verify_placement', check)
    with pytest.raises(AdmissionError, match='transformer: offload detected'):
        module._verify_component(model, 'transformer')
    assert seen == [model]


def test_anchor_requires_explicit_single_reference(tmp_path):
    row = request(tmp_path / 'out.png')
    row.update(width=512, height=512, anchor=True)
    with pytest.raises(ValueError, match='exactly one'):
        render_batch([row], backend='zimage')
    row['references'] = ['a', 'b']
    with pytest.raises(ValueError, match='exactly one'):
        render_batch([row], backend='zimage')
    row['references'] = ['a']
    row['anchor'] = False
    with pytest.raises(ValueError, match='anchor=true'):
        render_batch([row], backend='zimage')


def test_anchor_receipt_requires_consumption_and_hashes_reference(tmp_path, monkeypatch):
    import base64

    from echotales.pipeline.render import anchor
    from echotales.pipeline.workers_contract import ImageWorkerResponse

    reference = tmp_path / 'ref.png'
    reference.write_bytes(b'synthetic reference')
    row = request(tmp_path / 'out.png')
    row.update(width=512, height=512, anchor=True, references=[str(reference)])
    class Worker:
        source = ''
        def generate_many(self, requests):
            return [ImageWorkerResponse(base64.b64encode(b'result').decode(), 4,
                                        conditioned=bool(self.source), conditioning_source=self.source)]
        def close(self):
            pass
    monkeypatch.setattr(anchor, 'anchored_worker_class', lambda: Worker)
    with pytest.raises(RuntimeError, match='not consumed'):
        render_batch([row], backend='zimage')
    Worker.source = 'anchor_face'
    receipt = render_batch([row], backend='zimage')[0]
    assert receipt['conditioning']['anchor'] == 'applied'
    assert receipt['conditioning']['references'][0]['sha256'] == hashlib.sha256(reference.read_bytes()).hexdigest()


def test_zimage_spatial_control_request_reaches_and_is_consumed_by_worker(tmp_path, monkeypatch):
    import base64

    from echotales.pipeline import workers_zimage
    from echotales.pipeline.workers_contract import ImageWorkerResponse

    row = request(tmp_path / 'controlled.png')
    control_image = base64.b64encode(b'map').decode()
    row.update(width=512, height=768, control_image_b64=control_image, control_scale=0.65)
    seen = []

    class Worker:
        def generate_many(self, requests):
            seen.extend(requests)
            return [ImageWorkerResponse(base64.b64encode(b'image').decode(), 4,
                                        conditioned=True, conditioning_source='controlnet')]

        def close(self):
            pass

    monkeypatch.setattr(workers_zimage, 'LocalZImageWorker', Worker)
    receipt = render_batch([row], backend='zimage')[0]
    assert seen[0].control_image_b64 == control_image
    assert seen[0].control_scale == 0.65
    assert receipt['conditioning']['applied'] is True
    assert 'controlnet' in receipt['conditioning']['source']


def test_detail_face_refines_and_preserves_outside():
    from echotales.pipeline.render.anchor import detail_face
    from PIL import Image
    image = Image.new('RGB', (256, 256), 'blue')
    reference = Image.new('RGB', (256, 256), 'red')
    calls = []
    def refine(crop):
        calls.append(crop.size)
        return Image.new('RGB', crop.size, 'green')
    result = detail_face(image, reference, (100, 100, 156, 156), (100, 100, 156, 156), refine)
    assert calls and all(x % 16 == 0 for x in calls[0])
    assert result.getpixel((0, 0)) == image.getpixel((0, 0))
    assert result.getpixel((128, 128)) != image.getpixel((128, 128))


def test_anchor_abstains_on_ambiguous_or_unmapped_subject(monkeypatch):
    from echotales.pipeline.render import anchor
    reference, image = object(), object()
    face = (10, 10, 30, 30)
    monkeypatch.setattr(anchor, 'detect_faces', lambda _: [face])
    monkeypatch.setattr(anchor, 'detect_persons', lambda _: [(0, 0, 50, 50)])
    assert anchor.single_subject(reference, image) == (face, face)
    monkeypatch.setattr(anchor, 'detect_persons', lambda _: [(0, 0, 50, 50), (60, 0, 90, 50)])
    with pytest.raises(ValueError, match='not consumed'):
        anchor.single_subject(reference, image)
    monkeypatch.setattr(anchor, 'detect_persons', lambda _: [(60, 0, 90, 50)])
    with pytest.raises(ValueError, match='does not map'):
        anchor.single_subject(reference, image)
