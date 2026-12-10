"""WP12 Part A: the replan invariants (R063-R072, R096-R102, R117) as executable checks, not prose.

Every test names the requirement row it enforces. Where an invariant already has a dedicated test elsewhere, this file
points at it and asserts the pointer still resolves, so deleting the dedicated test fails here. Findings that are
true today but break the stated invariant are pinned as allow-lists: a NEW violation fails, an existing one is
reported (see the notes in REPLAN_TRACEABILITY.json) and left for the owner to decide.
"""

from __future__ import annotations

import ast
import inspect
import io
import json
import re
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
CORE_SRC = ROOT / "packages/core/src"
PIPE_SRC = ROOT / "packages/pipeline/src"


def _py(root: Path):
    return [p for p in root.rglob("*.py") if "__pycache__" not in p.parts]


def _imports(path: Path) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
    return out


# ---- R063 -------------------------------------------------------------------------------------------------------
def test_r063_core_never_imports_pipeline() -> None:
    """CI runs only core+pipeline tests, so the research-package copy (packages/research/tests/test_import_direction.py)
    is not enough on its own."""
    assert (ROOT / "packages/research/tests/test_import_direction.py").exists()
    bad = [str(p.relative_to(ROOT)) for p in _py(CORE_SRC) if any(m.startswith("echotales.pipeline") for m in _imports(p))]
    assert not bad, bad


# ---- R064 -------------------------------------------------------------------------------------------------------
def test_r064_state_of_signature_and_reader_default() -> None:
    from echotales.core.enums import OBSERVER_READER
    from echotales.core.state import StateResolver

    params = inspect.signature(StateResolver.state_of).parameters
    assert list(params) == ["self", "target_id", "target_kind", "timeline_id", "position", "observer_id", "knowledge_pos",
                            "include_plausible", "recorder"]
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for n, p in params.items() if n not in ("self", "target_id"))
    assert params["observer_id"].default is None  # None means the resolver default
    assert inspect.signature(StateResolver.__init__).parameters["default_observer"].default == OBSERVER_READER


# ---- R065 -------------------------------------------------------------------------------------------------------
def test_r065_local_only_points_at_the_api_client_gate() -> None:
    from echotales.pipeline.config import Settings

    assert (ROOT / "packages/pipeline/tests/test_no_api_clients.py").exists()  # the import/endpoint scan lives there
    assert Settings.model_fields["llm_mode"].default.value.lower() == "stub"
    assert Settings.model_fields["model_backend"].default.value.lower() == "stub"


# ---- R066 -------------------------------------------------------------------------------------------------------
_TAG = re.compile(r"""['"]?([a-z][a-z0-9._-]*:[0-9]+(?:\.[0-9]+)?b[a-z0-9._-]*)['"]?""")
_DEFAULT_FILES = [
    PIPE_SRC / "echotales/pipeline/config.py", PIPE_SRC / "echotales/pipeline/compute.py",
    PIPE_SRC / "echotales/pipeline/llm/tasks.py", PIPE_SRC / "echotales/pipeline/engines/registry.py",
    ROOT / "config.json", ROOT / ".env.example",
]


def _size_b(tag: str) -> float:
    return float(re.search(r":([0-9]+(?:\.[0-9]+)?)b", tag).group(1))  # type: ignore[union-attr]


def _default_tags() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for f in _DEFAULT_FILES:
        if not f.exists():
            continue
        if f.suffix == ".py":  # string literals only: a docstring naming a refused tag is not a default
            lines = [v for _ln, v in _code_strings(f)]
        else:
            lines = f.read_text().splitlines()
        for line in lines:
            for m in _TAG.finditer(line):
                found.setdefault(m.group(1), set()).add(f.name)
    return found


#: Documented exception: the reader default is gemma2:9b (D62: measured LotM 96.5, RI 96.4, ORV 89.7), 9B > the
#: 8B ceiling in the replan. The product config is NOT changed here; the owner decides (R066 failed_gate).
DOCUMENTED_OVERSIZE = {"gemma2:9b"}


def test_r066_default_model_tags_are_parsed_and_only_the_documented_one_exceeds_8b() -> None:
    tags = _default_tags()
    assert {"qwen2.5:7b", "qwen3:8b"} <= set(tags)  # the scan really reads the defaults
    oversize = {t for t in tags if _size_b(t) > 8.0}
    assert oversize <= DOCUMENTED_OVERSIZE, f"new >8B model tag in defaults: {oversize - DOCUMENTED_OVERSIZE}"


@pytest.mark.xfail(strict=True, reason="R066 failed_gate: reader default gemma2:9b is 9B (> 8B); D62 keeps it, owner decides")
def test_r066_no_default_exceeds_8b() -> None:
    assert not {t for t in _default_tags() if _size_b(t) > 8.0}


# ---- R067 -------------------------------------------------------------------------------------------------------
#: Every `DELETE FROM self_entity` in production code. None is a merge: a merge is a logged MERGE event plus re-pointed
#: mentions (corrections._apply_merge). These are a rebuild, a purge of non-person false positives, and the retraction of
#: the pipeline's own provisional chains. A new site fails the test.
SELF_DELETE_ALLOW = {
    "resolve/runner.py": "full re-resolve of one novel; human merges are replayed (corrections.replay_applied_merges)",
    "anaphora/provisional_chains.py": "retract of the pipeline's own PROVISIONAL/MERGED chain selves",
    "persona/reference_gen.py": "purge of entities judged not to be characters",
    "knowledge/location_extract.py": "purge of invalid location names",
}


def test_r067_self_entity_deletes_are_the_known_non_merge_sites() -> None:
    sites = {str(p.relative_to(PIPE_SRC / "echotales/pipeline")) for p in _py(PIPE_SRC)
             if re.search(r"DELETE FROM self_entity", p.read_text())}
    sites |= {str(p.relative_to(CORE_SRC)) for p in _py(CORE_SRC) if re.search(r"DELETE FROM self_entity", p.read_text())}
    assert sites == set(SELF_DELETE_ALLOW), sites ^ set(SELF_DELETE_ALLOW)


def test_r067_merge_is_an_event_and_deletes_no_self_row() -> None:
    from echotales.core.enums import EventType, TargetKind
    from echotales.core.models import DiscoursePosition, Self
    from echotales.core.store import Store
    from echotales.pipeline import corrections as cr

    st = Store(":memory:")
    st.add_novel("n", "N", "n.epub", "generic")
    for sid in ("n:a", "n:b"):
        st.add_self(Self(id=sid, novel_id="n", kind=TargetKind.SELF, canonical_label=sid,
                         first_attested_pos=DiscoursePosition(chapter=1)))
    corr = cr.Correction(id="c1", novel_id="n", type=cr.CorrectionType.MERGE_ENTITIES, payload={"from_id": "n:a", "into_id": "n:b"})
    cr._apply_merge(st, corr, seq=st.next_seq())
    assert {s.id for s in st.all_selves("n")} == {"n:a", "n:b"}
    assert any(e.type is EventType.MERGE and e.payload["from_id"] == "n:a" for e in st.iter_events())
    assert not any(re.search(r"DELETE\s+FROM\s+self_entity", inspect.getsource(f)) for f in (cr._apply_merge, cr.replay_applied_merges))


# ---- R068 + R003 ------------------------------------------------------------------------------------------------
def test_r068_r003_every_proposal_link_rests_on_a_promoted_hypothesis_with_projection_support() -> None:
    from echotales.core.enums import HypothesisStatus, ResolutionMethod
    from echotales.pipeline.anaphora import proposal_checker as pc
    from test_proposal_checker import FC, _run, _scorer, _store

    st = _store()
    props, _ = _run(st, FC)
    rep = pc.apply_proposals(st, "n", props, _scorer(fc_vote=5.0), min_p=0.9)
    assert rep.promoted == 2
    linked = [m for m in st.get_mentions("n", 1.0) if m.method is ResolutionMethod.PRONOUN_PROPOSAL]
    assert len(linked) == 2
    for m in linked:
        support = st.projection_support_for(m.id)
        assert support, f"{m.id} linked without projection_support"
        assert all(st.get_hypothesis(h).status is HypothesisStatus.PROMOTED for h, _ in support)


def test_r068_r003_below_threshold_external_cluster_writes_nothing_canonical() -> None:
    from echotales.core.enums import HypothesisStatus, ResolutionMethod
    from echotales.pipeline.anaphora import proposal_checker as pc
    from test_proposal_checker import FC, _run, _scorer, _store

    st = _store()
    props, _ = _run(st, FC)
    pc.apply_proposals(st, "n", props, _scorer(fc_vote=5.0), min_p=0.999999)
    assert not [m for m in st.get_mentions("n", 1.0) if m.method is ResolutionMethod.PRONOUN_PROPOSAL]
    assert st.list_hypotheses("n", status=HypothesisStatus.ACTIVE)  # kept as hypotheses, not facts


def test_r068_r003_provisional_chain_self_only_via_promoted_hypothesis() -> None:
    from echotales.core.enums import HypothesisStatus, ResolutionMethod
    from echotales.pipeline.anaphora import provisional_chains as pcn
    from test_provisional_chains import CLUSTERS, _scorer, _store

    st = _store()
    cands, _ = pcn.build_chain_candidates(st, "n", CLUSTERS, chapters=[1.0])
    pcn.apply_chains(st, "n", cands, _scorer(3.0), min_p=0.9)
    chained = [m for m in st.get_mentions("n", 1.0) if m.method is ResolutionMethod.PROPOSAL_CHAIN]
    assert chained
    hyp = st.get_hypothesis("hyp:chain:1:0:n:prov:1:0")
    assert hyp.status is HypothesisStatus.PROMOTED
    assert st.projection_support_for("n:prov:1:0") or st.conn.execute("SELECT 1 FROM projection_support WHERE hypothesis_id=?", (hyp.id,)).fetchone()
    st2 = _store()
    cands2, _ = pcn.build_chain_candidates(st2, "n", CLUSTERS, chapters=[1.0])
    pcn.apply_chains(st2, "n", cands2, _scorer(-3.0), min_p=0.9)
    assert st2.get_self("n:prov:1:0") is None  # no hypothesis promoted, no Self written


# ---- R069 -------------------------------------------------------------------------------------------------------
def test_r069_future_information_leak_tests_exist() -> None:
    for rel in ("packages/core/tests/test_spoiler_reader.py", "packages/pipeline/tests/test_prefix_faithfulness_algebra.py",
                "packages/pipeline/tests/test_prefix_faithfulness_readset.py", "packages/pipeline/tests/test_resolve_prefix.py"):
        assert (ROOT / rel).read_text().count("def test_") >= 1, rel


# ---- R070 -------------------------------------------------------------------------------------------------------
_GENERIC_NAME_WORDS = {"the", "and", "his", "her"}


def _gold_names() -> set[str]:
    names: dict[str, int] = {}
    for f in ("reverend-insanity", "lord-of-the-mysteries", "omniscient-readers-viewpoint"):
        p = ROOT / "data/gold" / f"{f}.jsonl"
        if not p.exists():
            continue
        for line in p.read_text().splitlines():
            r = json.loads(line)
            if r.get("kind") == "character" and r.get("alias_type") == "RIGID_NAME":
                n = str(r.get("identity") or "")
                if len(n) >= 5 and n[0].isupper() and n.lower() not in _GENERIC_NAME_WORDS:
                    names[n] = names.get(n, 0) + 1
    return {n for n, c in names.items() if c >= 5}


def _code_strings(path: Path) -> list[tuple[int, str]]:
    """String literals in code, excluding docstrings; comments are never tokens of interest."""
    tree = ast.parse(path.read_text())
    doc_ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                doc_ids.add(id(first.value))
    return [(n.lineno, n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in doc_ids]


#: Pre-existing hits (reported, not deleted): production code that names a gold character in a string literal.
#: First run 2026-12-10: eval/generate_gold.py (seed character lists for drafting gold; eval tool, never on the product
#: path) and render/direction.py (a director-prompt example naming a protagonist: a real novel-specific string in a
#: production prompt, reported as a finding). The test fails on any other file.
NOVEL_NAME_HITS_ALLOW: set[str] = {
    "packages/pipeline/src/echotales/pipeline/eval/generate_gold.py",
    "packages/pipeline/src/echotales/pipeline/render/direction.py",
}


def test_r070_no_new_novel_specific_names_in_production_code() -> None:
    names = _gold_names()
    if not names:
        pytest.skip("data/gold not present")
    pat = re.compile(r"\b(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")\b")
    hits: dict[str, set[str]] = {}
    for root in (PIPE_SRC, CORE_SRC):
        for p in _py(root):
            for _ln, s in _code_strings(p):
                for m in pat.finditer(s):
                    hits.setdefault(str(p.relative_to(ROOT)), set()).add(m.group(1))
    new = set(hits) - NOVEL_NAME_HITS_ALLOW
    assert not new, {f: sorted(hits[f]) for f in sorted(new)}


# ---- R071 -------------------------------------------------------------------------------------------------------
_WRITE = re.compile(r"write_text|write_bytes|write_jsonl|open\([^)]*['\"][wa]b?['\"]|json\.dump\(|\.unlink\(|shutil\.|\.rename\(|\.replace\(")
#: Production code that can write under data/gold: both write MODEL-drafted files with distinct names, never the
#: human-written reference files themselves (those are eval-only inputs). Reported as findings.
GOLD_WRITE_ALLOW = {"commands.py", "eval/generate_gold.py"}


def test_r071_only_known_draft_writers_touch_data_gold() -> None:
    hits = set()
    for p in _py(PIPE_SRC):
        text = p.read_text()
        if "GOLD_DIR" not in text and "data/gold" not in text:
            continue
        for stmt in ast.walk(ast.parse(text)):
            if isinstance(stmt, ast.stmt) and not isinstance(stmt, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef, ast.If, ast.For, ast.With, ast.Try)):
                seg = ast.get_source_segment(text, stmt) or ""
                if ("GOLD_DIR" in seg or "data/gold" in seg) and _WRITE.search(seg):
                    hits.add(str(p.relative_to(PIPE_SRC / "echotales/pipeline")))
    assert hits <= GOLD_WRITE_ALLOW, hits - GOLD_WRITE_ALLOW


# ---- R072 / R101 ------------------------------------------------------------------------------------------------
def test_r072_r101_every_schema_revision_has_a_migration_test() -> None:
    from echotales.core.store import SCHEMA_VERSION

    t = ROOT / f"packages/core/tests/test_schema_v{SCHEMA_VERSION}_migration.py"
    assert t.exists(), f"SCHEMA_VERSION={SCHEMA_VERSION} has no migration test"
    assert f"SCHEMA_VERSION == {SCHEMA_VERSION}" in t.read_text() and f"v{SCHEMA_VERSION - 1}" in t.read_text()


# ---- R096 (adapter compatibility) -------------------------------------------------------------------------------
def test_r096_adapter_modules_import_and_keep_their_public_entry_points() -> None:
    from echotales.pipeline.anaphora import proposal_checker, provisional_chains

    for mod, names in ((proposal_checker, ("build_proposals", "apply_proposals", "retract_proposal_links")),
                       (provisional_chains, ("build_chain_candidates", "apply_chains", "retract_provisional_chains"))):
        assert all(callable(getattr(mod, n)) for n in names)


# ---- R097 / R098 ------------------------------------------------------------------------------------------------
def test_r097_r098_experimental_envs_are_isolated_and_pinned() -> None:
    req = ROOT / "scripts/eval/fastcoref_env/requirements.txt"
    pkgs = [ln for ln in req.read_text().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    assert pkgs and all("==" in ln for ln in pkgs), pkgs
    assert (ROOT / "scripts/eval/fastcoref_env/setup.sh").exists()
    # the product package set must not depend on the experimental coref libraries
    pyproject = (ROOT / "packages/pipeline/pyproject.toml").read_text().lower()
    assert "fastcoref" not in pyproject and "booknlp" not in pyproject
    # BookNLP runs in its own interpreter (data/scratch/booknlp_venv), never the main venv
    assert "never the main .venv" in (ROOT / "scripts/eval/booknlp_run.py").read_text()


# ---- R100 -------------------------------------------------------------------------------------------------------
def test_r100_one_gpu_model_at_a_time_guard_exists() -> None:
    from echotales.pipeline import compute

    src = inspect.getsource(compute)
    assert "unload" in src and "local-low" in src
    assert (PIPE_SRC / "echotales/pipeline/gpu.py").exists()


# ---- R102 -------------------------------------------------------------------------------------------------------
def test_r102_replan_synthetic_tests_contain_no_novel_names() -> None:
    names = _gold_names() | {"Fang Yuan", "Gu Yue", "Klein Moretti", "Kim Dokja", "Reverend Insanity"}
    tests = ROOT / "packages"
    scanned = [p for p in list(tests.glob("*/tests/test_*.py")) if re.search(
        r"reveal_ledger|replan|repair|revelation|frames|hypothes|epistemic|dependency|ledger|designation_continuity|proposal_checker|provisional_chains",
        p.name)]
    assert scanned
    bad = {}
    for p in scanned:
        if p.name == "test_replan_invariants.py":
            continue
        text = p.read_text()
        found = [n for n in names if n in text]
        if found:
            bad[p.name] = sorted(found)
    assert not bad, bad


# ---- R117 -------------------------------------------------------------------------------------------------------
def test_r117_no_unproven_superiority_claim_in_replan_outputs() -> None:
    gate = json.loads((ROOT / "data/eval/replan/REPLAN_TRACEABILITY.json").read_text())
    by = {r["id"]: r for r in gate["requirements"]}
    assert by["R117"]["status"] in gate["statuses"]
    for p in (ROOT / "data/eval/replan").glob("*.md"):
        t = p.read_text().lower()
        assert not re.search(r"\b(state[- ]of[- ]the[- ]art|outperforms all|beats booknlp)\b", t), p.name
