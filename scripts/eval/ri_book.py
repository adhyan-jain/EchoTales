"""Assemble a private, source-indexed editorial edition and local comparison."""
import hashlib
import html
import json
import os
import sqlite3
from pathlib import Path

from echotales.worker_budget import admit
from PIL import Image, ImageDraw, ImageFont, ImageOps
from ri_chapter_run import OUT

OLD = Path('data/novels/RI/pages/ch1/v4_v7-comic-20261211')
AUTO = OUT/'novels/RI/adaptations/ch1/v2'
BOOK = OUT/'edited'
INK = '#14161b'
PAPER = '#f7f4eb'
ACCENT = '#923324'


def font(size, style='Sans-Bold'):
    return ImageFont.truetype(f'/usr/share/fonts/noto/Noto{style}.ttf', size)


def script():
    pages = []
    covered = []
    for group in Path(__file__).with_name('ri_editorial.txt').read_text().strip().split('\n\n'):
        page = []
        for line in group.splitlines():
            span, art, voice, copy = line.split('|')
            limits = list(map(int, span.split('-')))
            blocks = list(range(limits[0], limits[-1]+1))
            covered.extend(blocks)
            page.append(dict(blocks=blocks, art=art, voice=voice, text=copy))
        pages.append(page)
    if covered != list(range(86)):
        raise ValueError('Missing, repeated or reordered source blocks')
    return pages


def artwork(row, receipts):
    key = row['art']
    if key.isdigit():
        path = AUTO/'images'/f'{int(key):04}.png'
        receipt, = [v['receipt'] for v in receipts.values() if v.get('receipt', {}).get('output_path') == str(path)]
    else:
        path = OUT/'pickups'/f'{key}.png'
        receipt = json.loads(path.with_suffix('.json').read_text())['receipt']
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if receipt['sha256'] != digest:
        raise ValueError(path)
    row.update(path=str(path), sha256=digest)
    image = Image.open(path).convert('RGB')
    # Isolate one reaction when a generation contains an inset or a second figure.
    crop = {'fear': (287, 20, 621, 442), 'warn': (35, 485, 314, 772),
            'alone': (436, 62, 925, 525), 'turn': (130, 0, 451, 800)}.get(key)
    if crop:
        row['crop'] = crop
        return image.crop(crop)
    return image


def panel(canvas, box, row, art):
    x, y, w, h = box
    d = ImageDraw.Draw(canvas)
    voice = row['voice']
    f = font(34, 'Sans-Bold' if voice else 'Serif-Regular')
    lines = ['']
    for word in row['text'].split():
        test = (lines[-1]+' '+word).strip()
        if f.getlength(test) > w-56:
            lines.append(word)
        else:
            lines[-1] = test
    ih = h-54-49*len(lines)-(42 if voice else 0)
    if ih < 300 or max(map(f.getlength, lines)) > w-56:
        raise ValueError((row,box,ih))
    d.rectangle((x,y,x+w-1,y+h-1), fill=INK)
    aspect = (art.width/art.height)/(w/ih)
    if .72 <= aspect <= 1.38 or row["art"] in {"16", "village"}:
        pic = ImageOps.fit(art,(w-8,ih-4),centering=(.5,.32))
    else:
        pic = ImageOps.contain(art,(w-8,ih-4))
    canvas.paste(pic,(x+(w-pic.width)//2,y+2+(ih-pic.height)//2))
    y += ih
    if voice:
        d.rectangle((x+4,y,x+w-5,box[1]+h-5),fill='white')
        tag = voice.upper()
        if font(24).getlength(tag)>w-56:
            raise ValueError(tag)
        d.text((x+28,y+19),tag,fill=ACCENT,font=font(24),anchor='lt')
        y += 42
    for line in lines:
        d.text((x+28,y+19),line,fill=INK if voice else PAPER,font=f,anchor='la')
        y += 49


def layout(images):
    whole = (54,108,1372,1880)
    upper = (54,108,1372,930)
    lower = (54,1058,1372,930)
    def pair(y):
        return [(x,y,676,930) for x in (54,750)]
    if len(images)==1:
        return [whole]
    if len(images)==2:
        return [upper, lower]
    ratios = [im.width/im.height for im in images]
    if max(ratios) < 1.1:
        return [(54,108,694,1880),(768,108,658,930),(768,1058,658,930)]
    if ratios[1] > 1.5 and min(ratios)>1.15:
        return [(54,108+i*635,1372,610) for i in range(3)]
    if ratios[0] >= ratios[-1]:
        return [upper, *pair(1058)]
    return [*pair(108),lower]


def make_book():
    BOOK.mkdir(exist_ok=True)
    receipts = json.loads((AUTO/'manifest.json').read_text())['panels']
    pages = script()
    with sqlite3.connect(f'file:{OUT}/reverend-insanity-ch1.db?mode=ro',uri=True) as db:
        source, = db.execute('select blocks_json from chapter').fetchone()
    blocks = json.loads(source)
    if len(blocks)!=92 or blocks[86]['text']!='* * *':
        raise ValueError('Unexpected chapter boundary')
    for n, page in enumerate(pages,1):
        admit()
        canvas = Image.new('RGB',(1480,2096),PAPER)
        d = ImageDraw.Draw(canvas)
        d.text((54,34),'REVEREND INSANITY',fill=INK,font=font(36,'Serif-Bold'))
        d.text((1426,42),'CHAPTER   /   01',fill=ACCENT,font=font(26),anchor='ra')
        images = [artwork(row,receipts) for row in page]
        for box, row, art in zip(layout(images),page,images,strict=True):
            panel(canvas,box,row,art)
        d.text((740,2013),f'{n:02}',font=font(29),fill=INK,anchor='ma')
        canvas.save(BOOK/f'{n:04}.jpg',quality=94,subsampling=0)
    pdf = OUT/'RI_CH1_EDITED.pdf'
    tmp = pdf.with_suffix('.partial.pdf')
    for n in range(1,len(pages)+1):
        admit()
        with Image.open(BOOK/f'{n:04}.jpg') as page:
            page.save(tmp,append=n>1,resolution=180,quality=93,title='Reverend Insanity | Chapter 1 | Editorial adaptation')
    tmp.replace(pdf)
    (BOOK/'map.json').write_text(json.dumps(dict(source_sha256=hashlib.sha256(source.encode()).hexdigest(),
        excluded='86–91, dividers and translator notes',pages=pages),ensure_ascii=False,indent=2))
    return pages


def compare(pages):
    def link(path):
        return html.escape(os.path.relpath(path,OUT),quote=True)
    doc = ['''<!doctype html><meta charset=utf-8><title>RI • Chapter one</title>
<style>body{background:#171819;color:#f8f3e7;font:17px system-ui;margin:2em}
main{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1em}
article{overflow:auto;height:77vh}img{width:100%}a{color:#ffc78d}
header{position:sticky;top:0;background:#171819;padding:.7em 0}summary{cursor:pointer}</style>
<h1>Reverend Insanity · Chapter 1</h1>
<p>Scroll each edition independently. Pagination differs. Select a heading to open its PDF.
The edited edition uses rewritten dialogue, additional local renders and manual shot selection.</p><main>''']
    auto = json.loads((AUTO/'manifest.json').read_text())['exports']['formats']['comic']['paths']
    for label,pdf,paths in [
        ('11 Dec · V7', OLD/'reverend-insanity_ch1.pdf',sorted(OLD.glob('*.png'))),
        ('Automatic · Klein',OUT/'RI_CH1_AUTOMATIC.pdf',[Path(p) for p in auto if p.endswith('.png')]),
        ('Edited · Klein',OUT/'RI_CH1_EDITED.pdf',[BOOK/f'{i+1:04}.jpg' for i in range(len(pages))])]:
        if not pdf.is_file() or not paths:
            raise ValueError(pdf)
        doc.append(f'<article><header><a href="{link(pdf)}">{label}</a> · {len(paths)} pages</header>')
        for n,path in enumerate(paths,1):
            if not path.is_file():
                raise ValueError(path)
            doc.append(f'<a href="{link(path)}"><img loading="lazy" alt="Page {n}" src="{link(path)}"></a>')
        doc.append('</article>')
    doc.append('</main><details><summary>Edited source and shot ledger</summary>')
    for n,page in enumerate(pages,1):
        for p in page:
            doc.append(f"""<p>Page {n} · blocks {p['blocks'][0]}–{p['blocks'][-1]} · <a href="{link(p['path'])}">{p['art']}</a> · {html.escape(p['text'])}</p>""")
    (OUT/'compare.html').write_text(''.join(doc)+'</details>')


if __name__ == '__main__':
    compare(make_book())
