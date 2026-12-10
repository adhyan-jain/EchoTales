#!/usr/bin/env bash
# Reproducible, isolated fastcoref for evaluation runs.
# fastcoref 2.1.6 predates transformers 5, so it is installed OUTSIDE the project venv (the venv keeps
# transformers 5.15 for GLiNER) and the one compatibility patch lives in fastcoref_compat.py, imported only by
# scripts under scripts/eval/ -- never by packages/ (guarded by packages/pipeline/tests/test_eval_env_isolation.py).
set -euo pipefail
cd "$(dirname "$0")/../../.."
TARGET=data/scratch/fc_site
uv pip install --no-deps --target "$TARGET" -r scripts/eval/fastcoref_env/requirements.txt 2>&1 | grep -v '^#' || true
# The model must already be in the HF cache (offline runs); fetch once with network if absent.
HF_HUB_OFFLINE=1 PYTHONPATH="$TARGET" python - <<'PY' || { echo "model biu-nlp/f-coref not cached: run once with HF_HUB_OFFLINE unset"; exit 1; }
import sys; sys.path.insert(0, "scripts/eval")
import fastcoref_compat; fastcoref_compat.apply()
from fastcoref import FCoref
FCoref(model_name_or_path="biu-nlp/f-coref", device="cpu")
print("fastcoref ok")
PY
echo "run evaluations with: HF_HUB_OFFLINE=1 PYTHONPATH=$TARGET python scripts/eval/egis_spans.py ..."
