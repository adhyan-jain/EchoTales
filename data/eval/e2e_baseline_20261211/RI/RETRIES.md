# Retries

## RI ch1 render, attempt 1 (failed)
- Command: run_monitor --label render_ch1 ... render --chapters 1 --tier full --version-suffix e2e-baseline-20261211 (output version v74_e2e-baseline-20261211 announced).
- Died after 531 s in phase 1/2 (directing) with `OSError: [Errno 122] Disk quota exceeded` from `write_solid_png` (render/panels.py:334 -> _png.py:36).
- Cause: disk quota exhausted, not a code crash (coordinator confirmed /tmp quota was exhausted at the time). No pipeline change made.
- Partial output: no v74 dir was left on disk. Log kept at RI/ch1/render_ch1.log, monitor at render_ch1.monitor.jsonl.
- Monitor peaks: VRAM 6805 MiB, RAM used 14571 MiB, swap used 22980 MiB.
- Action: rerun once as attempt 2 after quota was freed.

## RI ch1 render, attempt 2
- Succeeded (rc 0, 3765.6 s). Version v74_e2e-baseline-20261211.

## RI ch3 render, attempt 1 (failed)
- Died after 457 s in the director phase with `httpx.RemoteProtocolError: Server disconnected without sending a response` (ollama daemon dropped the connection). Not a pipeline code defect, no code change made. No version dir was left on disk.
- Logs kept in RI/ch3/attempt1/. The e2e_dump/e2e_check/pages steps that followed ran against nothing and were discarded (pages rc 2).
- Action: rerun once as attempt 2 (same command).

## RI ch3 render, attempt 2
- Succeeded (rc 0, 2243.6 s). Version v1_e2e-baseline-20261211.

## V7 whole-chapter runs (ch1-3)
- No failed GPU step. ch1 waited about 3 h for the GPU (another agent's ORV/LotM jobs); waits were by `wait_idle.sh` (no echotales/run_monitor process, no ollama model, VRAM under 1500 MiB, RAM available at least 3000 MB, three checks in a row).
- A `pages` command of mine briefly held the idle check for ch2 (the check matches any `echotales ... pages` process); ch2 started once it ended.
- The storyboard-grammar `pages --storyboard` export without `--draw` fails if `<out>/chN_storyboard/` does not exist; created by hand. Its ch3 export hit my 100 s shell timeout once and was rerun in full (110 s).
