# Phantasia

**Turn an English novel chapter into a storyboard, illustrated comic, or webtoon on your own machine.**

Phantasia, formerly EchoTales, uses a local language model to plan the adaptation and a separate image model to draw the panels. The planner keeps track of who is speaking, who should be visible, what they look like at that point in the story, and what the reader knows. You can review those decisions in Studio and trace dialogue back to the source.

[Quick start](#quick-start) · [Chapter adaptation guide](docs/results/ADAPTATION_GUIDE.md) · [Results](#project-status) · [Contributing](CONTRIBUTING.md)

![An illustrated character looking out of a wooden room at a mountain village at night](data/eval/local_review/window-continuity-2026-12-18/matte_refined/shot_00.png)

*An original synthetic scene from the [window continuity experiment](docs/results/CONTINUITY_IMPLEMENTATION_2026-12-18.md). The experiment tests whether the same window and view can be preserved while the foreground changes.*

## Quick start

From a checkout, you'll need `uv`, Node.js 20+, FFmpeg, and Make. Use Python 3.12 for the local ML dependencies. The setup script checks your environment, installs the Python workspace and web app, and prompts before downloading Ollama models. You can skip the model downloads for the demo.

```bash
./scripts/setup.sh
make demo
make serve
```

`make demo` runs the sample workflow with placeholder models and needs no GPU. `make serve` starts Studio. Open [127.0.0.1:8787](http://127.0.0.1:8787). Create a project, upload an English EPUB or plain-text file, and ingest it. In **Pages → Adapt a chapter**, select a chapter and use the **Stub** backend to try the export workflow.

For real illustrations, follow the [chapter adaptation guide](docs/results/ADAPTATION_GUIDE.md) to install the selected model weights, run the source review, and check GPU admission. The tested local GPU workflow uses Linux, an NVIDIA CUDA GPU, and a user systemd session. Selected workflows have run on an RTX 4060 Laptop GPU with 8 GB VRAM. Chapter speed and memory use vary with the renderer and settings.

## How it works

1. **Read the chapter.** The narrative graph tracks characters, aliases, relationships, and changes over time. It also tracks when the reader learns each fact so early scenes can preserve later reveals.
2. **Plan the shots.** The storyboard assigns actions, speakers, visible cast, camera framing, and source-linked lettering. A reviewed set can reuse a background while the foreground changes.
3. **Draw and export.** The renderer generates images from the panel plan. The compositor adds lettering and exports paged comics or a vertical webtoon. A run manifest records the outputs and verification status.

The same story data also supports an audiobook workflow. The current research focus is visual direction: can a small local model produce stronger adaptations when the pipeline handles story state, continuity, and verification explicitly?

## Project status

Phantasia is in active research and development. The complete local chapter trial produced a **24-page comic with 64 generated illustrations**. The [trial report](docs/results/RI_DIRECTING_EXPERIMENTS_2026-12-18.md) includes the framing and wardrobe experiments and the regressions they exposed. Generated pages still need visual review for character identity, staging, and setting continuity. Independent quality review and comparison with larger models are open.

The next milestone is consistent full-chapter novel-to-comic adaptation on laptop hardware. [Manga-to-anime experiments](docs/design/EXTERNALIZED_DIRECTING_AND_MANGA_ANIME_PLAN.md) follow that milestone.

## Documentation

| If you want to… | Start here |
| --- | --- |
| Render with local models or resume a run | [Chapter adaptation guide](docs/results/ADAPTATION_GUIDE.md) |
| Understand the narrative graph | [Architecture](docs/design/architecture.md) |
| Inspect the benchmarks and limitations | [Research results](docs/results/RESULTS_2026-12.md) |
| Find development and evaluation notes | [Documentation index](docs/README.md) |
| Build, test, or contribute | [Contributing](CONTRIBUTING.md) |

## License

The code is [Apache-2.0](LICENSE). Model weights and source material have their own terms. Bring source text you have the right to use.
