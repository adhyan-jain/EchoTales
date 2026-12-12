"""Create sealed, independently randomized Q2 image pairs."""
import argparse
import csv
import hashlib
import json
import os
import secrets
from contextlib import suppress
from pathlib import Path

from PIL import Image, ImageDraw


def create(render_dir, out, key_out):
    render_dir, out, key_out = map(Path, (render_dir, out, key_out))
    if key_out.resolve().is_relative_to(out.resolve()):
        raise ValueError("The private key must be outside the public output directory")
    # Reserve the key before creating any public output to prevent accidental replacement.
    fd = os.open(key_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        mapping = {}
        pairs = []
        for prefix in ('T', 'E'):
            for n in range(1, 9):
                prompt_id = f'{prefix}{n:02}'
                pair_id = secrets.token_hex(8)
                sides = ['klein', 'zimage']
                if secrets.randbelow(2):
                    sides.reverse()
                mapping[pair_id] = {'prompt_id': prompt_id, 'left': sides[0], 'right': sides[1]}
                pairs.append((pair_id, prompt_id, sides))
        raw = json.dumps(mapping, sort_keys=True, separators=(',', ':')).encode()
        commitment = hashlib.sha256(raw).hexdigest()
        with os.fdopen(fd, 'w') as f:
            json.dump(mapping, f, sort_keys=True)
        out.mkdir(parents=True, exist_ok=True)
        for pair_id, prompt_id, sides in pairs:
            images = [Image.open(render_dir / engine / f'{prompt_id}.png').convert('RGB') for engine in sides]
            canvas = Image.new('RGB', (images[0].width + images[1].width, max(i.height for i in images) + 40), 'white')
            canvas.paste(images[0], (0, 40))
            canvas.paste(images[1], (images[0].width, 40))
            ImageDraw.Draw(canvas).text((5, 5), f'{pair_id}  |  left / right  |  {commitment}', fill='black')
            canvas.save(out / f'{pair_id}.png')
        (out / 'manifest.json').write_text(json.dumps({'probe_id': 'Q2b', 'commitment': commitment, 'pairs': [x[0] for x in pairs]}, indent=2))
        with (out / 'scores.csv').open('w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['pair_id', 'side', 'identity', 'attire', 'must_not_show', 'shot_type_achieved'])
            writer.writerows((pair_id, side, '', '', '', '') for pair_id, _, _ in pairs for side in ('left', 'right'))
    except Exception:
        # An incomplete key cannot be used to score a partial sheet.
        with suppress(OSError):
            os.close(fd)
        key_out.unlink(missing_ok=True)
        raise


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--render-dir', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--key-out', required=True)
    a = p.parse_args()
    create(a.render_dir, a.out, a.key_out)


if __name__ == '__main__':
    main()
