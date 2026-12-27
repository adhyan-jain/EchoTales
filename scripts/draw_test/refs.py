"""Stage 1: four candidate character pictures per person (Z-Image) and four empty backgrounds per place (klein)."""

from __future__ import annotations

import argparse

import common


def stages() -> list[tuple[str, list[dict]]]:
    people, places = [], []
    for scene in common.SCENES:
        data = common.load(scene)
        for k in common.TRIES:
            for name, look in data["people"].items():
                if not (path := common.ref_path(scene, name, k)).is_file():
                    prompt = common.text_of(common.STYLE, "Full figure from head to feet, standing, front view", look,
                                            "One single person alone, plain empty backdrop", common.CLOSING)
                    people.append(common.request(path, prompt, common.seed_of(f"ref:{scene}", name, k), "tall"))
            for name, look in data["places"].items():
                if not (path := common.ref_path(scene, name, k)).is_file():
                    prompt = common.text_of(common.STYLE, "An empty view of a place with no people and no creatures",
                                            look, common.CLOSING)
                    places.append(common.request(path, prompt, common.seed_of(f"ref:{scene}", name, k), "square"))
    return [("zimage", people), ("klein", places)]


def main(argv: list[str] | None = None) -> None:
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    todo = stages()
    common.check(todo)
    for backend, requests in todo:
        common.draw(backend, requests)


if __name__ == "__main__":
    main()
