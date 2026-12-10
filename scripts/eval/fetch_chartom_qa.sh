#!/usr/bin/env bash
# Fetch CharToM-QA (Apache-2.0, 4.4 MB) into data/external/chartom_qa/.
set -euo pipefail
d="$(dirname "$0")/../../data/external/chartom_qa"; mkdir -p "$d"
curl -sL -o "$d/data.parquet" https://huggingface.co/datasets/ZeroXeno/CharToM-QA/resolve/main/data.parquet
