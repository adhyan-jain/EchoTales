# Adaptation benchmark

Freeze the preregistered configuration before collecting judgments:

```sh
.venv/bin/python scripts/eval/adaptation_benchmark.py freeze /tmp/config.json > /tmp/lock.json
.venv/bin/python scripts/eval/adaptation_benchmark.py score /tmp/lock.json /tmp/ballots.json /tmp/calibration.json
```

The config JSON contains `baseline_files` (paths to frozen baseline source files), `splits` mapping split names to arrays of `{novel_id, scene_id, input_id}`, `exposed_novel_ids`, `original_holdout_input_ids`, `thresholds`, and `protocol`. The `holdout` split must contain whole novels absent from other splits and exposure; original holdout IDs cannot appear in another split. Thresholds must specify `fidelity`, `creative`, `calibration`, `minimum_scenes`, `minimum_raters`, `minimum_raters_per_scene`, and `minimum_calibration_per_rater`. The protocol must attest `blinded`, `independent_raters`, `known_answers_hidden`, and `provenance`.

Ballots are a JSON array of `{scene_id, rater_id, presentation_id, left, right, fidelity, creative}`. Left and right identify `candidate` and `baseline`; axis choices are `left`, `right`, `tie`, or `abstain`. Each rater scores each scene in both swapped orders with unique presentation IDs. Calibration is an array of `{rater_id, case_id, left, right, fidelity, creative, expected_fidelity, expected_creative}`, with distinct known-answer case IDs per judge; expected values identify `candidate`, `baseline`, or `tie`.

Promotion requires at least two judges, 20 calibration cases per judge, calibration accuracy at least 0.85 on each axis, complete holdout coverage and the preregistered sample and score thresholds. Smaller calibration settings are pilot only. An 18-scene quality holdout is permitted; B2 has a separate 30-pair pilot threshold. Hashes and attestations document evidence but do not independently establish when a lock was frozen or whether judges were actually blinded.
