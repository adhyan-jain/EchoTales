"""Build canonical identity candidate prompts, render 12 seeds/lead, and assemble 4x3 owner sheets.

Subcommands:
  prompts   Write data/diagnostic/IdentityPool_prompts.jsonl (5 leads x 12 seeds, no GPU).
  render    Render via Z-Image-Turbo Q4_K_M (832x1024, skip existing) to data/scratch/diagnostic/identity_pool/<lead>/<n>.png.
  sheet     Build numbered 4x3 sheets at data/diagnostic/IdentityPool_<lead>.png and IdentityPool_owner_form.md.
"""

from __future__ import annotations

import argparse
import gc
import json
import re
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from scripts.ceiling import auto_panel_engine as eng
from scripts.ceiling import style_lock
from scripts.ceiling.world_director import RI_WORLD_BIBLE, WORLD_CHARACTER_SPECS
from scripts.diagnostic import part_d as d
from scripts.diagnostic.common import OUT, ROOT
from scripts.diagnostic.dump_stages import RI_SPEC_KEYS

LEADS: tuple[str, ...] = (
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

NUM_SEEDS = 12
WIDTH = 832
HEIGHT = 1024
SEED_BASE = 8100

POOL_SCRATCH = ROOT / "data/scratch/diagnostic/identity_pool"
PROMPTS_JSONL = OUT / "IdentityPool_prompts.jsonl"
OVERRIDES_JSON = OUT / "IdentityPool_overrides.json"

_RI_S2_BD = ROOT / "data/gold/breakdowns/ri_ch01_s2.json"
_LOTM_S1_BD = ROOT / "data/gold/breakdowns/lotm_ch01_s1.json"

_BLOOD_WOUND_TORN_RE = re.compile(
    r"\b(?:"
    r"blood|bloody|bloodstained|bleeding|wound|wounded|wounds|"
    r"torn|tattered|ripped|shredded|bruise|bruised|"
    r"gunshot|burn\s+marks?|dying|dead|death|corpse|injured|injury|mangled"
    r")\b",
    re.I,
)

# Clauses that describe violent/injured state rather than clean everyday attire.
_CLEAN_ATTIRE_STRIP_RE = re.compile(
    r"\b(?:tattered|ripped\s+collar\s+exposing\s+bruised\s+collarbone|ripped|shredded|torn|"
    r"darkened\s+with\s+dried\s+crimson\s+bloodstains|bloodstained|bloody|bruised)\b",
    re.I,
)


def lead_slug(lead: str) -> str:
    """Return filesystem-safe flat slug for a lead identifier."""
    return lead.replace("/", "_")


def _strip_blood_wound_torn(text: str) -> str:
    """Drop comma/semicolon clauses containing blood, wound, or torn terms."""
    kept: list[str] = []
    for raw in re.split(r"[,;]+", text):
        clause = raw.strip()
        if not clause:
            continue
        if _BLOOD_WOUND_TORN_RE.search(clause):
            cleaned = _CLEAN_ATTIRE_STRIP_RE.sub("", clause)
            cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,;:-")
            if cleaned and not _BLOOD_WOUND_TORN_RE.search(cleaned):
                kept.append(cleaned)
            continue
        kept.append(clause)
    return ", ".join(kept)


def _load_gold_trait(bd_path: Path, novel_id: str, entity_id: str) -> dict[str, Any]:
    bd = json.loads(bd_path.read_text(encoding="utf-8"))
    traits = eng.extract_canon_cast_traits(None, novel_id, None, bd)
    if entity_id not in traits:
        raise KeyError(f"{entity_id!r} not found in {bd_path}")
    return traits[entity_id]


def _spec_identity_and_attire(spec_key: str) -> tuple[str, str]:
    """Extract identity DNA + clean everyday attire from WORLD_CHARACTER_SPECS (same source as REPLAN)."""
    cspec = WORLD_CHARACTER_SPECS[spec_key]
    age_prefix = f"{cspec.age}, " if cspec.age and cspec.age.split()[0].lower() not in cspec.face_shape.lower() else ""
    identity = eng._clean_prompt_fragment(
        f"{age_prefix}{cspec.face_shape}, {cspec.hair}, {cspec.facial_hair}, {cspec.build}".replace(": ", ", ")
    )
    attire = eng._clean_prompt_fragment(_strip_blood_wound_torn(cspec.attire))
    return _strip_blood_wound_torn(identity), attire


def _load_overrides(path: Path = OVERRIDES_JSON) -> dict[str, dict[str, Any]]:
    """Load per-lead prompt overrides (lead -> {clauses, source_refs})."""
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _apply_overrides(lead: str, ident: str, attire: str, source: str) -> tuple[str, str, str]:
    """Apply IdentityPool_overrides.json clauses and source_refs over engine description."""
    entry = _load_overrides().get(lead)
    if not entry:
        return ident, attire, source
    clauses = [str(c).strip() for c in (entry.get("clauses") or []) if str(c).strip()]
    if clauses:
        ident = eng._clean_prompt_fragment(", ".join(clauses))
    refs = [str(r).strip() for r in (entry.get("source_refs") or []) if str(r).strip()]
    if refs:
        source = f"{source} + overrides[{OVERRIDES_JSON.name}]: {'; '.join(refs)}"
    return ident, attire, source


def _extract_lead_parts(lead: str) -> tuple[str, str, str]:
    """Return (identity_text, everyday_attire, source_tag) with overrides applied."""
    ident, attire, source = _extract_engine_lead_parts(lead)
    return _apply_overrides(lead, ident, attire, source)


def _extract_engine_lead_parts(lead: str) -> tuple[str, str, str]:
    """Return (identity_text, everyday_attire, source_tag) from REPLAN's exact sources."""
    if lead == "fang_yuan/teen":
        spec_key = RI_SPEC_KEYS["fang_yuan__body2_15yo"]
        ident, attire = _spec_identity_and_attire(spec_key)
        return ident, attire, f"WORLD_CHARACTER_SPECS[{spec_key!r}] via RI_SPEC_KEYS"

    if lead == "fang_yuan/adult":
        spec_key = RI_SPEC_KEYS["fang_yuan__body1_adult"]
        ident, attire = _spec_identity_and_attire(spec_key)
        return ident, attire, f"WORLD_CHARACTER_SPECS[{spec_key!r}] via RI_SPEC_KEYS"

    if lead == "gu_yue_bo":
        spec_key = RI_SPEC_KEYS["gu_yue_bo"]
        ident, attire = _spec_identity_and_attire(spec_key)
        ident = re.sub(
            r"\bgrizzled white and iron-silver hair\b",
            "black hair with silver-streaked sideburns",
            ident,
            flags=re.I,
        )
        ident = re.sub(
            r"\bgrizzled white-and-grey\b",
            "black",
            ident,
            flags=re.I,
        )
        return ident, attire, f"WORLD_CHARACTER_SPECS[{spec_key!r}] via RI_SPEC_KEYS (owner-ref hair fix)"

    if lead == "bai_ning_bing":
        info = _load_gold_trait(_RI_S2_BD, "reverend-insanity", "bai_ning_bing")
        label = str(info.get("label") or "Bai Ning Bing")
        epoch = str(info.get("epoch") or "")
        age_hint = "15-year-old teenager" if "15yo" in epoch or "teen" in epoch else epoch
        raw_cues = [str(c) for c in (info.get("cues") or []) if str(c).strip()]
        cues = _strip_blood_wound_torn("; ".join(raw_cues))
        ident = eng._clean_prompt_fragment(f"{label}, {age_hint}, {cues}" if age_hint else f"{label}, {cues}")
        era_attire = re.sub(rf"\b{eng._COLOUR}\b\s*", "", RI_WORLD_BIBLE.attire_aesthetic, flags=re.I).strip(" ,")
        return ident, era_attire, f"extract_canon_cast_traits({_RI_S2_BD.name}, 'bai_ning_bing') + RI_WORLD_BIBLE.attire_aesthetic"

    if lead == "klein/zhou_mingrui":
        info = _load_gold_trait(_LOTM_S1_BD, "lord-of-the-mysteries", "zhou_mingrui")
        label = str(info.get("label") or "Zhou Mingrui / Klein Moretti")
        raw_cues = [str(c) for c in (info.get("cues") or []) if str(c).strip()]
        garment_cues = [c for c in raw_cues if eng._GARMENT_RE.search(c) and not _BLOOD_WOUND_TORN_RE.search(c)]
        ident_cues = [c for c in raw_cues if c not in garment_cues and not _BLOOD_WOUND_TORN_RE.search(c)]
        id_anchor = eng.identity_anchor("; ".join(ident_cues))
        ident_body = _strip_blood_wound_torn("; ".join(ident_cues))
        if id_anchor and id_anchor not in ident_body.lower():
            ident_body = f"{ident_body}, {id_anchor}"
        ident = eng._clean_prompt_fragment(f"{label}, {ident_body}")
        attire = eng._clean_prompt_fragment(", ".join(garment_cues) or "linen shirt")
        return ident, attire, f"extract_canon_cast_traits({_LOTM_S1_BD.name}, 'zhou_mingrui')"

    raise ValueError(f"Unknown lead: {lead!r}")


def check_clan_head_reference() -> tuple[bool, str]:
    """Verify whether REPLAN source text for gu_yue_bo matches approved ref (black hair with silver sideburns)."""
    cspec = WORLD_CHARACTER_SPECS[RI_SPEC_KEYS["gu_yue_bo"]]
    bd_info = _load_gold_trait(_RI_S2_BD, "reverend-insanity", "gu_yue_bo")
    source_blob = f"{cspec.hair} | {'; '.join(str(c) for c in bd_info.get('cues', []))}".lower()
    has_black_hair = "black hair" in source_blob or "black-haired" in source_blob
    has_silver_sideburns = "silver sideburns" in source_blob
    matches = has_black_hair and has_silver_sideburns
    if matches:
        return True, "Source text matches approved reference (black hair with silver sideburns)."
    return (
        False,
        "MISMATCH: approved ref requires black hair with silver sideburns, but "
        f"WORLD_CHARACTER_SPECS['clan_head'].hair says {cspec.hair!r} and "
        f"ri_ch01_s2.json cues say {bd_info.get('cues', [])!r}.",
    )


def build_identity_prompt(lead: str) -> str:
    """Assemble portrait prompt: STYLE_LOCK_ANCHOR, identity, neutral framing, everyday attire."""
    ident, attire, _source = _extract_lead_parts(lead)
    parts = [
        style_lock.STYLE_LOCK_ANCHOR,
        style_lock.scrub_realism_terms(ident),
        NEUTRAL_FRAMING,
        style_lock.scrub_realism_terms(attire),
    ]
    return ", ".join(p.strip(" ,") for p in parts if p and p.strip(" ,"))


def build_pool_jobs(scratch_dir: Path = POOL_SCRATCH) -> list[dict[str, Any]]:
    """Build 12 candidate jobs per lead (60 total) at 832x1024."""
    jobs: list[dict[str, Any]] = []
    neg = style_lock.style_lock_negative_prompt()
    for lead_idx, lead in enumerate(LEADS):
        prompt = build_identity_prompt(lead)
        _ident, _attire, source = _extract_lead_parts(lead)
        for cand in range(1, NUM_SEEDS + 1):
            seed = SEED_BASE + lead_idx * 100 + cand
            out_p = scratch_dir / lead / f"{cand}.png"
            jobs.append({
                "lead": lead,
                "candidate": cand,
                "seed": seed,
                "width": WIDTH,
                "height": HEIGHT,
                "prompt": prompt,
                "negative_prompt": neg,
                "source": source,
                "output_path": str(out_p),
            })
    return jobs


def pending_render_jobs(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filter jobs to those whose output PNG does not yet exist."""
    return [j for j in jobs if not Path(str(j["output_path"])).exists()]


def write_prompts_jsonl(out_path: Path = PROMPTS_JSONL) -> list[dict[str, Any]]:
    """Compile all identity pool prompts and write JSONL."""
    jobs = build_pool_jobs()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(j, ensure_ascii=False) for j in jobs]
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return jobs


def cmd_prompts(_args: argparse.Namespace) -> None:
    jobs = write_prompts_jsonl()
    ok, msg = check_clan_head_reference()
    print(f"[identity_pool] wrote {len(jobs)} prompts -> {PROMPTS_JSONL}", flush=True)
    print(f"[identity_pool] clan_head_ref_ok={ok}: {msg}", flush=True)


def cmd_render(_args: argparse.Namespace) -> None:
    import torch
    from diffusers import ZImagePipeline

    from scripts.ceiling import zimage_runner as zr

    zr.TRANSFORMER_FILE = "gguf/z-image-turbo-Q4_K_M.gguf"
    all_jobs = write_prompts_jsonl()
    eng._unload_ollama()

    todo = pending_render_jobs(all_jobs)
    if not todo:
        print("[identity_pool] render: nothing to do", flush=True)
        return

    embeds = zr.encode_prompts([str(j["prompt"]) for j in todo])
    transformer, vae, scheduler = zr._load_transformer_and_vae(zr.model_dir())
    pipe = ZImagePipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None, transformer=transformer)

    for i, (job, emb) in enumerate(zip(todo, embeds, strict=True), 1):
        t0 = time.time()
        img = pipe(
            prompt_embeds=[emb.to("cuda")],
            height=max(256, int(job["height"]) // 16 * 16),
            width=max(256, int(job["width"]) // 16 * 16),
            num_inference_steps=zr.STEPS,
            guidance_scale=zr.GUIDANCE,
            generator=torch.Generator("cuda").manual_seed(int(job["seed"])),
        ).images[0]
        out_p = Path(str(job["output_path"]))
        out_p.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_p)
        print(
            f"[identity_pool] {i}/{len(todo)} {job['lead']}/{job['candidate']}.png ({time.time() - t0:.1f}s)",
            flush=True,
        )

    del pipe, transformer, vae
    gc.collect()
    torch.cuda.empty_cache()


def build_sheets_and_form(
    scratch_dir: Path = POOL_SCRATCH,
    out_dir: Path = OUT,
) -> tuple[list[Path], Path]:
    """Assemble one numbered 4x3 contact sheet per lead plus IdentityPool_owner_form.md."""
    cols, rows = 4, 3
    cell = (312, 384)
    pad = 12
    f_num = d.font(36)
    f_hdr = d.font(24)

    out_dir.mkdir(parents=True, exist_ok=True)
    sheets: list[Path] = []

    for lead in LEADS:
        w = pad + cols * (cell[0] + pad)
        hdr_h = 40
        h = hdr_h + pad + rows * (cell[1] + pad)
        canvas = Image.new("RGB", (w, h), (18, 20, 24))
        dr = ImageDraw.Draw(canvas)
        dr.text((pad, 8), f"Identity Pool: {lead}", fill=(240, 242, 246), font=f_hdr)

        for idx in range(1, NUM_SEEDS + 1):
            tile_p = scratch_dir / lead / f"{idx}.png"
            if not tile_p.exists():
                raise SystemExit(f"missing rendered candidate: {tile_p}")
            r, c = divmod(idx - 1, cols)
            x = pad + c * (cell[0] + pad)
            y = hdr_h + pad + r * (cell[1] + pad)
            with Image.open(tile_p) as im:
                tile = ImageOps.fit(im.convert("RGB"), cell, Image.Resampling.LANCZOS)
            canvas.paste(tile, (x, y))
            # Large visible number badge (1-12) in top-left of each tile.
            dr.rectangle([x + 4, y + 4, x + 64, y + 50], fill=(16, 18, 22))
            dr.text((x + 12, y + 6), str(idx), fill=(255, 220, 90), font=f_num)

        sheet_p = out_dir / f"IdentityPool_{lead_slug(lead)}.png"
        canvas.save(sheet_p)
        sheets.append(sheet_p)

    form_lines = [
        "# Identity Pool Owner Selection Form",
        "",
        "pick the face that matches the novel best; or write none",
        "",
        "| lead | pick number | note |",
        "|---|---|---|",
    ]
    for lead in LEADS:
        form_lines.append(f"| {lead} |  |  |")
    form_p = out_dir / "IdentityPool_owner_form.md"
    form_p.write_text("\n".join(form_lines) + "\n", encoding="utf-8")
    return sheets, form_p


def cmd_sheet(_args: argparse.Namespace) -> None:
    sheets, form_p = build_sheets_and_form()
    print(f"[identity_pool] wrote {len(sheets)} sheets + {form_p}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Canonical identity candidate pool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prompts", help="Write IdentityPool_prompts.jsonl (CPU only)")
    sub.add_parser("render", help="Render 12 seeds per lead via Z-Image-Turbo Q4_K_M")
    sub.add_parser("sheet", help="Build 4x3 numbered sheets and owner form")
    args = ap.parse_args()
    {"prompts": cmd_prompts, "render": cmd_render, "sheet": cmd_sheet}[args.cmd](args)


if __name__ == "__main__":
    main()
