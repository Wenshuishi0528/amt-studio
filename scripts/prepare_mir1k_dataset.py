#!/usr/bin/env python3
"""Safely extract, inventory, and verify a private MIR-1K research copy."""

from __future__ import annotations

import argparse
import json
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from amt_core.utils import atomic_write_json, sha256_file

SCHEMA = "amt-private-mir1k-intake/v1"
DEFAULT_SOURCE_URL = "http://mirlab.org/dataset/public/MIR-1K.zip"


class MIR1KPreparationError(RuntimeError):
    """Raised when MIR-1K intake evidence is incomplete or unsafe."""


def _artifact(path: Path, *, base: Path | None = None) -> dict[str, Any]:
    resolved = path.resolve(strict=True)
    if not resolved.is_file() or resolved.is_symlink():
        raise MIR1KPreparationError(f"artifact must be a regular file: {path}")
    return {
        "path": str(resolved.relative_to(base)) if base is not None else str(resolved),
        "sha256": sha256_file(resolved),
        "size_bytes": resolved.stat().st_size,
    }


def _safe_members(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    members: list[zipfile.ZipInfo] = []
    names: set[str] = set()
    total_uncompressed = 0
    for member in archive.infolist():
        name = member.filename
        path = PurePosixPath(name)
        unix_mode = member.external_attr >> 16
        if (
            not name
            or name.startswith("/")
            or "\\" in name
            or path.is_absolute()
            or ".." in path.parts
            or any(part in {"", "."} for part in path.parts)
            or stat.S_ISLNK(unix_mode)
        ):
            raise MIR1KPreparationError(f"unsafe ZIP member: {name!r}")
        if name in names:
            raise MIR1KPreparationError(f"duplicate ZIP member: {name!r}")
        names.add(name)
        total_uncompressed += member.file_size
        if total_uncompressed > 20 * 1024**3:
            raise MIR1KPreparationError("MIR-1K archive expands beyond the 20 GiB limit")
        members.append(member)
    if not members:
        raise MIR1KPreparationError("MIR-1K archive is empty")
    return members


def _find_unique_directory(root: Path, name: str) -> Path:
    matches = [
        path
        for path in root.rglob("*")
        if path.is_dir() and not path.is_symlink() and path.name.casefold() == name.casefold()
    ]
    if len(matches) != 1:
        raise MIR1KPreparationError(
            f"expected exactly one {name!r} directory, found {len(matches)}"
        )
    return matches[0]


def _clip_identity(stem: str) -> tuple[str, str, str]:
    parts = stem.rsplit("_", 2)
    if len(parts) != 3 or not all(parts):
        raise MIR1KPreparationError(
            f"clip name does not match SingerId_SongId_ClipId: {stem!r}"
        )
    singer_id, song_id, _clip_id = parts
    return singer_id, song_id, f"{singer_id}/{song_id}"


def _inventory(
    extracted_dir: Path,
    *,
    expected_clips: int,
    expected_singers: int,
    expected_song_groups: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    wav_dir = _find_unique_directory(extracted_dir, "Wavfile")
    pitch_dir = _find_unique_directory(extracted_dir, "PitchLabel")
    wavs = sorted(path for path in wav_dir.rglob("*.wav") if path.is_file())
    label_paths = sorted(
        path
        for path in pitch_dir.rglob("*")
        if path.is_file() and path.suffix.casefold() in {".pv", ".txt", ".csv"}
    )
    labels: dict[str, Path] = {}
    for path in label_paths:
        if path.stem in labels:
            raise MIR1KPreparationError(f"duplicate pitch-label stem: {path.stem!r}")
        labels[path.stem] = path
    if len(wavs) != expected_clips:
        raise MIR1KPreparationError(
            f"expected {expected_clips} WAV clips, found {len(wavs)}"
        )
    if len(labels) != expected_clips:
        raise MIR1KPreparationError(
            f"expected {expected_clips} pitch labels, found {len(labels)}"
        )

    singers: set[str] = set()
    song_ids: set[str] = set()
    singer_song_groups: set[str] = set()
    missing_labels: list[str] = []
    for wav in wavs:
        singer_id, song_id, singer_song_group = _clip_identity(wav.stem)
        singers.add(singer_id)
        song_ids.add(song_id)
        singer_song_groups.add(singer_song_group)
        if wav.stem not in labels:
            missing_labels.append(wav.stem)
    if missing_labels:
        raise MIR1KPreparationError(
            f"{len(missing_labels)} WAV clips lack pitch labels; first={missing_labels[0]!r}"
        )
    if len(singers) != expected_singers:
        raise MIR1KPreparationError(
            f"expected {expected_singers} singers, found {len(singers)}"
        )
    if len(singer_song_groups) != expected_song_groups:
        raise MIR1KPreparationError(
            "expected "
            f"{expected_song_groups} singer/song recording groups, "
            f"found {len(singer_song_groups)}"
        )

    files = [
        _artifact(path, base=extracted_dir)
        for path in sorted(extracted_dir.rglob("*"))
        if path.is_file()
    ]
    summary = {
        "wav_clip_count": len(wavs),
        "paired_pitch_label_count": len(wavs),
        "pitch_label_file_count": len(labels),
        "singer_count": len(singers),
        "song_token_count": len(song_ids),
        "song_group_count": len(singer_song_groups),
        "singer_ids": sorted(singers),
        "song_tokens": sorted(song_ids),
        "wav_directory": str(wav_dir.relative_to(extracted_dir)),
        "pitch_label_directory": str(pitch_dir.relative_to(extracted_dir)),
    }
    return summary, files


def prepare_dataset(
    archive_path: Path,
    extracted_dir: Path,
    manifest_path: Path,
    *,
    source_url: str,
    expected_archive_bytes: int,
    expected_clips: int,
    expected_singers: int,
    expected_song_groups: int,
) -> dict[str, Any]:
    archive_path = archive_path.expanduser().resolve(strict=True)
    extracted_dir = extracted_dir.expanduser().resolve(strict=False)
    manifest_path = manifest_path.expanduser().resolve(strict=False)
    if (
        extracted_dir.exists()
        or extracted_dir.is_symlink()
        or manifest_path.exists()
        or manifest_path.is_symlink()
    ):
        raise MIR1KPreparationError("refusing to replace existing MIR-1K evidence")
    if archive_path.stat().st_size != expected_archive_bytes:
        raise MIR1KPreparationError(
            "MIR-1K archive size does not match the frozen source identity"
        )
    extracted_dir.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(
            prefix=f".{extracted_dir.name}.",
            dir=extracted_dir.parent,
        )
    )
    try:
        with zipfile.ZipFile(archive_path) as archive:
            members = _safe_members(archive)
            archive.extractall(staging, members=members)
        summary, files = _inventory(
            staging,
            expected_clips=expected_clips,
            expected_singers=expected_singers,
            expected_song_groups=expected_song_groups,
        )
        archive_record = _artifact(archive_path)
        manifest = {
            "schema": SCHEMA,
            "dataset": {
                "name": "MIR-1K",
                "source_url": source_url,
                "access": "public_direct_download",
                "license_status": "not_explicitly_stated_on_official_dataset_page",
                "allowed_project_use": "private_noncommercial_research_only",
                "redistribution_authorized": False,
                "commercial_product_use_authorized": False,
            },
            "archive": archive_record,
            "extracted": {
                "path": str(extracted_dir),
                "file_count": len(files),
                "files": files,
            },
            "summary": summary,
            "claims": {
                "candidate_output_inspected": False,
                "audio_listened_to_during_intake": False,
                "pitch_labels_inspected_during_intake": False,
                "eligible_for_metadata_only_split_freeze": True,
                "eligible_for_commercial_distribution": False,
            },
        }
        staging.rename(extracted_dir)
        atomic_write_json(manifest_path, manifest)
        return manifest
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def verify_dataset(
    archive_path: Path,
    extracted_dir: Path,
    manifest_path: Path,
) -> dict[str, Any]:
    archive_path = archive_path.expanduser().resolve(strict=True)
    extracted_dir = extracted_dir.expanduser().resolve(strict=True)
    manifest_path = manifest_path.expanduser().resolve(strict=True)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MIR1KPreparationError(f"cannot read MIR-1K intake manifest: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        raise MIR1KPreparationError("MIR-1K intake manifest schema is invalid")
    archive = manifest.get("archive")
    extracted = manifest.get("extracted")
    records = extracted.get("files") if isinstance(extracted, dict) else None
    if (
        not isinstance(archive, dict)
        or archive.get("path") != str(archive_path)
        or archive.get("sha256") != sha256_file(archive_path)
        or archive.get("size_bytes") != archive_path.stat().st_size
        or not isinstance(records, list)
        or extracted.get("path") != str(extracted_dir)
        or extracted.get("file_count") != len(records)
    ):
        raise MIR1KPreparationError("MIR-1K archive or file inventory is invalid")
    actual_paths: set[str] = set()
    for path in extracted_dir.rglob("*"):
        if path.is_symlink():
            raise MIR1KPreparationError(f"MIR-1K extracted path became a symlink: {path}")
        if path.is_file():
            actual_paths.add(str(path.relative_to(extracted_dir)))
    recorded_paths: set[str] = set()
    for record in records:
        if not isinstance(record, dict):
            raise MIR1KPreparationError("MIR-1K file record is invalid")
        relative = record.get("path")
        if (
            not isinstance(relative, str)
            or not relative
            or Path(relative).is_absolute()
            or ".." in Path(relative).parts
        ):
            raise MIR1KPreparationError("MIR-1K file record path is unsafe")
        if relative in recorded_paths:
            raise MIR1KPreparationError(f"duplicate MIR-1K file record: {relative}")
        recorded_paths.add(relative)
        path = extracted_dir / relative
        artifact = _artifact(path, base=extracted_dir)
        if artifact != record:
            raise MIR1KPreparationError(f"MIR-1K extracted file changed: {relative}")
    if actual_paths != recorded_paths:
        raise MIR1KPreparationError("MIR-1K extracted file set changed")
    return {
        "schema": SCHEMA,
        "archive_sha256": archive["sha256"],
        "verified_file_count": len(records),
        "summary": manifest.get("summary"),
        "status": "verified",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--extracted-dir", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--source-url", default=DEFAULT_SOURCE_URL)
    parser.add_argument("--expected-archive-bytes", type=int, default=1_022_400_042)
    parser.add_argument("--expected-clips", type=int, default=1_000)
    parser.add_argument("--expected-singers", type=int, default=19)
    parser.add_argument("--expected-song-groups", type=int, default=110)
    args = parser.parse_args()
    if args.verify_only:
        result = verify_dataset(args.archive, args.extracted_dir, args.manifest)
    else:
        result = prepare_dataset(
            args.archive,
            args.extracted_dir,
            args.manifest,
            source_url=args.source_url,
            expected_archive_bytes=args.expected_archive_bytes,
            expected_clips=args.expected_clips,
            expected_singers=args.expected_singers,
            expected_song_groups=args.expected_song_groups,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
