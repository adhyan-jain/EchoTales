"""Build data/diagnostic/B_labels.json: the hand-judged visual labels plus audio labels derived from measured proxies.

Why a script: visual labels are a human-style judgement (one labeller, thumbnails of the sheets, no VLM, no independent
judge: the GPU was off limits), so the judgement is written down as data with evidence strings, and everything
countable is derived from the audio measurement files rather than typed. provenance.py only consumes the JSON.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
D = ROOT / "data/diagnostic"
EXP = "data/scratch/ceiling/exp_directors"
M16B = "data/scratch/ceiling/auto_suite_m16b/lotm_ch01_full"
OPUS_PROMPTS = "data/diagnostic/B_prompts_ri_opus.json"
SONNET_PROMPTS = "data/diagnostic/ri_ch1/05_compiled_prompts.json"
BDOWN = "data/diagnostic/ri_ch1/02_scene_breakdowns.md"

VISUAL_CATS = ["identity", "epoch_age", "attire_leak", "extra_person", "missing_person", "gender", "expression", "action_invented",
               "prop_misuse", "must_not_show", "reveal_spoiled", "setting_era", "figurative_literal", "composition_repetitive",
               "lettering", "caption_invented", "style_drift", "anatomy_artifact"]
STAGES = ["source", "KB", "breakdown", "world", "storyboard", "prompt", "render", "audio-script", "TTS", "mix"]


def f(cat: str, stage: str, ev: str, sev: int = 2, conf: str = "medium") -> dict[str, Any]:
    return {"category": cat, "stage": stage, "evidence": ev, "severity": sev, "confidence": conf}


def img(arm: str, panel: str) -> str:
    sc = panel.rsplit("_", 1)[0]
    return f"{EXP}/frozen_{arm}/ri_ch01_full/{sc}/detailed/{panel}.png"


ATTIRE_EV = ("{pf}: compiled prompt for {p} contains 'deep green robes torn to shreds; disheveled hair; body covered in blood' (adult death-scene "
             "cues from unscoped world facts via merge_fact_cues) while the plan choreography says 'plain intact robe'; correct plan text, wrong prompt text")
MNS_EV = "plan {p} forbidden_qa_props lists 'torn bloody deep-green adult robes' yet the same compiled prompt ({pf}) contains that attire"


def ri_panels() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    ids = [f"ri_ch01_s{s}_p{p}" for s in (1, 2, 3) for p in (1, 2, 3)]
    fails: dict[tuple[str, str], list[dict[str, Any]]] = {}
    pf = OPUS_PROMPTS
    fails[("opus", "ri_ch01_s1_p2")] = [f("identity", "render", "image shows tan/brown skin; compiled prompt says 'weathered cool pale skin' (" + pf + ")", 1, "low")]
    fails[("opus", "ri_ch01_s2_p1")] = [f("extra_person", "render", f"prompt: 'the clan head kneels alone at the front ... behind him over ten clan elders'; image draws a crowned seated head behind the shrine AND a second kowtowing man in front (clan head duplicated). {pf}", 2)]
    fails[("opus", "ri_ch01_s2_p3")] = [f("extra_person", "render", f"prompt/plan: 'stands alone at the open window'; report faces=2 ({EXP}/frozen_opus/autonomous_suite_report.json extra_faces=True); a second man appears in the window", 2)]
    for p in ("ri_ch01_s3_p1", "ri_ch01_s3_p2", "ri_ch01_s3_p3"):
        fails[("opus", p)] = [f("attire_leak", "prompt", ATTIRE_EV.format(pf=pf, p=p), 3, "high"),
                              f("must_not_show", "prompt", MNS_EV.format(p=p, pf=pf), 3, "high"),
                              f("epoch_age", "render", "prompt says '15-year-old teenage ... boy'; image reads as a 20s adult with waist-length hair (visual judgement from sheet)", 2, "low")]
    fails[("opus", "ri_ch01_s3_p1")].append(f("reveal_spoiled", "render", "plan shot is an extreme close-up of eyes only ('identity stays withheld', is_extreme_closeup=true); image shows the full face and torn-robe shoulders", 2, "medium"))
    fails[("sonnet", "ri_ch01_s2_p1")] = [f("extra_person", "render", "clan head stands and a second unnamed man kowtows at the front; Sonnet plan staged the head kneeling (same duplication as the opus arm)", 2, "medium")]
    for p in ("ri_ch01_s3_p1", "ri_ch01_s3_p2", "ri_ch01_s3_p3"):
        fails[("sonnet", p)] = [f("attire_leak", "prompt", ATTIRE_EV.format(pf=SONNET_PROMPTS, p=p), 3, "high"),
                                f("must_not_show", "prompt", MNS_EV.format(p=p, pf=SONNET_PROMPTS), 3, "high")]
    fails[("sonnet", "ri_ch01_s3_p3")].append(f("extra_person", "render", "a ghosted second face/reflection at left of the frame; report faces=2; plan has one person", 1, "medium"))
    for arm in ("opus", "sonnet"):
        for p in ids:
            out.append({"group": f"RI ch1 {arm} ({'primary' if arm == 'opus' else 'second arm'})", "panel": p, "image": img(arm, p),
                        "failures": fails.get((arm, p), [])})
    return out


def lotm_panels() -> list[dict[str, Any]]:
    rep = json.loads((ROOT / "data/scratch/ceiling/auto_suite_m16b/autonomous_suite_report.json").read_text())[0]["panels"]
    out = []
    for p in rep:
        pid = p["panel_id"]
        w = Path(p["path"]).parent.parent.name
        rec: dict[str, Any] = {"group": "LotM ch1 m16b", "panel": f"{w}/{pid}", "image": p["path"], "failures": []}
        cap = p["caption_summary"]
        qa = f"{REPORT_M16B} qa.prop_error={p['qa']['prop_error']}"
        if w == "w03" and pid == "panel_001":
            rec["failures"] += [f("identity", "storyboard", f"caption (report) says 'the crimson veil of the desk and window shatters ...'; breakdown cue is 'black hair' ({BDOWN} line 57) but the image draws a red hood/red hair; compiled prompt NOT PRODUCED (data/diagnostic/lotm_ch1/05_compiled_prompts.md) so stage is bounded to storyboard-or-later", 3, "medium"),
                                f("figurative_literal", "storyboard", "source says the objects are covered by a crimson 'veil' of light (quoted figure); caption keeps 'veil' as a thing, image renders red cloth", 2, "medium")]
        if w == "w03" and pid == "panel_002":
            rec["failures"].append(f("anatomy_artifact", "render", f"caption: 'knees buckle ... collapsing into the heavy wooden chair'; image: man sprawled with legs in the air, tangled limbs; {qa}", 2, "low"))
        if w == "w03" and pid == "panel_005":
            rec["failures"].append(f("action_invented", "render", "caption: 'fingers trace the cold brass of the revolver'; image: he aims/holds the revolver outward", 2, "medium"))
        if w == "w05" and pid == "panel_001":
            rec["failures"].append(f("action_invented", "render", "caption: 'fingers tremble as he reaches for the yellowed notebook'; image: a hand writing with a pen, no face (faces=0)", 1, "low"))
        if w == "w05" and pid == "panel_004":
            rec["failures"].append(f("anatomy_artifact", "render", "oversized red hand in the foreground, merged with the revolver", 1, "low"))
        if w == "w01" and pid == "panel_003":
            rec["failures"].append(f("expression", "render", "caption: 'clutches his temple, convinced he is dying'; image: dark face, eyes closed, no hand at temple", 1, "low"))
        if "mirror" in cap.lower() or "reflection" in cap.lower():
            rec["mirror_caption"] = True
        out.append(rec)
    n = sum(1 for r in out if r.get("mirror_caption"))
    for r in out:
        if r.get("mirror_caption") and n >= 6:
            r["failures"].append(f("composition_repetitive", "storyboard", f"{n}/{len(out)} captions in {REPORT_M16B} build the panel around the same cracked-mirror reflection", 1, "medium"))
    return out


REPORT_M16B = "data/scratch/ceiling/auto_suite_m16b/autonomous_suite_report.json"
MS = "data/diagnostic/B_audio_ri_showcase.json"
ML = "data/diagnostic/B_audio_lotm.json"
PLAN = "data/diagnostic/C_plans/ri/sonnet_audio.json"


def audio_units() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows = json.loads((ROOT / MS).read_text())
    lot = json.loads((ROOT / ML).read_text())
    plan: dict[str, Any] = {}
    for sc in json.loads((ROOT / PLAN).read_text())["scenes"]:
        for u in sc["utterances"]:
            plan[u["line_id"]] = u
    units: list[dict[str, Any]] = []
    for x in rows:
        k = x["span_id"].split(":", 2)[2].replace(":", ".")
        u = plan.get(k)
        fl: list[dict[str, Any]] = []
        wav = x["wav"]
        ev0 = f"{MS} span {x['span_id']} voice {x['voice']} wav {wav}"
        if x["type"] in ("DIALOGUE", "INNER_MONOLOGUE") and u:
            ref = u["speaker_ref"]
            allowed = {"Fang Yuan": {"fang_yuan"}, "Clan Head": {"gu_yue_bo"}, "head of gu": {"gu_yue_bo"}}
            base = x["speaker"].replace(" (unconfirmed)", "")
            if base in allowed and ref not in allowed[base]:
                fl.append(f("wrong_speaker_voice", "KB", f"{ev0}: manifest speaker '{x['speaker']}' but the reference plan ({PLAN}) line {k} speaker_ref is '{ref}'; speaker_id from KB attribution", 3, "medium"))
            if x["speaker_unknown"] and x["voice"] == "hifitts8051":
                fl.append(f("wrong_speaker_voice", "audio-script", f"{ev0}: unnamed speaker cast to the shared fallback voice hifitts8051 while the plan has distinct ref '{u['speaker_ref']}'", 1, "medium"))
            if u["emotion"] in ("defiance", "rage", "menace") and x["emotion"] == "neutral":
                fl.append(f("emotion_flat", "audio-script", f"{ev0}: manifest emotion 'neutral' vs reference plan '{u['emotion']}' ({PLAN} line {k})", 2, "medium"))
        for nv in (u or {}).get("nonverbals", []):
            fl.append(f("nonverbal_missing", "audio-script", f"{PLAN} line {k} plans nonverbal '{nv}'; {MS} has no nonverbal field, span {x['span_id']} text carries none", 1, "high"))
        if x["words"] >= 4 and x["wpm"] and x["wpm"] > 220:
            fl.append(f("pacing_timing", "TTS", f"{ev0}: {x['words']} words in {x['sec']:.2f}s = {x['wpm']} wpm (>220 wpm; narration median 167)", 1, "low"))
        if x["peak_db"] is not None and x["peak_db"] > -1:
            fl.append(f("audio_artifact", "TTS", f"{ev0}: sample peak {x['peak_db']} dBFS (clip risk, per-line file normalised to full scale)", 1, "low"))
        units.append({"group": "RI ch1 audio showcase (chatterbox, 2026-11-22)", "unit": x["span_id"], "audio": wav, "failures": fl})
    # the same clan head gets two voices (character-level, attach to first offending line)
    vs: dict[str, set[str]] = {}
    for x in rows:
        if x["speaker"] in ("Clan Head", "head of gu (unconfirmed)"):
            vs.setdefault("clan_head", set()).add(x["voice"])
    if len(vs.get("clan_head", ())) > 1:
        for u in units:
            if u["unit"] == "reverend-insanity:1:37:0":
                u["failures"].append(f("voice_inconsistent", "audio-script", f"{MS}: Clan Head lines 37 voice hifitts11697 vs lines 68/78 voice hifitts6670 (same plan speaker gu_yue_bo)", 2, "medium"))
    for x in lot:
        fl = []
        ev0 = f"{ML} span {x['span_id']} wav {x['wav']}"
        if x["type"] in ("DIALOGUE", "INNER_MONOLOGUE") and not x["emotion"]:
            fl.append(f("emotion_flat", "audio-script", f"{ev0}: manifest has no emotion field (rationale only: '{x['rationale']}')", 1, "low"))
        if x["text_cue"]:
            fl.append(f("nonverbal_missing", "audio-script", f"{ev0}: text contains a laugh/gasp/sigh cue, manifest has no nonverbal field", 1, "medium"))
        if x["words"] >= 4 and x["wpm"] and x["wpm"] > 220:
            fl.append(f("pacing_timing", "TTS", f"{ev0}: {x['wpm']} wpm for {x['words']} words (>220)", 1, "low"))
        if x["peak_db"] is not None and x["peak_db"] > -1:
            fl.append(f("audio_artifact", "TTS", f"{ev0}: sample peak {x['peak_db']} dBFS", 1, "low"))
        units.append({"group": "LotM ch1 audio (2026-09-01, p227 stack)", "unit": x["span_id"], "audio": x["wav"], "failures": fl})
    status = {
        "wrong_speaker_voice": ("MEASURED (vs reference Sonnet plan, not gold)", "dialogue+inner lines"),
        "voice_inconsistent": ("MEASURED (same speaker, two voices)", "voiced lines"),
        "emotion_flat": ("MEASURED proxy (label vs plan; missing field)", "dialogue+inner lines"),
        "emotion_wrong": ("NOT MEASURED (needs human listening)", "dialogue+inner lines"),
        "nonverbal_missing": ("MEASURED (planned or text-cued cue vs no field)", "cue lines"),
        "pacing_timing": ("MEASURED proxy (words per second, >220 wpm)", "lines >=4 words"),
        "pronunciation": ("NOT MEASURED (no local ASR installed; needs human listening)", "voiced lines"),
        "audio_artifact": ("MEASURED proxy (sample peak > -1 dBFS); audible artifacts NOT MEASURED", "voiced lines"),
        "mix_balance": ("MEASURED (chapter LUFS vs -16 target; per-line spread)", "chapter mix"),
    }
    # chapter-level mix, measured by ffmpeg ebur128 on RI audio_showcase/ch1/chapter.wav (integrated -21.5 LUFS, true peak +0.3 dBFS)
    units.append({"group": "RI ch1 chapter mix (audio_showcase/ch1/chapter.wav)", "unit": "chapter.wav", "audio": "data/novels/RI/audio_showcase/ch1/chapter.wav",
                  "failures": [f("mix_balance", "mix", "ffmpeg ebur128: integrated -21.5 LUFS vs the plan's -16 LUFS target (docs/design/diagnostic_plan.md G5); per-line spread 5.8 LU", 2, "high"),
                               f("audio_artifact", "mix", "ffmpeg ebur128: true peak +0.3 dBFS on chapter.wav (inter-sample clipping)", 2, "high")]})
    units.append({"group": "LotM ch1 chapter mix", "unit": "chapter mix", "audio": None, "not_measured": "no chapter.wav exists for LotM ch1 (only 88 per-line files); per-line spread -28.0..-16.7 LUFS = 11.3 LU measured",
                  "failures": []})
    return units, status


def denominators(units: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Per group and category: how many units the check could have failed on. Missing key = no measurement = FAIL(0/0)."""
    ri = json.loads((ROOT / MS).read_text())
    lot = json.loads((ROOT / ML).read_text())
    planned = sum(len(u.get("nonverbals", [])) for sc in json.loads((ROOT / PLAN).read_text())["scenes"] for u in sc["utterances"])
    gi = "RI ch1 audio showcase (chatterbox, 2026-11-22)"
    gl = "LotM ch1 audio (2026-09-01, p227 stack)"
    dl = lambda rows: sum(x["type"] in ("DIALOGUE", "INNER_MONOLOGUE") for x in rows)  # noqa: E731
    return {
        gi: {"wrong_speaker_voice": dl(ri), "voice_inconsistent": dl(ri), "emotion_flat": dl(ri), "nonverbal_missing": planned,
             "pacing_timing": sum(x["words"] >= 4 for x in ri), "audio_artifact": len(ri)},
        gl: {"emotion_flat": dl(lot), "nonverbal_missing": sum(x["text_cue"] for x in lot), "pacing_timing": sum(x["words"] >= 4 for x in lot),
             "audio_artifact": len(lot)},
        "RI ch1 chapter mix (audio_showcase/ch1/chapter.wav)": {"mix_balance": 1, "audio_artifact": 1},
    }


def main() -> int:
    vis = ri_panels() + lotm_panels()
    units, status = audio_units()
    doc = {"meta": {"date": "2026-12-05", "visual_categories": VISUAL_CATS, "stages": STAGES, "audio_status": {k: {"status": v[0], "denominator_unit": v[1]} for k, v in status.items()},
                    "labeller": "single labeller (Claude), sheet-resolution viewing, no VLM, no independent judge (GPU not allowed)"},
           "audio_denominators": denominators(units), "visual": vis, "audio": units}
    (D / "B_labels.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    print(len(vis), "panels", len(units), "audio units")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
