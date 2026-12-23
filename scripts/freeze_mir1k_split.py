#!/usr/bin/env python3
"""Freeze a deterministic metadata-only MIR-1K singer split."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Any

from amt_core.benchmark import canonical_json_sha256
from amt_core.utils import atomic_write_json, sha256_file

if __package__:
    from scripts.prepare_mir1k_dataset import SCHEMA as INTAKE_SCHEMA
    from scripts.prepare_mir1k_dataset import (
        MIR1KPreparationError,
        verify_dataset,
    )
else:
    from prepare_mir1k_dataset import SCHEMA as INTAKE_SCHEMA  # type: ignore[no-redef]
    from prepare_mir1k_dataset import (
        MIR1KPreparationError,
        verify_dataset,
    )

SCHEMA = "amt-private-mir1k-split/v1"
DEFAULT_SEED = "task007d-mir1k-singer-split-v1"
SPLIT_ORDER = ("development", "blind_test", "holdout")


class MIR1KSplitError(RuntimeError):
    """Raised when a private MIR-1K split cannot be frozen or verified."""


def _read_json(path: Path, *, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MIR1KSplitError(f"cannot read {label}: {exc}") from exc
    if not isinstance(value, dict):
        raise MIR1KSplitError(f"{label} must contain a JSON object")
    return value


def _clip_identity(stem: str) -> tuple[str, str, str]:
    parts = stem.rsplit("_", 2)
    if len(parts) != 3 or not all(parts):
        raise MIR1KSplitError(
            f"clip name does not match SingerId_SongId_ClipId: {stem!r}"
        )
    singer_id, song_token, _clip_token = parts
    return singer_id, song_token, f"{singer_id}/{song_token}"


def _under_directory(path: PurePosixPath, name: str) -> bool:
    folded = name.casefold()
    return any(part.casefold() == folded for part in path.parts[:-1])


def _rank_singers(singer_ids: set[str], seed: str) -> list[str]:
    return sorted(
        singer_ids,
        key=lambda singer_id: (
            hashlib.sha256(f"{seed}\0{singer_id}".encode()).hexdigest(),
            singer_id,
        ),
    )


def _artifact_record(record: dict[str, Any], *, label: str) -> dict[str, Any]:
    path = record.get("path")
    sha256 = record.get("sha256")
    size_bytes = record.get("size_bytes")
    if (
        not isinstance(path, str)
        or not path
        or PurePosixPath(path).is_absolute()
        or ".." in PurePosixPath(path).parts
        or not isinstance(sha256, str)
        or len(sha256) != 64
        or not isinstance(size_bytes, int)
        or size_bytes < 0
    ):
        raise MIR1KSplitError(f"invalid {label} artifact record")
    return {
        "path": path,
        "sha256": sha256,
        "size_bytes": size_bytes,
    }


def _indexed_clips(intake: dict[str, Any]) -> list[dict[str, Any]]:
    extracted = intake.get("extracted")
    records = extracted.get("files") if isinstance(extracted, dict) else None
    if not isinstance(records, list):
        raise MIR1KSplitError("intake manifest lacks extracted file records")

    wavs: dict[str, dict[str, Any]] = {}
    labels: dict[str, dict[str, Any]] = {}
    for record in records:
        if not isinstance(record, dict):
            raise MIR1KSplitError("intake manifest contains a malformed file record")
        artifact = _artifact_record(record, label="intake")
        relative = PurePosixPath(artifact["path"])
        if relative.suffix.casefold() == ".wav" and _under_directory(
            relative, "Wavfile"
        ):
            target = wavs
        elif relative.suffix.casefold() in {".pv", ".txt", ".csv"} and _under_directory(
            relative, "PitchLabel"
        ):
            target = labels
        else:
            continue
        if relative.stem in target:
            raise MIR1KSplitError(f"duplicate clip artifact stem: {relative.stem!r}")
        target[relative.stem] = artifact

    if set(wavs) != set(labels):
        raise MIR1KSplitError("intake WAV and pitch-label stems do not match exactly")
    clips: list[dict[str, Any]] = []
    for clip_id in sorted(wavs):
        singer_id, song_token, recording_group = _clip_identity(clip_id)
        clips.append(
            {
                "clip_id": clip_id,
                "singer_id": singer_id,
                "song_token": song_token,
                "recording_group": recording_group,
                "wav": wavs[clip_id],
                "pitch_label": labels[clip_id],
            }
        )
    return clips


def _validate_admission_config(config: dict[str, Any]) -> None:
    if config.get("schema") != "amt-task007d-data-admission/v1":
        raise MIR1KSplitError("Task 007D data-admission config schema is invalid")
    scope = config.get("product_scope")
    candidate = config.get("candidate_dataset")
    if (
        not isinstance(scope, dict)
        or scope.get("mode") != "lead_vocal_main_melody_only"
        or not isinstance(candidate, dict)
        or candidate.get("name") != "MIR-1K"
        or candidate.get("allowed_project_use")
        != "private_noncommercial_research_only"
        or candidate.get("redistribution_authorized") is not False
        or candidate.get("commercial_product_use_authorized") is not False
    ):
        raise MIR1KSplitError("Task 007D product or rights boundary changed")


def build_freeze_payload(
    intake: dict[str, Any],
    admission_config: dict[str, Any],
    *,
    intake_manifest_path: Path,
    admission_config_path: Path,
    seed: str,
    development_singers: int,
    blind_singers: int,
    expected_clips: int,
    expected_singers: int,
    expected_song_groups: int,
    minimum_clips_per_split: int,
) -> dict[str, Any]:
    if intake.get("schema") != INTAKE_SCHEMA:
        raise MIR1KSplitError("MIR-1K intake schema is invalid")
    _validate_admission_config(admission_config)
    clips = _indexed_clips(intake)
    singer_ids = {clip["singer_id"] for clip in clips}
    recording_groups = {clip["recording_group"] for clip in clips}
    if len(clips) != expected_clips:
        raise MIR1KSplitError(f"expected {expected_clips} clips, found {len(clips)}")
    if len(singer_ids) != expected_singers:
        raise MIR1KSplitError(
            f"expected {expected_singers} singers, found {len(singer_ids)}"
        )
    if len(recording_groups) != expected_song_groups:
        raise MIR1KSplitError(
            "expected "
            f"{expected_song_groups} singer/song recording groups, "
            f"found {len(recording_groups)}"
        )
    if (
        development_singers < 1
        or blind_singers < 1
        or development_singers + blind_singers >= expected_singers
    ):
        raise MIR1KSplitError("split singer allocations leave no non-empty holdout")

    ranked = _rank_singers(singer_ids, seed)
    allocated_singers = {
        "development": set(ranked[:development_singers]),
        "blind_test": set(
            ranked[development_singers : development_singers + blind_singers]
        ),
        "holdout": set(ranked[development_singers + blind_singers :]),
    }
    split_records: dict[str, Any] = {}
    observed_singers: set[str] = set()
    observed_groups: set[str] = set()
    for split_name in SPLIT_ORDER:
        split_singers = allocated_singers[split_name]
        split_clips = [
            clip for clip in clips if clip["singer_id"] in split_singers
        ]
        split_groups = {clip["recording_group"] for clip in split_clips}
        if len(split_clips) < minimum_clips_per_split:
            raise MIR1KSplitError(
                f"{split_name} has only {len(split_clips)} clips; "
                f"minimum is {minimum_clips_per_split}"
            )
        if observed_singers & split_singers:
            raise MIR1KSplitError("singer identity leaked across MIR-1K splits")
        if observed_groups & split_groups:
            raise MIR1KSplitError("recording group leaked across MIR-1K splits")
        observed_singers.update(split_singers)
        observed_groups.update(split_groups)
        split_records[split_name] = {
            "singer_ids": sorted(split_singers),
            "singer_count": len(split_singers),
            "clip_count": len(split_clips),
            "recording_group_count": len(split_groups),
            "clips": split_clips,
        }

    if len(observed_singers) != expected_singers or len(observed_groups) != len(
        recording_groups
    ):
        raise MIR1KSplitError("not all MIR-1K singers or recording groups were assigned")
    return {
        "task": "007D",
        "dataset": {
            "name": "MIR-1K",
            "archive_sha256": intake["archive"]["sha256"],
            "archive_size_bytes": intake["archive"]["size_bytes"],
            "intake_manifest": {
                "path": str(intake_manifest_path),
                "sha256": sha256_file(intake_manifest_path),
            },
        },
        "admission_config": {
            "repository_path": "configs/task007d/data_admission.json",
            "sha256": sha256_file(admission_config_path),
        },
        "selection": {
            "algorithm": "sha256_rank_singer_ids_then_allocate_counts",
            "seed": seed,
            "development_singer_count": development_singers,
            "blind_test_singer_count": blind_singers,
            "holdout_singer_count": len(allocated_singers["holdout"]),
            "fields_inspected": [
                "clip filename",
                "singer ID token",
                "song token",
                "intake artifact hashes and sizes",
            ],
        },
        "identity_limitations": {
            "recording_group_definition": "SingerId/SongId from official filename",
            "raw_song_token_is_not_assumed_globally_unique": True,
            "cross_singer_composition_identity_available": False,
        },
        "splits": split_records,
        "disjointness": {
            "singer_identity": True,
            "singer_song_recording_group": True,
            "cross_singer_composition": "unavailable",
        },
        "claims": {
            "audio_listened_to_before_freeze": False,
            "pitch_label_values_inspected_before_freeze": False,
            "candidate_inference_run_before_freeze": False,
            "candidate_output_inspected_before_freeze": False,
            "blind_split_eligible_for_future_presealed_evaluation": True,
            "commercial_product_use_authorized": False,
        },
    }


def freeze_split(
    archive_path: Path,
    extracted_dir: Path,
    intake_manifest_path: Path,
    admission_config_path: Path,
    output_path: Path,
    *,
    seed: str = DEFAULT_SEED,
    development_singers: int = 6,
    blind_singers: int = 6,
    expected_clips: int = 1_000,
    expected_singers: int = 19,
    expected_song_groups: int = 110,
    minimum_clips_per_split: int = 20,
) -> dict[str, Any]:
    output_path = output_path.expanduser().resolve(strict=False)
    if output_path.exists() or output_path.is_symlink():
        raise MIR1KSplitError("refusing to replace an existing MIR-1K split freeze")
    archive_path = archive_path.expanduser().resolve(strict=True)
    extracted_dir = extracted_dir.expanduser().resolve(strict=True)
    intake_manifest_path = intake_manifest_path.expanduser().resolve(strict=True)
    admission_config_path = admission_config_path.expanduser().resolve(strict=True)
    try:
        verify_dataset(archive_path, extracted_dir, intake_manifest_path)
    except MIR1KPreparationError as exc:
        raise MIR1KSplitError(f"MIR-1K intake verification failed: {exc}") from exc
    intake = _read_json(intake_manifest_path, label="MIR-1K intake manifest")
    config = _read_json(admission_config_path, label="Task 007D admission config")
    payload = build_freeze_payload(
        intake,
        config,
        intake_manifest_path=intake_manifest_path,
        admission_config_path=admission_config_path,
        seed=seed,
        development_singers=development_singers,
        blind_singers=blind_singers,
        expected_clips=expected_clips,
        expected_singers=expected_singers,
        expected_song_groups=expected_song_groups,
        minimum_clips_per_split=minimum_clips_per_split,
    )
    result = {
        "schema": SCHEMA,
        "split_freeze_sha256": canonical_json_sha256(payload),
        "freeze_payload": payload,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(output_path, result)
    return result


def verify_split(
    archive_path: Path,
    extracted_dir: Path,
    intake_manifest_path: Path,
    admission_config_path: Path,
    split_manifest_path: Path,
) -> dict[str, Any]:
    split_manifest_path = split_manifest_path.expanduser().resolve(strict=True)
    frozen = _read_json(split_manifest_path, label="MIR-1K split manifest")
    if frozen.get("schema") != SCHEMA:
        raise MIR1KSplitError("MIR-1K split manifest schema is invalid")
    payload = frozen.get("freeze_payload")
    if (
        not isinstance(payload, dict)
        or frozen.get("split_freeze_sha256") != canonical_json_sha256(payload)
    ):
        raise MIR1KSplitError("MIR-1K split freeze hash is invalid")
    selection = payload.get("selection")
    splits = payload.get("splits")
    if not isinstance(selection, dict) or not isinstance(splits, dict):
        raise MIR1KSplitError("MIR-1K split payload is incomplete")
    archive_path = archive_path.expanduser().resolve(strict=True)
    extracted_dir = extracted_dir.expanduser().resolve(strict=True)
    intake_manifest_path = intake_manifest_path.expanduser().resolve(strict=True)
    admission_config_path = admission_config_path.expanduser().resolve(strict=True)
    try:
        verify_dataset(archive_path, extracted_dir, intake_manifest_path)
    except MIR1KPreparationError as exc:
        raise MIR1KSplitError(f"MIR-1K intake verification failed: {exc}") from exc
    intake = _read_json(intake_manifest_path, label="MIR-1K intake manifest")
    config = _read_json(admission_config_path, label="Task 007D admission config")
    expected_payload = build_freeze_payload(
        intake,
        config,
        intake_manifest_path=intake_manifest_path,
        admission_config_path=admission_config_path,
        seed=selection["seed"],
        development_singers=selection["development_singer_count"],
        blind_singers=selection["blind_test_singer_count"],
        expected_clips=sum(splits[name]["clip_count"] for name in SPLIT_ORDER),
        expected_singers=sum(splits[name]["singer_count"] for name in SPLIT_ORDER),
        expected_song_groups=sum(
            splits[name]["recording_group_count"] for name in SPLIT_ORDER
        ),
        minimum_clips_per_split=min(
            splits[name]["clip_count"] for name in SPLIT_ORDER
        ),
    )
    if expected_payload != payload:
        raise MIR1KSplitError("MIR-1K split manifest no longer reproduces")
    return {
        "schema": SCHEMA,
        "split_freeze_sha256": frozen["split_freeze_sha256"],
        "status": "verified",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--extracted-dir", type=Path, required=True)
    parser.add_argument("--intake-manifest", type=Path, required=True)
    parser.add_argument("--admission-config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.verify_only:
        result = verify_split(
            args.archive,
            args.extracted_dir,
            args.intake_manifest,
            args.admission_config,
            args.output,
        )
    else:
        result = freeze_split(
            args.archive,
            args.extracted_dir,
            args.intake_manifest,
            args.admission_config,
            args.output,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
