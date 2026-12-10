"""Synthetic labelled suite for the generic frame segmenter (replan Phase D gate, R039).

All text is invented (invented names, no source-novel vocabulary). Two splits: `DEV` was used while writing the cues;
`HOLDOUT` was written after the cues were frozen and is scored once, so its numbers are the honest ones. Gold is one
(frame, first_block, last_block) triple per frame run; everything else is PRIMARY. Negatives (empty gold) are chapters
that contain the cue words without the frame.

Gate: micro run-level precision >= 0.9 over the suite, else `frame_segmentation` stays False.
Run: python scripts/eval/frame_suite.py [--out data/eval/replan/frame_suite.json]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from echotales.core.enums import BlockType, FrameType
from echotales.core.models import Block, Chapter
from echotales.pipeline.segment.detect import segment_chapter
from echotales.pipeline.segment.frames import apply_frames

SYS = "\x00sys:"  # prefix marking a SYSTEM_WINDOW block


def _chapter(case_id: str, texts: list[str]) -> Chapter:
    blocks = []
    for i, t in enumerate(texts):
        if t.startswith(SYS):
            blocks.append(Block(index=i, block_type=BlockType.SYSTEM_WINDOW, text=t[len(SYS):]))
        else:
            quoted = t.strip()[:1] in "\"“‘"
            blocks.append(Block(index=i, block_type=BlockType.DIALOGUE if quoted else BlockType.PROSE, text=t))
    return Chapter(novel_id=f"suite-{case_id}", number=1, title="t", source_href="x", blocks=blocks)


F = FrameType
_walk = "Tessaly walked along the quay while the gulls wheeled over the empty fish market."
_talk = "Orrin kept his eyes on the water and said nothing for a long while."
_fill = [
    "The lamp on the desk guttered, and Mirelle pushed it closer to the map.",
    "Outside, the cart wheels rattled over the cobbles toward the lower gate.",
    "Kaden counted the coins twice and then slid them into his coat.",
]


def _pad(*mid: str, n: int = 2) -> list[str]:
    return list(_fill[:n]) + list(mid) + list(_fill[:n])


# (id, blocks, gold[(frame, lo, hi)])
DEV: list[tuple[str, list[str], list[tuple[FrameType, int, int]]]] = [
    # ---- system messages
    ("sys1", [_walk, SYS + "[Quest updated: reach the lower gate]", _talk], [(F.SYSTEM_MESSAGE, 1, 1)]),
    ("sys2", [_walk, SYS + "Name: Tessaly\nLevel: 4\nStamina: 31/40", SYS + "Skill: Quiet Step", _talk], [(F.SYSTEM_MESSAGE, 1, 2)]),
    ("sys3", [_walk, "[Warning: the bridge ahead is unstable]", _talk], [(F.SYSTEM_MESSAGE, 1, 1)]),
    ("sys4", [_talk, "【Notice: the guild hall closes at dusk】", _walk], [(F.SYSTEM_MESSAGE, 1, 1)]),
    ("sys5", [_walk, "<Incoming call from the harbour office>", _talk], [(F.SYSTEM_MESSAGE, 1, 1)]),
    ("sys6", [_walk, "[Ding! Reputation increased]", "[Ding! Title acquired: Quayside Walker]", _talk], [(F.SYSTEM_MESSAGE, 1, 2)]),
    # ---- letters
    ("let1", _pad("Dear Mirelle,", "The harvest was thin this year, and father has taken to sitting by the window.", "I hope the city treats you kindly.", "Yours faithfully,", "Orrin"), [(F.LETTER, 2, 6)]),
    ("let2", _pad("My dearest Kaden,", "I write from the ferry, where the wind is fierce and the tea is worse.", "Sincerely,", "Tessaly"), [(F.LETTER, 2, 4)]),
    ("let3", _pad("Dear Captain Brandt,", "The cargo has been counted and found short by nine crates.", "Please advise.", "Respectfully,"), [(F.LETTER, 2, 5)]),
    ("let4", _pad("The note read:", "“Meet me at the lower gate before the bells. Come alone.”"), [(F.LETTER, 3, 3)]),
    ("let5", _pad("Mirelle unfolded the message and read what he had wrote:", "“I cannot stay. Forgive me, and do not follow.”"), [(F.LETTER, 3, 3)]),
    ("let6", _pad("Dear Tessaly, I trust this finds you well and that the roof has been mended.", "Nothing here has changed, and the dog still waits at the gate.", "Love always,", "Kaden"), [(F.LETTER, 2, 5)]),
    ("let7", _pad("To whom it may concern,", "This certifies that the bearer has paid the toll in full.", "Faithfully,", "The Toll Warden"), [(F.LETTER, 2, 5)]),
    # ---- diary
    ("dia1", _pad("March 4th", "I could not sleep. My hands still smell of the tannery.", "I think I will leave at first light.", "March 5th", "I did not leave. I told myself the rain was too heavy."), [(F.DIARY, 2, 4), (F.DIARY, 5, 6)]),
    ("dia2", _pad("Day 12", "My supplies are low and I have started rationing the dried fish.", "I miss the sound of the market."), [(F.DIARY, 2, 4)]),
    ("dia3", _pad("Tuesday", "I met the new surveyor today. I did not like him.", "He asked too many questions about the quay."), [(F.DIARY, 2, 4)]),
    ("dia4", _pad("Her diary entry read:", "“I am afraid of the water, and I cannot tell anyone why.”"), [(F.DIARY, 3, 3)]),
    ("dia5", _pad("14 June", "My knee is worse. I walked to the chapel anyway, and I lit one candle for my brother."), [(F.DIARY, 2, 3)]),
    # ---- documents
    ("doc1", _pad("The notice on the door read:", "“Closed by order of the harbour council until further notice.”"), [(F.DOCUMENT, 3, 3)]),
    ("doc2", _pad("The inscription on the stone said:", "“Here lies the last toll keeper, who counted every coin and trusted none.”"), [(F.DOCUMENT, 3, 3)]),
    ("doc3", _pad("The report stated:", "“Nine crates missing; the seal on the eastern door was broken from within.”"), [(F.DOCUMENT, 3, 3)]),
    ("doc4", _pad("The poster ran:", "“Wanted for questioning: a man in a grey coat, last seen near the lower gate.”"), [(F.DOCUMENT, 3, 3)]),
    # ---- dream / vision / memory
    ("dre1", [_walk, "His vision blurred, and the quay folded away like paper.", "A pale house stood in a field of ash, and a child sat on its step.", "The child did not look up when he called.", "The house burned without sound, and the ash rose.", "He awoke with the taste of smoke in his mouth.", _talk], [(F.DREAM, 1, 5)]),
    ("dre2", [_talk, "Mirelle fell into a dream where the corridors had no ends.", "She walked past doors that breathed.", "At the last door a voice she knew counted backwards.", "She woke up in the dark with her heart pounding.", _walk], [(F.DREAM, 1, 4)]),
    ("dre3", [_walk, "The scene before her shifted, and the market was full of silent buyers.", "Each held a lantern and none cast a shadow.", "They parted as one, and a long table waited at the end.", "Then the dream faded, and she was holding the same cold cup.", _talk], [(F.DREAM, 1, 4)]),
    ("vis1", [_walk, "A vision appeared before Kaden, bright and unsteady.", "He saw a bridge giving way under a column of carts.", "He saw the river take them, one after another.", "The vision faded, and the quay was quiet again.", _talk], [(F.VISION, 1, 4)]),
    ("vis2", [_talk, "She saw a vision of the harbour under water.", "The masts stood like reeds, and the bells rang far below.", "Gulls crossed the drowned roofs without a sound.", "The vision cleared as suddenly as it had come.", _walk], [(F.VISION, 1, 4)]),
    ("mem1", [_walk, "Years ago, Orrin had crossed this same quay with his father.", "They had carried salt in grey sacks and said little.", "His father had stopped here and pointed at a ship he never named.", "The memory faded, and the quay was only a quay again.", _talk], [(F.MEMORY, 1, 4)]),
    ("mem2", [_talk, "Back then, Tessaly had believed the lamps burned on their own.", "She had followed the lamplighter one evening and learned otherwise.", "He had laughed and given her a spare wick.", "Returning to the present, she found the lamp had long gone out.", _walk], [(F.MEMORY, 1, 4)]),
    ("mem3", [_walk, "Thinking back, Kaden recalled that winter on the northern road.", "The inn had been full and they had slept in the stable.", "His brother had sung until the horses settled.", "He snapped out of it when the kettle began to whistle.", _talk], [(F.MEMORY, 1, 4)]),
    # ---- divination / prediction
    ("div1", _pad("The seer studied the ashes and said that the river will turn against the town before the thaw."), [(F.DIVINATION, 2, 2)]),
    ("div2", _pad("The fortune teller turned the third card and told him he would lose a brother and shall gain a debt."), [(F.DIVINATION, 2, 2)]),
    ("div3", _pad("The oracle said the child will carry the bell to the northern gate."), [(F.DIVINATION, 2, 2)]),
    ("div4", _pad("The astrologer read the sky and declared the council will fall within the year."), [(F.DIVINATION, 2, 2)]),
    ("pre1", _pad("The harbour clerk predicted that the fleet will return within the week."), [(F.PREDICTION, 2, 2)]),
    ("pre2", _pad("The old sailors foretold that the winter will be long and that the ice shall reach the quay."), [(F.PREDICTION, 2, 2)]),
    ("pre3", _pad("The surveyor forecast that the bridge will fail before the next harvest."), [(F.PREDICTION, 2, 2)]),
    # ---- hypothetical / counterfactual
    ("hyp1", _pad("Imagine that the gate had never been built, and the whole town spilled to the sea.", n=1), [(F.HYPOTHETICAL, 1, 1)]),
    ("hyp2", _pad("Suppose the council refused the toll and the carters simply went around.", n=1), [(F.HYPOTHETICAL, 1, 1)]),
    ("hyp3", _pad("What if the lamps had been lit an hour earlier, and nobody had gone to the shore?", n=1), [(F.HYPOTHETICAL, 1, 1)]),
    ("cf1", _pad("If Kaden had stayed on the quay that night, the cargo would have been saved.", n=1), [(F.COUNTERFACTUAL, 1, 1)]),
    ("cf2", _pad("If she had taken the earlier ferry, she would never have met the surveyor.", n=1), [(F.COUNTERFACTUAL, 1, 1)]),
    ("cf3", _pad("If the bell had rung on time, the carts would have cleared the bridge.", n=1), [(F.COUNTERFACTUAL, 1, 1)]),
    # ---- embedded story / legend / nested quotation
    ("sto1", _pad("The old carter began his story:", "“Once upon a time a toll keeper loved a river more than his wife.", "“Every night he fed it a coin, and every morning it gave him a fish.", "“One day the river asked for more, and he had nothing left to give.”"), [(F.EMBEDDED_STORY, 3, 5)]),
    ("sto2", _pad("“Once upon a time there was a lamp that refused to burn,” the lamplighter said, smiling."), [(F.EMBEDDED_STORY, 2, 2)]),
    ("sto3", _pad("She told the children a tale:", "“A fox once stole the moon and hid it in a well. The villagers lowered a bucket and pulled up only water.”"), [(F.EMBEDDED_STORY, 3, 3)]),
    ("leg1", _pad("“Long ago, there was a tower here that counted the tides,” Orrin said. “The legend goes that it still does.”"), [(F.LEGEND, 2, 2)]),
    ("leg2", _pad("“It is said that the bell was cast from a thousand spoons,” Mirelle murmured, “and that it rings by itself in storms.”"), [(F.LEGEND, 2, 2)]),
    ("nest1", _pad("“He turned to me and said, ‘You will never reach the gate before the bells,’ and then he laughed,” Kaden told them."), [(F.DIALOGUE, 2, 2)]),
    ("nest2", _pad("“And she told them, ‘I am not afraid of the dark any longer,’ though her hands shook,” Orrin said."), [(F.DIALOGUE, 2, 2)]),
    # ---- nested frames
    ("nst1", [_walk, "His vision blurred, and the quay folded away like paper.", "Dear Mirelle,", "The house is quiet and the ash has stopped falling.", "Yours faithfully,", "A voice read it aloud and the child nodded.", "He awoke with the taste of smoke in his mouth.", _talk], [(F.DREAM, 1, 6), (F.LETTER, 2, 4)]),
    ("nst2", [_walk, "She saw a vision of the harbour under water.", "A sign on the drowned door read:", "“Closed by order of the sea.”", "The vision cleared as suddenly as it had come.", _talk], [(F.VISION, 1, 4), (F.DOCUMENT, 3, 3)]),
    # ---- negatives (cue words without the frame)
    ("neg1", [_walk, "“Dear me,” said Orrin, “is that the time?”", _talk], []),
    ("neg2", [_walk, "She wrote slowly, and the ink pooled where she hesitated.", "Kaden watched her from the doorway.", _talk], []),
    ("neg3", [_walk, "The system was old, and the harbour clerks distrusted it.", "[1]", _talk], []),
    ("neg4", [_walk, "Monday was always the worst day for the carters, and Tuesday was only a little better.", _talk], []),
    ("neg5", [_walk, "The fortune teller sat by the gate all afternoon and sold nothing.", _talk], []),
    ("neg6", [_walk, "He dreamed of being a captain, though he had never left the harbour.", "That was his dream job, he liked to say, and he said it often.", _talk], []),
    ("neg7", [_walk, "“Years ago I would have run,” Orrin said. “Now I sit.”", "Kaden did not answer.", _talk], []),
    ("neg8", [_walk, "She read the letter twice and put it in her sleeve without a word.", _talk], []),
    ("neg9", [_walk, "“I will not go,” said Mirelle. “You will see.”", "“We shall see,” Kaden replied.", _talk], []),
    ("neg10", [_walk, "The weather forecast was never reliable on the coast.", "Tessaly packed an oilskin anyway.", _talk], []),
    ("neg11", [_walk, "He imagined the gate closing behind him and felt strangely light.", _talk], []),
    ("neg12", [_walk, "The doctor said, “If you had come sooner, we could have helped.”", _talk], []),
    ("neg13", [_walk, "“I told him, I don't care,” Kaden said. “He said, you will.”", _talk], []),
    ("neg14", [_walk, "Sincerely, nobody believed the clerk, who was forever predicting rain.", _talk], []),
    ("neg15", [_walk, "Orrin recalled that the gate had been painted green, though he could not say when.", _talk, "The gate was grey now."], []),
    ("neg16", [_walk, "The council read the report and shelved it.", "“Nobody will read it twice,” Mirelle muttered.", _talk], []),
    ("neg17", [_walk, "Warning signs lined the bridge, and Tessaly ignored them all.", _talk], []),
    ("neg18", [_walk, "I could not say how long she stood there, or what she was waiting for.", _talk], []),
    ("neg19", [_walk, "The old story of the tower was told differently in every tavern.", _talk], []),
    ("neg20", [_walk, "<b>", _talk], []),
]

# Written after the cues were frozen; scored once. Different surface forms on purpose.
HOLDOUT: list[tuple[str, list[str], list[tuple[FrameType, int, int]]]] = [
    ("h_let1", _pad("Dearest Orla,", "The mill has stopped and the miller swears the river is to blame.", "I will write again when the roads dry.", "Affectionately,", "Ivo"), [(F.LETTER, 2, 6)]),
    ("h_let2", _pad("The telegram read:", "“Arriving tomorrow. Hold the room.”"), [(F.LETTER, 3, 3)]),
    ("h_let3", _pad("Dear Sir,", "I regret to inform you that the shipment has been delayed.", "Kind regards,", "H. Venn"), [(F.LETTER, 2, 5)]),
    ("h_dia1", _pad("Thursday, June 9th", "I found the key under the loose stair. I have told no one.", "I will try the cellar door tomorrow."), [(F.DIARY, 2, 4)]),
    ("h_dia2", _pad("Entry 7", "My cough is back, and I cannot hear the bells over it."), [(F.DIARY, 2, 3)]),
    ("h_doc1", _pad("The plaque read:", "“Erected in memory of the drowned of the autumn flood.”"), [(F.DOCUMENT, 3, 3)]),
    ("h_doc2", _pad("The newspaper declared:", "“Ferry service suspended; no date for resumption.”"), [(F.DOCUMENT, 3, 3)]),
    ("h_sys1", [_walk, SYS + "[Task complete: deliver the parcel]", _talk], [(F.SYSTEM_MESSAGE, 1, 1)]),
    ("h_sys2", [_walk, "[Alert: unknown presence detected near the east wall]", _talk], [(F.SYSTEM_MESSAGE, 1, 1)]),
    ("h_dre1", [_walk, "He fell into a dream of long grey stairs.", "Each step turned to sand beneath him.", "At the top, a door stood open on nothing.", "He awoke and the lamp was still burning.", _talk], [(F.DREAM, 1, 3)]),
    ("h_vis1", [_walk, "In her mind's eye the tower stood whole again.", "Every window was lit and every stair was crowded.", "She watched the crowd turn to face the sea.", "The vision ended, and only the ruin remained.", _talk], [(F.VISION, 1, 4)]),
    ("h_mem1", [_walk, "Many years ago, Ivo had rowed this channel in a borrowed boat.", "He had been afraid of the dark water and had pretended otherwise.", "Nobody had noticed except the ferryman.", "Back in the present, he shipped the oars and listened.", _talk], [(F.MEMORY, 1, 4)]),
    ("h_div1", _pad("The soothsayer cast the bones and said the harvest will fail in the second year."), [(F.DIVINATION, 2, 2)]),
    ("h_pre1", _pad("The pilots predicted that the channel will silt up by spring."), [(F.PREDICTION, 2, 2)]),
    ("h_hyp1", _pad("Imagine a town where nobody ever lied, and what the market would look like.", n=1), [(F.HYPOTHETICAL, 1, 1)]),
    ("h_cf1", _pad("If the miller had listened, the wheel would have been saved.", n=1), [(F.COUNTERFACTUAL, 1, 1)]),
    ("h_sto1", _pad("The ferryman told them a story:", "“A heron once swallowed a lantern and walked the marsh for a hundred nights.”"), [(F.EMBEDDED_STORY, 3, 3)]),
    ("h_leg1", _pad("“Long ago, there was a well here that answered questions,” Ivo said, “but only the ones nobody asked.”"), [(F.LEGEND, 2, 2)]),
    ("h_nest1", _pad("“She said, ‘I have never seen the sea before today,’ and then she wept,” Orla told them."), [(F.DIALOGUE, 2, 2)]),
    ("h_neg1", [_walk, "“Dear Ivo, are you listening?” Orla asked.", _talk], []),
    ("h_neg2", [_walk, "He wrote his name in the margin and moved on.", _talk], []),
    ("h_neg3", [_walk, "Friday market was crowded and the stalls ran to the water.", _talk], []),
    ("h_neg4", [_walk, "The seer in the old stories always spoke in riddles, Ivo thought.", _talk], []),
    ("h_neg5", [_walk, "“Imagine my surprise,” said Orla dryly.", _talk], []),
    ("h_neg6", [_walk, "The ferry will leave at noon, the sign says.", _talk], []),
    ("h_neg7", [_walk, "She remembered the song but not the words.", "Ivo hummed it anyway.", _talk], []),
    ("h_neg8", [_walk, "The tower was said to count the tides, though nobody had checked.", _talk], []),
    ("h_neg9", [_walk, "I think therefore I row, the old boatman liked to say.", _talk], []),
    ("h_neg10", [_walk, "“Best wishes to your mother,” said the clerk, handing back the coins.", _talk], []),
]


def predict(case_id: str, blocks: list[str]) -> list[tuple[FrameType, int, int]]:
    ch = _chapter(case_id, blocks)
    segs = apply_frames(ch, segment_chapter(ch))
    # Pieces of one frame split by a nested child are one run. `apply_frames` names pieces `<tag><first block>` with a
    # per-run tag (`frame<k>_` / `layer`), so a run is the span of all pieces sharing (type, tag).
    spans: dict[tuple[str, str], list[int]] = {}
    for s in segs:
        if s.frame_type is F.PRIMARY:
            continue
        tag = s.id.rsplit(":", 1)[-1].rstrip("0123456789")
        key = (s.frame_type.value, tag)
        lo, hi = spans.setdefault(key, [s.offset_from, s.offset_to])
        spans[key] = [min(lo, s.offset_from), max(hi, s.offset_to)]
    return sorted(((FrameType(k[0]), v[0], v[1]) for k, v in spans.items()), key=lambda r: (r[1], r[0].value))


def _iou(a: tuple[FrameType, int, int], b: tuple[FrameType, int, int]) -> float:
    inter = max(0, min(a[2], b[2]) - max(a[1], b[1]) + 1)
    union = (a[2] - a[1] + 1) + (b[2] - b[1] + 1) - inter
    return inter / union


def score(cases: list) -> dict:
    per: dict[str, dict[str, int]] = {}
    fp_examples: list[str] = []
    fn_examples: list[str] = []
    for cid, blocks, gold in cases:
        pred = predict(cid, blocks)
        matched_gold: set[int] = set()
        for p in pred:
            hit = next((i for i, g in enumerate(gold) if i not in matched_gold and g[0] is p[0] and _iou(g, p) >= 0.5), None)
            d = per.setdefault(p[0].value, {"tp": 0, "fp": 0, "fn": 0})
            if hit is None:
                d["fp"] += 1
                fp_examples.append(f"{cid}:{p[0].value}@{p[1]}-{p[2]}")
            else:
                d["tp"] += 1
                matched_gold.add(hit)
        for i, g in enumerate(gold):
            d = per.setdefault(g[0].value, {"tp": 0, "fp": 0, "fn": 0})
            if i not in matched_gold:
                d["fn"] += 1
                fn_examples.append(f"{cid}:{g[0].value}@{g[1]}-{g[2]}")
    tp = sum(d["tp"] for d in per.values())
    fp = sum(d["fp"] for d in per.values())
    fn = sum(d["fn"] for d in per.values())
    out = {
        "cases": len(cases),
        "negatives": sum(1 for c in cases if not c[2]),
        "micro_precision": tp / (tp + fp) if tp + fp else 1.0,
        "micro_recall": tp / (tp + fn) if tp + fn else 1.0,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "per_class": {
            k: {**v, "precision": v["tp"] / (v["tp"] + v["fp"]) if v["tp"] + v["fp"] else None, "recall": v["tp"] / (v["tp"] + v["fn"]) if v["tp"] + v["fn"] else None}
            for k, v in sorted(per.items())
        },
        "false_positives": fp_examples,
        "misses": fn_examples,
    }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/eval/replan/frame_suite.json")
    args = ap.parse_args()
    res = {"dev": score(DEV), "holdout": score(HOLDOUT), "gate": "micro run-level precision >= 0.9"}
    res["gate_met_holdout"] = res["holdout"]["micro_precision"] >= 0.9
    res["gate_met_dev"] = res["dev"]["micro_precision"] >= 0.9
    Path(args.out).write_text(json.dumps(res, indent=2))
    for split in ("dev", "holdout"):
        r = res[split]
        print(f"{split}: cases={r['cases']} neg={r['negatives']} P={r['micro_precision']:.3f} R={r['micro_recall']:.3f} fp={r['fp']} fn={r['fn']}")
        for k, v in r["per_class"].items():
            p = "-" if v["precision"] is None else f"{v['precision']:.2f}"
            rc = "-" if v["recall"] is None else f"{v['recall']:.2f}"
            print(f"   {k:15s} P={p} R={rc} (tp{v['tp']} fp{v['fp']} fn{v['fn']})")
        print("   FP:", r["false_positives"])
        print("   FN:", r["misses"])


if __name__ == "__main__":
    main()
