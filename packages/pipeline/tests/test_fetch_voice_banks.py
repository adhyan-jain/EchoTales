"""Tests for scripts/maintenance/fetch_voice_banks.py (offline, mocked HF/HTTP)."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "maintenance"))

import fetch_voice_banks as fvb  # noqa: E402


def _wav_bytes(seconds: float = 10.0, sr: int = 16000) -> bytes:
    buf = io.BytesIO()
    data = (0.1 * np.sin(np.arange(int(sr * seconds)) * 0.05)).astype("float32")
    sf.write(buf, data, sr, format="WAV")
    return buf.getvalue()


def _parquet_bytes(rows: dict[str, list]) -> bytes:
    buf = io.BytesIO()
    table = pa.table(rows)
    pq.write_table(table, buf, row_group_size=2)
    return buf.getvalue()


class _FakeHfFs:
    def __init__(self, files: dict[str, bytes], dirs: dict[str, list[str]] | None = None) -> None:
        self._files = files
        self._dirs = dirs or {}

    def ls(self, path: str, detail: bool = False):
        return self._dirs.get(path, [])

    def open(self, path: str, mode: str = "rb"):
        return io.BytesIO(self._files[path])


def test_fetch_vctk_filters_accents_and_writes_speaker_info(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    flac_stub = b"fLaC_dummy_audio"
    pq_data = _parquet_bytes(
        {
            "speaker_id": ["p225", "p294", "p294", "p302"],
            "file": [
                "/x/p225_001_mic1.flac",
                "/x/p294_001_mic1.flac",
                "/x/p294_001_mic2.flac",
                "/x/p302_001_mic1.flac",
            ],
            "age": ["23", "33", "33", "20"],
            "gender": ["F", "F", "F", "M"],
            "accent": ["English", "American", "American", "Canadian"],
            "region": ["Southern England", "San Francisco", "San Francisco", "Montreal"],
            "comment": ["", "", "", ""],
            "audio": [{"bytes": flac_stub, "path": None} for _ in range(4)],
        }
    )
    shard = f"{fvb.VCTK_REPO}/data/train-00000-of-00001.parquet"
    fake_fs = _FakeHfFs({shard: pq_data}, {f"{fvb.VCTK_REPO}/data": [shard]})
    monkeypatch.setattr(fvb, "HfFileSystem", lambda: fake_fs)

    fvb.fetch_vctk(tmp_path, accents=("American", "Canadian"), max_clips_per_speaker=5)

    info = (tmp_path / "speaker-info.txt").read_text(encoding="utf-8")
    assert "p294" in info
    assert "p302" in info
    assert "p225" not in info
    assert (tmp_path / "wav48_silence_trimmed" / "p294" / "p294_001_mic1.flac").read_bytes() == flac_stub
    assert not (tmp_path / "wav48_silence_trimmed" / "p294" / "p294_001_mic2.flac").exists()
    assert (tmp_path / "wav48_silence_trimmed" / "p302" / "p302_001_mic1.flac").exists()


def test_fetch_cremad_writes_demographics_and_wavs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wav = _wav_bytes(2.5)
    pq_data = _parquet_bytes(
        {
            "file": ["1001_DFA_ANG_XX.wav", "1002_IEO_HAP_HI.wav"],
            "audio": [{"bytes": wav, "path": None}, {"bytes": wav, "path": None}],
        }
    )
    shard = f"{fvb.CREMAD_REPO}/data/train-00000-of-00001.parquet"
    fake_fs = _FakeHfFs({shard: pq_data}, {f"{fvb.CREMAD_REPO}/data": [shard]})
    monkeypatch.setattr(fvb, "HfFileSystem", lambda: fake_fs)

    csv_text = "ActorID,Age,Sex,Race,Ethnicity\n1001,25,Male,Caucasian,Not Hispanic\n"
    resp = MagicMock()
    resp.__enter__ = MagicMock(return_value=resp)
    resp.__exit__ = MagicMock(return_value=False)
    resp.read = MagicMock(return_value=csv_text.encode("utf-8"))
    monkeypatch.setattr(fvb.urllib.request, "urlopen", lambda url: resp)

    fvb.fetch_cremad(tmp_path)

    assert (tmp_path / "VideoDemographics.csv").read_text(encoding="utf-8") == csv_text
    assert (tmp_path / "AudioWAV" / "1001_DFA_ANG_XX.wav").read_bytes() == wav
    assert (tmp_path / "AudioWAV" / "1002_IEO_HAP_HI.wav").read_bytes() == wav


def test_fetch_libritts_r_respects_max_speakers_and_subsets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wav_ok = _wav_bytes(10.0)
    speakers_tsv = (
        "READER\tGENDER\tSUBSET NAME\n"
        "101\tF\ttrain-clean-100\tAlice\n"
        "102\tM\ttrain-clean-100\tBob\n"
    )
    (tmp_path / "speakers.tsv").write_text(speakers_tsv, encoding="utf-8")
    text_ok = "A" * 150
    pq_data = _parquet_bytes(
        {
            "speaker_id": ["101", "102"],
            "id": ["101_1_0001_0000", "102_1_0001_0000"],
            "chapter_id": ["1", "1"],
            "text_normalized": [text_ok, text_ok],
            "audio": [{"bytes": wav_ok, "path": None}, {"bytes": wav_ok, "path": None}],
        }
    )
    shard = f"{fvb.LIBRITTS_REPO}/data/train.clean.100/train.clean.100-00000.parquet"
    fake_fs = _FakeHfFs(
        {shard: pq_data},
        {f"{fvb.LIBRITTS_REPO}/data/train.clean.100": [shard]},
    )
    monkeypatch.setattr(fvb, "HfFileSystem", lambda: fake_fs)

    fvb.fetch_libritts_r(tmp_path, subsets=("train.clean.100",), per_speaker=1, max_speakers=1)

    wavs = list(tmp_path.rglob("*.wav"))
    assert len(wavs) == 1
    assert wavs[0].parent.parent.name == "101"
