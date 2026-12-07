"""Fetch a small, balanced sample of voice banks without downloading full multi-GB corpora.

Hi-Fi TTS (OpenSLR 109), LibriTTS-R (OpenSLR 141), VCTK (0.92), and CREMA-D exist on Hugging Face as parquet
(or per-file repos for RAVDESS), so this reads metadata columns over HTTP range requests, picks speakers/utterances,
and downloads only the row groups or files needed. Output mirrors each corpus's own directory layout so
`voice/bank.py` loaders read the sample and the full corpus identically.

    uv run --with pyarrow --with huggingface_hub python scripts/maintenance/fetch_voice_banks.py \\
        --out data/voice --bank cremad --bank vctk --bank libritts_r --max-speakers 450

pyarrow is deliberately not a project dependency: this is a one-off maintenance script. Audio is never committed
(`data/*` is gitignored).
"""

from __future__ import annotations

import argparse
import io
import tarfile
import urllib.request
from pathlib import Path

import pyarrow.parquet as pq
import soundfile as sf
from huggingface_hub import HfFileSystem

PER_SPEAKER = 3
SECONDS = (8.0, 20.0)

HIFITTS_REPO = "datasets/MikhailT/hifi-tts"
#: dev.clean holds speakers 92/6097/9017, dev.other the other seven; between them all ten (verified 2026-11-18).
HIFITTS_SHARDS = ("dev.clean-00000-of-00001-2202c1655cccc3db", "dev.other-00000-of-00001-331a8f0a0261df76")

LIBRITTS_REPO = "datasets/mythicinfinity/libritts_r"
LIBRITTS_DOC = "https://www.openslr.org/resources/141/doc.tar.gz"
LIBRITTS_DEFAULT_SUBSETS = ("dev.clean", "train.clean.100", "train.clean.360")

CREMAD_REPO = "datasets/AbstractTTS/CREMA-D"
CREMAD_DEMOGRAPHICS_URL = "https://raw.githubusercontent.com/CheyneyComputerScience/CREMA-D/master/VideoDemographics.csv"

VCTK_REPO = "datasets/sanchit-gandhi/vctk"
RAVDESS_REPO = "datasets/birgermoell/ravdess"


def _row_groups(pf: pq.ParquetFile) -> list[tuple[int, int]]:
    out, start = [], 0
    for i in range(pf.num_row_groups):
        n = pf.metadata.row_group(i).num_rows
        out.append((start, start + n))
        start += n
    return out


def _group_of(groups: list[tuple[int, int]], row: int) -> int:
    return next(i for i, (lo, hi) in enumerate(groups) if lo <= row < hi)


def fetch_hifitts(out: Path) -> None:
    fs = HfFileSystem()
    for shard in HIFITTS_SHARDS:
        with fs.open(f"{HIFITTS_REPO}/data/{shard}.parquet", "rb") as handle:
            pf = pq.ParquetFile(handle)
            meta = pf.read(columns=["speaker", "file", "duration"]).to_pydict()
            groups = _row_groups(pf)
            picked: dict[str, list[int]] = {}
            for row, (spk, dur) in enumerate(zip(meta["speaker"], meta["duration"])):
                if SECONDS[0] <= dur <= SECONDS[1] and len(picked.setdefault(spk, [])) < 5:
                    picked[spk].append(row)
            for spk, rows in sorted(picked.items()):
                for gi in sorted({_group_of(groups, r) for r in rows}):
                    audio = pf.read_row_group(gi, columns=["audio"]).to_pydict()["audio"]
                    for r in rows:
                        if groups[gi][0] <= r < groups[gi][1]:
                            target = out / meta["file"][r]
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_bytes(audio[r - groups[gi][0]]["bytes"])  # already FLAC
                print(f"hifitts {spk}: {len(rows)} clips")


def _speakers_tsv() -> str:
    with urllib.request.urlopen(LIBRITTS_DOC) as resp, tarfile.open(fileobj=io.BytesIO(resp.read())) as tar:
        member = next(m for m in tar.getmembers() if m.name.endswith("speakers.tsv"))
        return tar.extractfile(member).read().decode("utf-8")  # type: ignore[union-attr]


def fetch_libritts_r(
    out: Path,
    *,
    subsets: tuple[str, ...] = LIBRITTS_DEFAULT_SUBSETS,
    per_speaker: int = PER_SPEAKER,
    max_speakers: int | None = 450,
) -> None:
    out.mkdir(parents=True, exist_ok=True)
    tsv_path = out / "speakers.tsv"
    if tsv_path.exists():
        table = tsv_path.read_text(encoding="utf-8")
    else:
        table = _speakers_tsv()
        tsv_path.write_text(table, encoding="utf-8")

    tsv_subsets = {s.replace(".", "-") for s in subsets}
    gender = {
        c[0]: (c[1], c[2])
        for c in (ln.split("\t") for ln in table.splitlines())
        if len(c) > 3 and c[2] in tsv_subsets
    }
    done: dict[str, int] = {}
    for spk, (_, tsv_sub) in gender.items():
        spk_dir = out / tsv_sub / spk
        if spk_dir.is_dir():
            n = sum(1 for _ in spk_dir.rglob("*.wav"))
            if n > 0:
                done[spk] = n

    fs = HfFileSystem()
    for hf_subset in subsets:
        if max_speakers is not None and len(done) >= max_speakers:
            break
        tsv_sub = hf_subset.replace(".", "-")
        shards = sorted(p for p in fs.ls(f"{LIBRITTS_REPO}/data/{hf_subset}", detail=False) if p.endswith(".parquet"))
        for shard in shards:
            if max_speakers is not None and len(done) >= max_speakers:
                break
            with fs.open(shard, "rb") as handle:
                pf = pq.ParquetFile(handle)
                meta = pf.read(columns=["speaker_id", "id", "chapter_id", "text_normalized"]).to_pydict()
                groups = _row_groups(pf)
                cand: list[int] = []
                queued: dict[str, int] = {}
                for r, t in enumerate(meta["text_normalized"]):
                    spk = meta["speaker_id"][r]
                    if spk not in gender or gender[spk][1] != tsv_sub:
                        continue
                    already = done.get(spk, 0)
                    if already >= per_speaker:
                        continue
                    if spk not in done and max_speakers is not None and len(done) + len(queued) >= max_speakers:
                        continue
                    if queued.get(spk, 0) >= (per_speaker - already) * 2:
                        continue
                    if 120 <= len(t) <= 300:
                        cand.append(r)
                        queued[spk] = queued.get(spk, 0) + 1
                by_group: dict[int, list[int]] = {}
                for r in cand:
                    by_group.setdefault(_group_of(groups, r), []).append(r)
                for gi, rows in sorted(by_group.items()):
                    audio = pf.read_row_group(gi, columns=["audio"]).to_pydict()["audio"]
                    for r in rows:
                        spk = meta["speaker_id"][r]
                        if done.get(spk, 0) >= per_speaker:
                            continue
                        if spk not in done and max_speakers is not None and len(done) >= max_speakers:
                            continue
                        raw = audio[r - groups[gi][0]]["bytes"]
                        if not SECONDS[0] <= sf.info(io.BytesIO(raw)).duration <= SECONDS[1]:
                            continue
                        target = out / tsv_sub / spk / meta["chapter_id"][r] / f"{meta['id'][r]}.wav"
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(raw)
                        done[spk] = done.get(spk, 0) + 1
    print(f"libritts_r: {len(done)} speakers, {sum(done.values())} clips")


def fetch_cremad(out: Path) -> None:
    """Fetch CREMA-D WAVs and VideoDemographics.csv into `out`."""
    out.mkdir(parents=True, exist_ok=True)
    demo_path = out / "VideoDemographics.csv"
    if not demo_path.exists():
        with urllib.request.urlopen(CREMAD_DEMOGRAPHICS_URL) as resp:
            demo_path.write_bytes(resp.read())

    audio_dir = out / "AudioWAV"
    audio_dir.mkdir(parents=True, exist_ok=True)
    fs = HfFileSystem()
    shards = sorted(p for p in fs.ls(f"{CREMAD_REPO}/data", detail=False) if p.endswith(".parquet"))
    written = 0
    for shard in shards:
        with fs.open(shard, "rb") as handle:
            pf = pq.ParquetFile(handle)
            for gi in range(pf.num_row_groups):
                batch = pf.read_row_group(gi, columns=["file", "audio"]).to_pydict()
                for fname, audio in zip(batch["file"], batch["audio"]):
                    target = audio_dir / Path(fname).name
                    if not target.exists():
                        target.write_bytes(audio["bytes"])
                    written += 1
    print(f"cremad: {written} clips")


def fetch_vctk(
    out: Path,
    *,
    accents: tuple[str, ...] = ("American", "Canadian"),
    max_clips_per_speaker: int = 12,
) -> None:
    """Fetch VCTK speakers matching `accents` into `out` in standard VCTK layout."""
    out.mkdir(parents=True, exist_ok=True)
    want_accents = {a.casefold() for a in accents}
    fs = HfFileSystem()
    shards = sorted(p for p in fs.ls(f"{VCTK_REPO}/data", detail=False) if p.endswith(".parquet"))

    speaker_meta: dict[str, tuple[str, str, str, str]] = {}
    counts: dict[str, int] = {}
    audio_root = out / "wav48_silence_trimmed"

    for shard in shards:
        with fs.open(shard, "rb") as handle:
            pf = pq.ParquetFile(handle)
            meta = pf.read(columns=["speaker_id", "file", "age", "gender", "accent", "region"]).to_pydict()
            groups = _row_groups(pf)
            cand: list[int] = []
            for r, (spk, fpath, age, gender, accent, region) in enumerate(
                zip(meta["speaker_id"], meta["file"], meta["age"], meta["gender"], meta["accent"], meta["region"])
            ):
                if str(accent).strip().casefold() not in want_accents:
                    continue
                speaker_meta.setdefault(spk, (str(age), str(gender), str(accent), str(region)))
                name = Path(fpath).name
                if "_mic2" in name:
                    continue
                if counts.get(spk, 0) >= max_clips_per_speaker:
                    continue
                cand.append(r)
            if not cand:
                continue
            by_group: dict[int, list[int]] = {}
            for r in cand:
                by_group.setdefault(_group_of(groups, r), []).append(r)
            for gi, rows in sorted(by_group.items()):
                audio = pf.read_row_group(gi, columns=["audio"]).to_pydict()["audio"]
                for r in rows:
                    spk = meta["speaker_id"][r]
                    if counts.get(spk, 0) >= max_clips_per_speaker:
                        continue
                    target = audio_root / spk / Path(meta["file"][r]).name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if not target.exists():
                        target.write_bytes(audio[r - groups[gi][0]]["bytes"])
                    counts[spk] = counts.get(spk, 0) + 1

    lines = ["ID  AGE  GENDER  ACCENTS  REGION"]
    for spk, (age, gender, accent, region) in sorted(speaker_meta.items()):
        lines.append(f"{spk}  {age}  {gender}  {accent}  {region}".rstrip())
    (out / "speaker-info.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"vctk: {len(counts)} speakers, {sum(counts.values())} clips")


def fetch_ravdess(out: Path, *, max_clips_per_actor: int = 16) -> None:
    """Fetch RAVDESS speech WAVs (CC BY-NC-SA 4.0, test-only) into `out/Actor_XX/`."""
    out.mkdir(parents=True, exist_ok=True)
    fs = HfFileSystem()
    actor_dirs = sorted(p for p in fs.ls(RAVDESS_REPO, detail=False) if Path(p).name.startswith("Actor_"))
    total = 0
    for adir in actor_dirs:
        actor_name = Path(adir).name
        dest_dir = out / actor_name
        dest_dir.mkdir(parents=True, exist_ok=True)
        wavs = sorted(p for p in fs.ls(adir, detail=False) if Path(p).name.startswith("03-01-") and p.endswith(".wav"))
        for remote in wavs[:max_clips_per_actor]:
            target = dest_dir / Path(remote).name
            if not target.exists():
                with fs.open(remote, "rb") as src:
                    target.write_bytes(src.read())
            total += 1
    print(f"ravdess: {len(actor_dirs)} actors, {total} clips")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", default="data/voice", help="bank root (paths.VOICE_BANK_DIR)")
    parser.add_argument(
        "--bank",
        action="append",
        choices=["hifitts", "libritts_r", "cremad", "vctk", "ravdess"],
        required=True,
    )
    parser.add_argument("--max-speakers", type=int, default=450, help="max speakers for libritts_r")
    parser.add_argument("--per-speaker", type=int, default=3, help="clips per speaker for libritts_r")
    parser.add_argument("--vctk-accents", nargs="+", default=["American", "Canadian"], help="VCTK accents to keep")
    args = parser.parse_args()
    root = Path(args.out)
    if "hifitts" in args.bank:
        fetch_hifitts(root / "hifitts")
    if "libritts_r" in args.bank:
        fetch_libritts_r(root / "libritts_r", per_speaker=args.per_speaker, max_speakers=args.max_speakers)
    if "cremad" in args.bank:
        fetch_cremad(root / "cremad")
    if "vctk" in args.bank:
        fetch_vctk(root / "vctk", accents=tuple(args.vctk_accents))
    if "ravdess" in args.bank:
        fetch_ravdess(root / "ravdess")


if __name__ == "__main__":
    main()
