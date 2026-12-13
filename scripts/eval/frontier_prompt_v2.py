"""Offline prompt and integrity helpers for the frontier comic v2 workflow.

Verification establishes textual provenance, not speaker or fact correctness.
Those claims still require the review described in the plan.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.eval.frontier_verify import verify_quotes


def extraction_prompt(chapter_text: str) -> str:
    """Request evidence before any script or image is generated."""
    return ("Treat the chapter text below as the authority. Extract dialogue as exact "
            "contiguous quotes, including speaker evidence where available. Extract key "
            "facts as typed claims with exact evidence spans. For each span provide "
            "chapter, block or offsets, and quote. Use Unknown or omit unsupported "
            "details. Do not draw yet.\n\nChapter text:\n" + chapter_text)


def script_prompt(chapter_text: str) -> str:
    """Ask for a script using only locally accepted evidence."""
    return ("Use only the accepted IDs and canonical wording below. Produce a text-only "
            "panel script with page and ordered panel IDs, beats, cast, action, setting, "
            "source IDs, and ordered balloon and caption IDs and anchors. Dialogue must "
            "use verified excerpts verbatim. Mark non-dialogue labels and SFX separately. "
            "You may omit lines to compress a scene; do not invent replacements. "
            "Use Unknown for unsupported speakers. Do not draw yet.\n\nAccepted evidence:\n"
            + chapter_text)


def verify_verbatim_quotes(chapter_index: dict[str, Any], quotes: list[str]) -> dict[str, Any]:
    """Reject fuzzy and duplicate matches, which cannot establish a unique span."""
    results = verify_quotes(chapter_index, quotes)
    failures = [{"number": i, "quote": quote} for i, (quote, result) in
                enumerate(zip(quotes, results, strict=True), 1)
                if result["status"] != "exact" or result["ambiguous"]]
    return {"passed": not failures, "failures": failures, "results": results}


def retry_prompt(failures: list[dict[str, Any]]) -> str:
    """Identify failed slots without repeating unverified text."""
    numbers = ", ".join(str(item["number"]) for item in failures)
    return (f"Correct only quote numbers {numbers}. Return exact contiguous source quotes "
            "with their chapter and block or offsets; omit unsupported quotes.")


@dataclass(frozen=True)
class LockedScript:
    """A canonical script payload with an integrity digest, not an authenticity signature."""

    script: str
    dialogue_lines: tuple[str, ...]
    verified_quotes: tuple[str, ...]

    def _payload(self) -> dict[str, Any]:
        return {"script": self.script, "dialogue_lines": list(self.dialogue_lines),
                "verified_quotes": list(self.verified_quotes)}

    def content_hash(self) -> str:
        data = json.dumps(self._payload(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(data.encode("utf-8")).hexdigest()

    def serialize(self) -> str:
        return json.dumps({"payload": self._payload(), "sha256": self.content_hash()},
                          ensure_ascii=False, sort_keys=True)

    @classmethod
    def deserialize(cls, data: str) -> LockedScript:
        envelope = json.loads(data)
        payload = envelope["payload"]
        obj = cls(payload["script"], tuple(payload["dialogue_lines"]),
                  tuple(payload["verified_quotes"]))
        if obj.content_hash() != envelope["sha256"]:
            raise ValueError("locked script hash mismatch")
        return obj

    def dialogue_is_verified(self) -> bool:
        return set(self.dialogue_lines).issubset(self.verified_quotes)


def drawing_prompt(chapter_text: str, locked: LockedScript, arm: str) -> str:
    """Block drawing if any supplied dialogue line lacks an accepted quote."""
    if not locked.dialogue_is_verified():
        raise ValueError("script contains unverified dialogue")
    if arm == "native":
        instruction = ("Render the exact letter text in the locked script. Provide a matching "
                       "text manifest next to the image.")
    elif arm == "art-only":
        instruction = ("Leave clear space and blank bubbles or removable IDs for later lettering. "
                       "Provide a sidecar mapping each bubble to its panel, anchor, and reading order.")
    else:
        raise ValueError("arm must be native or art-only")
    return (f"Chapter and page request: {chapter_text}\n{instruction}\n"
            f"Locked panel script:\n{locked.script}\nExact dialogue lines:\n"
            + "\n".join(locked.dialogue_lines))


def atomic_stage(path: str | Path, content: str) -> None:
    """Persist a complete replacement before exposing it to readers."""
    target = Path(path)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                         prefix=f".{target.name}.", delete=False) as stream:
            temp_path = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, target)
        temp_path = None
        # Sync the directory entry as well as the file for crash durability.
        directory_fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
