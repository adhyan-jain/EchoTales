#!/usr/bin/env bash
# Recreate the isolated BookNLP env (never the main .venv). Verified 2026-12-10 on Linux x86_64.
# Path that worked: uv-managed CPython 3.10 + CPU torch 1.13.1 + transformers 4.30.2 / tokenizers 0.13.3 (has a cp310
# wheel, so no Rust build). BookNLP's own pin (transformers>=4.11.3) is unbounded; transformers 4.11.3 needs
# tokenizers 0.10.3, which has no cp310 wheel and fails to build from source here (cargo error), so 4.30.2 is used.
# booknlp is installed --no-deps: its setup.py demands tensorflow, which the code never imports.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
VENV="$ROOT/data/scratch/booknlp_venv"
uv python install 3.10
uv venv "$VENV" --python 3.10
. "$VENV/bin/activate"
uv pip install torch==1.13.1+cpu --index-url https://download.pytorch.org/whl/cpu
uv pip install -r "$ROOT/scripts/eval/booknlp_env/requirements.txt" --no-deps --extra-index-url https://download.pytorch.org/whl/cpu
# en_core_web_sm is pinned in requirements.txt as a wheel URL. Models (~160 MB) download to ~/booknlp_models on the first run.
python -W ignore -c "import spacy; spacy.load('en_core_web_sm'); import booknlp.booknlp; print('booknlp env ok')"
