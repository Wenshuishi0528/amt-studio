# Task 007D: Lead-vocal MVP and new accompanied-data admission

Status: in progress

## Objective

Freeze the lead-vocal-only research MVP and admit a genuinely new
singer-disjoint accompanied-vocal dataset without inspecting model output.
This task ends at a private, verified MIR-1K intake and a metadata-only split
freeze. It does not run GAME, source separation, fusion, scoring, Task 009B2B,
or Task 010.

## Frozen product route

- Target: one clearly identifiable lead-vocal main melody.
- Input route: canonical full mix to the pinned BS-Roformer
  `vocal_quality_a` stem.
- Melody route: pinned GAME medium worker on that selected vocal stem.
- Output: canonical performance-timing `voice` note events.
- Excluded claims: automatic instrumental melody, full arrangement,
  production readiness, and Gate 4 passage.

## Prior-data boundary

- All 29 Vocadito singer identities have been exposed across Task 006,
  Task 007, and Task 007B. Withheld tracks `28`, `31`, and `40` share exposed
  singers and are also ineligible.
- The two MedleyDB Sample tracks were used by Task 006 or Task 007C.
- The owner's three supplied songs have been listened to, reviewed, corrected,
  or used for development/blind evidence.
- All old blind scores and outputs are diagnostic-only. They cannot choose
  this task's split, thresholds, calibration, variants, or excerpts.

The machine-readable boundary is
`configs/task007d/data_admission.json`.

## Candidate-data restrictions

MIR-1K is admitted only for private, non-commercial research. The archive,
audio, annotations, hashes, and split manifest remain in ignored persistent
storage. No redistribution or product/commercial use is authorized because an
explicit official license has not been verified.

The official direct archive is transferred over HTTP and no authoritative
upstream checksum is published. Intake therefore records the observed
SHA-256, exact byte size, complete extracted file hashes, source URL, and this
limitation. These records establish internal reproducibility, not
cryptographic upstream authenticity.

## Acceptance criteria

- `docs/adr/0012-lead-vocal-mvp-and-new-accompanied-data.md` records the
  product and data decision.
- The intake script rejects traversal, absolute/backslash members, symlinks,
  oversized expansion, wrong counts, missing/duplicate pitch labels, and
  changed or unrecorded extracted files.
- Download, extraction, hashing, and inventory execute only inside a Slurm CPU
  compute allocation; the login node is used only for submission and status.
- The private intake verifies exactly 1,000 WAV clips, 1,000 paired pitch
  labels, 19 singers, and 110 `SingerId_SongId` recording groups.
- A metadata-only split manifest is frozen before candidate inference,
  listening, or pitch-label inspection, with singer and recording-group
  disjointness proven. Cross-singer composition identity remains unavailable
  rather than being guessed from local numeric song tokens.
- No audio, annotations, dataset archive, model weights, or private manifest is
  staged for Git.
- One `make check`, one focused `/review`, evidence/doc updates, and one Git
  commit complete Task 007D.

## Evidence

Pending private Hyak intake and split freeze.

### Public tooling in v0.2.2 (2026-12-23)

The seven MIR-1K tests use synthetic fixtures and local guard checks. They
cover archive safety, label pairing, file changes, reproducible singer
allocation, split hash changes, and refusal to run outside Slurm. Commands
run from a clean source tree:

```sh
uv lock --check
bash -n slurm/38_task007d_mir1k_ingest.slurm
uv run --locked python scripts/prepare_mir1k_dataset.py --help
uv run --locked python scripts/freeze_mir1k_split.py --help
uvx ruff check tests/test_prepare_mir1k_dataset.py scripts/prepare_mir1k_dataset.py scripts/freeze_mir1k_split.py
make check
```

All 297 Python tests and 57 Swift tests passed. Three private Swift
integration tests were skipped. The public release did not download MIR-1K,
submit a cluster job, freeze a real split, or run a model. Task 007D remains
in progress.
