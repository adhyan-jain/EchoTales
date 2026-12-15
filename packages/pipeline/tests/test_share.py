"""Export ZIP and opt-in sharing: nothing uploads unless configured AND the user confirmed the rights."""

from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

import pytest
from echotales.pipeline.share import (
    EXPORT_MANIFEST_SCHEMA_VERSION,
    REDACTED_SOURCE_PATH,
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


class FakeS3Error(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}


class _FakeBody:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self.closed = False

    def read(self) -> bytes:
        return self._data

    def close(self) -> None:
        self.closed = True


class FakeS3:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.objects: dict[tuple[str, str], tuple[bytes, str]] = {}
        self.bodies: list[_FakeBody] = []
        self._seq = 0
        self.on_put_object: Any = None

    def upload_file(self, path: str, bucket: str, key: str) -> None:
        data = Path(path).read_bytes()
        self._seq += 1
        etag = f'"etag-{self._seq}"'
        self.objects[(bucket, key)] = (data, etag)
        self.calls.append(("upload_file", bucket, key))

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        item = self.objects.get((Bucket, Key))
        if item is None:
            raise FakeS3Error("NoSuchKey", 404)
        data, etag = item
        body = _FakeBody(data)
        self.bodies.append(body)
        return {"Body": body, "ETag": etag}

    def put_object(
        self,
        *,
        Bucket: str,
        Key: str,
        Body: Any,
        ContentType: str = "",
        IfNoneMatch: str | None = None,
        IfMatch: str | None = None,
    ) -> dict[str, Any]:
        if self.on_put_object is not None:
            self.on_put_object(Bucket=Bucket, Key=Key, IfNoneMatch=IfNoneMatch, IfMatch=IfMatch)
        raw = Body.read() if hasattr(Body, "read") else bytes(Body)
        existing = self.objects.get((Bucket, Key))
        if IfNoneMatch == "*" and existing is not None:
            raise FakeS3Error("PreconditionFailed", 412)
        if IfMatch is not None and (existing is None or existing[1] != IfMatch):
            raise FakeS3Error("PreconditionFailed", 412)
        self._seq += 1
        etag = f'"etag-{self._seq}"'
        self.objects[(Bucket, Key)] = (raw, etag)
        self.calls.append(("put_object", Bucket, Key))
        return {"ETag": etag}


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
        readme = zf.read("README.txt").decode("utf-8")
    assert {"panels/ch1/p1.png", "audio/a.wav", "manifest.json", "README.txt"} <= names
    assert "references/private.png" not in names
    assert manifest["title"] == "Toy"
    assert "Phantasia (formerly EchoTales)" in readme


def test_export_of_an_empty_project_is_refused(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        build_export_zip("toy", "Toy", tmp_path, tmp_path / "x.zip")


def test_sharing_is_off_without_settings_and_never_leaks_keys() -> None:
    assert share_status({}) == {"configured": False, "catalog_configured": False, "destination": None}
    st = share_status(ENV)
    assert st == {"configured": True, "catalog_configured": True, "destination": "gallery"}
    assert "sk" not in json.dumps(st)
    storage_only = share_status({"ECHOTALES_SHARE_BUCKET": "gallery"})
    assert storage_only == {"configured": True, "catalog_configured": False, "destination": "gallery"}
    insecure_url = share_status({"ECHOTALES_SHARE_BUCKET": "gallery", "ECHOTALES_SHARE_PUBLIC_URL": "http://cdn.example.org"})
    assert insecure_url == {"configured": True, "catalog_configured": False, "destination": "gallery"}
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
    res = share_bundle(z, "My Story!", ShareConfig.from_env(ENV), rights_confirmed=True, title="My Story Title", client=s3)
    assert s3.calls == [
        ("upload_file", "gallery", res["key"]),
        ("put_object", "gallery", "community/catalog.json"),
    ]
    assert res["key"].startswith("community/my-story/") and res["url"] == f"https://cdn.example.org/{res['key']}"
    assert res["published"] is True
    assert res["catalog_key"] == "community/catalog.json"
    catalog = json.loads(s3.objects[("gallery", "community/catalog.json")][0].decode("utf-8"))
    assert catalog["schema_version"] == 1
    assert catalog["updated_at"]
    assert catalog["items"] == [
        {
            "id": catalog["items"][0]["id"],
            "title": "My Story Title",
            "format": "Bundle",
            "description": "Shared Phantasia (formerly EchoTales) media bundle (generated panels, audio, video, and pages).",
            "download_url": f"https://cdn.example.org/{res['key']}",
        }
    ]
    assert catalog["items"][0]["id"].startswith("my-story-")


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
    assert len(s3.calls) == 2
    assert res["key"].startswith("community/toy/")
    assert res["published"] is True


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


def test_catalog_first_publish_and_configurable_catalog_key(tmp_path: Path) -> None:
    z = tmp_path / "a.zip"
    z.write_bytes(b"z")
    s3 = FakeS3()
    seen_conditions: list[tuple[str, str | None, str | None]] = []

    def _track(*, Bucket: str, Key: str, IfNoneMatch: str | None, IfMatch: str | None) -> None:
        seen_conditions.append((Key, IfNoneMatch, IfMatch))

    s3.on_put_object = _track
    cfg = ShareConfig.from_env({**ENV, "ECHOTALES_SHARE_CATALOG_KEY": "custom/index.json"})
    res = share_bundle(z, "first-story", cfg, rights_confirmed=True, title="First Story", client=s3)

    assert res["published"] is True
    assert res["catalog_key"] == "custom/index.json"
    assert s3.calls == [
        ("upload_file", "gallery", res["key"]),
        ("put_object", "gallery", "custom/index.json"),
    ]
    assert seen_conditions == [
        ("custom/index.json", "*", None),
    ]
    catalog = json.loads(s3.objects[("gallery", "custom/index.json")][0].decode("utf-8"))
    assert catalog["schema_version"] == 1
    assert len(catalog["items"]) == 1
    assert catalog["items"][0]["id"].startswith("first-story-")
    assert catalog["items"][0]["download_url"].startswith("https://cdn.example.org/")
    assert "?" not in catalog["items"][0]["download_url"]


def test_catalog_updates_existing_entries_and_preserves_others(tmp_path: Path) -> None:
    z = tmp_path / "a.zip"
    z.write_bytes(b"z")
    s3 = FakeS3()
    existing_catalog = {
        "schema_version": 1,
        "updated_at": "2026-01-01T00:00:00Z",
        "items": [
            {
                "id": "other-story",
                "title": "Other Story",
                "format": "Comic",
                "description": "Existing entry",
                "download_url": "https://cdn.example.org/community/other-story/1.zip",
            },
            {
                "id": "toy",
                "title": "Old Toy Title",
                "format": "Bundle",
                "description": "Old description",
                "download_url": "https://cdn.example.org/community/toy/old.zip",
            },
        ],
    }
    s3.objects[("gallery", "community/catalog.json")] = (json.dumps(existing_catalog).encode("utf-8"), '"etag-initial"')

    seen_conditions: list[tuple[str, str | None, str | None]] = []
    s3.on_put_object = lambda *, Bucket, Key, IfNoneMatch, IfMatch: seen_conditions.append((Key, IfNoneMatch, IfMatch))

    cfg = ShareConfig.from_env(ENV)
    res = share_bundle(z, "toy", cfg, rights_confirmed=True, title="New Toy Title", client=s3)
    assert res["published"] is True
    assert (res["catalog_key"], None, '"etag-initial"') in seen_conditions
    assert s3.bodies and all(body.closed for body in s3.bodies)

    updated = json.loads(s3.objects[("gallery", "community/catalog.json")][0].decode("utf-8"))
    assert [item["id"] for item in updated["items"]][1:] == ["other-story", "toy"]
    assert updated["items"][0]["id"].startswith("toy-")
    assert updated["items"][0]["title"] == "New Toy Title"
    assert updated["items"][0]["download_url"] == f"https://cdn.example.org/{res['key']}"
    assert updated["items"][1]["title"] == "Other Story"
    assert updated["items"][2]["title"] == "Old Toy Title"


def test_catalog_discloses_db_inclusion_without_leaking_db_contents(tmp_path: Path) -> None:
    z = tmp_path / "a.zip"
    z.write_bytes(b"z")
    s3 = FakeS3()
    cfg = ShareConfig.from_env(ENV)
    res = share_bundle(
        z,
        "db-story",
        cfg,
        rights_confirmed=True,
        include_story_database=True,
        story_database_rights_confirmed=True,
        title="DB Story",
        client=s3,
    )
    assert res["published"] is True
    raw_catalog = s3.objects[("gallery", "community/catalog.json")][0].decode("utf-8")
    catalog = json.loads(raw_catalog)
    desc = catalog["items"][0]["description"]
    assert "db/story.db" in desc
    assert "full imported chapter text" in desc
    assert "sk" not in raw_catalog
    assert "ak" not in raw_catalog


def test_catalog_retries_conflict_and_preserves_concurrent_entry(tmp_path: Path) -> None:
    z = tmp_path / "a.zip"
    z.write_bytes(b"z")
    s3 = FakeS3()
    initial = {"schema_version": 1, "updated_at": "2026-01-01T00:00:00Z", "items": []}
    s3.objects[("gallery", "community/catalog.json")] = (json.dumps(initial).encode("utf-8"), '"etag-1"')

    injected = False

    def _inject_concurrent_writer(*, Bucket: str, Key: str, IfNoneMatch: str | None, IfMatch: str | None) -> None:
        nonlocal injected
        if Key == "community/catalog.json" and not injected:
            injected = True
            concurrent = {
                "schema_version": 1,
                "updated_at": "2026-01-01T00:00:01Z",
                "items": [
                    {
                        "id": "concurrent-story",
                        "title": "Concurrent",
                        "format": "Bundle",
                        "description": "Concurrent entry",
                        "download_url": "https://cdn.example.org/community/concurrent/1.zip",
                    }
                ],
            }
            s3.objects[(Bucket, Key)] = (json.dumps(concurrent).encode("utf-8"), '"etag-2"')

    s3.on_put_object = _inject_concurrent_writer
    res = share_bundle(z, "my-story", ShareConfig.from_env(ENV), rights_confirmed=True, title="My Story", client=s3)
    assert res["published"] is True
    final_catalog = json.loads(s3.objects[("gallery", "community/catalog.json")][0].decode("utf-8"))
    assert len(final_catalog["items"]) == 2
    assert final_catalog["items"][0]["id"].startswith("my-story-")
    assert final_catalog["items"][1]["id"] == "concurrent-story"


def test_catalog_conflict_exhausted_or_unsupported_preserves_bundle_and_returns_unpublished(tmp_path: Path) -> None:
    z = tmp_path / "a.zip"
    z.write_bytes(b"z")

    # 1) Exhausted conflicts on catalog write preserve uploaded bundle and return published=False.
    s3_conflict = FakeS3()
    s3_conflict.objects[("gallery", "community/catalog.json")] = (
        json.dumps({"schema_version": 1, "updated_at": None, "items": []}).encode("utf-8"),
        '"etag-0"',
    )

    def _always_conflict(*, Bucket: str, Key: str, IfNoneMatch: str | None, IfMatch: str | None) -> None:
        if Key == "community/catalog.json":
            raise FakeS3Error("PreconditionFailed", 412)

    s3_conflict.on_put_object = _always_conflict
    res_conflict = share_bundle(z, "toy", ShareConfig.from_env(ENV), rights_confirmed=True, client=s3_conflict)
    assert res_conflict["published"] is False
    assert "warning" in res_conflict
    assert ("gallery", res_conflict["key"]) in s3_conflict.objects

    # 2) Unsupported conditional write on catalog never falls back to unconditional overwrite.
    s3_unsupported = FakeS3()
    original_catalog = json.dumps({"schema_version": 1, "updated_at": None, "items": [{"id": "keep", "title": "Keep", "download_url": "https://cdn.example.org/k.zip"}]}).encode("utf-8")
    s3_unsupported.objects[("gallery", "community/catalog.json")] = (original_catalog, '"etag-keep"')

    def _unsupported_catalog(*, Bucket: str, Key: str, IfNoneMatch: str | None, IfMatch: str | None) -> None:
        if Key == "community/catalog.json":
            raise FakeS3Error("NotImplemented", 501)

    s3_unsupported.on_put_object = _unsupported_catalog
    res_unsupported = share_bundle(z, "toy", ShareConfig.from_env(ENV), rights_confirmed=True, client=s3_unsupported)
    assert res_unsupported["published"] is False
    assert "does not support conditional writes" in res_unsupported["warning"]
    assert ("gallery", res_unsupported["key"]) in s3_unsupported.objects
    assert s3_unsupported.objects[("gallery", "community/catalog.json")][0] == original_catalog

    # 3) Bundle upload uses upload_file even when catalog conditional writes are unsupported.
    class _NoConditionalClient:
        def __init__(self) -> None:
            self.uploaded: list[tuple[str, str, str]] = []

        def upload_file(self, path: str, bucket: str, key: str) -> None:
            self.uploaded.append((path, bucket, key))

        def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
            raise FakeS3Error("NoSuchKey", 404)

        def put_object(self, *, Bucket: str, Key: str, Body: Any, ContentType: str = "") -> None:
            raise AssertionError("put_object should not be called without conditional support")

    no_cond = _NoConditionalClient()
    res_no_cond = share_bundle(z, "toy", ShareConfig.from_env(ENV), rights_confirmed=True, client=no_cond)
    assert res_no_cond["published"] is False
    assert "conditional writes" in res_no_cond["warning"]
    assert no_cond.uploaded == [(str(z), "gallery", res_no_cond["key"])]


def test_catalog_rejects_malformed_item_entries_without_overwrite_and_closes_body(tmp_path: Path) -> None:
    z = tmp_path / "a.zip"
    z.write_bytes(b"z")
    for bad_item in ("not-a-dict", 123, {"title": "Missing ID"}, {"id": "   "}):
        s3 = FakeS3()
        malformed_catalog = json.dumps(
            {
                "schema_version": 1,
                "updated_at": "2026-01-01T00:00:00Z",
                "items": [
                    {"id": "keep", "title": "Keep", "download_url": "https://cdn.example.org/k.zip"},
                    bad_item,
                ],
            }
        ).encode("utf-8")
        s3.objects[("gallery", "community/catalog.json")] = (malformed_catalog, '"etag-malformed"')

        res = share_bundle(z, "toy", ShareConfig.from_env(ENV), rights_confirmed=True, client=s3)
        assert res["published"] is False
        assert "malformed item entry" in res["warning"]
        assert s3.calls == [("upload_file", "gallery", res["key"])]
        assert s3.objects[("gallery", "community/catalog.json")] == (malformed_catalog, '"etag-malformed"')
        assert len(s3.bodies) == 1 and s3.bodies[0].closed is True


def test_share_without_public_url_uploads_bundle_and_returns_published_false(tmp_path: Path) -> None:
    z = tmp_path / "a.zip"
    z.write_bytes(b"z")
    s3 = FakeS3()
    cfg = ShareConfig.from_env({"ECHOTALES_SHARE_BUCKET": "gallery"})
    res = share_bundle(z, "toy", cfg, rights_confirmed=True, client=s3)
    assert res["published"] is False
    assert res["catalog_key"] is None
    assert res["url"] == f"s3://gallery/{res['key']}"
    assert "warning" in res
    assert ("gallery", res["key"]) in s3.objects
    assert ("gallery", "community/catalog.json") not in s3.objects


def test_catalog_keeps_same_slug_uploads_from_different_creators_with_newest_first(tmp_path: Path) -> None:
    z1 = tmp_path / "creator1.zip"
    z1.write_bytes(b"creator-1")
    z2 = tmp_path / "creator2.zip"
    z2.write_bytes(b"creator-2")
    s3 = FakeS3()
    cfg = ShareConfig.from_env(ENV)

    res1 = share_bundle(z1, "same-novel", cfg, rights_confirmed=True, title="Creator One", client=s3)
    res2 = share_bundle(z2, "same-novel", cfg, rights_confirmed=True, title="Creator Two", client=s3)

    assert res1["published"] is True
    assert res2["published"] is True
    assert res1["key"] != res2["key"]

    catalog = json.loads(s3.objects[("gallery", "community/catalog.json")][0].decode("utf-8"))
    items = catalog["items"]
    assert len(items) == 2
    assert items[0]["title"] == "Creator Two"
    assert items[1]["title"] == "Creator One"
    assert items[0]["id"] != items[1]["id"]
    assert items[0]["id"].startswith("same-novel-")
    assert items[1]["id"].startswith("same-novel-")
    assert items[0]["download_url"] == f"https://cdn.example.org/{res2['key']}"
    assert items[1]["download_url"] == f"https://cdn.example.org/{res1['key']}"


@pytest.mark.parametrize(
    ("bad_url", "secret_token"),
    [
        ("https://alice:super-secret-pass@cdn.example.org", "super-secret-pass"),
        ("https://cdn.example.org?token=query-secret", "query-secret"),
        ("https://cdn.example.org#fragment-secret", "fragment-secret"),
        ("http://insecure.example.org", "insecure.example.org"),
    ],
)
def test_share_with_invalid_public_url_returns_s3_uri_and_does_not_leak_or_publish(
    tmp_path: Path, bad_url: str, secret_token: str
) -> None:
    z = tmp_path / "a.zip"
    z.write_bytes(b"z")
    s3 = FakeS3()
    cfg = ShareConfig.from_env({**ENV, "ECHOTALES_SHARE_PUBLIC_URL": bad_url})

    res = share_bundle(z, "toy", cfg, rights_confirmed=True, client=s3)

    assert res["published"] is False
    assert res["catalog_key"] is None
    assert res["url"] == f"s3://gallery/{res['key']}"
    assert secret_token not in json.dumps(res)
    assert ("gallery", "community/catalog.json") not in s3.objects
    assert s3.calls == [("upload_file", "gallery", res["key"])]


@pytest.mark.parametrize(
    "source_path",
    [
        "/home/synthetic-user/private-library/secret-novel.epub",
        r"C:\Users\synthetic-user\Books\secret-novel.epub",
        "books/private/secret-novel.epub",
        "../secret-novel.epub",
        "file:///home/synthetic-user/private-library/secret-novel.epub",
    ],
)
def test_export_redacts_novel_source_path_without_modifying_source_db(
    tmp_path: Path, source_path: str
) -> None:
    proj = _project(tmp_path / "proj")
    db_file = tmp_path / "story.db"
    conn = sqlite3.connect(db_file)
    try:
        conn.execute(
            "CREATE TABLE novel (id TEXT PRIMARY KEY, title TEXT NOT NULL, source_path TEXT NOT NULL, adapter TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE chapter (id INTEGER PRIMARY KEY, title TEXT NOT NULL, source_href TEXT)"
        )
        conn.execute(
            "INSERT INTO novel (id, title, source_path, adapter) VALUES (?, ?, ?, ?)",
            ("toy", "Synthetic Toy", source_path, "epub"),
        )
        conn.execute(
            "INSERT INTO chapter (title, source_href) VALUES (?, ?)",
            ("Chapter One", "OEBPS/Text/chapter01.xhtml"),
        )
        conn.commit()
    finally:
        conn.close()

    out = build_export_zip(
        "toy",
        "Synthetic Toy",
        proj,
        tmp_path / "out" / "toy.zip",
        include_story_database=True,
        db_path=db_file,
    )

    with zipfile.ZipFile(out) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        readme = zf.read("README.txt").decode("utf-8")
        extracted_db = tmp_path / "extracted.db"
        extracted_db.write_bytes(zf.read(STORY_DATABASE_ARCHIVE_PATH))

    assert manifest["local_source_paths_redacted"] is True
    assert manifest["story_database_redactions"] == ["novel.source_path"]
    assert "local source paths in novel.source_path are redacted" in readme

    snap_conn = sqlite3.connect(extracted_db)
    try:
        exported_paths = snap_conn.execute("SELECT source_path FROM novel").fetchall()
        exported_hrefs = snap_conn.execute("SELECT source_href FROM chapter").fetchall()
    finally:
        snap_conn.close()
    assert exported_paths == [(REDACTED_SOURCE_PATH,)]
    assert exported_hrefs == [("OEBPS/Text/chapter01.xhtml",)]

    src_conn = sqlite3.connect(db_file)
    try:
        original_paths = src_conn.execute("SELECT source_path FROM novel").fetchall()
        original_hrefs = src_conn.execute("SELECT source_href FROM chapter").fetchall()
    finally:
        src_conn.close()
    assert original_paths == [(source_path,)]
    assert original_hrefs == [("OEBPS/Text/chapter01.xhtml",)]


def test_export_preserves_empty_and_null_novel_source_path(tmp_path: Path) -> None:
    proj = _project(tmp_path / "proj")
    db_file = tmp_path / "story.db"
    conn = sqlite3.connect(db_file)
    try:
        conn.execute(
            "CREATE TABLE novel (id TEXT PRIMARY KEY, title TEXT NOT NULL, source_path TEXT, adapter TEXT NOT NULL)"
        )
        conn.executemany(
            "INSERT INTO novel (id, title, source_path, adapter) VALUES (?, ?, ?, ?)",
            [
                ("empty", "Empty Path", "", "epub"),
                ("blank", "Blank Path", "   ", "epub"),
                ("null", "Null Path", None, "epub"),
            ],
        )
        conn.commit()
    finally:
        conn.close()

    out = build_export_zip(
        "toy",
        "Synthetic Toy",
        proj,
        tmp_path / "out" / "toy.zip",
        include_story_database=True,
        db_path=db_file,
    )

    with zipfile.ZipFile(out) as zf:
        extracted_db = tmp_path / "extracted.db"
        extracted_db.write_bytes(zf.read(STORY_DATABASE_ARCHIVE_PATH))

    snap_conn = sqlite3.connect(extracted_db)
    try:
        exported_rows = snap_conn.execute(
            "SELECT id, source_path FROM novel ORDER BY id"
        ).fetchall()
    finally:
        snap_conn.close()
    assert exported_rows == [
        ("blank", "   "),
        ("empty", ""),
        ("null", None),
    ]


def test_export_snapshot_handles_schema_without_novel_table_safely(tmp_path: Path) -> None:
    proj = _project(tmp_path / "proj")
    db_file = tmp_path / "compatible.db"
    conn = sqlite3.connect(db_file)
    try:
        conn.execute("CREATE TABLE chapter (id INTEGER PRIMARY KEY, title TEXT NOT NULL)")
        conn.execute("INSERT INTO chapter (title) VALUES (?)", ("Chapter One",))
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
        extracted_db = tmp_path / "extracted_compatible.db"
        extracted_db.write_bytes(zf.read(STORY_DATABASE_ARCHIVE_PATH))

    snap_conn = sqlite3.connect(extracted_db)
    try:
        rows = snap_conn.execute("SELECT title FROM chapter").fetchall()
    finally:
        snap_conn.close()
    assert rows == [("Chapter One",)]
