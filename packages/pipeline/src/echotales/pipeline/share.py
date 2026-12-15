"""Export a project's finished media as a ZIP, and optionally publish it to S3-compatible storage.

Sharing is opt-in by construction: with no `ECHOTALES_SHARE_*` settings `share_status()` reports
`configured: False` and `share_bundle()` refuses, so nothing can leave the machine by accident. A
download never needs any of this.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

#: Same folders the Studio's output library lists; the export is "what you see there", nothing else.
EXPORT_KINDS = ("panels", "video", "audio", "pages")
EXPORT_MANIFEST_SCHEMA_VERSION = 2
CATALOG_SCHEMA_VERSION = 1
STORY_DATABASE_ARCHIVE_PATH = "db/story.db"
REDACTED_SOURCE_PATH = "[redacted]"
_MAX_CONDITIONAL_RETRIES = 5

_README = """This folder was made with Phantasia (formerly EchoTales) (https://github.com/adhyan-jain/EchoTales).
panels/  comic images     audio/  voice recordings     video/  finished clips
db/story.db (when opted in)  narrative knowledge database snapshot (may contain full imported chapter text and source-derived evidence/knowledge; local source paths in novel.source_path are redacted)
Only share generated media and any opted-in db/story.db snapshot (including imported chapter text and source-derived evidence/knowledge) if you have the rights to distribute all of it.
"""


def _redact_snapshot_db(conn: sqlite3.Connection) -> None:
    """Redact nonempty textual `novel.source_path` values in the temporary snapshot only."""
    has_novel = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'novel'"
    ).fetchone()
    if has_novel is None:
        return
    columns = {row[1] for row in conn.execute("PRAGMA table_info(novel)").fetchall()}
    if "source_path" not in columns:
        return
    with conn:
        conn.execute(
            "UPDATE novel SET source_path = ? "
            "WHERE typeof(source_path) = 'text' AND trim(source_path) != ''",
            (REDACTED_SOURCE_PATH,),
        )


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
        _redact_snapshot_db(out)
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
        manifest["story_database_redactions"] = ["novel.source_path"]
        manifest["local_source_paths_redacted"] = True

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
    catalog_key: str | None = None

    @property
    def resolved_catalog_key(self) -> str:
        return (self.catalog_key or "").strip().lstrip("/") or f"{self.prefix}/catalog.json"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> ShareConfig | None:
        """Use the normal AWS credential chain unless explicit compatibility keys are set."""
        e = os.environ if env is None else env
        bucket, ak, sk = (e.get(k, "").strip() for k in ("ECHOTALES_SHARE_BUCKET", "ECHOTALES_SHARE_ACCESS_KEY", "ECHOTALES_SHARE_SECRET_KEY"))
        if not bucket or bool(ak) != bool(sk):
            return None
        prefix = e.get("ECHOTALES_SHARE_PREFIX", "community").strip().strip("/") or "community"
        catalog_key = e.get("ECHOTALES_SHARE_CATALOG_KEY", "").strip().lstrip("/") or f"{prefix}/catalog.json"
        return cls(
            endpoint_url=e.get("ECHOTALES_SHARE_ENDPOINT", "").strip() or None,
            bucket=bucket,
            access_key=ak or None,
            secret_key=sk or None,
            prefix=prefix,
            public_base_url=(e.get("ECHOTALES_SHARE_PUBLIC_URL", "").strip().rstrip("/") or None),
            catalog_key=catalog_key,
        )


def _public_https_base_url(cfg: ShareConfig) -> str | None:
    """Return a clean HTTPS public base URL without credentials, query strings, or fragments."""
    raw = (cfg.public_base_url or "").strip().rstrip("/")
    if not raw:
        return None
    parsed = urlsplit(raw)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return None
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc or parsed.query or parsed.fragment:
        return None
    return raw


def share_status(env: dict[str, str] | None = None) -> dict[str, Any]:
    """What the UI may show: whether storage and public catalog are configured, never a key."""
    cfg = ShareConfig.from_env(env)
    catalog_configured = bool(cfg is not None and _public_https_base_url(cfg) is not None)
    return {
        "configured": cfg is not None,
        "catalog_configured": catalog_configured,
        "destination": cfg.bucket if cfg else None,
    }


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


def _error_code_and_status(exc: Exception) -> tuple[str, int | None]:
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return ("", None)
    err = response.get("Error")
    code = str(err.get("Code", "")) if isinstance(err, dict) else ""
    meta = response.get("ResponseMetadata")
    status = meta.get("HTTPStatusCode") if isinstance(meta, dict) else None
    return (code, status if isinstance(status, int) else None)


def _is_not_found(exc: Exception) -> bool:
    if isinstance(exc, KeyError):
        return True
    code, status = _error_code_and_status(exc)
    return code in ("NoSuchKey", "404", "NotFound") or status == 404


def _is_conditional_conflict(exc: Exception) -> bool:
    code, status = _error_code_and_status(exc)
    return code in ("PreconditionFailed", "ConditionalRequestConflict") or status in (409, 412)


def _is_unsupported_conditional(exc: Exception) -> bool:
    if isinstance(exc, TypeError) or exc.__class__.__name__ == "ParamValidationError":
        return True
    code, status = _error_code_and_status(exc)
    return code in ("NotImplemented", "UnsupportedHeader", "InvalidRequest", "InvalidArgument") or status == 501


def _require_conditional_write_support(client: Any) -> None:
    if not callable(getattr(client, "put_object", None)):
        raise ShareError("S3 client does not support conditional writes (put_object with If-Match/If-None-Match)")
    meta = getattr(client, "meta", None)
    service_model = getattr(meta, "service_model", None)
    if service_model is not None:
        try:
            op = service_model.operation_model("PutObject")
            members = getattr(getattr(op, "input_shape", None), "members", {}) or {}
            if "IfNoneMatch" not in members or "IfMatch" not in members:
                raise ShareError("S3 SDK does not support conditional writes (If-Match/If-None-Match)")
        except ShareError:
            raise
        except Exception:
            pass


def _upload_bundle(client: Any, zip_path: Path, bucket: str, prefix: str, slug: str) -> str:
    """Upload the export ZIP using multipart-capable upload_file and a collision-resistant key."""
    timestamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    key = f"{prefix}/{slug}/{timestamp}-{uuid.uuid4().hex[:12]}.zip"
    client.upload_file(str(zip_path), bucket, key)
    return key


def _catalog_entry_id(slug: str, key: str) -> str:
    """Derive a collision-resistant per-upload catalog ID tied to the uploaded bundle key."""
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    prefix = (slug.strip("-") or "story")[:107]
    return f"{prefix}-{digest}"


def _build_catalog_entry(
    *,
    entry_id: str,
    title: str,
    media_format: str,
    download_url: str,
    include_story_database: bool,
) -> dict[str, str]:
    clean_id = (entry_id.strip() or "story")[:120]
    clean_title = (title.strip() or clean_id)[:160]
    clean_format = (media_format.strip() or "Bundle")[:50]
    if include_story_database:
        description = (
            "Shared Phantasia (formerly EchoTales) media bundle with opted-in db/story.db snapshot "
            "(may contain full imported chapter text and source-derived evidence/knowledge)."
        )
    else:
        description = "Shared Phantasia (formerly EchoTales) media bundle (generated panels, audio, video, and pages)."
    return {
        "id": clean_id,
        "title": clean_title,
        "format": clean_format,
        "description": description[:600],
        "download_url": download_url,
    }


def _publish_catalog_entry(
    client: Any,
    bucket: str,
    catalog_key: str,
    entry: dict[str, str],
) -> None:
    """Read-modify-write the static community catalog using S3 ETag/If-Match or If-None-Match."""
    _require_conditional_write_support(client)
    if not callable(getattr(client, "get_object", None)):
        raise ShareError("S3 client does not support get_object for conditional catalog updates")

    for _attempt in range(_MAX_CONDITIONAL_RETRIES):
        etag: str | None = None
        items: list[dict[str, Any]] = []
        try:
            obj = client.get_object(Bucket=bucket, Key=catalog_key)
            if not isinstance(obj, dict) or "Body" not in obj:
                raise ShareError("S3 get_object response missing Body for conditional catalog update")
            body = obj["Body"]
            try:
                raw_body = body.read()
            finally:
                close = getattr(body, "close", None)
                if callable(close):
                    close()
            raw_text = raw_body.decode("utf-8") if isinstance(raw_body, bytes) else str(raw_body)
            parsed = json.loads(raw_text)
            if (
                not isinstance(parsed, dict)
                or parsed.get("schema_version") != CATALOG_SCHEMA_VERSION
                or not isinstance(parsed.get("items"), list)
            ):
                raise ShareError("existing community catalog has an unsupported schema")
            for it in parsed["items"]:
                if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not it["id"].strip():
                    raise ShareError("existing community catalog contains a malformed item entry")
                items.append(dict(it))
            etag = obj.get("ETag")
            if not isinstance(etag, str) or not etag.strip():
                raise ShareError("S3 get_object response missing ETag for conditional catalog update")
        except ShareError:
            raise
        except Exception as exc:
            if not _is_not_found(exc):
                raise ShareError(f"could not read existing community catalog: {exc}") from exc

        updated_items = [entry, *(existing for existing in items if existing.get("id") != entry["id"])]

        catalog_payload = {
            "schema_version": CATALOG_SCHEMA_VERSION,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "items": updated_items,
        }
        body_bytes = (json.dumps(catalog_payload, indent=2) + "\n").encode("utf-8")
        put_kwargs: dict[str, Any] = {
            "Bucket": bucket,
            "Key": catalog_key,
            "Body": body_bytes,
            "ContentType": "application/json",
        }
        if etag is not None:
            put_kwargs["IfMatch"] = etag
        else:
            put_kwargs["IfNoneMatch"] = "*"

        try:
            client.put_object(**put_kwargs)
            return
        except Exception as exc:
            if _is_unsupported_conditional(exc):
                raise ShareError("S3 client or endpoint does not support conditional writes (If-Match/If-None-Match)") from exc
            if _is_conditional_conflict(exc):
                continue
            raise ShareError(f"catalog write failed: {exc}") from exc

    raise ShareError(f"catalog update conflicted after {_MAX_CONDITIONAL_RETRIES} attempts")


def share_bundle(
    zip_path: Path,
    novel_id: str,
    cfg: ShareConfig | None,
    *,
    rights_confirmed: bool,
    include_story_database: bool = False,
    story_database_rights_confirmed: bool = False,
    title: str | None = None,
    media_format: str = "Bundle",
    client: Any = None,
) -> dict[str, Any]:
    """Upload the export ZIP once the user has confirmed they hold the rights, then publish to catalog if configured.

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
    key = _upload_bundle(client, zip_path, cfg.bucket, cfg.prefix, slug)
    https_base = _public_https_base_url(cfg)
    if https_base is None:
        return {
            "key": key,
            "url": f"s3://{cfg.bucket}/{key}",
            "published": False,
            "catalog_key": None,
            "warning": "Bundle uploaded, but no HTTPS public base URL is configured so it was not added to the community catalog.",
        }

    url = f"{https_base}/{key}"
    catalog_key = cfg.resolved_catalog_key
    entry = _build_catalog_entry(
        entry_id=_catalog_entry_id(slug, key),
        title=title or novel_id,
        media_format=media_format,
        download_url=url,
        include_story_database=include_story_database,
    )
    try:
        _publish_catalog_entry(client, cfg.bucket, catalog_key, entry)
    except ShareError as exc:
        return {
            "key": key,
            "url": url,
            "published": False,
            "catalog_key": catalog_key,
            "warning": f"Bundle uploaded, but community catalog publication failed: {exc}",
        }

    return {
        "key": key,
        "url": url,
        "published": True,
        "catalog_key": catalog_key,
    }
