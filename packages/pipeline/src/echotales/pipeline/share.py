"""Export a project's finished media as a ZIP, and optionally publish it to S3-compatible storage.

Sharing is opt-in by construction: with no `ECHOTALES_SHARE_*` settings `share_status()` reports
`configured: False` and `share_bundle()` refuses, so nothing can leave the machine by accident. A
download never needs any of this.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: Same folders the Studio's output library lists; the export is "what you see there", nothing else.
EXPORT_KINDS = ("panels", "video", "audio", "pages")
EXPORT_MANIFEST_SCHEMA_VERSION = 2
STORY_DATABASE_ARCHIVE_PATH = "db/story.db"

_README = """This folder was made with EchoTales (https://github.com/adhyan-jain/EchoTales).
panels/  comic images     audio/  voice recordings     video/  finished clips
db/story.db (when opted in)  narrative knowledge database snapshot (may contain full imported chapter text and source-derived evidence/knowledge)
Only share generated media and any opted-in db/story.db snapshot (including imported chapter text and source-derived evidence/knowledge) if you have the rights to distribute all of it.
"""


def _snapshot_sqlite_db(src: Path, dst: Path) -> None:
    """Create a consistent SQLite snapshot of `src` at `dst` using SQLite's online backup API."""
    if not src.is_file():
        raise FileNotFoundError(f"story database not found: {src}")
    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{dst}{suffix}")
        if p.exists():
            p.unlink()
    source_uri = f"{src.resolve().as_uri()}?mode=ro"
    source = sqlite3.connect(source_uri, uri=True)
    out = sqlite3.connect(dst)
    try:
        with out:
            source.backup(out)
    finally:
        out.close()
        source.close()


def build_export_zip(
    novel_id: str,
    title: str,
    root: Path,
    dest: Path,
    *,
    include_story_database: bool = False,
    db_path: Path | None = None,
) -> Path:
    """Zip the media under `root/<kind>/` plus a manifest and README into `dest`.

    When `include_story_database` is explicitly True, a consistent SQLite snapshot of `db_path`
    is included at `db/story.db` (which may contain full imported chapter text in `chapter.blocks_json`
    and `span.text`, plus source-derived evidence/knowledge) and recorded in `manifest.json`.
    Standalone source files (e.g., .epub), credentials, and arbitrary project-root files are never included.

    Raises FileNotFoundError when there is nothing to export, so the caller can say "make something first"
    instead of handing someone an empty archive.
    """
    if not isinstance(include_story_database, bool):
        raise ShareError("include_story_database must be a boolean")
    resolved_root = root.resolve()
    files: list[Path] = []
    for kind in EXPORT_KINDS:
        kind_dir = root / kind
        if kind_dir.is_symlink() or not kind_dir.is_dir():
            continue
        resolved_kind_dir = kind_dir.resolve()
        if not resolved_kind_dir.is_relative_to(resolved_root):
            continue
        for p in sorted(kind_dir.rglob("*")):
            if p.is_symlink() or not p.is_file():
                continue
            if not p.resolve().is_relative_to(resolved_kind_dir):
                continue
            files.append(p)
    if not files:
        raise FileNotFoundError("nothing has been generated for this project yet")
    if include_story_database and db_path is None:
        raise FileNotFoundError("story database path is required when include_story_database is True")

    dest.parent.mkdir(parents=True, exist_ok=True)
    archive_files = [str(p.relative_to(root)) for p in files]
    if include_story_database:
        archive_files.append(STORY_DATABASE_ARCHIVE_PATH)
    manifest: dict[str, Any] = {
        "schema_version": EXPORT_MANIFEST_SCHEMA_VERSION,
        "novel_id": novel_id,
        "title": title,
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "includes_story_database": include_story_database,
        "files": archive_files,
    }
    if include_story_database:
        manifest["story_database"] = STORY_DATABASE_ARCHIVE_PATH

    # Media is already compressed; DEFLATE would spend CPU on videos and PNGs for no size gain.
    with tempfile.TemporaryDirectory() as tmpdir:
        db_snapshot: Path | None = None
        if include_story_database:
            assert db_path is not None
            db_snapshot = Path(tmpdir) / "story.db"
            _snapshot_sqlite_db(db_path, db_snapshot)
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_STORED) as zf:
            for p in files:
                zf.write(p, str(p.relative_to(root)))
            if db_snapshot is not None:
                zf.write(db_snapshot, STORY_DATABASE_ARCHIVE_PATH)
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
            zf.writestr("README.txt", _README)
    return dest


@dataclass(frozen=True)
class ShareConfig:
    endpoint_url: str | None
    bucket: str
    access_key: str | None
    secret_key: str | None
    prefix: str = "community"
    public_base_url: str | None = None

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> ShareConfig | None:
        """Use the normal AWS credential chain unless explicit compatibility keys are set."""
        e = os.environ if env is None else env
        bucket, ak, sk = (e.get(k, "").strip() for k in ("ECHOTALES_SHARE_BUCKET", "ECHOTALES_SHARE_ACCESS_KEY", "ECHOTALES_SHARE_SECRET_KEY"))
        if not bucket or bool(ak) != bool(sk):
            return None
        return cls(
            endpoint_url=e.get("ECHOTALES_SHARE_ENDPOINT", "").strip() or None,
            bucket=bucket,
            access_key=ak or None,
            secret_key=sk or None,
            prefix=e.get("ECHOTALES_SHARE_PREFIX", "community").strip().strip("/") or "community",
            public_base_url=(e.get("ECHOTALES_SHARE_PUBLIC_URL", "").strip().rstrip("/") or None),
        )


def share_status(env: dict[str, str] | None = None) -> dict[str, Any]:
    """What the UI may show: whether sharing is on and where, never a key."""
    cfg = ShareConfig.from_env(env)
    return {"configured": cfg is not None, "destination": cfg.bucket if cfg else None}


class ShareError(Exception):
    pass


_SLUG = re.compile(r"[^a-z0-9-]+")


def validate_share_request(
    cfg: ShareConfig | None,
    rights_confirmed: Any,
    *,
    include_story_database: Any = False,
    story_database_rights_confirmed: Any = False,
) -> None:
    """Ensure sharing is configured and required rights are explicitly confirmed with boolean True."""
    if cfg is None:
        raise ShareError("sharing is not set up")
    if rights_confirmed is not True:
        raise ShareError("confirm that you have the rights to distribute this generated media")
    if not isinstance(include_story_database, bool):
        raise ShareError("include_story_database must be a boolean")
    if include_story_database is True:
        if not isinstance(story_database_rights_confirmed, bool) or story_database_rights_confirmed is not True:
            raise ShareError(
                "confirm that you have the rights to distribute the db/story.db snapshot, "
                "including any full imported chapter text and source-derived evidence and knowledge it may contain"
            )


def share_bundle(
    zip_path: Path,
    novel_id: str,
    cfg: ShareConfig | None,
    *,
    rights_confirmed: bool,
    include_story_database: bool = False,
    story_database_rights_confirmed: bool = False,
    client: Any = None,
) -> dict[str, str]:
    """Upload the export ZIP once the user has confirmed they hold the rights. Returns {"key", "url"}.

    `client` is an S3 client; tests pass a fake, real runs build a boto3 one lazily so boto3 stays an optional
    install for people who only download.
    """
    validate_share_request(
        cfg,
        rights_confirmed,
        include_story_database=include_story_database,
        story_database_rights_confirmed=story_database_rights_confirmed,
    )
    assert cfg is not None
    if client is None:
        try:
            import boto3
        except ImportError as exc:
            raise ShareError("install boto3 to enable sharing: pip install boto3") from exc
        client = boto3.client(
            "s3",
            endpoint_url=cfg.endpoint_url,
            # Omit both options for the SDK credential chain (profiles, SSO,
            # instance/task roles, or environment credentials). Long-lived
            # app-specific keys remain supported for existing installations.
            **(
                {"aws_access_key_id": cfg.access_key, "aws_secret_access_key": cfg.secret_key}
                if cfg.access_key and cfg.secret_key else {}
            ),
        )
    slug = _SLUG.sub("-", novel_id.lower()).strip("-") or "story"
    key = f"{cfg.prefix}/{slug}/{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.zip"
    client.upload_file(str(zip_path), cfg.bucket, key)
    url = f"{cfg.public_base_url}/{key}" if cfg.public_base_url else f"s3://{cfg.bucket}/{key}"
    return {"key": key, "url": url}
