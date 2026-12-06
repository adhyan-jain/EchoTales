"""Tests for scripts/diagnostic/identity_pool.py (CPU-only, stub LLM, no model loading)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from PIL import Image

from scripts.ceiling import style_lock
from scripts.diagnostic import identity_pool as ip

FORBIDDEN_BLOOD_WOUND_TORN_RE = re.compile(
    r"\b(?:"
    r"blood|bloody|bloodstained|bleeding|wound|wounded|wounds|"
    r"torn|tattered|ripped|shredded|bruise|bruised|"
    r"gunshot|dying|dead|death|corpse|injured|injury|mangled"
    r")\b",
    re.I,
)

EXPECTED_LEADS = (
    "fang_yuan/teen",
    "fang_yuan/adult",
    "gu_yue_bo",
    "bai_ning_bing",
    "klein/zhou_mingrui",
)

NEUTRAL_FRAMING = (
    "head-and-shoulders portrait, facing viewer, neutral expression, "
    "plain light grey background, even soft light"
)


def test_leads_exact_set() -> None:
    assert tuple(ip.LEADS) == EXPECTED_LEADS


def test_prompt_structure_and_forbidden_terms() -> None:
    for lead in EXPECTED_LEADS:
        prompt = ip.build_identity_prompt(lead)
        assert prompt.startswith(style_lock.STYLE_LOCK_ANCHOR), f"{lead}: missing STYLE_LOCK_ANCHOR prefix"
        assert NEUTRAL_FRAMING in prompt, f"{lead}: missing neutral portrait framing"
        assert not FORBIDDEN_BLOOD_WOUND_TORN_RE.search(prompt), (
            f"{lead}: forbidden blood/wound/torn term in prompt: {prompt}"
        )


def test_identity_descriptions_reuse_replan_sources_and_keep_epoch_age() -> None:
    fy_teen = ip.build_identity_prompt("fang_yuan/teen")
    assert "younger 15-year-old teenage version of Fang Yuan" in fy_teen
    assert "15-year-old" in fy_teen
    assert "tunic" in fy_teen.lower()

    fy_adult = ip.build_identity_prompt("fang_yuan/adult")
    assert "strong chiseled masculine jawline" in fy_adult
    assert "28-year-old adult" in fy_adult
    assert "robes" in fy_adult.lower()

    clan_head = ip.build_identity_prompt("gu_yue_bo")
    assert "heavy broad square authoritative jaw" in clan_head
    assert "middle-aged" in clan_head.lower()
    assert "robes" in clan_head.lower()

    bnb = ip.build_identity_prompt("bai_ning_bing")
    assert "Bai Ning Bing" in bnb
    assert "15-year-old" in bnb or "teen" in bnb.lower()
    assert "robes" in bnb.lower()

    klein = ip.build_identity_prompt("klein/zhou_mingrui")
    assert "Zhou Mingrui" in klein or "Klein Moretti" in klein
    assert "black hair" in klein.lower()
    assert "brown eyes" in klein.lower()
    assert "linen shirt" in klein.lower()


def test_clan_head_reference_check_reports_mismatch() -> None:
    matches, report = ip.check_clan_head_reference()
    assert matches is False
    assert "black hair" in report.lower()
    assert "silver sideburns" in report.lower()


def test_pool_jobs_12_seeds_and_dimensions() -> None:
    jobs = ip.build_pool_jobs()
    assert len(jobs) == 5 * 12
    by_lead: dict[str, list[dict[str, object]]] = {}
    seeds: set[int] = set()
    for job in jobs:
        assert job["width"] == 832
        assert job["height"] == 1024
        assert 1 <= int(job["candidate"]) <= 12
        seeds.add(int(job["seed"]))
        lead = str(job["lead"])
        by_lead.setdefault(lead, []).append(job)
        out_p = Path(str(job["output_path"]))
        assert out_p.name == f"{job['candidate']}.png"
        assert str(out_p).endswith(f"data/scratch/diagnostic/identity_pool/{lead}/{job['candidate']}.png")
    assert len(seeds) == 60
    assert set(by_lead) == set(EXPECTED_LEADS)
    for lead, items in by_lead.items():
        assert len(items) == 12, f"{lead}: expected 12 candidates"


def test_pending_render_jobs_skips_existing(tmp_path: Path) -> None:
    jobs = ip.build_pool_jobs(scratch_dir=tmp_path)
    first = Path(str(jobs[0]["output_path"]))
    first.parent.mkdir(parents=True, exist_ok=True)
    first.write_bytes(b"png")
    todo = ip.pending_render_jobs(jobs)
    assert len(todo) == len(jobs) - 1
    assert all(Path(str(j["output_path"])) != first for j in todo)


def test_write_prompts_jsonl(tmp_path: Path) -> None:
    out_jsonl = tmp_path / "IdentityPool_prompts.jsonl"
    ip.write_prompts_jsonl(out_jsonl)
    lines = out_jsonl.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 60
    recs = [json.loads(ln) for ln in lines]
    assert all(r["width"] == 832 and r["height"] == 1024 for r in recs)
    assert all(r["prompt"].startswith(style_lock.STYLE_LOCK_ANCHOR) for r in recs)


def test_build_sheets_and_owner_form(tmp_path: Path) -> None:
    scratch_dir = tmp_path / "scratch"
    out_dir = tmp_path / "diag"
    jobs = ip.build_pool_jobs(scratch_dir=scratch_dir)
    for j in jobs:
        p = Path(str(j["output_path"]))
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (64, 80), (180, 180, 180)).save(p)

    sheets, form_path = ip.build_sheets_and_form(scratch_dir=scratch_dir, out_dir=out_dir)
    assert len(sheets) == 5
    for lead in EXPECTED_LEADS:
        expected_sheet = out_dir / f"IdentityPool_{ip.lead_slug(lead)}.png"
        assert expected_sheet in sheets
        assert expected_sheet.exists()
        with Image.open(expected_sheet) as im:
            w, h = im.size
            assert w > 0 and h > 0

    assert form_path == out_dir / "IdentityPool_owner_form.md"
    form_text = form_path.read_text(encoding="utf-8")
    assert "pick the face that matches the novel best; or write none" in form_text
    assert "| lead | pick number | note |" in form_text
    for lead in EXPECTED_LEADS:
        assert f"| {lead} |" in form_text


def test_gu_yue_bo_matches_owner_reference_no_white_hair() -> None:
    prompt = ip.build_identity_prompt("gu_yue_bo")
    low = prompt.lower()
    assert "black hair with silver-streaked sideburns" in low
    assert "carved jade-and-silver guan hair crown" in low
    for forbidden in ("white hair", "grizzled white", "white-and-grey"):
        assert forbidden not in low, f"forbidden term {forbidden!r} found in gu_yue_bo prompt: {prompt}"


def test_bai_ning_bing_has_canon_physical_description_from_overrides() -> None:
    overrides_path = ip.OVERRIDES_JSON
    assert overrides_path.exists(), f"missing overrides file: {overrides_path}"
    data = json.loads(overrides_path.read_text(encoding="utf-8"))
    assert "bai_ning_bing" in data
    entry = data["bai_ning_bing"]
    assert entry["clauses"]
    assert entry["source_refs"]

    prompt = ip.build_identity_prompt("bai_ning_bing")
    low = prompt.lower()
    for required in (
        "15-year-old boy",
        "striking cold handsome face",
        "white hair",
        "calm black eyes",
        "white robes",
    ):
        assert required in low, f"missing {required!r} in bai_ning_bing prompt: {prompt}"


def test_klein_single_body_no_slash_alternatives() -> None:
    overrides_path = ip.OVERRIDES_JSON
    assert overrides_path.exists(), f"missing overrides file: {overrides_path}"
    data = json.loads(overrides_path.read_text(encoding="utf-8"))
    assert "klein/zhou_mingrui" in data
    entry = data["klein/zhou_mingrui"]
    assert entry["clauses"]
    assert entry["source_refs"]

    prompt = ip.build_identity_prompt("klein/zhou_mingrui")
    low = prompt.lower()
    assert "Klein Moretti" in prompt
    assert "black hair" in low
    assert "brown eyes" in low
    assert "thin scholarly young man" in low
    assert "/" not in prompt, f"unexpected '/' alternative in klein prompt: {prompt}"
