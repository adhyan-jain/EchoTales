# K1 Split Run 4 Failure Table (`ministral-3:8b`, `run4_candidates`)

Source: `data/diagnostic/K1_split/*_ministral-3_8b_run4_candidates.json` (7 books x 6 parts = 42 parts).

## Summary

- **Valid parts:** `26/42` (`0/7` books assembled)
- **Failed parts:** `16/42`
  - `schema`: `12/16` (`12/42` overall)
  - `other` (in-world leak term): `3/16` (`3/42` overall)
  - `ollama 500 token-repeat`: `1/16` (`1/42` overall; 8 total HTTP 500 token-repeat call errors across 4/7 books, 6 of which recovered on retry)
  - `quote not found`: `0/16` (`0/42` overall)

## Per Part x Book Matrix

| Book | `world` | `visual_style` | `shot_grammar` | `lettering_sfx` | `voice_music` | `leak_list` | Valid |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `alice` | pass (1) | **schema** (no evidence for `format_convention`) | **schema** (plain str instead of `{value, evidence}`) | pass (1; 1 transient 500) | pass (2; 2 transient 500s) | **schema** (`contrast_evidence` str not list) | `3/6` |
| `lotm` | pass (1) | pass (2) | **schema** (no evidence for `pacing`) | pass (1) | pass (2; 1 transient 500) | **schema** (`contrast_evidence` str not list) | `4/6` |
| `orv` | pass (1) | pass (1) | **schema** (plain str instead of `{value, evidence}`) | pass (1) | pass (1) | **schema** (`contrast_evidence` str not list) | `4/6` |
| `pnp` | pass (1) | pass (1) | **schema** (no evidence for `pacing`) | pass (1) | pass (1) | **other** (5 in-world leak terms) | `4/6` |
| `ri` | pass (1) | pass (1) | pass (2) | pass (1) | pass (2; 2 transient 500s) | **schema** (`contrast_evidence` str not list) | `5/6` |
| `sherlock` | pass (1) | **schema** (nested dict in candidate IDs) | **schema** (plain str instead of `{value, evidence}`) | pass (1) | pass (1) | **other** (5 in-world leak terms) | `3/6` |
| `study` | pass (1) | pass (2) | **schema** (plain str instead of `{value, evidence}`) | pass (2) | **ollama 500 token-repeat** (no JSON after 2x 500) | **other** (9 in-world leak terms) | `3/6` |
| **Part Pass** | **`7/7`** | **`5/7`** | **`1/7`** | **`7/7`** | **`6/7`** | **`0/7`** | **`26/42`** |

## Error Class Breakdown

| Error Class | Failed Parts (num/den) | Share of Failures (num/den) | Notes |
| :--- | :--- | :--- | :--- |
| `schema` | `12/42` | `12/16` | `shot_grammar` 6/7 (4 plain str, 2 missing `pacing` evidence); `leak_list` 4/7 (`contrast_evidence` str); `visual_style` 2/7 (1 missing evidence, 1 malformed candidate dict) |
| `other` | `3/42` | `3/16` | `leak_list` 3/7 (`pnp`, `sherlock`, `study` picked terms present in source text) |
| `ollama 500 token-repeat` | `1/42` | `1/16` | `study` `voice_music` (2x HTTP 500 `prediction aborted, token repeat limit reached`); 6 additional transient 500s in `alice`, `lotm`, `ri` recovered on retry |
| `quote not found` | `0/42` | `0/16` | Eliminated by candidate-quote ID mode (`K1_CANDIDATES=1`) |
