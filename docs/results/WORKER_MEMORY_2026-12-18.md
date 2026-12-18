# EchoTales laptop memory audit · 18 December 2026

[Launch inventory](WORKER_INVENTORY_2026-12-18.md) · [Focused patch](WORKER_MEMORY_2026-12-18.diff)

## Decision

Keep the GPU single-owner. Set ECHOTALES_WORKERS to 1 for serial CPU and I/O work, 2 for the default or 3 for the maximum. Restart existing Python jobs to pick up the early Torch compiler setting. New GPU owners acquire a Linux work slot and the existing GPU lease. They still require the existing zero-swap admission.

The original chapter used one Python rendering child per batch of three storyboard slots. A recursive replay exposed a helper with 16 additional processes at roughly 300 MiB RSS each. A single persistent renderer removed repeated initialization, but the extra process tree only disappeared after limiting TorchInductor to synchronous compilation. The monitoring helper and Python resource tracker still exist. External encoders and model servers can have their own helpers.

## Five-shot replay

The first five saved requests were rendered in batches of three and two under the same 5 GiB memory.high, 6 GiB memory.max and zero-swap limits. These cgroup memory limits were experiment settings. The baseline reproduces the isolated lifecycle with the instrumented runner. It is not a checkout of the older code. The full chapter was generated before these changes.

| Lifecycle | Peak aggregate RSS in MiB | Max sampled process count including parent and helpers | Lowest available MiB | Peak PSI some avg10 | Time | Identical PNGs |
|---|---:|---:|---:|---:|---:|---:|
| Separate worker per batch | 10,043 | 21 | 3,226 | 7.51% | 57.82 s | 5/5 |
| Shared renderer, compiler pool active | 10,125 | 21 | 3,311 | 6.45% | 42.18 s | 5/5 |
| Shared renderer, synchronous compiler | 4,775 | 4 | 2,614 | 6.01% | 43.62 s | 5/5 |

Process tree RSS can double count shared mappings. The 52.5% drop does not represent an equal amount of physical RAM reclaimed. The host had less available RAM at the minimum of the last trial. PSI is machine-wide, the trials ran at different times and the test load varied. These measurements cannot establish a desktop latency guarantee.

The following are the last /proc/pressure/memory samples from each comparison arm. Totals are cumulative host counters in microseconds.

```text
isolated
some avg10=2.84 avg60=1.86 avg300=0.81 total=860923559
full avg10=2.84 avg60=1.86 avg300=0.80 total=823149742

bounded
some avg10=0.66 avg60=0.91 avg300=0.27 total=891478932
full avg10=0.66 avg60=0.91 avg300=0.27 total=853082006
```

The initial full-chapter vision stage reached 1,051 MiB available and 33.98% some avg10. During cold loading of the longer edited run, some avg10 briefly reached 17.85% even with over 5 GiB available. This motivated the additional pressure gate after the replay. Existing in-flight work continues. The latest guard checks before new work and sleeps for two seconds while MemAvailable is below 2 GiB or memory PSI some avg10 is at least 10%. The final pressure rule and cross-process slots were tested separately. They were not active in the measured replay.

## Scope and verification

- The Klein preview stage pre-encodes expected prompts one at a time to temporary files. One spawned GPU worker retains the denoiser across compatible batches. Every dispatch still uses its actual prompt, history-dependent seed and reference images. A changed prompt may require another encoder stage. Temporary files are removed at normal stage teardown.
- No CPU model offload or simultaneous residency of the encoder and denoiser. The worker releases the lease before CLIP, Ollama or a different job. Model residency across independent chapters, Z-Image stages and vision audits is still bounded by these transitions. A blanket process-wide cache of all models would exceed the hardware budget.
- The comic exporter spools PNGs one page at a time. The streamed 25-page PDF and original returned the same SHA-256 over all pages rasterized with pdftoppm -scale-to 720, 4d23613154c0ecb6aa11aa20d5b17cb344d3b14d1b41b0995c9c5f77a282c114.
- Raw profiles are in data/scratch/full_chapter_acceptance_2026-12-18/private_readthrough/memory/{isolated,shared,bounded}/profile.json. Run scripts/eval/ri_memory_probe.py with --compare under the project Python and zero-swap GPU scope to compare lifecycles with today's compiler limit. It keeps new runs separate.

The final targeted run passed 207 tests, including the 59 local HTTP fixtures that require permission to bind sockets. A separate rerun of the ten budget and streaming tests passed after lint cleanup. These counts overlap.
