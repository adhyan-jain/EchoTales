"""Export ZIP and opt-in sharing: nothing uploads unless configured AND the user confirmed the rights."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from echotales.pipeline.share import (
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
