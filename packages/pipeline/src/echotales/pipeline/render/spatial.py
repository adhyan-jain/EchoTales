"""Conservative spatial plans and optional structural conditioning.

Only explicit screen positions produce control maps. The mannequin geometry is
an approximation, not evidence about the story, and is kept separate from the
source clauses used by the prompt compiler.
"""
from __future__ import annotations

import base64
import re
import tempfile
from pathlib import Path
from typing import Any

from echotales.pipeline.storyboard.blocking_3d import (
    ActorBlock3D,
    BlockingSpec3D,
    blocking_from_panel,
    render_blocking_maps,
)


def order_explicit_slots(actors):
    """Reject missing or contested positions before assigning detector boxes."""
    ranks = {'left': 0, 'center': 1, 'right': 2}
    order = [ranks.get(position) for _, position in actors]
    if None in order or len(set(order)) != len(order):
        return []
    return [actor for _, (actor, _) in sorted(zip(order, actors, strict=True))]


def plan_spatial(board: Any, panel: Any, entry: dict, *, width: int, height: int,
                 backend: str, enable_control: bool = False) -> dict:
    """Plan actors without changing source facts; optionally build a depth map.

    ``conditioning`` can be merged directly into a render.engine request.
    A control map is omitted unless every visible named actor has an explicit,
    unambiguous left/right/center screen position and a full-body shot is viable.
    """
    if backend not in {'stub', 'zimage', 'klein'}:
        raise ValueError(f'unknown renderer backend: {backend}')
    if enable_control and backend != 'zimage':
        raise ValueError(f'{backend} does not support spatial control conditioning')
    if any(not isinstance(v, int) or isinstance(v, bool) or v <= 0 for v in (width, height)):
        raise ValueError('width and height must be positive integers')

    withheld = bool(getattr(panel, 'withheld', False))
    visual = str(getattr(panel, 'visual', '') or '')
    cast = [] if withheld else list(getattr(panel, 'cast', ()) or ())
    # The storyboard visual is the source for positions. Sequence observations
    # and guessed mannequin positions cannot become protected story facts.
    actors = []
    protected: dict[str, str] = {}
    warnings: list[str] = []
    positioned = []
    occupied: set[str] = set()
    for member in cast:
        name = str(getattr(member, 'name', '') or '')
        entity_id = str(getattr(member, 'entity_id', '') or '')
        matches = []
        if name:
            pattern = rf'\b{re.escape(name)}\b\s+(?:is\s+|stands?\s+|sits?\s+)?(?:on\s+|at\s+|in\s+)?(?:the\s+)?(left|right|center|centre)\b(?!\s+of\b)'
            matches = list(re.finditer(pattern, visual, re.IGNORECASE))
        slots = {'center' if m.group(1).lower() == 'centre' else m.group(1).lower() for m in matches}
        slot = next(iter(slots)) if len(slots) == 1 else None
        actors.append({'entity_id': entity_id, 'name': name, 'position': slot,
                       'position_source': 'visual' if slot else 'unknown'})
        if slot:
            protected[f'spatial_actor_{len(actors) - 1}'] = matches[0].group(0)
            positioned.append((name, slot))
            if slot in occupied:
                warnings.append(f'Multiple actors occupy {slot}; spatial control omitted.')
            occupied.add(slot)
        elif len(slots) > 1:
            warnings.append(f'Conflicting positions for {name}; spatial control omitted.')

    # Reuse camera interpretation, but never its two-actor truncation, guessed
    # positions, heuristic posture, or keyword-generated crowd.
    camera = blocking_from_panel(panel)
    blocking = {'actors': actors, 'camera_pitch_deg': camera.camera_pitch_deg,
                'camera_yaw_deg': camera.camera_yaw_deg}
    conditioning: dict[str, Any] = {}
    if enable_control:
        shot = str(entry.get('shot', getattr(panel, 'shot', '')))
        if withheld:
            warnings.append('Spatial control omitted for a withheld panel.')
        elif not cast or len(positioned) != len(cast):
            warnings.append('Spatial control omitted because actor positions are unknown.')
        elif len(occupied) != len(positioned):
            pass  # warning already recorded above
        elif shot not in {'wide', 'extreme_wide', 'low_angle'}:
            warnings.append('Spatial control omitted for a shot that may crop the actors.')
        elif not _worker_size_is_valid(width, height):
            warnings.append('Spatial control omitted because the worker would resize the map.')
        else:
            # The staging layout uses separated sides and a clear center. World
            # coordinates approximate those slots; they are not source facts.
            x = {'left': -0.65, 'center': 0.0, 'right': 0.65}
            spec = BlockingSpec3D(panel_id='spatial', width=width, height=height,
                                  focal_length=min(width, height) * 0.8,
                                  camera_pitch_deg=camera.camera_pitch_deg,
                                  camera_yaw_deg=camera.camera_yaw_deg,
                                  actors=[ActorBlock3D(name=name, slot=slot, x=x[slot], z_depth=3.0)
                                          for name, slot in positioned])
            with tempfile.TemporaryDirectory(prefix='echotales-spatial-') as tmp:
                depth, _ = render_blocking_maps(spec, Path(tmp))
                conditioning = {'control_image_b64': base64.b64encode(depth.read_bytes()).decode('ascii'),
                                'control_scale': 0.65}
    return {'protected': protected, 'blocking': blocking, 'conditioning': conditioning, 'warnings': warnings}


def _worker_size_is_valid(width: int, height: int) -> bool:
    from echotales.pipeline.workers_local import fit_size

    return fit_size(width, height) == (width, height)
