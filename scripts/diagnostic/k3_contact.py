"""K3 contact sheet: one fixed shot per genre, the three arms side by side, small enough to commit.

Shot 3 for every genre, chosen before looking at held-out results, so the sheet is not a cherry-pick. Images stay in
the ignored scratch tree; only this downscaled JPEG is committed (budget 300 KB).
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from scripts.diagnostic.common import OUT, ROOT

SHOT = 3
ARMS = ("A0", "A1", "B")
GENRES = ("pnp", "sherlock", "alice", "dracula", "wotw")
THUMB = (200, 250)
BUDGET = 300 * 1024


def build(out: Path) -> int:
    pad = 14
    sheet = Image.new(
        "RGB",
        (pad + len(ARMS) * (THUMB[0] + pad), pad + len(GENRES) * (THUMB[1] + pad)),
        (24, 24, 24),
    )
    draw = ImageDraw.Draw(sheet)
    for r, g in enumerate(GENRES):
        for c, arm in enumerate(ARMS):
            src = ROOT / f"data/scratch/diagnostic/K3/{g}/img/{arm}_k0_s{SHOT}.png"
            x, y = pad + c * (THUMB[0] + pad), pad + r * (THUMB[1] + pad)
            if src.exists():
                sheet.paste(Image.open(src).convert("RGB").resize(THUMB, Image.LANCZOS), (x, y))
            draw.text((x + 4, y + 2), f"{g} {arm}", fill=(255, 255, 0))
    for q in (80, 70, 60, 50, 40):
        sheet.save(out, "JPEG", quality=q, optimize=True)
        if out.stat().st_size <= BUDGET:
            break
    return out.stat().st_size


if __name__ == "__main__":
    p = OUT / "K3_contact_sheet.jpg"
    print(p, build(p), "bytes")
