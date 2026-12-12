"""Unit tests for scripts/eval/build_results.py on tiny synthetic fixtures."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

from scripts.eval.build_results import build_all, find_latest_t1_dir


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _write_png(path: Path, size: tuple[int, int] = (120, 90), color: tuple[int, int, int] = (80, 120, 160)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format="PNG")


def _build_tiny_fixture_repo(root: Path, include_t1_images: bool = True) -> None:
    # 1. Blind adaptation analysis (2 chapters to test mean aggregation).
    for ch, f_m, p_m, v_m in ((1, 3.8, 2.5, 2.1), (2, 4.0, 2.5, 2.3)):
        _write_json(
            root / f"data/eval/adaptation_analysis/RI/ch{ch}/chapter_scores.json",
            {
                "chapter": ch,
                "systems": {
                    "frontier": {
                        "mean": f_m,
                        "scores": {"beat_coverage": 4},
                        "probe": {"right": 8, "wrong": 1, "cant_tell": 1},
                        "defects_by_severity": {"1": 2, "2": 3, "3": 1},
                    },
                    "p1": {
                        "mean": p_m,
                        "scores": {"beat_coverage": 3},
                        "probe": {"right": 9, "wrong": 0, "cant_tell": 1},
                        "defects_by_severity": {"1": 1, "2": 2, "3": 1},
                    },
                    "v7": {
                        "mean": v_m,
                        "scores": {"beat_coverage": 3},
                        "probe": {"right": 7, "wrong": 2, "cant_tell": 1},
                        "defects_by_severity": {"1": 1, "2": 3, "3": 2},
                    },
                },
            },
        )
    summary_md = root / "data/eval/adaptation_analysis/RI/SUMMARY.md"
    summary_md.write_text(
        "| rank | share | defect | stage (evidence) |\n|---|---|---|---|\n| 1 | 50% | same face | persona |\n",
        encoding="utf-8",
    )

    # 2. T1 gate results and run summary.
    _write_json(
        root / "data/eval/rnd2/t1_short_scene_state.json",
        {
            "attempt": 1,
            "baseline_flags": {"n": 40, "extra_faces": 22, "setting_fail": 2, "prop_fail": 5, "beats_covered": 25},
            "variant_flags": {"n": 40, "extra_faces": 4, "setting_fail": 1, "prop_fail": 0, "collage_fail": 1, "beats_covered": 23},
            "preference": {"variant": 3, "baseline": 8, "tie": 1},
            "passed": False,
        },
    )
    _write_json(
        root / "data/eval/rnd2/t1/t1_ri_ch1_render.summary.json",
        {"wall_s": 5000.0, "returncode": 0, "peak": {"vram_used_mib": 7800, "ram_used_mib": 12000}, "min_ram_available_mib": 2500},
    )
    (root / "data/eval/rnd2/RND2_PROGRESS.md").write_text(
        "| 2026-12-12 | T1 attempt 1 | failed | extra_faces 22/40 -> 4/40 |\n",
        encoding="utf-8",
    )

    # 3. E2E baseline summaries.
    _write_json(
        root / "data/eval/e2e_baseline_20261211/RI/run_ch1-3.summary.json",
        {"wall_s": 700.0, "returncode": 0, "peak": {"vram_used_mib": 6800}, "min_ram_available_mib": 1100},
    )
    _write_json(
        root / "data/eval/e2e_baseline_20261211/RI/ch1/render_ch1.summary.json",
        {"wall_s": 3000.0, "returncode": 0, "peak": {"vram_used_mib": 7050}, "min_ram_available_mib": 1000},
    )
    _write_json(
        root / "data/eval/e2e_baseline_20261211/RI/ch1_v7/render_ch1.summary.json",
        {"wall_s": 5000.0, "returncode": 0, "peak": {"vram_used_mib": 7850}, "min_ram_available_mib": 2100},
    )

    # 4. Text side: NARRATIVE_RND_2026-12.md + r2_hpred.json.
    narrative_md = root / "docs/results/NARRATIVE_RND_2026-12.md"
    narrative_md.parent.mkdir(parents=True, exist_ok=True)
    narrative_md.write_text(
        "\n".join([
            "# Narrative intelligence replan",
            "| # | Capability | Target | Measured | Split | Status |",
            "|---|---|---|---|---|---|",
            "| 1 | Coref | within 3 | EGIS 45.14 vs f-coref 57.84 | holdout | failed_gate |",
            "| 5 | Temporal QA | win | OpenToM 0.673 vs RAG 0.525 vs flat KG 0.463 | proxy | verified |",
            "| 6 | Observer QA | >= 85% | CharToM 0.44 vs passage 0.45 | holdout | failed_gate |",
            "| 7 | Spoiler | < 1% | BOOKCOREF 2.2% vs 31.6% | gold | verified |",
            "## Audit table",
            "| verified | 10 |",
            "| failed_gate | 2 |",
        ]),
        encoding="utf-8",
    )
    _write_json(
        root / "data/eval/rnd2/r2_hpred.json",
        {
            "detection_pronoun_links": {
                "n_items": 100,
                "n_wrong": 30,
                "auc": {"conf_shipped": 0.76, "conf_gbdt_same_candidate": 0.69},
                "ablation_k": {"3": {"hpred_auc": 0.65, "combined_auc": 0.762}},
                "boot_k3": {"hpred_minus_best_conf": {"point": -0.11}, "combined_minus_best_conf": {"point": 0.002}},
            },
            "detection_name_rows": {"auc_confidence": 0.70, "auc_hpred": 0.43},
            "correction": {
                "flagged_per_arm": 20,
                "base": {"LEA_F1": 46.4},
                "arms": {"hpred": {"pick_level": {"fixed": 1, "broken": 1}, "system": {"LEA_F1": 46.5}, "delta_vs_base": {"LEA_F1": 0.1, "false_merge_per_100_pred_links": 0.02}}},
            },
            "leakage_test": {"pass": True, "items_checked": 50},
            "wallclock_s": 2.5,
            "verdict": {"overall": "REJECT"},
        },
    )

    # 5. Frontier baseline + ChatGPT-gold + loss audit.
    _write_json(
        root / "data/eval/frontier_chatgpt/RI/state.json",
        {
            "sent": 10,
            "retries": 1,
            "ch": {
                "1": {"phase": "done", "complete": True, "end_reason": "complete", "pages": 10, "images": 12, "noimg": 0},
                "2": {"phase": "E", "complete": False, "end_reason": "stalled", "pages": 4, "images": 0, "noimg": 4},
            },
        },
    )
    _write_json(
        root / "data/gold/frontier_gpt/state.json",
        {"gold_progress": {"reverend-insanity": 35, "lord-of-the-mysteries": 18, "omniscient-readers-viewpoint": 19}, "batches_done": 5, "sent": 32, "retries": 24},
    )
    audit_md = root / "docs/results/INTERSTAGE_LOSS_AUDIT.md"
    audit_md.write_text(
        "\n".join([
            "| # | Hop | What Is Lost | Code | Example | Severity | Status |",
            "|---|---|---|---|---|---|---|",
            "| 1 | a -> b | field x | f.py:1 | ex | **HIGH** | **FIXED** |",
            "| 2 | b -> c | field y | g.py:2 | ex | **MEDIUM** | **INSTRUMENTED** |",
            "- **Verification:** 124 passed, 1 skipped.",
        ]),
        encoding="utf-8",
    )

    # 6. Tiny images for RI ch1 showcase.
    _write_png(root / "data/eval/frontier_chatgpt/RI/ch1/img_006.png", size=(300, 200))
    _write_png(root / "data/novels/RI/panels/ch1/v75_v7-fullchapter-20261211/reverend-insanity:1:h001.png", size=(160, 144))
    _write_png(root / "data/novels/RI/panels/ch1/v75_v7-fullchapter-20261211/reverend-insanity:1:h002.png", size=(160, 144))
    if include_t1_images:
        _write_png(root / "data/novels/RI/panels/ch1/v76_t1-old/w01_panel_01.png", size=(160, 144), color=(20, 20, 20))
        _write_png(root / "data/novels/RI/panels/ch1/v77_t1-new/w01_panel_01.png", size=(160, 144), color=(200, 100, 60))
        _write_png(root / "data/novels/RI/panels/ch1/v77_t1-new/w01_panel_02.png", size=(160, 144), color=(200, 100, 60))


def test_build_results_on_tiny_fixture_with_latest_t1(tmp_path: Path) -> None:
    _build_tiny_fixture_repo(tmp_path, include_t1_images=True)
    out_md = tmp_path / "docs/results/RESULTS_2026-12.md"
    out_sb = tmp_path / "data/eval/results_2026-12/scoreboard.json"
    out_sc = tmp_path / "data/eval/results_2026-12/showcase"

    res = build_all(tmp_path, out_md, out_sb, out_sc)
    # Rerunning over existing outputs must succeed cleanly.
    res = build_all(tmp_path, out_md, out_sb, out_sc)

    assert out_md.is_file()
    assert out_sb.is_file()
    assert (out_sc / "index.html").is_file()

    sb = json.loads(out_sb.read_text(encoding="utf-8"))
    assert sb["summary"]["blind_analysis"]["overall"]["frontier"]["mean"] == 3.9
    assert sb["summary"]["frontier_chatgpt"]["RI"]["complete_chapters"] == 1
    assert sb["summary"]["frontier_chatgpt"]["RI"]["stalled_chapters"] == 1
    assert sb["summary"]["frontier_gold"]["total_chapters"] == 72
    assert sb["summary"]["interstage_loss_audit"]["total_hops"] == 2

    # Scoreboard tasks include all three arms with explicit cost labels.
    vis_arms = {r["arm"]: r for r in sb["tasks"][0]["rows"]}
    assert vis_arms["local_raw"]["cost"] == "$0 (local)"
    assert "subscription" in vis_arms["frontier_chatgpt"]["cost"]

    # Latest *t1* directory (v77) beats older v76.
    assert res["showcase"]["t1_dir"] == "v77_t1-new"
    assert find_latest_t1_dir(tmp_path / "data/novels/RI/panels/ch1").name == "v77_t1-new"  # type: ignore[union-attr]

    # Showcase images stay <= 1600 px and < 30 MB, and HTML has relative paths / no CDN.
    assert res["showcase"]["total_bytes"] < 30 * 1024 * 1024
    for entry in res["showcase"]["sheets"]:
        sheet_path = out_sc / entry["rel_path"]
        assert sheet_path.is_file()
        with Image.open(sheet_path) as im:
            assert max(im.size) <= 1600

    html = (out_sc / "index.html").read_text(encoding="utf-8")
    assert "http://" not in html and "https://" not in html
    assert "sheets/ri_ch1_w01.jpg" in html

    md = out_md.read_text(encoding="utf-8")
    for required in ("## What Worked / What Failed / What's Next", "R2", "WP13", "The Reader Is the Ceiling", "22/40 -> 4/40"):
        assert required in md


def test_build_results_skips_t1_column_when_missing(tmp_path: Path) -> None:
    _build_tiny_fixture_repo(tmp_path, include_t1_images=False)
    out_md = tmp_path / "docs/results/RESULTS_2026-12.md"
    out_sb = tmp_path / "data/eval/results_2026-12/scoreboard.json"
    out_sc = tmp_path / "data/eval/results_2026-12/showcase"

    res = build_all(tmp_path, out_md, out_sb, out_sc)
    assert res["showcase"]["t1_dir"] is None
    assert res["showcase"]["t1_skipped_reason"] is not None
    assert "T1 column skipped" in out_md.read_text(encoding="utf-8")
    assert "T1 column skipped" in (out_sc / "index.html").read_text(encoding="utf-8")
