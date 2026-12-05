#!/usr/bin/env bash
# Resume script for the G2 engine envs. Idempotent. Never touches the repo .venv. CPU/network/disk only (no GPU use).
# Weights land in data/scratch/diagnostic/tts_env/weights/<engine>; venvs in tts_env/<engine>. Slow link: ~1 MB/s measured.
set -euo pipefail
E="$(cd "$(dirname "$0")/../../.." && pwd)/data/scratch/diagnostic/tts_env"; mkdir -p "$E/weights" "$E/src"; cd "$E"
HF="$(cd "$E/../../../.." && pwd)/.venv/bin/python"
dl() { "$HF" -I -c 'import sys;from huggingface_hub import snapshot_download as s;print("OK",s(sys.argv[1],local_dir=sys.argv[2],ignore_patterns=sys.argv[3:] or None))' "$@"; }
venv() { [ -x "$E/$1/bin/python" ] || uv venv -q --python "$2" "$E/$1"; }
pipin() { VIRTUAL_ENV="$E/$1" uv pip install -q "${@:2}"; }
venv chatterbox_turbo 3.12; pipin chatterbox_turbo chatterbox-tts==0.1.7 huggingface_hub
dl ResembleAI/chatterbox-turbo weights/chatterbox_turbo
venv indextts2 3.11; pipin indextts2 -e src/index-tts
dl IndexTeam/IndexTTS-2.5 weights/indextts2
venv cosyvoice3 3.10; grep -v -i "tensorrt\|deepspeed\|^torch\|^--extra" src/CosyVoice/requirements.txt > cosy_req.txt
pipin cosyvoice3 torch==2.3.1 torchaudio==2.3.1 -r cosy_req.txt
dl FunAudioLLM/Fun-CosyVoice3-0.5B-2512 weights/cosyvoice3 llm.rl.pt '*batch*' '*fp32.onnx'
venv orpheus 3.12; pipin orpheus snac soundfile numpy llama-cpp-python huggingface_hub
dl isaiahbjork/orpheus-3b-0.1-ft-Q4_K_M-GGUF weights/orpheus
dl hubertsiuzdak/snac_24khz weights/snac_24khz
