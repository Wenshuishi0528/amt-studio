from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.freeze_mir1k_split import MIR1KSplitError, freeze_split, verify_split
from scripts.prepare_mir1k_dataset import (
    MIR1KPreparationError,
    prepare_dataset,
    verify_dataset,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ADMISSION_CONFIG = REPO_ROOT / "configs" / "task007d" / "data_admission.json"
INGEST_SLURM = REPO_ROOT / "slurm" / "38_task007d_mir1k_ingest.slurm"


def _write_fixture_archive(path: Path) -> None:
    clips = (
        "Alice_SongA_1",
        "Alice_SongB_2",
        "Bob_SongA_1",
        "Carol_SongC_1",
    )
    with zipfile.ZipFile(path, "w") as archive:
        for clip in clips:
            archive.writestr(f"MIR-1K/Wavfile/{clip}.wav", f"wav:{clip}".encode())
            archive.writestr(f"MIR-1K/PitchLabel/{clip}.pv", b"0.01 440.0\n")
        archive.writestr("MIR-1K/README.txt", b"fixture only\n")


class PrepareMIR1KDatasetTests(unittest.TestCase):
    def test_committed_admission_boundary_excludes_all_prior_vocadito_singers(self) -> None:
        config = json.loads(ADMISSION_CONFIG.read_text(encoding="utf-8"))
        excluded = config["prohibited_reuse"]["datasets"]["vocadito_v3"][
            "all_singer_ids_exposed"
        ]
        self.assertEqual(excluded, [f"S{index}" for index in range(1, 30)])
        self.assertEqual(
            config["product_scope"]["retained_baseline"]["melody_route"],
            "game-medium",
        )
        self.assertFalse(
            config["experiment_preconditions"][
                "frame_pitch_metrics_are_sufficient_for_gate4"
            ]
        )

    def test_prepare_and_verify_private_inventory_under_non_ascii_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "MIR 资料"
            root.mkdir()
            archive = root / "MIR-1K fixture.zip"
            extracted = root / "private extracted"
            manifest = root / "intake_manifest.json"
            _write_fixture_archive(archive)

            prepared = prepare_dataset(
                archive,
                extracted,
                manifest,
                source_url="https://example.invalid/MIR-1K.zip",
                expected_archive_bytes=archive.stat().st_size,
                expected_clips=4,
                expected_singers=3,
                expected_song_groups=4,
            )

            self.assertEqual(prepared["summary"]["wav_clip_count"], 4)
            self.assertEqual(prepared["summary"]["singer_count"], 3)
            self.assertEqual(prepared["summary"]["song_token_count"], 3)
            self.assertEqual(prepared["summary"]["song_group_count"], 4)
            self.assertFalse(prepared["claims"]["candidate_output_inspected"])
            self.assertFalse(prepared["claims"]["audio_listened_to_during_intake"])
            verified = verify_dataset(archive, extracted, manifest)
            self.assertEqual(verified["status"], "verified")
            self.assertEqual(
                verified["verified_file_count"],
                prepared["extracted"]["file_count"],
            )
            split_manifest = root / "split_manifest.json"
            frozen = freeze_split(
                archive,
                extracted,
                manifest,
                ADMISSION_CONFIG,
                split_manifest,
                development_singers=1,
                blind_singers=1,
                expected_clips=4,
                expected_singers=3,
                expected_song_groups=4,
                minimum_clips_per_split=1,
            )
            splits = frozen["freeze_payload"]["splits"]
            singer_sets = [
                set(splits[name]["singer_ids"])
                for name in ("development", "blind_test", "holdout")
            ]
            self.assertTrue(singer_sets[0].isdisjoint(singer_sets[1]))
            self.assertTrue(singer_sets[0].isdisjoint(singer_sets[2]))
            self.assertTrue(singer_sets[1].isdisjoint(singer_sets[2]))
            self.assertFalse(
                frozen["freeze_payload"]["claims"][
                    "candidate_inference_run_before_freeze"
                ]
            )
            self.assertEqual(
                verify_split(
                    archive,
                    extracted,
                    manifest,
                    ADMISSION_CONFIG,
                    split_manifest,
                )["status"],
                "verified",
            )
            changed_split = json.loads(split_manifest.read_text(encoding="utf-8"))
            changed_split["freeze_payload"]["claims"][
                "candidate_output_inspected_before_freeze"
            ] = True
            split_manifest.write_text(json.dumps(changed_split), encoding="utf-8")
            with self.assertRaisesRegex(MIR1KSplitError, "freeze hash"):
                verify_split(
                    archive,
                    extracted,
                    manifest,
                    ADMISSION_CONFIG,
                    split_manifest,
                )

    def test_verify_rejects_changed_or_unrecorded_extracted_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "fixture.zip"
            extracted = root / "extracted"
            manifest = root / "manifest.json"
            _write_fixture_archive(archive)
            prepare_dataset(
                archive,
                extracted,
                manifest,
                source_url="https://example.invalid/MIR-1K.zip",
                expected_archive_bytes=archive.stat().st_size,
                expected_clips=4,
                expected_singers=3,
                expected_song_groups=4,
            )

            changed = extracted / "MIR-1K" / "PitchLabel" / "Alice_SongA_1.pv"
            changed.write_text("changed\n", encoding="utf-8")
            with self.assertRaisesRegex(MIR1KPreparationError, "changed"):
                verify_dataset(archive, extracted, manifest)

            changed.write_bytes(b"0.01 440.0\n")
            (extracted / "unrecorded.txt").write_text("unexpected\n", encoding="utf-8")
            with self.assertRaisesRegex(MIR1KPreparationError, "file set changed"):
                verify_dataset(archive, extracted, manifest)

    def test_unsafe_archive_member_is_rejected_without_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "unsafe.zip"
            extracted = root / "extracted"
            manifest = root / "manifest.json"
            with zipfile.ZipFile(archive, "w") as handle:
                handle.writestr("../escape.txt", b"unsafe")

            with self.assertRaisesRegex(MIR1KPreparationError, "unsafe ZIP member"):
                prepare_dataset(
                    archive,
                    extracted,
                    manifest,
                    source_url="https://example.invalid/MIR-1K.zip",
                    expected_archive_bytes=archive.stat().st_size,
                    expected_clips=1,
                    expected_singers=1,
                    expected_song_groups=1,
                )
            self.assertFalse(extracted.exists())
            self.assertFalse(manifest.exists())
            self.assertFalse((root.parent / "escape.txt").exists())

    def test_archive_symlink_and_duplicate_label_stem_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            symlink_archive = root / "symlink.zip"
            member = zipfile.ZipInfo("MIR-1K/Wavfile/link.wav")
            member.create_system = 3
            member.external_attr = (stat.S_IFLNK | 0o777) << 16
            with zipfile.ZipFile(symlink_archive, "w") as handle:
                handle.writestr(member, "target.wav")
            with self.assertRaisesRegex(MIR1KPreparationError, "unsafe ZIP member"):
                prepare_dataset(
                    symlink_archive,
                    root / "symlink-output",
                    root / "symlink-manifest.json",
                    source_url="https://example.invalid/MIR-1K.zip",
                    expected_archive_bytes=symlink_archive.stat().st_size,
                    expected_clips=1,
                    expected_singers=1,
                    expected_song_groups=1,
                )

            duplicate_archive = root / "duplicate-label.zip"
            _write_fixture_archive(duplicate_archive)
            with zipfile.ZipFile(duplicate_archive, "a") as handle:
                handle.writestr(
                    "MIR-1K/PitchLabel/Alice_SongA_1.txt",
                    b"0.01 440.0\n",
                )
            with self.assertRaisesRegex(MIR1KPreparationError, "duplicate pitch-label"):
                prepare_dataset(
                    duplicate_archive,
                    root / "duplicate-output",
                    root / "duplicate-manifest.json",
                    source_url="https://example.invalid/MIR-1K.zip",
                    expected_archive_bytes=duplicate_archive.stat().st_size,
                    expected_clips=4,
                    expected_singers=3,
                    expected_song_groups=4,
                )

    def test_prepare_refuses_to_replace_existing_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "fixture.zip"
            extracted = root / "extracted"
            manifest = root / "manifest.json"
            _write_fixture_archive(archive)
            extracted.mkdir()

            with self.assertRaisesRegex(MIR1KPreparationError, "refusing to replace"):
                prepare_dataset(
                    archive,
                    extracted,
                    manifest,
                    source_url="https://example.invalid/MIR-1K.zip",
                    expected_archive_bytes=archive.stat().st_size,
                    expected_clips=4,
                    expected_singers=3,
                    expected_song_groups=4,
                )

    def test_slurm_ingest_rejects_non_allocation_execution(self) -> None:
        script = INGEST_SLURM.read_text(encoding="utf-8")
        self.assertIn("#SBATCH --account=ckpt-stf", script)
        self.assertIn("#SBATCH --partition=ckpt", script)
        self.assertIn("prepare_mir1k_dataset.py", script)
        self.assertIn("srun --ntasks=1 curl", script)
        result = subprocess.run(
            ["/bin/bash", str(INGEST_SLURM)],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={"PATH": os.environ["PATH"]},
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("sbatch", result.stderr)


if __name__ == "__main__":
    unittest.main()
