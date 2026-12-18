"""EchoTales pipeline: ingestion, resolution, evaluation.

Depends on `echotales.core`; the reverse dependency is forbidden and checked
by `tools/check_deps.py`.
"""

import os

# Set before Torch imports Inductor. Values above one start a compiler
# supervisor and a second process pool in every model worker.
os.environ["TORCHINDUCTOR_COMPILE_THREADS"] = "1"
