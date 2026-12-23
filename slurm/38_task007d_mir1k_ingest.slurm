#!/bin/bash
#SBATCH --job-name=amt-t007d-mir1k
#SBATCH --account=ckpt-stf
#SBATCH --partition=ckpt
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=4G
#SBATCH --time=02:00:00
#SBATCH --requeue
#SBATCH --signal=B:TERM@120
#SBATCH --output=slurm-%x-%j.out
#SBATCH --error=slurm-%x-%j.err
#SBATCH --export=ALL

set -euo pipefail
umask 077

if [[ -z "${SLURM_JOB_ID:-}" || "$(hostname)" == klone-login* ]]; then
  echo "Submit with sbatch; do not download, extract, or hash MIR-1K on a login node." >&2
  exit 2
fi

: "${AMT_REPO_ROOT:?Export the absolute Hyak repository path}"
: "${MIR1K_DATASET_ROOT:?Export the absolute private MIR-1K dataset root}"

REPO_ROOT="$AMT_REPO_ROOT"
ROOT_PYTHON="${AMT_ROOT_PYTHON:-$REPO_ROOT/.venv/bin/python}"
SOURCE_URL="${MIR1K_SOURCE_URL:-http://mirlab.org/dataset/public/MIR-1K.zip}"
EXPECTED_ARCHIVE_BYTES=1022400042
ARCHIVE="$MIR1K_DATASET_ROOT/MIR-1K.zip"
PARTIAL="$MIR1K_DATASET_ROOT/MIR-1K.zip.part"
EXTRACTED="$MIR1K_DATASET_ROOT/extracted"
MANIFEST="$MIR1K_DATASET_ROOT/intake_manifest.json"
SPLIT_MANIFEST="$MIR1K_DATASET_ROOT/split_manifest.json"
ADMISSION_CONFIG="$REPO_ROOT/configs/task007d/data_admission.json"
LOG_ROOT="$MIR1K_DATASET_ROOT/logs/$SLURM_JOB_ID"

if [[ "$REPO_ROOT" != /* || "$MIR1K_DATASET_ROOT" != /* ]]; then
  echo "Task 007D paths must be absolute." >&2
  exit 2
fi
for path in \
  "$MIR1K_DATASET_ROOT" \
  "$ARCHIVE" \
  "$PARTIAL" \
  "$EXTRACTED" \
  "$MANIFEST" \
  "$SPLIT_MANIFEST"; do
  if [[ -L "$path" ]]; then
    echo "Task 007D private evidence paths must not be symlinks: $path" >&2
    exit 2
  fi
done
for path in \
  "$ROOT_PYTHON" \
  "$REPO_ROOT/scripts/prepare_mir1k_dataset.py" \
  "$REPO_ROOT/scripts/freeze_mir1k_split.py" \
  "$ADMISSION_CONFIG"; do
  if [[ ! -f "$path" ]]; then
    echo "Required Task 007D input is unavailable: $path" >&2
    exit 2
  fi
done
mkdir -p "$MIR1K_DATASET_ROOT" "$LOG_ROOT"

echo "timestamp=$(date --iso-8601=seconds)"
echo "hostname=$(hostname)"
echo "slurm_job_id=$SLURM_JOB_ID"
echo "source_url=$SOURCE_URL"
echo "expected_archive_bytes=$EXPECTED_ARCHIVE_BYTES"
echo "intake_script_sha256=$(sha256sum "$REPO_ROOT/scripts/prepare_mir1k_dataset.py" | cut -d' ' -f1)"
echo "split_script_sha256=$(sha256sum "$REPO_ROOT/scripts/freeze_mir1k_split.py" | cut -d' ' -f1)"
echo "admission_config_sha256=$(sha256sum "$ADMISSION_CONFIG" | cut -d' ' -f1)"
"$ROOT_PYTHON" --version
curl --version | head -n 1

if [[ -f "$MANIFEST" ]]; then
  srun --ntasks=1 "$ROOT_PYTHON" "$REPO_ROOT/scripts/prepare_mir1k_dataset.py" \
    --archive "$ARCHIVE" \
    --extracted-dir "$EXTRACTED" \
    --manifest "$MANIFEST" \
    --verify-only | tee "$LOG_ROOT/verify.json"
else
  if [[ -e "$ARCHIVE" || -L "$ARCHIVE" ]]; then
    observed_bytes="$(stat -c %s "$ARCHIVE")"
    if [[ "$observed_bytes" != "$EXPECTED_ARCHIVE_BYTES" ]]; then
      echo "Existing MIR-1K archive has unexpected size: $observed_bytes" >&2
      exit 2
    fi
  else
    srun --ntasks=1 curl \
      --fail \
      --location \
      --retry 5 \
      --retry-delay 2 \
      --continue-at - \
      --silent \
      --show-error \
      --output "$PARTIAL" \
      "$SOURCE_URL"
    observed_bytes="$(stat -c %s "$PARTIAL")"
    if [[ "$observed_bytes" != "$EXPECTED_ARCHIVE_BYTES" ]]; then
      echo "Downloaded MIR-1K archive has unexpected size: $observed_bytes" >&2
      exit 2
    fi
    mv "$PARTIAL" "$ARCHIVE"
  fi

  srun --ntasks=1 "$ROOT_PYTHON" "$REPO_ROOT/scripts/prepare_mir1k_dataset.py" \
    --archive "$ARCHIVE" \
    --extracted-dir "$EXTRACTED" \
    --manifest "$MANIFEST" \
    --source-url "$SOURCE_URL" \
    --expected-archive-bytes "$EXPECTED_ARCHIVE_BYTES" \
    --expected-clips 1000 \
    --expected-singers 19 \
    --expected-song-groups 110 | tee "$LOG_ROOT/intake.json"
fi

if [[ -f "$SPLIT_MANIFEST" ]]; then
  split_mode=(--verify-only)
else
  split_mode=()
fi
srun --ntasks=1 "$ROOT_PYTHON" "$REPO_ROOT/scripts/freeze_mir1k_split.py" \
  --archive "$ARCHIVE" \
  --extracted-dir "$EXTRACTED" \
  --intake-manifest "$MANIFEST" \
  --admission-config "$ADMISSION_CONFIG" \
  --output "$SPLIT_MANIFEST" \
  "${split_mode[@]}" | tee "$LOG_ROOT/split.json"
