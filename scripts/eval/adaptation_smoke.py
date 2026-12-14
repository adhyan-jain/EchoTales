"""Run a self-contained adaptation smoke test.

Example: uv run python scripts/eval/adaptation_smoke.py --output-dir /tmp/adapt-smoke
Use --backend klein or --backend zimage for local GPU rendering; --qwen selects
local Qwen storyboard generation. The fixture and its bible lock are synthetic.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import tempfile
import zipfile
from pathlib import Path

from echotales.core.enums import OBSERVER_READER, TargetKind
from echotales.core.interval import FuzzyInterval
from echotales.core.models import Attribute, DiscoursePosition
from echotales.core.store import Store
from echotales.pipeline import review_gate
from echotales.pipeline.cli import main as cli_main
from PIL import Image

NOVEL = "smoke-lantern"


def fixture(root: Path) -> tuple[Path, Path]:
    epub = root / "fixture.epub"
    files = {
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": ('<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="book.opf" media-type="application/oebps-package+xml"/>'
            '</rootfiles></container>'),
        "book.opf": ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" '
            'version="2.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<dc:title>The Lantern Seed</dc:title><dc:language>en</dc:language>'
            '<dc:identifier id="id">smoke-lantern</dc:identifier></metadata><manifest>'
            '<item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
            '</manifest><spine toc="ncx"><itemref idref="chapter"/></spine></package>'),
        "toc.ncx": ('<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" '
            'version="2005-1"><docTitle><text>The Lantern Seed</text></docTitle><navMap>'
            '<navPoint id="one" playOrder="1"><navLabel><text>Chapter 1: The Seed</text>'
            '</navLabel><content src="chapter.xhtml"/></navPoint></navMap></ncx>'),
        "chapter.xhtml": ('<html xmlns="http://www.w3.org/1999/xhtml"><body>'
            '<p>At dusk, Mira, with short black hair and a blue coat, found a glowing seed by the pond.</p>'
            '<p>Mira brushed her short black hair from her blue coat as a lantern flower opened in the pot.</p>'
            '</body></html>'),
    }
    with zipfile.ZipFile(epub, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    sources = root / "sources.toml"
    sources.write_text(
        f'[[novel]]\nid = "{NOVEL}"\ntitle = "The Lantern Seed"\n'
        f'path = {json.dumps(str(epub))}\nadapter = "generic"\n', encoding="utf-8"
    )
    return epub, sources


def invoke(args: list[str]) -> str:
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = cli_main(args)
    if code:
        raise RuntimeError(f"CLI failed with exit code {code}: {' '.join(args)}")
    return output.getvalue()


def inspect(result: dict, board_path: Path, expected_panels: int) -> dict[str, str]:
    out = Path(result["out_dir"])
    manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
    board = json.loads(board_path.read_text(encoding="utf-8"))
    sequence = json.loads((out / "sequence.json").read_text(encoding="utf-8"))
    if result["status"] != "complete" or manifest["status"] != "complete":
        raise RuntimeError("adaptation did not complete")
    if result["source_verification"] != "verified" or manifest["source_verification"] != "verified":
        raise RuntimeError("source was not verified")
    if len(board["panels"]) != expected_panels or len(sequence["panels"]) != expected_panels:
        raise RuntimeError(f"expected {expected_panels} panels")
    ids = {panel["panel_id"] for panel in board["panels"]}
    if ids != set(manifest["panels"]):
        raise RuntimeError("manifest panel IDs do not match storyboard")
    hashes = {}
    for panel_id, entry in manifest["panels"].items():
        image = Path(entry["receipt"]["output_path"])
        with Image.open(image) as rendered:
            rendered.verify()
        digest = hashlib.sha256(image.read_bytes()).hexdigest()
        if digest != entry["sha256"]:
            raise RuntimeError(f"panel hash mismatch: {panel_id}")
        hashes[panel_id] = digest
    formats = manifest["exports"]["formats"]
    timeline_path = out / manifest["visual_timeline"]
    if hashlib.sha256(timeline_path.read_bytes()).hexdigest() != manifest["visual_timeline_sha256"]:
        raise RuntimeError("visual timeline hash mismatch")
    timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
    if [row["panel_id"] for row in timeline["panels"]] != [row["panel_id"] for row in board["panels"]]:
        raise RuntimeError("visual timeline panel order mismatch")
    if set(formats) != {"comic", "webtoon"}:
        raise RuntimeError("both export formats are required")
    for kind, export in formats.items():
        files = [Path(p) for p in export["paths"]]
        if not files or not all(p.is_file() and p.stat().st_size for p in files):
            raise RuntimeError(f"missing {kind} export")
        if {item["panel_id"] for item in export["layout"]} != ids:
            raise RuntimeError(f"incomplete {kind} layout")
    return hashes


def seed_fixture_bible(store: Store) -> None:
    """Set explicit source-grounded fixture attributes and reader-visible embodiment."""
    entities = [x for x in store.all_selves(NOVEL) if x.canonical_label == "Mira"]
    if len(entities) != 1:
        raise RuntimeError("fixture build did not resolve Mira uniquely")
    bindings = store.get_self_persona_bindings(self_id=entities[0].id)
    if len(bindings) != 1:
        raise RuntimeError("fixture build did not create a unique persona")
    binding = bindings[0]
    interval = FuzzyInterval.open_ended(1, last_evidence=2)
    pos = DiscoursePosition(chapter=1, offset=0)
    store.clear_self_persona_bindings(entities[0].id)
    store.add_self_persona_binding(binding.model_copy(update={
        "interval": interval, "learned_at_pos": pos, "observer_id": OBSERVER_READER,
    }))
    for key, value in (("hair_color", "black"), ("typical_attire", "blue coat")):
        store.add_attribute(NOVEL, Attribute(
            target_kind=TargetKind.PERSONA, target_id=binding.persona_id,
            key=key, value=value, interval=interval, learned_at_pos=pos,
            observer_id=OBSERVER_READER, evidence=value,
        ))
    # The second source paragraph explicitly uses “her” for Mira. Preserve the
    # source quote and its block cutoff; a name alone is never a gender cue.
    store.add_attribute(NOVEL, Attribute(
        target_kind=TargetKind.PERSONA, target_id=binding.persona_id,
        key="visual_presentation", value="feminine", interval=interval,
        learned_at_pos=DiscoursePosition(chapter=1, offset=1), observer_id=OBSERVER_READER,
        evidence="Mira brushed her short black hair from her blue coat",
    ))
    store.conn.commit()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("stub", "klein", "zimage"), default="stub")
    parser.add_argument("--output-dir", type=Path, default=Path("/tmp/echotales-adaptation-smoke"))
    parser.add_argument("--quality", choices=("preview", "standard", "high"), default="preview")
    parser.add_argument("--qwen", action="store_true", help="generate the storyboard with local Qwen")
    args = parser.parse_args()
    if args.qwen and args.backend == "stub":
        parser.error("--qwen requires a real backend; the stub CLI uses deterministic generation")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="run-", dir=args.output_dir.resolve()))
    db = root / "fixture.db"
    _, sources = fixture(root)
    previous = Path.cwd()
    try:
        # The build has relative correction paths; keep every write inside the fixture.
        os.chdir(root)
        invoke(["--db", str(db), "run", "--novel", NOVEL, "--sources", str(sources),
                "--no-llm", "--ner", "heuristic"])
        store = Store(db)
        try:
            seed_fixture_bible(store)
            lock = review_gate.lock_bible(store, NOVEL, "Synthetic smoke fixture only")
        finally:
            store.close()
        command = ["--db", str(db), "adapt", "--novel", NOVEL, "--chapters", "1",
                   "--data-root", str(root), "--quality", args.quality, "--format", "both",
                   "--backend", args.backend]
        if not args.qwen:
            command.append("--deterministic-storyboard")
        result = json.loads(invoke(command))
        board_path = Path(result["out_dir"]) / "storyboard.json"
        board = json.loads(board_path.read_text(encoding="utf-8"))
        meta = json.loads(board_path.with_suffix(".meta.json").read_text(encoding="utf-8"))
        if args.qwen and (meta.get("model") != "qwen3:8b" or meta.get("fallback")):
            raise RuntimeError(f"Qwen storyboard fell back: {meta.get('fallback')}")
        if not board["panels"] or (not args.qwen and len(board["panels"]) != 2):
            raise RuntimeError("unexpected storyboard panel count")
        hashes = inspect(result, board_path, len(board["panels"]))
        manifest_path = Path(result["manifest"])
        before = json.loads(manifest_path.read_text(encoding="utf-8"))
        metadata_before = board_path.with_suffix(".meta.json").read_bytes()
        board_before = board_path.read_bytes()
        attempts_path = Path(result["out_dir"]) / "attempts.jsonl"
        attempts_before = attempts_path.read_bytes() if attempts_path.exists() else b""
        resumed = json.loads(invoke([*command, "--resume"]))
        resumed_hashes = inspect(resumed, board_path, len(board["panels"]))
        after = json.loads(manifest_path.read_text(encoding="utf-8"))
        sessions = ("gpu_sessions", "design_sheet_gpu_sessions", "embedding_gpu_sessions")
        attempts_after = attempts_path.read_bytes() if attempts_path.exists() else b""
        if (resumed["out_dir"] != result["out_dir"] or resumed_hashes != hashes
                or attempts_before != attempts_after
                or metadata_before != board_path.with_suffix(".meta.json").read_bytes()
                or board_before != board_path.read_bytes()
                or any(before.get(key, []) != after.get(key, []) for key in sessions)
                or before.get("panels") != after.get("panels")):
            raise RuntimeError("resume performed new work or changed panel hashes")
        if any(not sheet.get("reused") for sheet in after.get("design_sheets", [])):
            raise RuntimeError("resume regenerated a design sheet")
        references = before.get("references", {})
        sheet_ids = {sheet["asset_id"] for sheet in before.get("design_sheets", [])}
        imported_sheets = {item["asset_id"] for info in references.values()
                           for item in info.get("provenance", []) if item["asset_id"] in sheet_ids}
        print(json.dumps({"fixture_dir": str(root), "backend": args.backend,
                          "quality": args.quality, "bible_lock": lock,
                          "storyboard": {"model": meta.get("model"),
                                         "fallback": meta.get("fallback"),
                                         "metadata": str(board_path.with_suffix(".meta.json")),
                                         "path": str(board_path),
                                         "source_links": [{"panel_id": panel["panel_id"],
                                                           "source_blocks": panel["source_blocks"],
                                                           "span_ids": [letter.get("source_span_id")
                                                                        for letter in panel["letters"]]}
                                                          for panel in board["panels"]],
                                         "gpu_session": meta.get("gpu_session")},
                          "sessions": {key: before.get(key, []) for key in sessions},
                          "design_sheet_count": len(before.get("design_sheets", [])),
                          "imported_sheet_count": len(imported_sheets),
                          "reference_count": sum(len(info.get("references", [])) for info in references.values()),
                          "design_sheets": before.get("design_sheets", []),
                          "clip_status": before.get("embedding_status"),
                          "clip_observations": [{"panel_id": item.get("panel_id"),
                                                 "visual_similarity": item.get("visual_similarity")}
                                                for item in before.get("observations", [])],
                          "result": result, "panel_hashes": hashes, "resume_verified": True}, indent=2))
    finally:
        os.chdir(previous)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
