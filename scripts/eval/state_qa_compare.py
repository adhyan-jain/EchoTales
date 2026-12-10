"""WP7: state QA on OpenToM, three systems that all read only the story text.

    python scripts/eval/state_qa_compare.py prereg              # write the fixed DEV/EVAL id lists (commit BEFORE any eval run)
    python scripts/eval/state_qa_compare.py embed  --split dev  # nomic-embed-text vectors for chunks and questions (cached)
    python scripts/eval/state_qa_compare.py run    --split dev --attempt a=1 b=1 c=1
    python scripts/eval/state_qa_compare.py report --split eval # writes data/eval/replan/state_qa_compare.json

OpenToM, LLM-drafted stories, research only; not human gold. CC BY-NC 4.0: read from the local cache, never trained on,
sent to no hosted model, no story text copied into the repo (the committed JSON holds row ids, gold labels and
predictions only).

Systems (all: qwen3:8b, num_ctx 4096, temperature 0, fixed seed, one shared answer prompt, the same evidence budget):
  a  unstructured RAG: sentence-window chunks, nomic-embed-text, top-k chunks by cosine.
  b  flat KG: qwen3:8b triples (subject, relation, object) with no time or observer; lexical retrieval over triples.
  c  EchoTales: qwen3:8b extracts mention-bound events into ledger_observation/ledger_argument; epistemic_state rows
     are derived from those ledger rows; belief questions are answered deterministically from `beliefs_of`, the rest
     by the same LLM over (state summary + retrieved chunks). The answering path is recorded per question.
The structured `plot` fields of OpenToM are never read by any system (only `narrative`, the question and, for scoring,
its answer).
"""

from __future__ import annotations

import argparse
import collections
import glob
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages/core/src"))

from echotales.core.enums import Attitude, ObservationKind  # noqa: E402
from echotales.core.models import DiscoursePosition  # noqa: E402
from echotales.core.representation import ArgumentRef, EpistemicState, EventObservation  # noqa: E402
from echotales.core.state import StateResolver  # noqa: E402
from echotales.core.store import Store  # noqa: E402

OLLAMA = "http://localhost:11434"
LLM = "qwen3:8b"
DEFAULT_LLM = LLM
#: "ollama" (local, Track A) or "bedrock" (research Track B, `echotales.research.backends.bedrock`); set by `apply_backend_args`.
BACKEND = "ollama"
#: Frontier-allowlist id sent with every bedrock request; each harness sets its own dataset id before `main` runs.
SOURCE_ID = "opentom"
EMBED = "nomic-embed-text"
SEED = 7
NUM_CTX = 4096
EVIDENCE_CHARS = 1600  # about 400 tokens; identical cap for every system's evidence block
LABEL = "OpenToM, LLM-drafted stories, research only; not human gold"
SCRATCH = ROOT / "data/scratch/state_qa"
PREREG = ROOT / "data/eval/replan/state_qa_prereg.json"
OUT = ROOT / "data/eval/replan/state_qa_compare.json"

# question strata; fine-grained location is excluded because its gold semantics are unresolved (opentom_eval.json caveat)
BELIEF_TYPES = ["location-fo/coarse", "location-so/coarse", "multihop-fo/fullness", "multihop-so/fullness"]
CONTROL_TYPES = ["multihop-fo/accessibility", "multihop-so/accessibility", "attitude/attitude"]
ALL_TYPES = BELIEF_TYPES + CONTROL_TYPES
DEV_ALLOC = {t: 10 for t in BELIEF_TYPES} | {"multihop-fo/accessibility": 8, "multihop-so/accessibility": 8, "attitude/attitude": 4}
EVAL_ALLOC = {t: 120 for t in BELIEF_TYPES} | {"multihop-fo/accessibility": 40, "multihop-so/accessibility": 40, "attitude/attitude": 40}
OPTIONS = {
    "location": ["Yes", "No"],
    "fullness": ["more full", "less full", "equally full"],
    "accessibility": ["more accessible", "less accessible", "equally accessible"],
    "attitude": ["positive", "negative", "neutral"],
}


# ---------------------------------------------------------------- data


def load_rows() -> list[dict]:
    path = glob.glob(os.path.expanduser("~/.cache/huggingface/hub/datasets--SeacowX--OpenToM/snapshots/*/opentom.json"))[0]
    return json.loads(Path(path).read_text())


def qtype(q: dict) -> str | None:
    t, text = q["type"], q["question"]
    if t == "attitude":
        return "attitude/attitude"
    if t.startswith("location"):
        return f"{t}/coarse" if "initial location" in text and "precisely" not in text else None
    if "fullness" in text:
        return f"{t}/fullness"
    if "accessibility" in text:
        return f"{t}/accessibility"
    return None


def option_key(strat: str) -> str:
    s = strat.split("/")
    return "location" if s[0].startswith("location") else s[1]


def story_ids(rows: list[dict]) -> list[int]:
    """Story index per row: stories are identified by their narrative text, never by a plot field."""
    seen: dict[str, int] = {}
    return [seen.setdefault(hashlib.sha1(r["narrative"].encode()).hexdigest(), len(seen)) for r in rows]


def sample_split(rows: list[dict], sid: list[int], stories: set[int], alloc: dict[str, int], seed: int) -> list[int]:
    rng = random.Random(seed)
    by_type: dict[str, list[int]] = collections.defaultdict(list)
    for i, r in enumerate(rows):
        if sid[i] in stories and (t := qtype(r["question"])):
            by_type[t].append(i)
    out: list[int] = []
    for t in ALL_TYPES:
        out += sorted(rng.sample(by_type[t], alloc[t]))
    return out


def make_prereg() -> dict:
    rows = load_rows()
    sid = story_ids(rows)
    allst = sorted(set(sid))
    dev_st = sorted(random.Random(1).sample(allst, 15))
    rest = [s for s in allst if s not in set(dev_st)]
    eval_st = sorted(random.Random(2).sample(rest, 150))
    dev_q = sample_split(rows, sid, set(dev_st), DEV_ALLOC, 1)
    eval_q = sample_split(rows, sid, set(eval_st), EVAL_ALLOC, 2)
    return {
        "label": LABEL,
        "registered": "before any EVAL run; ids are row indexes in the cached opentom.json (13,708 rows), stories are indexed by order of first appearance of the narrative text",
        "dev": {"seed": 1, "story_ids": dev_st, "question_rows": dev_q, "allocation": DEV_ALLOC},
        "eval": {"seed": 2, "story_ids": eval_st, "question_rows": eval_q, "allocation": EVAL_ALLOC, "note": "600 questions, reduction not needed (estimated run well under 2 h)"},
        "disjoint_stories": not (set(dev_st) & set(eval_st)),
        "excluded_types": "location fine-grained (gold semantics unresolved, see opentom_eval.json fine_grained_caveat)",
        "primary_family": "accuracy on the 4 belief-state strata, (a) vs (c) and (b) vs (c), paired story-cluster sign-flip permutation, Holm over the 2 tests; control strata (accessibility, attitude) and overall are secondary",
        "rules": {"max_prompt_attempts_per_system_on_dev": 3, "eval_answers_never_inspected_during_development": True},
    }


# ---------------------------------------------------------------- ollama


class Meter:
    """Wall time per system and peak VRAM; a sampler thread keeps VRAM honest across the whole run."""

    def __init__(self) -> None:
        self.peak_mib = 0
        self._stop = False
        self.t = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop:
            try:
                v = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout
                self.peak_mib = max(self.peak_mib, int(v.split()[0]))
            except Exception:
                pass
            time.sleep(2)

    def start(self) -> None:
        self.t.start()

    def stop(self) -> None:
        self._stop = True


def _post(path: str, body: dict, timeout: int = 600) -> dict:
    req = urllib.request.Request(OLLAMA + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def model_tag() -> str:
    """"" for the default model, else "__<sanitised model>": two models must never share an extraction cache or a
    result file (a qwen3:8b cache silently answering for a Claude run would void the comparison), while the old
    default-model filenames keep hitting the caches that already exist."""
    if BACKEND == "ollama" and LLM == DEFAULT_LLM:
        return ""
    return "__" + re.sub(r"[^A-Za-z0-9._-]+", "-", f"{BACKEND}-{LLM}" if BACKEND != "ollama" else LLM).strip("-")


def keyed(name: str) -> str:
    """Cache name with the model tag; embeddings are model-independent (always local nomic) and stay shared."""
    return name if name.startswith("embed") else name + model_tag()


def add_backend_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--backend", choices=["ollama", "bedrock"], default="ollama")
    ap.add_argument("--model", default=DEFAULT_LLM, help="ollama tag, or a Bedrock model id with --backend bedrock")


def apply_backend_args(a: argparse.Namespace, source_id: str) -> None:
    global BACKEND, LLM, SOURCE_ID
    BACKEND, LLM, SOURCE_ID = a.backend, a.model, source_id


def out_path(path: Path) -> Path:
    return path.with_name(path.stem + model_tag() + path.suffix)


def chat(system: str, user: str, *, num_predict: int, json_mode: bool = False) -> tuple[str, int]:
    if BACKEND == "bedrock":
        from echotales.research.backends import bedrock

        reply = bedrock.chat(
            [{"role": "user", "content": user}], LLM, SOURCE_ID, num_predict,
            system=system + ("\nRespond with a single JSON object and nothing else." if json_mode else ""),
        )
        return reply.text, reply.prompt_tokens
    body = {
        "model": LLM, "stream": False, "think": False, "keep_alive": "60s",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "options": {"temperature": 0, "seed": SEED, "num_ctx": NUM_CTX, "num_predict": num_predict},
    }
    if json_mode:
        body["format"] = "json"
    r = _post("/api/chat", body)
    return r["message"]["content"], int(r.get("prompt_eval_count", 0))


def embed(texts: list[str]) -> list[list[float]]:
    out: list[list[float]] = []
    for i in range(0, len(texts), 64):
        out += _post("/api/embed", {"model": EMBED, "input": texts[i : i + 64], "keep_alive": "60s", "options": {"num_ctx": 2048}})["embeddings"]
    return out


# ---------------------------------------------------------------- shared answer layer


ANSWER_SYSTEM = "You answer a question about a short story using only the evidence given. Reply with exactly one option from the list and nothing else."


def answer_prompt(label: str, evidence: str, question: str, options: list[str]) -> str:
    return f"Evidence ({label}):\n{evidence}\n\nQuestion: {question}\nOptions: {' | '.join(options)}\nAnswer:"


def parse_option(text: str, options: list[str]) -> str | None:
    low = text.lower().strip()
    hits = sorted(((low.find(o.lower()), o) for o in options if o.lower() in low))
    return hits[0][1] if hits else None


def cap(text: str, n: int = EVIDENCE_CHARS) -> str:
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0]


def norm(s: str) -> str:
    s = s.lower().replace("_", " ").strip().rstrip(".")
    return re.sub(r"^(the|a|an|his|her|their|its)\s+", "", s)


def same_thing(a: str, b: str) -> bool:
    x, y = set(norm(a).split()), set(norm(b).split())
    return bool(x and y) and (x <= y or y <= x or len(x & y) / len(x | y) >= 0.5)


# ---------------------------------------------------------------- system a: RAG


def sentences(story: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", story) if s.strip()]


def chunks(story: str, size: int, stride: int) -> list[str]:
    ss = sentences(story)
    return [" ".join(ss[i : i + size]) for i in range(0, max(1, len(ss) - size + stride), stride)]


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)) + 1e-9)


def retrieve(chunk_texts: list[str], chunk_vecs: list[list[float]], qvec: list[float], budget: int) -> str:
    order = sorted(range(len(chunk_texts)), key=lambda i: -cosine(chunk_vecs[i], qvec))
    keep: list[int] = []
    used = 0
    for i in order:
        if used + len(chunk_texts[i]) > budget and keep:
            continue
        keep.append(i)
        used += len(chunk_texts[i])
    return "\n".join(chunk_texts[i] for i in sorted(keep))[: budget + 400]


RAG_CFG = {1: {"size": 3, "stride": 2, "doc_prefix": "search_document: ", "q_prefix": "search_query: "},
           2: {"size": 2, "stride": 1, "doc_prefix": "search_document: ", "q_prefix": "search_query: "},
           3: {"size": 2, "stride": 1, "doc_prefix": "", "q_prefix": ""}}

# ---------------------------------------------------------------- extraction prompts (b, c)

EXTRACT_SYSTEM = "You extract structured data from a short story. Output JSON only."
B_PROMPTS = {
    1: 'Extract knowledge triples from the story as JSON {"triples": [["subject", "relation", "object"], ...]}. Use short relation phrases. Cover who, what, where and attitudes.\n\nStory:\n',
    2: ('Extract knowledge triples from the story as JSON {"triples": [["subject", "relation", "object"], ...]}. Use short relation phrases. '
        'Cover who, what, where and attitudes. Include: where each object starts, who moves which object where, who is in or leaves which place, '
        'and who sees or does not see each action.\n\nStory:\n'),
    3: ('Extract knowledge triples from the story as JSON {"triples": [["subject", "relation", "object"], ...]}. Use short relation phrases. '
        'Cover: initial location of each object; each move (person, object, from, to); which people stayed in the room and watched; which people '
        'left or were unaware; feelings and preferences.\n\nStory:\n'),
}
_C_SCHEMA = ('Output JSON {"people": [names], "initial": [{"object": str, "place": str}], '
             '"moves": [{"actor": str, "object": str, "from": str, "to": str, "witnesses": [names]}]}. '
             '"initial" gives where each moved object starts. "moves" lists, in story order, each time a person moved an object to a different place. ')
C_PROMPTS = {
    1: ('Read the story. ' + _C_SCHEMA +
        '"witnesses" lists the OTHER people who saw that move happen; leave it empty if nobody else saw it. '
        'Use short nouns for objects and places, as in the story.\n\nStory:\n'),
    2: ('Read the story. ' + _C_SCHEMA +
        '"witnesses" lists only the OTHER people who were still in the same place at the moment of the move and noticed it. '
        'A person who had already left, was in another room, or is described as unaware, distracted or not noticing is NOT a witness. '
        'Being present earlier in the story is not enough. Use short nouns for objects and places, as in the story.\n\nStory:\n'),
    3: ('Read the story carefully. ' + _C_SCHEMA +
        '"witnesses": decide for each other person whether, at the moment of the move, they were in the same place AND saw it (watched, noticed, observed). '
        'If the story says they left, stepped out, were away, were busy, or never learned of it, they are not witnesses. When unsure, leave them out. '
        'Use short nouns for objects and places, as in the story.\n\nStory:\n'),
}


def parse_json(text: str) -> dict | None:
    try:
        d = json.loads(text)
        return d if isinstance(d, dict) else None
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                d = json.loads(m.group(0))
                return d if isinstance(d, dict) else None
            except Exception:
                return None
    return None


def triples_ok(d: dict | None) -> list[tuple[str, str, str]] | None:
    if not d or not isinstance(d.get("triples"), list):
        return None
    out = [tuple(str(x) for x in t) for t in d["triples"] if isinstance(t, list) and len(t) == 3]
    return out or None


def kg_evidence(triples: list[tuple[str, str, str]], question: str, budget: int = EVIDENCE_CHARS) -> str:
    """Flat store, lexical retrieval: no time, no observer. Triples sharing words with the question come first."""
    qw = set(re.findall(r"[a-z]+", question.lower()))
    scored = sorted(range(len(triples)), key=lambda i: (-len(qw & set(re.findall(r"[a-z]+", " ".join(triples[i]).lower()))), i))
    keep, used = [], 0
    for i in scored:
        line = f"({triples[i][0]}; {triples[i][1]}; {triples[i][2]})"
        if used + len(line) > budget and keep:
            break
        keep.append((i, line))
        used += len(line) + 1
    return "\n".join(line for _, line in sorted(keep))


# ---------------------------------------------------------------- system c: ledger -> epistemic rows -> beliefs_of


def pos(i: int) -> DiscoursePosition:
    return DiscoursePosition(chapter=1, offset=10 * i)


END = pos(10**5)


def _s(x: object) -> str:
    return str(x).strip() if isinstance(x, (str, int, float)) else ""


def clean_extraction(d: dict | None) -> dict | None:
    """Structural validation only (no gold): needs at least one initial place and one move with an actor."""
    if not d:
        return None
    init = [{"object": _s(x.get("object")), "place": _s(x.get("place"))} for x in d.get("initial", []) if isinstance(x, dict)]
    init = [x for x in init if x["object"] and x["place"]]
    moves = []
    for m in d.get("moves", []):
        if not isinstance(m, dict):
            continue
        mv = {k: _s(m.get(k)) for k in ("actor", "object", "from", "to")}
        mv["witnesses"] = [_s(w) for w in (m.get("witnesses") or []) if _s(w)] if isinstance(m.get("witnesses"), list) else []
        if mv["actor"] and mv["object"] and mv["to"]:
            moves.append(mv)
    if not init and moves:
        init = [{"object": moves[0]["object"], "place": moves[0]["from"]}] if moves[0]["from"] else []
    if not init or not moves:
        return None
    people = {_s(p) for p in d.get("people", []) if _s(p)} if isinstance(d.get("people"), list) else set()
    people |= {m["actor"] for m in moves} | {w for m in moves for w in m["witnesses"]}
    return {"people": sorted(people), "initial": init, "moves": moves}


def mention_id(nid: str, name: str) -> str:
    return f"{nid}:m:{name}"


def write_ledger(store: Store, nid: str, ex: dict) -> None:
    """Mention-bound events: people are mention references, objects/places are literals. Identity is never decided here."""
    n = 0
    for who in ex["people"]:  # a named person who never moves anything is still an observer with beliefs
        store.add_ledger_observation(EventObservation(
            id=f"{nid}:p{n}", novel_id=nid, chapter_from=1, offset_from=0, discourse_pos=pos(0), predicate="person_mentioned",
            extractor=LLM, extractor_version="state_qa_c1", arguments=[ArgumentRef(role="person", mention_id=mention_id(nid, who))]))
        n += 1
    n = 0
    for x in ex["initial"]:
        store.add_ledger_observation(EventObservation(
            id=f"{nid}:o{n}", novel_id=nid, chapter_from=1, offset_from=10 * n, discourse_pos=pos(n), predicate="initial_location",
            extractor=LLM, extractor_version="state_qa_c1",
            arguments=[ArgumentRef(role="object", literal=x["object"]), ArgumentRef(role="place", literal=x["place"])]))
        n += 1
    for m in ex["moves"]:
        args = [ArgumentRef(role="actor", mention_id=mention_id(nid, m["actor"])), ArgumentRef(role="object", literal=m["object"]),
                ArgumentRef(role="to", literal=m["to"])]
        if m["from"]:
            args.append(ArgumentRef(role="from", literal=m["from"]))
        args += [ArgumentRef(role="witness", mention_id=mention_id(nid, w)) for w in m["witnesses"]]
        store.add_ledger_observation(EventObservation(
            id=f"{nid}:o{n}", novel_id=nid, chapter_from=1, offset_from=10 * n, discourse_pos=pos(n), predicate="move",
            extractor=LLM, extractor_version="state_qa_c1", arguments=args))
        n += 1


def derive_epistemics(store: Store, nid: str) -> list[str]:
    """Read the ledger back and derive per-agent epistemic rows.

    Rule (stated, not fitted): whoever performs or witnesses a move updates; anyone else keeps the old belief, and
    believes nobody updated. Second-order rows (`bel:B:...`) record what A believes B believes: a witness A knows
    exactly who else updated; a non-witness assumes nothing changed.
    """
    obs = sorted(store.list_ledger_observations(nid), key=lambda o: o.discourse_pos.offset)
    people: set[str] = set()
    for o in obs:
        for a in o.arguments:
            if a.mention_id:
                people.add(a.mention_id.rsplit(":m:", 1)[1])
    people = sorted(people)  # type: ignore[assignment]
    open_rows: dict[tuple[str, str], tuple[str, DiscoursePosition]] = {}

    def setb(key: tuple[str, str], ref: str, at: DiscoursePosition) -> None:
        old = open_rows.get(key)
        if old and old[0] == ref:
            return
        if old:
            store.add_epistemic_state(nid, EpistemicState(agent_id=key[0], attitude=Attitude.BELIEVES, proposition_ref=old[0], learned_at=old[1], forgotten_at=at))
        open_rows[key] = (ref, at)

    objects: list[str] = []
    for o in obs:
        role = {}
        for a in o.arguments:
            role.setdefault(a.role, []).append(a.literal if a.literal is not None else (a.mention_id or "").rsplit(":m:", 1)[-1])
        obj = role.get("object", [""])[0]
        if o.predicate == "initial_location":
            objects.append(obj)
            for a in people:
                setb((a, f"loc:{obj}"), f"loc:{obj}={role['place'][0]}", o.discourse_pos)
                for b in people:
                    if b != a:
                        setb((a, f"bel:{b}:loc:{obj}"), f"bel:{b}:loc:{obj}={role['place'][0]}", o.discourse_pos)
        elif o.predicate == "move":
            actor = role["actor"][0]
            seers = {actor, *role.get("witness", [])}
            to = role["to"][0]
            for a in people:
                if a in seers:
                    setb((a, f"loc:{obj}"), f"loc:{obj}={to}", o.discourse_pos)
                for b in people:
                    if b != a and a in seers and b in seers:
                        setb((a, f"bel:{b}:loc:{obj}"), f"bel:{b}:loc:{obj}={to}", o.discourse_pos)
    for (agent, _), (ref, at) in open_rows.items():
        store.add_epistemic_state(nid, EpistemicState(agent_id=agent, attitude=Attitude.BELIEVES, proposition_ref=ref, learned_at=at))
    return people


def believed(sr: StateResolver, agent: str, prefix: str) -> str | None:
    refs = [s.proposition_ref for s in sr.beliefs_of(agent, END) if s.proposition_ref.startswith(prefix + "=")]
    return refs[-1].split("=", 1)[1] if refs else None


Q_PATTERNS = [
    ("loc_fo", re.compile(r"^From (\w+)'s perspective, is the (.+?) in its initial location")),
    ("loc_so", re.compile(r"^From (\w+)'s perspective, does (\w+) think that the (.+?) is in its initial location")),
    ("full_fo", re.compile(r"^From (\w+)'s perspective, how does (.+?)'s fullness change")),
    ("full_so", re.compile(r"^From (\w+)'s perspective, how does (\w+) think (.+?)'s fullness would change")),
]


def initial_of(sr_obs: list, obj: str) -> str | None:
    for o in sr_obs:
        if o.predicate == "initial_location":
            r = {a.role: a.literal for a in o.arguments}
            if same_thing(r.get("object", ""), obj):
                return r["place"]
    return None


def state_answer(store: Store, nid: str, people: list[str], question: str) -> str | None:
    """Deterministic answer from beliefs_of; None means the question does not map to a belief query (or names do not bind)."""
    for kind, pat in Q_PATTERNS:
        m = pat.match(question)
        if m:
            break
    else:
        return None
    sr = StateResolver(store, nid)
    obs = store.list_ledger_observations(nid)
    objs = [o for o in obs if o.predicate == "initial_location"]
    g = m.groups()
    persp = next((p for p in people if p.lower() == g[0].lower()), None)
    other = None
    if kind in ("loc_so", "full_so"):
        other = next((p for p in people if p.lower() == g[1].lower()), None)
        if other is None:
            return None
    if persp is None:
        return None
    if kind == "loc_fo":
        obj_q = g[1]
    elif kind == "loc_so":
        obj_q = g[2]
    else:
        obj_q = None
    if obj_q is not None:
        cand = [r for r in ({a.role: a.literal for a in o.arguments} for o in objs) if same_thing(r["object"], obj_q)]
        if not cand and len(objs) == 1:
            cand = [{a.role: a.literal for a in objs[0].arguments}]
    else:
        cand = [{a.role: a.literal for a in o.arguments} for o in objs[:1]]  # fullness is asked about a place; the tracked object is the (single) moved one
        if len({r["object"] for r in ({a.role: a.literal for a in o.arguments} for o in objs)}) > 1:
            return None
    if not cand:
        return None
    obj, init = cand[0]["object"], cand[0]["place"]
    prefix = f"loc:{obj}" if other is None else f"bel:{other}:loc:{obj}"
    now = believed(sr, persp, prefix)
    if now is None:
        return None
    if kind.startswith("loc"):
        return "Yes" if same_thing(now, init) else "No"
    subj = g[1] if kind == "full_fo" else g[2]
    if same_thing(now, init):
        return "equally full"
    if same_thing(subj, init):
        return "less full"
    if same_thing(subj, now):
        return "more full"
    return "equally full"


def state_summary(store: Store, nid: str, people: list[str], question: str, budget: int) -> str:
    sr = StateResolver(store, nid)
    qw = {p for p in people if p.lower() in question.lower()}
    lines = []
    for o in sorted(store.list_ledger_observations(nid), key=lambda o: o.discourse_pos.offset):
        r: dict[str, list[str]] = {}
        for a in o.arguments:
            r.setdefault(a.role, []).append(a.literal if a.literal is not None else (a.mention_id or "").rsplit(":m:", 1)[-1])
        if o.predicate == "initial_location":
            lines.append(f"Initially the {r['object'][0]} is in the {r['place'][0]}.")
        elif o.predicate == "move":
            seen = ", ".join(r.get("witness", [])) or "nobody else"
            lines.append(f"{r['actor'][0]} moved the {r['object'][0]} to the {r['to'][0]}; seen by {seen}.")
    for p in sorted(qw or set(people)):
        for st in sr.beliefs_of(p, END):
            ref = st.proposition_ref
            if ref.startswith("loc:"):
                lines.append(f"{p} believes the {ref[4:].replace('=', ' is in the ')}.")
            elif ref.startswith("bel:") and (not qw or ref.split(":")[1] in qw):
                _, b, rest = ref.split(":", 2)
                lines.append(f"{p} believes {b} believes the {rest[4:].replace('=', ' is in the ')}.")
    return cap("\n".join(lines), budget)


# ---------------------------------------------------------------- stats


def holm(ps: list[float]) -> list[float]:
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    adj = [0.0] * len(ps)
    run = 0.0
    for rank, i in enumerate(order):
        run = max(run, min(1.0, (len(ps) - rank) * ps[i]))
        adj[i] = run
    return adj


def by_story(units: list[int], vals: list[float]) -> dict[int, list[float]]:
    d: dict[int, list[float]] = collections.defaultdict(list)
    for u, v in zip(units, vals):
        d[u].append(v)
    return d


def cluster_ci(units: list[int], vals: list[float], n: int = 4000, seed: int = 11) -> tuple[float, float, float]:
    """Story-cluster bootstrap 95% CI (questions of one story are not independent)."""
    d = by_story(units, vals)
    keys = list(d)
    rng = random.Random(seed)
    tot = sum(len(v) for v in d.values())
    pt = sum(sum(v) for v in d.values()) / tot
    stats = []
    for _ in range(n):
        s = c = 0
        for k in rng.choices(keys, k=len(keys)):
            s += sum(d[k])
            c += len(d[k])
        stats.append(s / c)
    stats.sort()
    return pt, stats[int(0.025 * n)], stats[int(0.975 * n) - 1]


def sign_flip_p(units: list[int], diffs: list[float], n: int = 20000, seed: int = 13) -> float:
    """Paired two-sided permutation test, unit = story: flip the sign of each story's summed difference."""
    d = by_story(units, diffs)
    sums = [sum(v) for v in d.values()]
    obs = abs(sum(sums))
    rng = random.Random(seed)
    ge = 0
    for _ in range(n):
        if abs(sum(s if rng.random() < 0.5 else -s for s in sums)) >= obs - 1e-12:
            ge += 1
    return (ge + 1) / (n + 1)


# ---------------------------------------------------------------- runner


def cache_path(split: str, name: str) -> Path:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    return SCRATCH / f"{split}_{keyed(name)}.json"


def load_cache(split: str, name: str) -> dict:
    p = cache_path(split, name)
    return json.loads(p.read_text()) if p.exists() else {}


def save_cache(split: str, name: str, d: dict) -> None:
    cache_path(split, name).write_text(json.dumps(d))


def split_info(split: str) -> tuple[list[dict], list[int], dict]:
    pre = json.loads(PREREG.read_text())
    rows = load_rows()
    return rows, story_ids(rows), pre[split]


def cmd_embed(split: str, attempts: list[int]) -> None:
    rows, sid, info = split_info(split)
    stories = {sid[i]: rows[i]["narrative"] for i in info["question_rows"]}
    for att in attempts:
        cfg = RAG_CFG[att]
        name = f"embed_a{att}"
        cache = load_cache(split, name)
        todo_s = [s for s in stories if f"s{s}" not in cache]
        for s in todo_s:
            ch = chunks(stories[s], cfg["size"], cfg["stride"])
            cache[f"s{s}"] = {"chunks": ch, "vecs": embed([cfg["doc_prefix"] + c for c in ch])}
        qs = [i for i in info["question_rows"] if f"q{i}" not in cache]
        if qs:
            for i, v in zip(qs, embed([cfg["q_prefix"] + rows[i]["question"]["question"] for i in qs])):
                cache[f"q{i}"] = v
        save_cache(split, name, cache)
        print(f"embedded attempt {att}: {len(stories)} stories, {len(info['question_rows'])} questions")


def extract(split: str, system: str, att: int, rows: list[dict], sid: list[int], info: dict, meter: dict) -> dict:
    name = f"extract_{system}{att}"
    cache = load_cache(split, name)
    prompts = B_PROMPTS if system == "b" else C_PROMPTS
    stories = {sid[i]: rows[i]["narrative"] for i in info["question_rows"]}
    for s, text in stories.items():
        if f"s{s}" in cache:
            continue
        t0 = time.time()
        try:
            out, ptoks = chat(EXTRACT_SYSTEM, prompts[att] + text, num_predict=900, json_mode=True)
            d = parse_json(out)
            ok = (triples_ok(d) if system == "b" else clean_extraction(d))
            cache[f"s{s}"] = {"ok": ok is not None, "data": ({"triples": ok} if system == "b" and ok else ok), "prompt_tokens": ptoks}
        except Exception as e:  # network/model error counts as an extraction failure
            cache[f"s{s}"] = {"ok": False, "data": None, "error": str(e)[:100], "prompt_tokens": 0}
        meter[system] += time.time() - t0
        save_cache(split, name, cache)
    return cache


def cmd_run(split: str, att: dict[str, int], tag: str) -> dict:
    rows, sid, info = split_info(split)
    meter_t: dict[str, float] = collections.defaultdict(float)
    vm = Meter()
    vm.start()
    emb = load_cache(split, f"embed_a{att['a']}")
    cfg_a = RAG_CFG[att["a"]]
    exb = extract(split, "b", att["b"], rows, sid, info, meter_t)
    exc = extract(split, "c", att["c"], rows, sid, info, meter_t)
    # system c's store: one in-memory database, one novel per story
    store = Store(":memory:")
    c_people: dict[int, list[str]] = {}
    for s_key, e in exc.items():
        if e["ok"]:
            nid = f"{s_key}"
            store.add_novel(nid, "t", "x", "generic")
            write_ledger(store, nid, e["data"])
            c_people[int(s_key[1:])] = derive_epistemics(store, nid)
    preds: dict[str, dict] = {"a": {}, "b": {}, "c": {}}
    ptok: dict[str, list[int]] = collections.defaultdict(list)
    for n, i in enumerate(info["question_rows"]):
        q = rows[i]["question"]
        st = qtype(q)
        opts = OPTIONS[option_key(st)]
        s = sid[i]
        qtxt = q["question"]
        # a
        t0 = time.time()
        e = emb[f"s{s}"]
        ev = retrieve(e["chunks"], e["vecs"], emb[f"q{i}"], EVIDENCE_CHARS)
        out, pt = chat(ANSWER_SYSTEM, answer_prompt("retrieved passages", ev, qtxt, opts), num_predict=12)
        meter_t["a"] += time.time() - t0
        ptok["a"].append(pt)
        preds["a"][str(i)] = {"pred": parse_option(out, opts), "raw": out[:40], "path": "rag"}
        # b
        t0 = time.time()
        eb = exb[f"s{s}"]
        kev = kg_evidence([tuple(t) for t in eb["data"]["triples"]], qtxt) if eb["ok"] else "(no facts extracted)"
        out, pt = chat(ANSWER_SYSTEM, answer_prompt("extracted facts", kev, qtxt, opts), num_predict=12)
        meter_t["b"] += time.time() - t0
        ptok["b"].append(pt)
        preds["b"][str(i)] = {"pred": parse_option(out, opts), "raw": out[:40], "path": "triples" if eb["ok"] else "extraction_failed"}
        # c
        t0 = time.time()
        ec = exc[f"s{s}"]
        path, pred, raw = "", None, ""
        if ec["ok"]:
            det = state_answer(store, f"s{s}", c_people[s], qtxt)
            if det is not None:
                path, pred = "state_deterministic", det
        if not path:
            summ = state_summary(store, f"s{s}", c_people[s], qtxt, EVIDENCE_CHARS // 2) if ec["ok"] else "(no state extracted)"
            ctx = retrieve(e["chunks"], e["vecs"], emb[f"q{i}"], EVIDENCE_CHARS - len(summ))
            out, pt = chat(ANSWER_SYSTEM, answer_prompt("tracked state, then retrieved passages", summ + "\n" + ctx, qtxt, opts), num_predict=12)
            ptok["c"].append(pt)
            path, pred, raw = ("llm_over_state" if ec["ok"] else "extraction_failed_llm_rag"), parse_option(out, opts), out[:40]
        meter_t["c"] += time.time() - t0
        preds["c"][str(i)] = {"pred": pred, "raw": raw, "path": path}
        if n % 20 == 0:
            print(f"{split} {n}/{len(info['question_rows'])}", flush=True)
    vm.stop()
    res = {"split": split, "attempt": att, "tag": tag, "predictions": preds, "seconds": dict(meter_t), "peak_vram_mib": vm.peak_mib,
           "mean_prompt_tokens": {k: (sum(v) / len(v) if v else None) for k, v in ptok.items()},
           "extraction_failures": {"b": sum(not e["ok"] for e in exb.values()), "c": sum(not e["ok"] for e in exc.values()), "stories": len(exb)}}
    (SCRATCH / f"{split}_result_{tag}.json").write_text(json.dumps(res))
    summarize(rows, info, res)
    return res


def score(rows: list[dict], info: dict, preds: dict) -> dict:
    out = {}
    for sysn, p in preds.items():
        correct = {i: int(p[str(i)]["pred"] is not None and p[str(i)]["pred"].lower() == rows[i]["question"]["answer"].strip().lower()) for i in info["question_rows"]}
        out[sysn] = correct
    return out


def summarize(rows: list[dict], info: dict, res: dict) -> None:
    sc = score(rows, info, res["predictions"])
    for sysn, c in sc.items():
        bel = [v for i, v in c.items() if qtype(rows[i]["question"]) in BELIEF_TYPES]
        allv = list(c.values())
        print(f"  {sysn}: belief {sum(bel)}/{len(bel)} = {sum(bel)/len(bel):.3f}  overall {sum(allv)/len(allv):.3f}  paths {dict(collections.Counter(p['path'] for p in res['predictions'][sysn].values()))}")


def cmd_report(split: str, tag: str, dev_log: str | None) -> None:
    rows, sid, info = split_info(split)
    res = json.loads((SCRATCH / f"{split}_result_{tag}.json").read_text())
    sc = score(rows, info, res["predictions"])
    qrows = info["question_rows"]
    units = [sid[i] for i in qrows]
    types = [qtype(rows[i]["question"]) for i in qrows]

    def acc(sysn: str, sel) -> dict:
        idx = [k for k, i in enumerate(qrows) if sel(types[k])]
        pt, lo, hi = cluster_ci([units[k] for k in idx], [sc[sysn][qrows[k]] for k in idx])
        return {"n": len(idx), "accuracy": round(pt, 4), "ci95": [round(lo, 4), round(hi, 4)]}

    def test(x: str, y: str, sel) -> dict:
        idx = [k for k, i in enumerate(qrows) if sel(types[k])]
        d = [sc[y][qrows[k]] - sc[x][qrows[k]] for k in idx]
        return {"n": len(idx), "mean_diff_c_minus_other": round(sum(d) / len(d), 4), "p_raw": sign_flip_p([units[k] for k in idx], d)}

    sels = {"belief_primary": lambda t: t in BELIEF_TYPES, "control": lambda t: t in CONTROL_TYPES, "overall": lambda t: True}
    per_type = {t: {s: acc(s, lambda x, t=t: x == t) for s in "abc"} for t in ALL_TYPES}
    groups = {g: {s: acc(s, f) for s in "abc"} for g, f in sels.items()}
    prim = {"a_vs_c": test("a", "c", sels["belief_primary"]), "b_vs_c": test("b", "c", sels["belief_primary"])}
    adj = holm([prim["a_vs_c"]["p_raw"], prim["b_vs_c"]["p_raw"]])
    for k, a in zip(prim, adj):
        prim[k]["p_holm"] = round(a, 5)
        prim[k]["p_raw"] = round(prim[k]["p_raw"], 5)
    sec = {g: {"a_vs_c": test("a", "c", f), "b_vs_c": test("b", "c", f)} for g, f in sels.items() if g != "belief_primary"}
    sec_t = {t: {"a_vs_c": test("a", "c", lambda x, t=t: x == t), "b_vs_c": test("b", "c", lambda x, t=t: x == t)} for t in ALL_TYPES}
    wins = all(p["p_holm"] < 0.05 and p["mean_diff_c_minus_other"] > 0 for p in prim.values())
    paths = {s: dict(collections.Counter(p["path"] for p in res["predictions"][s].values())) for s in "abc"}
    unparsable = {s: sum(p["pred"] is None for p in res["predictions"][s].values()) for s in "abc"}
    n_state = paths["c"].get("state_deterministic", 0)
    state_acc = [sc["c"][i] for i in qrows if res["predictions"]["c"][str(i)]["path"] == "state_deterministic"]
    out = {
        "label": LABEL, "requirements": {"R027": "temporal-state QA vs RAG and flat KG", "R028": "observer-knowledge QA (needs human gold: stays not satisfied)"},
        "split": split, "n_questions": len(qrows), "n_stories": len(set(units)),
        "fairness": {
            "model": LLM, "num_ctx": NUM_CTX, "temperature": 0, "seed": SEED, "embedder_for_a_and_c_fallback": EMBED,
            "evidence_budget_chars": EVIDENCE_CHARS, "evidence_budget_note": "about 400 tokens; same cap on retrieved passages (a), retrieved triples (b), and state summary plus passages (c); measured mean prompt tokens below",
            "answer_prompt": "one shared system prompt and template; the evidence header word differs by system (passages, facts, state)",
            "extraction_budget": "one qwen3:8b JSON extraction call per story for b and for c, num_predict 900, no retry",
            "same_question_set": True, "structured_plot_fields_read": False,
            "dev_attempts": "max 3 per system; see dev_log", "dev_log": dev_log,
            "inference_asymmetry_disclosed": "c adds hand-written epistemic update rules (witnesses update, others do not) in code; a and b leave all reasoning to the LLM. That is the design under test, not hidden.",
            "ci_method": "story-cluster bootstrap, 4000 resamples", "test_method": "paired two-sided sign-flip permutation on per-story summed differences, 20000 flips, Holm over the 2 primary tests",
            "excluded": "location fine-grained questions (gold semantics unresolved)",
        },
        "accuracy_by_type": per_type, "accuracy_by_group": groups,
        "primary_belief_questions_tests": prim, "secondary_group_tests": sec, "secondary_type_tests_uncorrected": sec_t,
        "r027_verdict": "verified" if wins else "failed_gate",
        "c_answer_paths": paths, "c_deterministic_path_accuracy": {"n": n_state, "accuracy": round(sum(state_acc) / max(1, len(state_acc)), 4)},
        "extraction_failures": res["extraction_failures"], "unparsable_answers": unparsable,
        "runtime_seconds_by_system": {k: round(v, 1) for k, v in res["seconds"].items()}, "peak_vram_mib_all_runs": res["peak_vram_mib"],
        "mean_prompt_tokens_llm_calls": res["mean_prompt_tokens"],
        "frozen_attempts": res["attempt"],
    }
    out_path(OUT).write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ("accuracy_by_group", "primary_belief_questions_tests", "r027_verdict", "extraction_failures")}, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prereg", "embed", "run", "report"])
    ap.add_argument("--split", default="dev")
    ap.add_argument("--attempt", nargs="*", default=["a=1", "b=1", "c=1"])
    ap.add_argument("--tag", default="")
    ap.add_argument("--dev-log", default=None)
    add_backend_args(ap)
    a = ap.parse_args()
    apply_backend_args(a, "opentom")
    att = {x.split("=")[0]: int(x.split("=")[1]) for x in a.attempt}
    if a.cmd == "prereg":
        if PREREG.exists():
            raise SystemExit("prereg already written; it is frozen")
        PREREG.write_text(json.dumps(make_prereg(), indent=1))
    elif a.cmd == "embed":
        cmd_embed(a.split, sorted(set(att.values())) if a.split == "dev" else [att["a"]])
    elif a.cmd == "run":
        cmd_run(a.split, att, a.tag or f"a{att['a']}b{att['b']}c{att['c']}")
    else:
        cmd_report(a.split, a.tag, a.dev_log)


if __name__ == "__main__":
    main()
