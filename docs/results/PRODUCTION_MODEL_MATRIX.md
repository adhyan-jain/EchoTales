# Production model matrix

Reviewed 2026-12-17. Configuration identity is not admission or quality approval. No final `config.models.lock.json` has been frozen.

| Job | Current implementation / identity source | Status and limitation |
|---|---|---|
| Narrative director | Local Ollama; engine inventory in `engines/registry.py`; source model metadata in storyboard receipts | Live chapter run and final director/fallback selection remain unverified in completion handoff. Tags alone are not immutable content identities. |
| Z-Image rendering | `render/engine.py::renderer_spec`; `workers_zimage.py`; exact required file hashes in `runtime/admission.py::Z_HASHES` | Local quantized transformer and Qwen3-4B encoder; isolated admission evidence exists, not six-chapter quality acceptance. |
| Klein rendering | `render/engine.py::renderer_spec`; pinned repository revisions, required-file manifest and encoder hashes in `runtime/admission.py` | FLUX.2-klein-4B Q4_K_M, four steps, declared 512-token limit; scoped references need actor/asset verification. |
| Semantic observer | Optional local factual observer | Existing multi-person sentinel failed; semantic claims cannot be promoted to hard facts. |
| Similarity feedback | Optional CLIP descriptors | Advisory similarity/duplicate evidence, not identity or artistic acceptance. |
| Audio | `voice/engine.py`, `engines/registry.py` | Separate downstream integration; comic release evidence does not establish audiobook quality. |
| Test execution | `stub` | No model or GPU evidence. |

The registry records licence, policy approval, parameter class, versions and measurements where checked; unknown fields deliberately remain unknown. Consult `THIRD_PARTY_LICENSES.md` and `NOTICE` at repository root before distribution. Experimental registry entries are not automatically supported production configurations.

## Required final lock

Capture code revision, configuration digest, actual Ollama content digest, all active model and auxiliary file hashes/revisions, tokenizer and quantization identity, inference settings, worker/runtime versions, licence records and admission receipts. Validate local files before freezing. Existing renderer pins are useful inputs but do not constitute a complete installed-model lock. Do not manufacture a lock from declared names or unverified cache state.

Runtime limits: local production only, approved size policy, sequential heavy GPU residency, no active GPU-weight offload, no inference-tree swap, sampled device-wide ceiling 7,680 MiB. Reproduce measured admission under the final configuration; sampling cannot prove absence of brief peaks.
