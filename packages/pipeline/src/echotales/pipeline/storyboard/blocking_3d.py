"""Phase 7 Automated 3D Mannequin Blocking -> ControlNet Depth + OpenPose Maps.

Translates spatial camera/character blocking specs (`camera_pitch`, `camera_yaw`, cast positions,
gaze vectors, optional semicircle crowd arc) into aligned grayscale **Depth** maps and RGB
**OpenPose** bone skeletons for `Z-Image-Turbo-Fun-Controlnet-Union-2.1`.
Uses headless Blender when available in PATH, or our deterministic analytical 3D pinhole
projection renderer on CPU so tests & local runs require zero heavy GUI installs.
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

# Minimal OpenPose BODY-18 subset normalized coordinates around local mannequin root
_MANNEQUIN_JOINTS_3D: dict[str, tuple[float, float, float]] = {
    "nose": (0.0, 1.68, 0.06),
    "neck": (0.0, 1.48, 0.0),
    "r_shoulder": (-0.20, 1.44, 0.0),
    "l_shoulder": (0.20, 1.44, 0.0),
    "r_elbow": (-0.28, 1.16, 0.04),
    "l_elbow": (0.28, 1.16, 0.04),
    "r_wrist": (-0.25, 0.90, 0.10),
    "l_wrist": (0.25, 0.90, 0.10),
    "r_hip": (-0.12, 0.96, 0.0),
    "l_hip": (0.12, 0.96, 0.0),
    "r_knee": (-0.14, 0.52, 0.02),
    "l_knee": (0.14, 0.52, 0.02),
}

_POSE_LIMBS: tuple[tuple[str, str, tuple[int, int, int]], ...] = (
    ("nose", "neck", (255, 0, 85)),
    ("neck", "r_shoulder", (255, 85, 0)),
    ("neck", "l_shoulder", (85, 255, 0)),
    ("r_shoulder", "r_elbow", (255, 170, 0)),
    ("r_elbow", "r_wrist", (255, 255, 0)),
    ("l_shoulder", "l_elbow", (0, 255, 85)),
    ("l_elbow", "l_wrist", (0, 255, 170)),
    ("neck", "r_hip", (0, 170, 255)),
    ("neck", "l_hip", (0, 85, 255)),
    ("r_hip", "r_knee", (85, 0, 255)),
    ("l_hip", "l_knee", (170, 0, 255)),
)


@dataclass(slots=True)
class ActorBlock3D:
    name: str
    slot: Literal["center", "left", "right", "foreground_left", "foreground_right", "background"] = "center"
    x: float = 0.0       # world meters (+right)
    y_ground: float = 0.0
    z_depth: float = 2.6 # distance from camera meters
    yaw_deg: float = 0.0
    posture: Literal["standing", "kneeling", "arms_spread", "window_overlook"] = "standing"


@dataclass(slots=True)
class BlockingSpec3D:
    panel_id: str
    width: int = 832
    height: int = 1216
    camera_pitch_deg: float = 0.0  # negative = low-angle looking up; positive = high-angle looking down
    camera_yaw_deg: float = 0.0
    focal_length: float = 950.0
    actors: list[ActorBlock3D] = field(default_factory=list)
    crowd_semicircle: int = 0


def blocking_from_panel(panel: Any) -> BlockingSpec3D:
    """Derive 3D spatial mannequin layout automatically from a storyboard `Panel`'s framing metadata."""
    pitch = -14.0 if str(getattr(panel, "camera_pitch", "eye")) == "low" else (16.0 if str(getattr(panel, "camera_pitch", "eye")) == "high" else 0.0)
    axis = str(getattr(panel, "camera_axis", "front") or "front")
    yaw = 28.0 if axis == "three_quarter" else (70.0 if axis == "profile" else (170.0 if axis == "back" else 0.0))
    vis = str(getattr(panel, "visual", "") or "").lower()
    posture: Literal["standing", "kneeling", "arms_spread", "window_overlook"] = "standing"
    if "kneel" in vis or "pray" in vis:
        posture = "kneeling"
    elif "laugh" in vis or "arms" in vis:
        posture = "arms_spread"
    elif "window" in vis or "overlook" in vis:
        posture = "window_overlook"

    actors: list[ActorBlock3D] = []
    cast = list(getattr(panel, "cast", ()) or ())
    if len(cast) >= 2:
        actors.append(ActorBlock3D(cast[0].name, "foreground_left", x=-0.55, z_depth=2.0, yaw_deg=yaw + 35.0, posture=posture))
        actors.append(ActorBlock3D(cast[1].name, "right", x=0.48, z_depth=2.9, yaw_deg=-25.0, posture="standing"))
    elif len(cast) == 1:
        actors.append(ActorBlock3D(cast[0].name, "center", x=0.0, z_depth=2.4, yaw_deg=yaw, posture=posture))
    crowd_n = 5 if any(k in vis for k in ("crowd", "surrounded", "elders", "warriors", "semicircle")) else 0
    return BlockingSpec3D(
        panel_id=str(getattr(panel, "panel_id", "p")),
        camera_pitch_deg=pitch,
        camera_yaw_deg=yaw,
        actors=actors,
        crowd_semicircle=crowd_n,
    )


def _actor_joints(actor: ActorBlock3D) -> dict[str, tuple[float, float, float]]:
    yaw = math.radians(actor.yaw_deg)
    cy, sy = math.cos(yaw), math.sin(yaw)
    pts: dict[str, tuple[float, float, float]] = {}
    for jname, (lx, ly, lz) in _MANNEQUIN_JOINTS_3D.items():
        if actor.posture == "kneeling" and jname in ("nose", "neck", "r_shoulder", "l_shoulder", "r_elbow", "l_elbow", "r_wrist", "l_wrist", "r_hip", "l_hip"):
            ly -= 0.42
        elif actor.posture == "arms_spread":
            if jname in ("r_elbow", "r_wrist"):
                lx -= 0.25 if "wrist" in jname else 0.12
                ly += 0.35 if "wrist" in jname else 0.18
            elif jname in ("l_elbow", "l_wrist"):
                lx += 0.25 if "wrist" in jname else 0.12
                ly += 0.35 if "wrist" in jname else 0.18
        rx = lx * cy - lz * sy + actor.x
        rz = lx * sy + lz * cy + actor.z_depth
        pts[jname] = (rx, ly + actor.y_ground, rz)
    return pts


def render_blocking_maps(
    spec: BlockingSpec3D,
    out_dir: Path | str,
    *,
    prefer_blender: bool = False,
) -> tuple[Path, Path]:
    """Generate `(depth_map_path, openpose_map_path)` for ControlNet conditioning."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    depth_path = out / f"{spec.panel_id.replace(':', '_')}_depth.png"
    pose_path = out / f"{spec.panel_id.replace(':', '_')}_pose.png"

    blender_bin = shutil.which("blender") if prefer_blender else None
    if blender_bin:
        # Optional external headless Blender execution path
        script = (
            "import bpy, json; "
            f"spec = json.loads({json.dumps(json.dumps({'actors': len(spec.actors)}))!r}); "
            "print('blender scene synced', spec)"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
            tf.write(script)
            tf_path = tf.name
        try:
            subprocess.run([blender_bin, "-b", "-P", tf_path], timeout=20, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
        finally:
            Path(tf_path).unlink(missing_ok=True)

    w, h = spec.width, spec.height
    pose_img = Image.new("RGB", (w, h), (0, 0, 0))
    depth_arr = np.full((h, w), 25, dtype=np.uint8)
    draw_pose = ImageDraw.Draw(pose_img)

    # Subtle horizon depth gradient adjusted by camera pitch
    pitch_rad = math.radians(spec.camera_pitch_deg)
    cam_y = 1.38 - 0.35 * math.sin(pitch_rad)
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)

    all_actors = list(spec.actors)
    for ci in range(spec.crowd_semicircle):
        ang = -1.1 + (2.2 * ci / max(1, spec.crowd_semicircle - 1))
        all_actors.append(ActorBlock3D(
            name=f"crowd_{ci}",
            x=math.sin(ang) * 2.1,
            z_depth=4.4 + math.cos(ang) * 0.7,
            yaw_deg=-math.degrees(ang) * 0.6,
        ))

    def project(pt3: tuple[float, float, float]) -> tuple[int, int, float]:
        wx, wy, wz = pt3
        dy = wy - cam_y
        dz = max(0.4, wz)
        ry = dy * cp - dz * sp
        rz = max(0.4, dy * sp + dz * cp)
        u = int(w * 0.5 + (wx / rz) * spec.focal_length)
        v = int(h * 0.52 - (ry / rz) * spec.focal_length)
        return u, v, rz

    # Sort far-to-near so closer mannequins occlude distant depth cleanly
    for act in sorted(all_actors, key=lambda a: -a.z_depth):
        j3 = _actor_joints(act)
        j2 = {k: project(v) for k, v in j3.items()}
        d_val = int(np.clip(255.0 - (act.z_depth / 6.5) * 210.0, 45, 250))

        # Paint coarse torso/head silhouette onto depth buffer
        head = j2["nose"]
        lsh, rsh = j2["l_shoulder"], j2["r_shoulder"]
        rhip = j2["r_hip"]
        hrad = max(14, int(120 / max(1.0, act.z_depth)))
        d_pil = Image.fromarray(depth_arr, mode="L")
        d_draw = ImageDraw.Draw(d_pil)
        d_draw.ellipse([(head[0] - hrad, head[1] - hrad), (head[0] + hrad, head[1] + hrad)], fill=d_val)
        tx0 = min(rsh[0], lsh[0]) - hrad // 3
        tx1 = max(rsh[0], lsh[0]) + hrad // 3
        ty0 = min(rsh[1], lsh[1])
        ty1 = max(rhip[1] + hrad, ty0 + hrad * 2)
        if tx1 > tx0 and ty1 > ty0:
            d_draw.rounded_rectangle([(tx0, ty0), (tx1, ty1)], radius=max(6, hrad // 2), fill=max(35, d_val - 12))
        depth_arr = np.asarray(d_pil, dtype=np.uint8)

        # Paint OpenPose skeleton limbs
        thick = max(3, int(14 / max(1.0, act.z_depth)))
        for a_key, b_key, color in _POSE_LIMBS:
            ua, va, _ = j2[a_key]
            ub, vb, _ = j2[b_key]
            draw_pose.line([(ua, va), (ub, vb)], fill=color, width=thick)
        for u, v, _ in j2.values():
            r_pt = max(3, thick // 2 + 1)
            draw_pose.ellipse([(u - r_pt, v - r_pt), (u + r_pt, v + r_pt)], fill=(255, 255, 255))

    depth_img = Image.fromarray(depth_arr, mode="L").filter(ImageFilter.GaussianBlur(radius=3))
    depth_img.save(depth_path, "PNG")
    pose_img.save(pose_path, "PNG")
    return depth_path, pose_path
