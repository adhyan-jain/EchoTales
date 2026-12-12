"""Synthetic regression cases for the frontier verification readouts."""
import hashlib
import json
import subprocess
import sys
import zipfile

import pytest
from echotales.pipeline.ingest.adapters import get_adapter
from echotales.pipeline.ingest.epub import Epub

from scripts.eval.frontier_verify import build_chapter_index, dialogue_metrics, verify_quotes


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "invented.epub"
    opf = '''<package xmlns="http://www.idpf.org/2007/opf"><manifest>
      <item id="text" href="text.xhtml" media-type="application/xhtml+xml"/>
      <item id="toc" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
      </manifest><spine><itemref idref="text"/></spine></package>'''
    ncx = '''<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>
      <navPoint playOrder="1"><navLabel><text>Chapter 1</text></navLabel><content src="text.xhtml#one"/></navPoint>
      <navPoint playOrder="2"><navLabel><text>Chapter 2</text></navLabel><content src="text.xhtml#two"/></navPoint>
      </navMap></ncx>'''
    html = '''<html><head><meta charset="utf-8"/></head><body><h1 id="one">Chapter 1</h1>
      <p>“The little bird sings beside the old stone bridge today.”</p>
      <p>“Wait here.” Then “Wait here.”</p>
      <p>The silent moon is made of cheese.</p>
      <h1 id="two">Chapter 2</h1><p>“A different chapter has its own words.”</p>
      </body></html>'''
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("book.opf", opf)
        archive.writestr("toc.ncx", ncx)
        archive.writestr("text.xhtml", html)
    return path


def test_index_matches_ingestion_and_offsets(book):
    index = build_chapter_index(book, 1)
    with Epub(book) as epub:
        chapter = next(get_adapter("generic")(epub, "test").chapters())
    assert index["blocks"] == [{"index": b.index, "text": b.text} for b in chapter.blocks]
    assert index["source_sha256"] == hashlib.sha256(book.read_bytes()).hexdigest()
    result = verify_quotes(index, ["little bird", "different chapter"])
    hit = result[0]["matches"][0]
    assert index["blocks"][hit["block"]]["text"][hit["start"]:hit["end"]] == "little bird"
    assert result[1]["status"] == "unmatched"


def test_dialogue_scores_and_ambiguity(book):
    index = build_chapter_index(book, 1)
    units = [
        '"The little bird sings beside the old stone bridge today."',
        "The little bird sings beside the old stone bridge tonight",
        "Wait here.",
        "The silent moon is made of cheese.",
        {"parts": ["The little bird sings", "beside the old stone bridge today."],
         "names": ["Mira", "Ghost"], "kinship": ["sister"], "ranks": ["captain"]},
        "Wait there.",
        {"text": None},
    ]
    result = dialogue_metrics(index, units, ["Mira", "sister", "captain"])
    assert result["counts"] == {"exact": 3, "fuzzy": 1, "unmatched": 2, "unreadable": 1}
    assert result["units"][2]["ambiguous"]
    assert result["assertions"]["names"]["unattested"] == ["ghost"]
    assert result["exact_precision"] == 3 / 7
    assert dialogue_metrics(index, ["The silent moon is made of cheese."])["exact_precision"] == 0
    assert dialogue_metrics(index, [])['exact_precision'] is None


def test_cli(book, tmp_path):
    units = tmp_path / "units.json"
    units.write_text(json.dumps(["Wait here."]), encoding="utf-8")
    result = subprocess.run([sys.executable, "scripts/eval/frontier_verify.py", "--epub", str(book),
                             "--chapter", "1", "--units", str(units)],
                            capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)["metrics"]["counts"]["exact"] == 1
