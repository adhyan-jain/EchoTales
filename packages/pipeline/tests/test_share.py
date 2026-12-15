"""Export ZIP and opt-in sharing: nothing uploads unless configured AND the user confirmed the rights."""

from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

import pytest
from echotales.pipeline.share import (
    EXPORT_MANIFEST_SCHEMA_VERSION,
    STORY_DATABASE_ARCHIVE_PATH,
    ShareConfig,
    ShareError,
    build_export_zip,
    share_bundle,
    share_status,
)

ENV = {
    "ECHOTALES_SHARE_BUCKET": "gallery",
    "ECHOTALES_SHARE_ACCESS_KEY": "ak",
    "ECHOTALES_SHARE_SECRET_KEY": "sk",
    "ECHOTALES_SHARE_PUBLIC_URL": "https://cdn.example.org/",
}


class FakeS3:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def upload_file(self, path: str, bucket: str, key: str) -> None:
        self.calls.append((path, bucket, key))


def _project(tmp_path: Path) -> Path:
    (tmp_path / "panels" / "ch1").mkdir(parents=True)
    (tmp_path / "panels" / "ch1" / "p1.png").write_bytes(b"png")
    (tmp_path / "audio").mkdir()
    (tmp_path / "audio" / "a.wav").write_bytes(b"wav")
    (tmp_path / "references").mkdir()
    (tmp_path / "references" / "private.png").write_bytes(b"x")
    return tmp_path


def test_export_contains_media_manifest_and_readme_but_not_internal_folders(tmp_path: Path) -> None:
    out = build_export_zip("toy", "Toy", _project(tmp_path), tmp_path / "out" / "toy.zip")
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
    assert {"panels/ch1/p1.png", "audio/a.wav", "manifest.json", "README.txt"} <= names
    assert "references/private.png" not in names
    assert manifest["title"] == "Toy"


def test_export_of_an_empty_project_is_refused(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        build_export_zip("toy", "Toy", tmp_path, tmp_path / "x.zip")


def test_sharing_is_off_without_settings_and_never_leaks_keys() -> None:
    assert share_status({}) == {"configured": False, "destination": None}
    st = share_status(ENV)
    assert st == {"configured": True, "destination": "gallery"}
    assert "sk" not in json.dumps(st)
    role_config = ShareConfig.from_env({"ECHOTALES_SHARE_BUCKET": "b"})
    assert role_config is not None and role_config.access_key is None and role_config.secret_key is None
    assert ShareConfig.from_env({"ECHOTALES_SHARE_BUCKET": "b", "ECHOTALES_SHARE_ACCESS_KEY": "ak"}) is None


def test_share_requires_config_and_confirmed_rights(tmp_path: Path) -> None:
    z = tmp_path / "a.zip"
    z.write_bytes(b"z")
    s3 = FakeS3()
    cfg = ShareConfig.from_env(ENV)
    with pytest.raises(ShareError):
        share_bundle(z, "toy", None, rights_confirmed=True, client=s3)
    for bad_confirmation in (False, None, "true", 1, ["yes"]):
        with pytest.raises(ShareError):
            share_bundle(z, "toy", cfg, rights_confirmed=bad_confirmation, client=s3)  # type: ignore[arg-type]
    assert s3.calls == []


def test_share_uploads_once_under_the_prefix_and_returns_a_public_url(tmp_path: Path) -> None:
    z = tmp_path / "a.zip"
    z.write_bytes(b"z")
    s3 = FakeS3()
    res = share_bundle(z, "My Story!", ShareConfig.from_env(ENV), rights_confirmed=True, client=s3)
    assert len(s3.calls) == 1 and s3.calls[0][1] == "gallery"
    assert res["key"].startswith("community/my-story/") and res["url"] == f"https://cdn.example.org/{res['key']}"


def test_export_excludes_story_database_and_sensitive_root_files_by_default(tmp_path: Path) -> None:
    proj = _project(tmp_path)
    (proj / "source.epub").write_bytes(b"epub")
    (proj / ".env").write_text("AWS_SECRET_ACCESS_KEY=secret\n", encoding="utf-8")
    (proj / "credentials.json").write_text('{"secret": "x"}', encoding="utf-8")
    db_file = tmp_path / "story.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
    conn.execute("INSERT INTO notes (body) VALUES ('hello')")
    conn.commit()
    conn.close()

    out = build_export_zip("toy", "Toy", proj, tmp_path / "out" / "toy.zip", db_path=db_file)
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))

    assert manifest["schema_version"] == EXPORT_MANIFEST_SCHEMA_VERSION
    assert manifest["includes_story_database"] is False
    assert "story_database" not in manifest
    assert STORY_DATABASE_ARCHIVE_PATH not in names
    assert not any(n.endswith((".db", ".epub", ".env")) or "credentials" in n for n in names)


def test_export_includes_consistent_sqlite_snapshot_while_wal_db_is_open(tmp_path: Path) -> None:
    proj = _project(tmp_path)
    (proj / "novel.epub").write_bytes(b"epub")
    (proj / ".env").write_text("ECHOTALES_SHARE_SECRET_KEY=sk\n", encoding="utf-8")

    db_file = tmp_path / "live.db"
    live_conn = sqlite3.connect(db_file)
    live_conn.execute("PRAGMA journal_mode = WAL;")
    live_conn.execute("CREATE TABLE chapter (id INTEGER PRIMARY KEY, title TEXT, blocks_json TEXT)")
    live_conn.execute("CREATE TABLE span (id INTEGER PRIMARY KEY, chapter_id INTEGER, text TEXT)")
    synthetic_chapter_text = "Synthetic chapter one text: Alice met Bob at the station."
    live_conn.execute(
        "INSERT INTO chapter (title, blocks_json) VALUES (?, ?)",
        ("Chapter One", json.dumps([{"text": synthetic_chapter_text}])),
    )
    live_conn.execute(
        "INSERT INTO span (chapter_id, text) VALUES (?, ?)",
        (1, synthetic_chapter_text),
    )
    live_conn.commit()
    # Keep live_conn open while snapshotting (including WAL state).
    try:
        default_out = build_export_zip(
            "toy",
            "Toy",
            proj,
            tmp_path / "out" / "toy-default.zip",
            db_path=db_file,
        )
        out = build_export_zip(
            "toy",
            "Toy",
            proj,
            tmp_path / "out" / "toy-with-db.zip",
            include_story_database=True,
            db_path=db_file,
        )
    finally:
        live_conn.close()

    with zipfile.ZipFile(default_out) as zf:
        default_names = set(zf.namelist())
        default_manifest = json.loads(zf.read("manifest.json"))
    assert STORY_DATABASE_ARCHIVE_PATH not in default_names
    assert default_manifest["includes_story_database"] is False

    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
        readme = zf.read("README.txt").decode("utf-8")
        extracted_db = tmp_path / "extracted.db"
        extracted_db.write_bytes(zf.read(STORY_DATABASE_ARCHIVE_PATH))

    assert STORY_DATABASE_ARCHIVE_PATH in names
    assert manifest["schema_version"] == EXPORT_MANIFEST_SCHEMA_VERSION
    assert manifest["includes_story_database"] is True
    assert manifest["story_database"] == STORY_DATABASE_ARCHIVE_PATH
    assert STORY_DATABASE_ARCHIVE_PATH in manifest["files"]
    assert "novel.epub" not in names
    assert ".env" not in names
    assert "db/story.db" in readme
    assert "imported chapter text" in readme
    assert "source-derived evidence/knowledge" in readme

    snap_conn = sqlite3.connect(extracted_db)
    try:
        chapter_rows = snap_conn.execute("SELECT title, blocks_json FROM chapter").fetchall()
        span_rows = snap_conn.execute("SELECT text FROM span").fetchall()
    finally:
        snap_conn.close()
    assert chapter_rows == [("Chapter One", json.dumps([{"text": synthetic_chapter_text}]))]
    assert span_rows == [(synthetic_chapter_text,)]


def test_share_bundle_rejects_database_inclusion_without_explicit_second_consent(tmp_path: Path) -> None:
    z = tmp_path / "a.zip"
    z.write_bytes(b"z")
    s3 = FakeS3()
    cfg = ShareConfig.from_env(ENV)
    for bad_db_consent in (False, None, "true", 1):
        with pytest.raises(ShareError, match="full imported chapter text"):
            share_bundle(
                z,
                "toy",
                cfg,
                rights_confirmed=True,
                include_story_database=True,
                story_database_rights_confirmed=bad_db_consent,  # type: ignore[arg-type]
                client=s3,
            )
    with pytest.raises(ShareError):
        share_bundle(
            z,
            "toy",
            cfg,
            rights_confirmed=True,
            include_story_database="true",  # type: ignore[arg-type]
            story_database_rights_confirmed=True,
            client=s3,
        )
    assert s3.calls == []

    res = share_bundle(
        z,
        "toy",
        cfg,
        rights_confirmed=True,
        include_story_database=True,
        story_database_rights_confirmed=True,
        client=s3,
    )
    assert len(s3.calls) == 1
    assert res["key"].startswith("community/toy/")


def test_export_skips_symlinks_under_allowlisted_output_folders(tmp_path: Path) -> None:
    proj = _project(tmp_path / "proj")
    outside_secret = tmp_path / "outside_secret.txt"
    outside_secret.write_text("top-secret-value", encoding="utf-8")
    leak_link = proj / "panels" / "leak.txt"
    try:
        leak_link.symlink_to(outside_secret)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"platform lacks symlink permission or support: {exc}")

    out = build_export_zip("toy", "Toy", proj, tmp_path / "out" / "toy.zip")
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))

    assert "panels/leak.txt" not in names
    assert "panels/leak.txt" not in manifest["files"]
    assert "panels/ch1/p1.png" in names


def test_export_snapshots_sqlite_db_with_reserved_uri_characters(tmp_path: Path) -> None:
    proj = _project(tmp_path / "proj")
    db_file = tmp_path / "story#draft?v=1.db"
    conn = sqlite3.connect(db_file)
    try:
        conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
        conn.execute("INSERT INTO notes (body) VALUES (?)", ("synthetic-uri-safe-row",))
        conn.commit()
    finally:
        conn.close()

    out = build_export_zip(
        "toy",
        "Toy",
        proj,
        tmp_path / "out" / "toy.zip",
        include_story_database=True,
        db_path=db_file,
    )
    with zipfile.ZipFile(out) as zf:
        assert STORY_DATABASE_ARCHIVE_PATH in zf.namelist()
        extracted_db = tmp_path / "extracted.db"
        extracted_db.write_bytes(zf.read(STORY_DATABASE_ARCHIVE_PATH))

    snap_conn = sqlite3.connect(extracted_db)
    try:
        rows = snap_conn.execute("SELECT body FROM notes").fetchall()
    finally:
        snap_conn.close()
    assert rows == [("synthetic-uri-safe-row",)]
