"""Evaluation-only compatibility patch for fastcoref 2.1.6 under transformers 5.

`FCorefModel` lacks `all_tied_weights_keys`, which transformers 5 reads while loading weights. The patch
is a no-op elsewhere. It lives here, outside `packages/`, so production code never carries a workaround for
a package it does not depend on.
"""

from __future__ import annotations


def apply() -> None:
    import fastcoref.modeling as fm

    if not hasattr(fm.FCorefModel, "all_tied_weights_keys"):
        fm.FCorefModel.all_tied_weights_keys = {}
