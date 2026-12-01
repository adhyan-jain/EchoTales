"""Character Reference Portrait Generation, Vision Facial-DNA Extraction, and Twin Linking.

Generates canonical manhwa character reference portraits BEFORE panel rendering, registers them
in `ref_image_candidate` (feeding both Webview UI timelines and pipeline consistency), extracts
an invariant facial DNA signature (`derived_artifact`), and links identical twins (`same_face_as`)
such as Fang Yuan and Fang Zheng while keeping their demeanor and attire distinct.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

from echotales.core.enums import OBSERVER_SYSTEM, AssertedBy, Prominence, TargetKind, TruthStatus
from echotales.core.interval import POS_INF, Certainty, FuzzyInterval
from echotales.core.models import DiscoursePosition, RefImageCandidate, Relation
from echotales.core.store import Store

log = logging.getLogger(__name__)

TIER_FACE_DNA = "FACE_DNA"
_TWIN_PROSE_RE = re.compile(
    r"\b(twin\s+(?:younger\s+|older\s+|elder\s+)?brother|twin\s+brothers|identical\s+twins|twin\s+sister|younger\s+twin)\b",
    re.I,
)


def link_twin_identities(store: Store, novel_id: str) -> int:
    """Detect twin pairs across chapters/attributes and persist `twin_of` edges in `relation`."""
    people = [e for e in store.all_selves(novel_id) if e.kind is TargetKind.SELF]
    if len(people) < 2:
        return 0
    existing = {
        (r["src_self"], r["dst_self"])
        for r in store.conn.execute(
            "SELECT src_self, dst_self FROM relation WHERE novel_id=? AND type='twin_of'",
            (novel_id,),
        ).fetchall()
    }
    by_id = {str(e.id): e for e in people}
    text_samples = [
        b.text
        for ch in store.iter_chapters(novel_id)
        for b in ch.blocks
        if _TWIN_PROSE_RE.search(b.text or "")
    ]
    if not text_samples:
        return 0

    # Match surname twins (e.g., Fang Yuan & Fang Zheng appearing in twin prose windows)
    by_mentions = sorted(
        people,
        key=lambda e: (-store.mention_count_for(novel_id, str(e.id)), str(e.id)),
    )
    added = 0
    twin_blocks_low = [t.lower() for t in text_samples]
    for ent in by_mentions:
        name = ent.canonical_label.strip()
        name_l = name.lower()
        name_re = re.compile(rf"\b{re.escape(name_l)}\b") if name else None
        if not name_re or not any(name_re.search(blk) for blk in twin_blocks_low):
            continue
        toks = name.split()
        if len(toks) < 2:
            continue
        surname = toks[0].lower()
        # Look for another person with the same surname co-occurring in the SAME twin-mention block
        for other in by_mentions:
            if other.id == ent.id:
                continue
            oname = other.canonical_label.strip()
            oname_l = oname.lower()
            if not oname_l.startswith(surname + " "):
                continue
            oname_re = re.compile(rf"\b{re.escape(oname_l)}\b")
            if not any((name_re.search(blk) and oname_re.search(blk)) for blk in twin_blocks_low):
                continue
            # Higher mention-count (tie-break: earliest attested, lower id) becomes canonical face anchor (`dst_self`)
            m1 = (store.mention_count_for(novel_id, str(ent.id)), -ent.first_attested_pos.chapter, -ent.first_attested_pos.offset)
            m2 = (store.mention_count_for(novel_id, str(other.id)), -other.first_attested_pos.chapter, -other.first_attested_pos.offset)
            src_id, dst_id = (str(other.id), str(ent.id)) if m1 >= m2 else (str(ent.id), str(other.id))
            if (src_id, dst_id) in existing or (dst_id, src_id) in existing:
                continue
            store.add_relation(
                novel_id,
                Relation(
                    src_self=src_id,
                    dst_self=dst_id,
                    type="twin_of",
                    interval=FuzzyInterval(from_lb=1.0, from_ub=1.0, to_lb=POS_INF, to_ub=POS_INF, certainty=Certainty.CERTAIN),
                    learned_at_pos=DiscoursePosition(chapter=1, offset=0),
                    observer_id=OBSERVER_SYSTEM,
                    asserted_by=AssertedBy.NARRATOR,
                    truth_status=TruthStatus.TRUE,
                    evidence=f"Identical twins sharing family name {toks[0]}",
                    confidence=0.9,
                ),
            )
            existing.add((src_id, dst_id))
            added += 1
            break
    if added:
        store.conn.commit()
    return added


def get_twin_partner(store: Store, novel_id: str, self_id: str) -> str | None:
    """Return the canonical name of the twin facial anchor for `self_id`, if any."""
    row = store.conn.execute(
        """
        SELECT s.canonical_label
        FROM relation r
        JOIN self_entity s ON s.id = r.dst_self
        WHERE r.novel_id=? AND r.src_self=? AND r.type='twin_of'
        LIMIT 1
        """,
        (novel_id, self_id),
    ).fetchone()
    return str(row["canonical_label"]) if row else None


def get_face_dna(store: Store, novel_id: str, key: str) -> dict[str, str] | None:
    """Read stored invariant facial DNA dictionary for `key` (persona_id or `<self_id>@<epoch>`)."""
    aid = f"face_dna:{novel_id}:{key}"
    row = store.conn.execute("SELECT payload_json FROM derived_artifact WHERE id=?", (aid,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row["payload_json"])
    except Exception:
        return None


def save_face_dna(store: Store, novel_id: str, key: str, dna: dict[str, str]) -> None:
    aid = f"face_dna:{novel_id}:{key}"
    store.record_artifact(aid, TIER_FACE_DNA, [], "", json.dumps(dna))
    store.conn.commit()


def _baseline_visual_traits(store: Store, self_id: str) -> dict[str, str]:
    """Fallback to earliest volume-attested hair/eyes/attire when early chapters only reference a character by name."""
    rows = store.conn.execute(
        """
        SELECT key, value
        FROM attribute
        WHERE (target_id = ? OR target_id LIKE ?)
          AND key IN ('hair_color', 'hair', 'eye_color', 'eyes', 'typical_attire', 'distinguishing_features')
        ORDER BY story_from_lb ASC
        """,
        (self_id, f"{self_id}:%"),
    ).fetchall()
    out: dict[str, str] = {}
    for row in rows:
        key = str(row["key"] or "").lower()
        val = str(row["value"] or "").strip()
        if not val or val.lower() == "not specified":
            continue
        low = val.lower()
        if "hair" not in out and (key in ("hair_color", "hair") or "hair" in low):
            out["hair"] = f"long silky {val} hair" if key == "hair_color" and "hair" not in low else val
        if "eyes" not in out and (key in ("eye_color", "eyes") or "eyes" in low):
            if "blue crystal" in low or "blue eyes" in low or key in ("eye_color", "eyes"):
                out["eyes"] = "clear icy blue eyes" if "blue" in low else val
        if "outfit" not in out and key == "typical_attire":
            out["outfit"] = val
    return out


def _vision_extract_face_dna(image_path: Path, name: str, hint: str) -> dict[str, str] | None:
    """Ask local `qwen2.5vl:3b` via Ollama to describe invariant facial geometry from `image_path`."""
    try:
        b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
        payload = json.dumps(
            {
                "model": "qwen2.5vl:3b",
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            f"Describe the invariant face geometry of {name} ({hint}) from this character sheet "
                            "in concise JSON with keys `face` (jawline, cheekbones, nose, brow), "
                            "`hair` (exact color, length, parting/style), `eyes` (shape and iris color). "
                            "Output JSON only, under 35 words total."
                        ),
                        "images": [b64],
                    }
                ],
                "stream": False,
                "format": "json",
                "keep_alive": 0,
                "options": {"temperature": 0.1, "num_predict": 120},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "http://127.0.0.1:11434/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = (body.get("message") or {}).get("content", "")
        parsed = json.loads(content)
        face = str(parsed.get("face", "")).strip()
        hair = str(parsed.get("hair", "")).strip()
        eyes = str(parsed.get("eyes", "")).strip()
        if face or hair or eyes:
            return {"face": face, "hair": hair, "eyes": eyes}
    except Exception as exc:
        log.debug("vision face DNA extraction skipped for %s: %s", name, exc)
    return None


def _default_dna_from_prompt(age_band: str, gender: str, is_past_battle: bool) -> dict[str, str]:
    if is_past_battle:
        return {
            "face": "gaunt sharp angular pale jawline, high cheekbones, straight nose, thin cold lips",
            "hair": "long disheveled ink-black hair with loose strands framing his face",
            "eyes": "narrow sharp pitch-black phoenix eyes",
        }
    if age_band == "elder":
        if gender == "female":
            return {
                "face": "dignified wrinkled elderly woman's face, clean-shaven smooth chin, zero facial hair",
                "hair": "silver-white hair coiled neatly into a bun",
                "eyes": "keen observant dark eyes",
            }
        return {
            "face": "deeply lined weathered elderly face, long silver-grey beard and moustache",
            "hair": "grizzled white-streaked grey hair neatly bound in a topknot",
            "eyes": "sharp seasoned dark eyes under grey brows",
        }
    if age_band in ("youth", "teen"):
        return {
            "face": "smooth youthful pale oval face with sharp delicate jawline and straight nose",
            "hair": "dark ink-black hair worn neat and shoulder-length",
            "eyes": "calm narrow dark onyx eyes",
        }
    return {
        "face": "defined angular pale face with straight nose and sharp jaw",
        "hair": "long ink-black hair tied back cleanly",
        "eyes": "piercing dark eyes",
    }


def ensure_storyboard_character_refs(
    store: Store,
    novel_id: str,
    storyboard: Any,
    *,
    looks: dict[str, Any] | None = None,
    generate_images: bool = True,
    extract_vision_dna: bool = True,
    model_key: str = "z-image-turbo",
) -> dict[str, Path]:
    """Ensure named characters in `storyboard` (+ their twins) have canonical reference portraits & locked facial DNA."""
    from echotales.pipeline import paths
    from echotales.pipeline.persona.genre import style_lead, use_store_genre
    from echotales.pipeline.render.compiled_route import generate_compiled_batch, release_worker
    from echotales.pipeline.render.compiler import PromptSection
    from echotales.pipeline.render.panels import PanelImageRequest

    use_store_genre(store, novel_id)
    link_twin_identities(store, novel_id)
    ref_dir = paths.asset_dir(novel_id, "references")
    ref_dir.mkdir(parents=True, exist_ok=True)

    seg_by_id = {s.segment_id: s for s in storyboard.segments}
    targets: dict[tuple[str, str], tuple[str, str, str, str, bool, Any]] = {}
    # key = (self_id, epoch_tag) -> (name, persona_id, age_band, gender, is_past_battle, brief)
    for p in storyboard.panels:
        if getattr(p, "withheld", False):
            continue
        seg = seg_by_id.get(p.segment_id)
        is_past_battle = bool(
            (getattr(p.layer, "value", p.layer) == "past" or (seg and getattr(seg.layer, "value", seg.layer) == "past"))
            and (seg is None or seg.block_from == 0)
        )
        epoch_tag = "past" if is_past_battle else "present"
        for m in p.cast:
            if m.entity_id.startswith(("crowd:", "extra:", "ref:", "unresolved:")):
                continue
            ent = store.get_self(m.entity_id)
            if ent is None or not ent.kind.is_person:
                continue
            brief = (
                (looks or {}).get(f"{m.look_id or m.entity_id}@{p.panel_id}")
                or (looks or {}).get(f"{m.entity_id}@{p.panel_id}")
                or (looks or {}).get(f"{m.look_id or m.entity_id}@{p.segment_id}")
                or (looks or {}).get(m.look_id or m.entity_id)
                or (looks or {}).get(m.entity_id)
            )
            age_band = getattr(brief, "age_band", "adult") if brief else "adult"
            gender = getattr(brief, "gender", "male") if brief else "male"
            pid = f"{m.entity_id}:{epoch_tag}"
            key = (m.entity_id, epoch_tag)
            prev = targets.get(key)
            if prev is None or (prev[2] not in ("youth", "teen") and age_band in ("youth", "teen")):
                targets[key] = (ent.canonical_label, pid, age_band, gender, is_past_battle, brief)

    reqs: list[PanelImageRequest] = []
    secs_list: list[list[tuple[str, str]]] = []
    pending: list[tuple[str, str, str, str, str, str, bool, Path]] = []
    created: dict[str, Path] = {}
    lead = style_lead(novel_id, people=True, look="colour")

    from echotales.pipeline.persona.split import bodies_of

    for (sid, epoch_tag), (name, dna_key, age_band, gender, is_past_battle, brief) in targets.items():
        short_sid = hashlib.sha1(f"{sid}:{epoch_tag}".encode()).hexdigest()[:10]
        out_path = ref_dir / f"ref_{short_sid}_{epoch_tag}.png"
        bodies = bodies_of(store, sid)
        target_pid = bodies[1][0] if (epoch_tag == "present" and len(bodies) >= 2) else (bodies[0][0] if bodies else f"{sid}:body1")
        dna = _default_dna_from_prompt(age_band, gender, is_past_battle)
        locked = getattr(brief, "locked", None) if brief else None
        base_traits = _baseline_visual_traits(store, sid) if not is_past_battle else {}
        _generic_defaults = {
            "dark ink-black hair worn neat and shoulder-length",
            "calm narrow dark onyx eyes",
            "long ink-black hair tied back cleanly",
            "piercing dark eyes",
            "grizzled white-streaked grey hair neatly bound in a topknot",
            "sharp seasoned dark eyes under grey brows",
        }
        locked_hair = getattr(locked, "hair", "") if locked is not None else ""
        locked_eyes = getattr(locked, "eyes", "") if locked is not None else ""
        if base_traits.get("hair"):
            dna["hair"] = base_traits["hair"]
        elif locked_hair and locked_hair not in _generic_defaults:
            dna["hair"] = locked_hair
        if base_traits.get("eyes"):
            dna["eyes"] = base_traits["eyes"]
        elif locked_eyes and locked_eyes not in _generic_defaults:
            dna["eyes"] = locked_eyes
        attire_locked = getattr(locked, "outfit", "") if locked else ""
        attire = (
            "tattered bloodstained deep dark-green hanfu cultivation robes"
            if is_past_battle
            else (
                attire_locked
                or base_traits.get("outfit", "")
                or getattr(brief, "attire", "")
                or ("formal dark traditional clan robes" if age_band == "elder" else "traditional dark cultivation robes")
            )
        )
        created[f"{sid}:{epoch_tag}"] = out_path
        created[f"{sid}@{target_pid}"] = out_path
        created[target_pid] = out_path
        if out_path.exists() and out_path.stat().st_size >= 20_000:
            if get_face_dna(store, novel_id, dna_key) is None:
                save_face_dna(store, novel_id, dna_key, dna)
            continue
        if not generate_images:
            if get_face_dna(store, novel_id, dna_key) is None:
                save_face_dna(store, novel_id, dna_key, dna)
            continue

        save_face_dna(store, novel_id, dna_key, dna)
        head = f"{name} is {'a 15-year-old boy' if age_band in ('youth', 'teen') else ('an elderly woman' if age_band == 'elder' and gender == 'female' else ('an elderly man' if age_band == 'elder' else 'a man'))}"
        prompt_parts = [
            PromptSection("style", lead),
            PromptSection("framing", "Clean front-facing character reference portrait, full head with generous headroom and upper torso centered, sharp consistent facial features, flat neutral grey studio backdrop, no text."),
            PromptSection("identity", f"{head} with {dna['face']}, {dna['eyes']}, {dna['hair']}, wearing {attire}."),
        ]
        pos = " ".join(s.text for s in prompt_parts)
        reqs.append(
            PanelImageRequest(
                prompt=pos,
                out_path=out_path,
                width=768,
                height=1024,
                seed=zlib_seed(f"{sid}:{epoch_tag}"),
            )
        )
        secs_list.append([(s.label, s.text) for s in prompt_parts])
        pending.append((sid, epoch_tag, name, dna_key, age_band, gender, is_past_battle, out_path))

    if reqs and generate_images:
        generate_compiled_batch(reqs, secs_list, model_key, greyscale=False)
        release_worker(model_key)

    from echotales.pipeline.persona.split import bodies_of

    vision_used = False
    for sid, epoch_tag, name, dna_key, age_band, gender, is_past_battle, out_path in pending:
        if not out_path.exists():
            continue
        bodies = bodies_of(store, sid)
        target_pid = bodies[1][0] if (epoch_tag == "present" and len(bodies) >= 2) else (bodies[0][0] if bodies else f"{sid}:body1")
        cid = f"ref_{hashlib.sha1(f'{sid}:{epoch_tag}'.encode()).hexdigest()[:12]}"
        store.add_ref_image_candidate(
            RefImageCandidate(
                id=cid,
                novel_id=novel_id,
                self_id=sid,
                persona_id=target_pid,
                character_label=name,
                source="generated",
                source_url=str(out_path),
                local_path=str(out_path),
                title=f"{name} ({epoch_tag} reference)",
                role="character",
                selected=True,
            )
        )
        dna = get_face_dna(store, novel_id, dna_key) or _default_dna_from_prompt(age_band, gender, is_past_battle)
        if extract_vision_dna:
            vis = _vision_extract_face_dna(out_path, name, f"{age_band} {gender}")
            if vis:
                vision_used = True
                dna = {k: (vis.get(k) or dna[k]) for k in ("face", "hair", "eyes")}
        save_face_dna(store, novel_id, dna_key, dna)
    store.conn.commit()
    if vision_used:
        try:
            subprocess.run(["ollama", "stop", "qwen2.5vl:3b"], capture_output=True, timeout=10)
        except Exception:
            pass
    return created


def zlib_seed(key: str) -> int:
    import zlib

    return zlib.crc32(key.encode("utf-8")) % (2**31)
