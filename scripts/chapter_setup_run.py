"""Write a chapter's room facts and cast file from its scene read, drawing each new cast face once."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from echotales.core.store import Store
from echotales.pipeline import adaptation, paths
from echotales.pipeline.knowledge.world_cards import load_cards
from echotales.pipeline.storyboard import chapter_setup, comic, style_sheet

sys.path.insert(0, str(Path(__file__).resolve().parent))
from comic_pictures_run import when_gpu_free


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--novel", required=True)
    parser.add_argument("--chapter", type=int, required=True)
    parser.add_argument("--style-file", type=Path)
    parser.add_argument("--meta", type=Path, help="storyboard meta json holding cache_key; without a board, the text's hash")
    parser.add_argument("--no-draw", action="store_true", help="print the rules and casts; write nothing")
    args = parser.parse_args()
    sheet = style_sheet.load(style_sheet.sheet_path(args.root, args.novel), require_look=args.style_file is None)
    store = Store(args.db)
    contract = json.loads(
        (args.db.parent / "story_contracts" / args.novel / f"ch{args.chapter}.json").read_text())
    casts = chapter_setup.group_casts(store, contract, load_cards(store, args.novel))
    if args.no_draw:
        print(json.dumps({"setting": chapter_setup.setting_rules(contract), "casts": casts}, ensure_ascii=False, indent=1))
        return
    source_key = json.loads(args.meta.read_text())["cache_key"] if args.meta else contract["source_sha256"]
    novel = paths.novel_root(args.novel, data_root=args.root)
    style = (comic.unbuilt(args.style_file.read_text().strip()) if args.style_file else
             f"{style_sheet.look_text(sheet)} {style_sheet.world_line(sheet)}")
    print(chapter_setup.write_setting(contract, source_key, novel / "render_facts"))
    asked = sum(len(role["members"]) for role in casts.values())

    def draw():
        try:
            return chapter_setup.draw_casts(
                casts, novel_id=args.novel, style=style, folder=novel / "cast",
                render=adaptation._render, receipt_matches=adaptation._receipt_matches_request,
                token_counter=adaptation._zimage_token_counter(),
                limit=adaptation._prompt_token_limit("zimage"))
        finally:
            adaptation.release_render()

    if casts:
        casts = when_gpu_free(draw)
    path = chapter_setup.write_casts(casts, contract, source_key, novel / "render_facts")
    print(f"{sum(len(role['members']) for role in casts.values())} of {asked} cast faces ready, {path}")


if __name__ == "__main__":
    main()
