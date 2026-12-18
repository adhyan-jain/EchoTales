"""Prepare randomized sequence comparisons. No preference is inferred from generation."""
import json
from pathlib import Path

import blind_pairs
from echotales.worker_budget import admit
from PIL import Image, ImageDraw, ImageOps
from ri_chapter_run import OUT


def sheet(rows, path):
    admit()
    canvas = Image.new('RGB', (1120, ((len(rows)+3)//4)*220), 'white')
    draw = ImageDraw.Draw(canvas)
    for index, (art, blocks) in enumerate(rows):
        x, y = index % 4*280, index//4*220
        if art is not None:
            with Image.open(art) as source:
                image = ImageOps.contain(source.convert('RGB'), (274, 193))
                canvas.paste(image, (x+(274-image.width)//2, y))
        draw.text((x+5,y+198), f'Blocks {blocks[0]}-{blocks[-1]}', fill='black')
    canvas.save(path)


def main():
    root = OUT/'sequence_review'
    root.mkdir(exist_ok=True)
    board = json.loads((OUT/'novels/RI/adaptations/ch1/v2/storyboard.json').read_text())
    edited = json.loads((OUT/'edited/map.json').read_text())
    sides = [root/'automatic', root/'edited']
    for side in sides:
        side.mkdir(exist_ok=True)
    for name, lo, hi in [('cliff',0,30),('temple',31,78),('windows',73,85)]:
        rows = [(OUT/f'novels/RI/adaptations/ch1/v2/images/{i:04d}.png',p['source_blocks'])
                for i,p in enumerate(board['panels'])
                if p['source_blocks'] and lo<=min(p['source_blocks'])<=hi and p['shape']!='text_only']
        sheet(rows, sides[0]/f'{name}.png')
        rows = [(Path(p['path']),p['blocks']) for page in edited['pages'] for p in page if lo<=min(p['blocks'])<=hi]
        sheet(rows, sides[1]/f'{name}.png')
    ids = root/'ids.txt'
    ids.write_text('cliff\ntemple\nwindows\n')
    blind_pairs.build(*sides, ids, root/'blind', 'automatic', 'manual editorial', both_orders=True)
    (root/'README.md').write_text(
        'Judge only the pairs directory. Keep key_SEALED.json away from judges. '
        'No ballots have been collected. Compare identity, costume, location, camera continuity and story clarity. '
        'This compares complete automatic and manually edited workflows. It does not isolate references or planner reasoning. '
        'The two window locations are separate rooms. Shared village lights should preserve their geographic relation. '
        'Each sheet shows the sequence before page lettering and cropping. Blocks are shown to align story positions.\n')
    print(root/'blind')


if __name__ == '__main__':
    main()
