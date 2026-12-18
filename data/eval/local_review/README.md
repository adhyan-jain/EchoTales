# Local reviewer materials

These synthetic review materials and retained experiment outputs contain no novel text. Generated databases and sealed answer keys remain local and are excluded from version control.

- `echotales-review-calibration-2026-12-14/reviewer/index.html`: 20 synthetic geometric cases for objective instruction-following calibration. Keep the sibling `sealed/` directory private. A passing score does not calibrate artistic preference or qualify a release reviewer.
- `zimage-spatial-control-smoke-v2-2026-12-14/`: one same-prompt, same-seed synthetic Z-Image pair. `control_off.png` uses prompt conditioning only; `control_on.png` uses the cached Z-Image Union Lite ControlNet. Target staging: “Ada stands on the left and Bo stands on the right”; both full-body actors should remain visible. This is one exploratory render pair, not a blind quality comparison or a renderer promotion result.

The ControlNet output visibly crops the full-body staging closer than the control-off output. Production adaptation therefore leaves ControlNet disabled by default pending a larger blinded comparison. The paired run used a zero-swap GPU scope and sampled 7,327 MiB device memory peak; sampling does not prove the device never transiently exceeded that value.
