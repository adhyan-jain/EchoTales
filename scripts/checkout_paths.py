"""Find shared scratch inputs even when a harness runs from a linked worktree."""

import os
import subprocess
from pathlib import Path


def main_checkout() -> Path:
    repo = Path(__file__).resolve().parents[1]
    common = subprocess.check_output(["git", "rev-parse", "--git-common-dir"], cwd=repo, text=True).strip()
    return (repo / common).resolve().parent


def data_dir() -> Path:
    override = os.environ.get("ECHOTALES_DATA")
    return Path(override) if override else main_checkout() / "data"


if __name__ == "__main__":
    print(main_checkout())
