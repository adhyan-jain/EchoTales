"""Part C2/C3 scorer. Diagnostic only. Extends exp_directors/score_text.py ideas.
Usage: python -m scripts.diagnostic.score_plans   (writes data/diagnostic/C_scores.json and prints the tables)
Every metric is reported as num/den; den==0 is printed as FAIL(0/0)."""
import json
import re
from pathlib import Path

GOLD = Path("data/gold/breakdowns")
PLANS = Path("data/diagnostic/C_plans")
OLD = Path("data/scratch/ceiling/exp_directors")
BAKE = Path("data/scratch/breakdown_bakeoff_v2")
CHECK = json.loads(Path("scripts/diagnostic/checklists.json").read_text())
SCENES = {"ri": ["ri_ch01_s1", "ri_ch01_s2", "ri_ch01_s3"], "lotm": ["lotm_ch01_s1"]}
DRAWN = ("setting_anchor", "shot_framing", "time_grade", "subject_action_and_emotion", "choreography", "gaze_direction", "subject_ref")
def _words(s):
    return set(re.findall(r"[a-z]{4,}", str(s).lower()))


def frac(n, d):
    return (n, d)


def fmt(t):
    n, d = t
    return "FAIL(0/0)" if d == 0 else f"{n}/{d}"


def load(p):
    return json.loads(p.read_text()) if p.exists() else None


def ptext(p):
    return " ".join(str(p.get(k, "")) for k in DRAWN).lower()


def beat_map(plan_bd, g):
    """Map a panel's beat_index to gold beats. Gold-indexed arms map identity; own-breakdown arms map by block-range midpoint."""
    if plan_bd is None:
        return lambda i: {int(i)}
    own = {b["beat_index"]: (b["block_from"] + b["block_to"]) / 2 for b in plan_bd.get("beats", [])}
    def f(i):
        m = own.get(int(i))
        return {b["beat_index"] for b in g["beats"] if m is not None and b["block_from"] <= m <= b["block_to"]}
    return f


def score_storyboard(arm_dir, novel, own_bd=False):
    r = {k: (0, 0) for k in ("beat_cov", "subject_in_gold_cast", "attire_per_person", "epoch_ok_no_adult_leak", "must_not_show_clean")}
    panels_total, panels_expected = 0, 0
    per_scene_text = {}
    for sc in SCENES[novel]:
        plan = load(arm_dir / f"{sc}.json")
        if plan is None:
            continue
        g = load(GOLD / f"{sc}.json")
        bd = load(arm_dir / f"{sc}.breakdown.json") if own_bd else None
        panels = plan.get("panels", [])
        bm = beat_map(bd, g)
        covered = set().union(*[bm(p.get("beat_index", -1)) for p in panels]) if panels else set()
        gb = {b["beat_index"] for b in g["beats"]}
        r["beat_cov"] = (r["beat_cov"][0] + len(gb & covered), r["beat_cov"][1] + len(gb))
        panels_total += len(panels)
        panels_expected += len(gb)
        present = {p["entity_id"]: p for p in g["participants"]["named"] if not p.get("referenced_only")}
        groups = {x["group_id"] for x in g["participants"].get("groups", [])}
        forb = [m["item"].lower() for m in g.get("must_not_show", [])]
        per_scene_text[sc] = [ptext(p) for p in panels]
        clean = 0
        for p in panels:
            ref = str(p.get("subject_ref", ""))
            ok = ref in present or ref.replace("GROUP:", "") in groups or any(ref.lower() in (e + " " + v.get("label", "")).lower() or e in ref.lower() or bool(_words(ref) & _words(e + " " + v.get("label", ""))) for e, v in present.items())
            r["subject_in_gold_cast"] = (r["subject_in_gold_cast"][0] + bool(ok), r["subject_in_gold_cast"][1] + 1)
            t = ptext(p)
            hit = any(len(it) > 4 and re.search(re.escape(it.split()[0]) + r".*" + re.escape(it.split()[-1]), t) and "caption" not in it for it in forb)
            clean += not hit
        r["must_not_show_clean"] = (r["must_not_show_clean"][0] + clean, r["must_not_show_clean"][1] + len(panels))
        for e, ent in present.items():
            if ent.get("attire_facts"):
                words = set().union(*[_words(a["value"]) for a in ent["attire_facts"]])
                ts = [t for p, t in zip(panels, per_scene_text[sc], strict=False) if e in str(p.get("subject_ref", "")) or ent["label"].lower() in t]
                r["attire_per_person"] = (r["attire_per_person"][0] + bool(any(words & _words(t) for t in ts)), r["attire_per_person"][1] + 1)
    # epoch: no adult-body attire leaking into a scene whose gold epoch is a different body (RI s3; s2 is clan head only)
    if novel == "ri":
        for p in (load(arm_dir / "ri_ch01_s3.json") or {}).get("panels", []):
            t = ptext(p)
            leak = bool(re.search(r"shred|torn|bloody|sideburn", t))
            r["epoch_ok_no_adult_leak"] = (r["epoch_ok_no_adult_leak"][0] + (not leak), r["epoch_ok_no_adult_leak"][1] + 1)
    r["panels_vs_beats"] = (panels_total, panels_expected)
    # checklist
    items = [c for c in CHECK[novel]]
    hit = 0
    for c in items:
        panels = (load(arm_dir / f"{c['scene']}.json") or {}).get("panels", [])
        txt = " ".join(ptext(p) for p in panels)
        if not panels:
            continue
        if "layer" in c:
            ok = any(str(p.get("narrative_layer")) in ("memory", "past") for p in panels)
        elif "first_panel_none" in c:
            ok = not any(re.search(x, ptext(panels[0])) for x in c["first_panel_none"])
        else:
            ok = all(re.search(x, txt) for x in c.get("all", [])) and not any(re.search(x, txt) for x in c.get("none", []))
        hit += ok
    r["checklist"] = (hit, len(items) if any((arm_dir / f"{sc}.json").exists() for sc in SCENES[novel]) else 0)
    return r


def named(g):
    return {n["entity_id"]: n for n in g["participants"]["named"]}


def score_breakdown(path_fn, novel):
    """Breakdown-level: speaker accuracy, epoch, attire per person, must_not_show recall, beat count, dialogue kept."""
    r = {k: (0, 0) for k in ("speaker_named", "speaker_unnamed", "epoch", "attire_per_person", "must_not_show_recall", "dialogue_kept")}
    r["beats"] = (0, 0)
    for sc in SCENES[novel]:
        g = load(GOLD / f"{sc}.json")
        b = path_fn(sc)
        if b is None:
            continue
        gn = named(g)
        pn = {}
        for n in b.get("participants", {}).get("named", []):
            pn[str(n.get("entity_id", "")).lower()] = n
        pu = {str(u.get("line_id")): u for u in b.get("utterances", [])}
        pu_blk = {}
        for u in b.get("utterances", []):
            pu_blk.setdefault(u.get("block_index"), []).append(u)
        for u in g["utterances"]:
            pu_u = pu.get(str(u["line_id"]))
            if pu_u is None:
                lst = pu_blk.get(u["block_index"], [])
                pu_u = lst[u.get("q_index", 0)] if len(lst) > u.get("q_index", 0) else (lst[0] if lst else None)
            r["dialogue_kept"] = (r["dialogue_kept"][0] + (pu_u is not None), r["dialogue_kept"][1] + 1)
            gs = u["speaker_ref"]
            ps = str(pu_u.get("speaker_ref", "")).lower() if pu_u else ""
            key = "speaker_named" if gs in gn else "speaker_unnamed"
            ok = (ps == gs.lower()) if gs in gn else ((ps not in gn and ps != "" and ps not in ("narrator",)) or ps == gs.lower())
            r[key] = (r[key][0] + bool(ok), r[key][1] + 1)
        for e, n in gn.items():
            p = pn.get(e.lower())
            r["epoch"] = (r["epoch"][0] + bool(p and str(p.get("epoch", "")).lower() == str(n.get("epoch", "")).lower()), r["epoch"][1] + 1)
            if n.get("attire_facts"):
                gw = set().union(*[_words(a["value"]) for a in n["attire_facts"]])
                pw = _words(json.dumps(p.get("attire_facts", [])) + json.dumps(p.get("appearance_cues", []))) if p else set()
                r["attire_per_person"] = (r["attire_per_person"][0] + bool(gw & pw), r["attire_per_person"][1] + 1)
        pm = " ".join(_words(json.dumps(m)) and json.dumps(m).lower() for m in b.get("must_not_show", []))
        for m in g["must_not_show"]:
            kw = [w for w in _words(m["item"]) if w not in ("show", "visible")][:3]
            r["must_not_show_recall"] = (r["must_not_show_recall"][0] + bool(kw and sum(w in pm for w in kw) >= max(1, len(kw) // 2)), r["must_not_show_recall"][1] + 1)
        r["beats"] = (r["beats"][0] + len(b.get("beats", [])), r["beats"][1] + len(g["beats"]))
    return r


def main():
    out = {"storyboard": {}, "breakdown": {}}
    arms = {
        "ri": {"haiku": (OLD / "haiku", False), "sonnet_pack": (OLD / "sonnet", False), "opus": (OLD / "opus", False),
               "sonnet_raw": (PLANS / "ri/sonnet_raw", True), "local_ministral": (PLANS / "ri/local_ministral", False)},
        "lotm": {"sonnet_pack": (PLANS / "lotm/sonnet_pack", False), "sonnet_raw": (PLANS / "lotm/sonnet_raw", True),
                 "local_ministral": (PLANS / "lotm/local_ministral", False)},
    }
    for nov, a in arms.items():
        for name, (d, own) in a.items():
            if any((d / f"{sc}.json").exists() for sc in SCENES[nov]):
                out["storyboard"][f"{nov}/{name}"] = score_storyboard(d, nov, own)
            else:
                out["storyboard"][f"{nov}/{name}"] = "NOT RUN"
    for nov in SCENES:
        for m in ("ministral-3_8b", "qwen3.5_9b", "qwen3_8b", "qwen2.5_7b"):
            out["breakdown"][f"{nov}/{m}"] = score_breakdown(lambda sc, m=m: load(BAKE / m / f"{sc}.json"), nov)
        out["breakdown"][f"{nov}/sonnet_raw"] = score_breakdown(lambda sc, nov=nov: load(PLANS / nov / "sonnet_raw" / f"{sc}.breakdown.json"), nov)
    Path("data/diagnostic/C_scores.json").write_text(json.dumps(out, indent=1))
    for sec in out:
        print("##", sec)
        for k, v in out[sec].items():
            print(k.ljust(26), v if isinstance(v, str) else "  ".join(f"{m}={fmt(t)}" for m, t in v.items()))


if __name__ == "__main__":
    main()
