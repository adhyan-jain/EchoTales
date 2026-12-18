"""Directed additional shots for the frozen private RI read-through only."""
import hashlib
import json

from echotales.pipeline.adaptation import _render
from echotales.pipeline.review_gate import unlocked_reason
from echotales.pipeline.runtime.render_pool import render_stage
from ri_chapter_run import OUT, PLAN, Store, Storyboard, verify_source

ART = OUT / 'pickups'
STYLE = 'Dramatic Chinese wuxia manhua, finely inked shadows, cinematic muted colors, single illustration without lettering. '
CLIFF = 'Ancient Chinese warriors on a barren rocky mountain summit above clouds, copper sunset. '
FANG = 'Same wounded Chinese man with long black hair, torn dark green traditional hanfu stained with blood, pale face. Copper sunset above mountain peaks. '
HALL = 'Gu Yue ancestral hall at night, dark wooden lattice and amber candlelight. '
CHIEF = 'Middle aged Chinese clan chief with graying temples, short pointed beard, topknot, white ceremonial hanfu. '
GROUP = 'Elderly Chinese men in flowing white ceremonial hanfu, long grey beards and topknots. '
BOY = 'Young fifteen year old Chinese boy with straight black shoulder length hair, pale face, simple ivory hanfu. Rainy night, wooden lattice window, dark blue shadows, amber rim light. '
# Shot, direction, frame, reference. Reuse the village master for both sightlines.
SHOTS = [
    ('siege', CLIFF+'Extreme high wide shot, a circle of armed swordsmen around one lone wounded man with long black hair in dark green robes.', 'w', None),
    ('accuser', CLIFF+'Close on a furious elderly swordsman in white, pointing towards camera.', 'p', None),
    ('survivor', CLIFF+'Tight closeup, angry old Chinese woman in martial robes, silver hair, shouting, tears in her eyes.', 'w', None),
    ('blood', 'Ground detail of black cloth boots and torn hem of a dark green robe in a widening pool of red blood on grey rock at sunset.', 'p', None),
    ('watch', CLIFF+'Tense faces of young and old swordsmen, sweat on their brows, looking towards the left.', 'p', None),
    ('memory', 'Sepia flashback, solitary Chinese scholar reading a book at a desk in a modest study on Earth, silhouette, shafts of sunlight.', 'p', None),
    ('village', 'High wide establishing shot of an ancient Chinese mountain village at midnight in fine spring rain. Curved black tiled roofs, hundreds of glowing amber windows tracing an S down the mountainside. Blue mist.', 'w', None),
    ('prayer', HALL+CHIEF+'Profile kneeling in prayer with hands clasped and eyes tightly closed facing a tall black altar with three tiers of ancestral tablets, white robed elders kneel behind him.', 'w', None),
    ('elders', HALL+'Two elderly Chinese men wearing flowing white ceremonial hanfu and topknots lean together whispering in the corridor, close up.', 'p', None),
    ('eyes', 'Extreme macro crop ONLY a pair of clear dark eyes with tiny golden lights reflected in the pupils, black hair, narrow band of blue moonlight across eyes. No other features visible.', 'w', None),
    ('young', BOY+'Medium full profile standing beside the open window looking out into the rain to the right, pale hand against the frame.', 'w', None),
    ('rain', 'Detail of raindrops splashing against a dark wooden window sill in ancient China, defocused amber pinpoints of light and indigo darkness beyond.', 'w', None),
    ('bow', HALL+'Change to a low side shot as all men in white kneeling bow deeply down with foreheads touching the wooden floor.', 'p', 'prayer'),
    ('chief', HALL+CHIEF+'Show only the same leader now standing in the hallway, close on his slight smile, eyes open.', 'p', 'prayer'),
    ('window', CHIEF+'The same leader alone in profile at an open lattice window looking right into rainy blue night at tiny amber lights. Close on his thoughtful expression.', 'p', 'prayer'),
    ('hand', BOY+'Extreme close up of his single pale open palm in front of his chest, studying it in disbelief. Focus on hand.', 'p', 'young'),
    ('quiet', BOY+'Closeup of the same boy with eyes closed sighing quietly, three quarter profile.', 'p', 'young'),
    ('end', BOY+'Tight portrait. The same boy turns towards the viewer. Both eyes now open, calm, resolute, penetrating gaze. Rain on face.', 'p', 'young'),
    ('still', FANG+'Tight frontal portrait, his eyes are utterly calm, strands of hair blow in the wind.', 'p', '6'),
    ('turn', FANG+'Show him turning slowly to his right, side view from waist up. Wind lifts his sleeves.', 'p', '6'),
    ('pale', FANG+'Close detail of his blood streaked pale cheek and weary eyes in intense orange backlight, side profile.', 'p', '6'),
    ('poem', FANG+'Wide shot from behind, he gazes into the setting sun on the horizon, mountain ridges veiled in mist.', 'w', '6'),
    ('sigh', FANG+'Tight closeup as he sighs, face lowered and eyes closed.', 'p', '6'),
    ('laugh', FANG+'Closeup as he throws back his head and laughs defiantly, eyes open.', 'p', '6'),
    ('flash', FANG+'A blinding white explosion of light radiates out from the lone central figure, the warriors surrounding him thrown back, rocks flying.', 'w', '6'),
    ('rush', CLIFF+'Panicked ancient Chinese warriors charge forward with drawn swords, urgent motion, dust and wind.', 'w', None),
    ('step', CLIFF+'Tight detail of a dozen pairs of black cloth boots stepping back suddenly on rocky ground, puffs of dust.', 'p', None),
    ('exit', HALL+GROUP+'Wide view of a long timber corridor, a procession of elders walking through a doorway into the corridor after prayers.', 'w', 'elders'),
    ('year', HALL+GROUP+'Close shot of just one of the two elders as he sighs wistfully.', 'p', 'elders'),
    ('hope', HALL+GROUP+'Reverse angle showing a different elder speaking with raised eyebrows, hopeful.', 'p', 'elders'),
    ('bai', HALL+GROUP+'Show one elder gesturing out the open window to distant mountain villages, serious.', 'p', 'elders'),
    ('fear', HALL+GROUP+'Extreme closeup of furrowed brow and worried eyes of one old man, candlelight.', 'p', 'elders'),
    ('future', 'Wide landscape, distant rival mountain stronghold high on a craggy summit outlined against the cold moonlit night, rain and mist. Ancient China.', 'w', None),
    ('optimist', HALL+GROUP+'One elder raises his index finger with a confident smile.', 'p', 'elders'),
    ('poetry', 'Ancient Chinese ink brush on a wooden desk beside an unfurled paper scroll and a lit oil lamp. Extreme close up. Shallow depth of field.', 'w', None),
    ('last', HALL+CHIEF+'Wide shot. The chief walks out through an ornate doorway as the elders in white whisper in the foreground.', 'w', 'prayer'),
    ('listen', HALL+CHIEF+'Show the same middle aged man listening in profile, eyes open. Portrait.', 'p', 'prayer'),
    ('rest', HALL+CHIEF+'Wide shot of the same clan chief standing addressing the elders in white, his fist raised to his mouth to cough.', 'w', 'prayer'),
    ('glance', HALL+GROUP+'The two elders suddenly turn to look at each other in shock.', 'p', 'elders'),
    ('scheme', HALL+GROUP+'Tight detail of an old man clasping his hands behind his back inside long white sleeves, back view.', 'p', 'elders'),
    ('warn', HALL+CHIEF+'Close up of same chief now stern and frowning as he admonishes the elders.', 'p', 'prayer'),
    ('reply', HALL+GROUP+'Two white robed men standing, bowing their heads respectfully with hands clasped at chest height.', 'p', 'elders'),
    ('scatter', HALL+GROUP+'Wide shot of the elders in white walking away from each other down different corridors, seen from behind.', 'w', 'elders'),
    ('alone', HALL+CHIEF+'Distant full length rear shot of this man alone at the end of a long deserted timber corridor walking toward a moonlit window, midnight.', 'w', 'prayer'),
    ('altar', HALL+'Detail of three tiers of black ancestral tablets on a tall altar and billowing incense smoke from a copper censer, warm candlelight.', 'p', None),
]


@render_stage(tuple(STYLE+desc for _,desc,_,_ in SHOTS))
def main():
    board = Storyboard.model_validate_json((PLAN/'storyboard.json').read_text())
    with Store(OUT/'reverend-insanity-ch1.db') as store:
        verify_source(board, store, OUT, json.loads((PLAN/'storyboard.meta.json').read_text()))
        reason = unlocked_reason(store, board.novel_id)
        if reason:
            raise RuntimeError(reason)
    ART.mkdir(exist_ok=True)
    for start in range(0, len(SHOTS), 3):
        rows = []
        for i, (name, desc, shape, ref) in enumerate(SHOTS[start:start+3], start):
            path = ART/f'{name}.png'
            w,h = (960,544) if shape == 'w' else (640,800)
            row = dict(panel_id=name, prompt=STYLE+desc, protected={'scene':desc}, width=w, height=h,
                       output_path=str(path), seed=7012+i, references=([str(OUT/'novels/RI/adaptations/ch1/v2/images/0006.png')] if ref=='6' else [str(ART/f'{ref}.png')] if ref else []))
            record = ART/f'{name}.json'
            if record.exists():
                prev = json.loads(record.read_text())
                if prev['request'] != row or prev['receipt']['sha256'] != hashlib.sha256(path.read_bytes()).hexdigest():
                    raise ValueError(name)
                continue
            rows.append(row)
        if rows:
            receipts, gpu = _render(rows, 'klein')
            for row, receipt in zip(rows, receipts, strict=True):
                (ART/(row['panel_id']+'.json')).write_text(json.dumps(dict(request=row,receipt=receipt,gpu=gpu),indent=2))


if __name__ == '__main__':
    main()
