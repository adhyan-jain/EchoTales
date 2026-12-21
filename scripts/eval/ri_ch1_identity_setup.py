"""One-off setup of the RI ch1 render DB (2026-12-21): register the owner-approved cast_v2 faces for both Fang Yuan bodies.

Run after rebuilding personas with ticket 07 (clear_self_persona_bindings + build_personas) and locking bible v2.
Each face is scoped to its own body: earliest attestation as the disclosure cutoff, the bounded epoch interval as validity.
"""
import hashlib
from pathlib import Path

from echotales.core.store import Store
from echotales.core.visual_memory import FactProvenance, VisualAssetKind, VisualAssetRecord
from echotales.pipeline import paths
from echotales.pipeline.bible.references import register_cast_portrait

ROOT = Path('data/scratch/full_chapter_acceptance_2026-12-18/reviewed_planning')
NID = 'reverend-insanity'
FY = 'reverend-insanity:self:476821534c'
s = Store(str(ROOT / 'reverend-insanity-ch1.db'))
binds = {}
for b in s.get_self_persona_bindings(self_id=FY):
    binds.setdefault(b.persona_id, []).append(b)
nroot = paths.novel_root(NID, data_root=ROOT)
picks = {'body1': 'data/scratch/ceiling/cast_v2/fy_body1/08.png', 'body2': 'data/scratch/ceiling/cast_v2/fy_body2_v3/t2i_04.png'}
src_dir = nroot / 'cast_v2_picks'
src_dir.mkdir(parents=True, exist_ok=True)
for body, pick in picks.items():
    pid = f'{FY}:{body}'
    final = max(binds[pid], key=lambda b: (b.learned_at_pos.chapter, b.learned_at_pos.offset))
    first = min(binds[pid], key=lambda b: (b.learned_at_pos.chapter, b.learned_at_pos.offset))
    data = Path(pick).read_bytes()
    dst = src_dir / f'fy_{body}.png'
    dst.write_bytes(data)
    rec = VisualAssetRecord(
        asset_id=f'fy_{body}_cast_v2', asset_kind=VisualAssetKind.CHARACTER_PORTRAIT, self_id=FY, persona_id=pid,
        story_interval=final.interval,
        source_facts=(FactProvenance(fact_ref=f'binding:{FY}:{body}', learned_at_pos=first.learned_at_pos, valid_interval=final.interval),),
        body_epoch_index=int(body[-1]), effective_cutoff=min((b.learned_at_pos for b in binds[pid]), key=lambda p: (p.chapter, p.offset)),
        image_path=str(dst.relative_to(nroot)), image_content_digest=hashlib.sha256(data).hexdigest(), engine_id='zimage',
    )
    m = register_cast_portrait(rec, novel_root=nroot, selection=f'cast_v2 picks.json {body}: {pick}',
                               approval_ref='owner 2026-12-07: start from the v3 look and the existing cast_v2 picks')
    print(body, final.interval, final.learned_at_pos, '->', m)
s.close()
