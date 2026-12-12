"""Prepare a local bnb NF4 encoder outside the gated probe.

This one-time conversion may touch swap; it is not part of the gated run.
"""
import gc
import hashlib
import json
import os
import tempfile
from pathlib import Path


def main():
    import torch
    from accelerate import init_empty_weights
    from bitsandbytes.nn import Linear4bit, Params4bit
    from safetensors import safe_open
    from safetensors.torch import save_file
    from transformers import AutoConfig, BitsAndBytesConfig, Qwen3ForCausalLM
    from transformers.integrations import replace_with_bnb_linear
    from transformers.quantizers.quantizer_bnb_4bit import Bnb4BitHfQuantizer

    root = Path(os.environ.get('ECHOTALES_KLEIN_DIR', '~/.cache/echotales/flux2-klein-4b')).expanduser()
    source, target = root / 'base/text_encoder', root / 'encoder_bnb4'
    if target.exists():
        raise FileExistsError(f'Remove or relocate the existing output first: {target}')
    if not torch.cuda.is_available():
        raise RuntimeError('CUDA is required for encoder preparation')
    config = AutoConfig.from_pretrained(str(source), local_files_only=True)
    quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
                               bnb_4bit_compute_dtype=torch.bfloat16)
    # Build only a meta model to identify exactly the linear layers Transformers converts.
    with init_empty_weights():
        model = Qwen3ForCausalLM(config)
    quantizer = Bnb4BitHfQuantizer(quant)
    skip = quantizer.get_modules_to_not_convert(model, quant.llm_int8_skip_modules,
                                                 model._keep_in_fp32_modules)
    replace_with_bnb_linear(model, modules_to_not_convert=skip, quantization_config=quant)
    linear_names = {name + '.weight' for name, module in model.named_modules() if isinstance(module, Linear4bit)}
    del model
    index_path = source / 'model.safetensors.index.json'
    if index_path.is_file():
        source_map = json.loads(index_path.read_text())['weight_map']
        shards = sorted(set(source_map.values()))
    elif (source / 'model.safetensors').is_file():
        shards = ['model.safetensors']
    else:
        raise FileNotFoundError(f'No safetensors checkpoint found in {source}')
    config.quantization_config = quant
    with tempfile.TemporaryDirectory(prefix='.encoder_bnb4-', dir=root) as tmp:
        output = Path(tmp)
        config.save_pretrained(output)
        weight_map = {}
        for shard in shards:
            state = {}
            with safe_open(source / shard, framework='pt', device='cpu') as handle:
                for name in list(handle.keys()):
                    value = handle.get_tensor(name)
                    if name in linear_names:
                        # Quantize one tensor at a time; discard its bf16 copy before the next.
                        packed = Params4bit(value, requires_grad=False, quant_type='nf4',
                                            compress_statistics=quant.bnb_4bit_use_double_quant).to('cuda')
                        state[name] = packed.data.cpu().contiguous()
                        for key, item in packed.quant_state.as_dict(packed=True).items():
                            state[name + '.' + key] = item.cpu().contiguous()
                        del packed
                    else:
                        state[name] = value.contiguous()
                    del value
            save_file(state, str(output / shard), metadata={'format': 'pt'})
            weight_map.update(dict.fromkeys(state, shard))
            del state
            gc.collect()
            torch.cuda.empty_cache()
        if index_path.is_file():
            (output / 'model.safetensors.index.json').write_text(json.dumps({'metadata': {}, 'weight_map': weight_map}, indent=2) + '\n')
        files = {}
        for path in sorted(output.iterdir()):
            if path.is_file():
                digest = hashlib.sha256()
                with path.open('rb') as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                        digest.update(chunk)
                files[path.name] = digest.hexdigest()
        (output / 'manifest.json').write_text(json.dumps({'quantization_config': quant.to_dict(), 'sha256': files}, indent=2) + '\n')
        output.rename(target)
    print(f'Prepared encoder: {target}')


if __name__ == '__main__':
    main()
