# ADR 0012: Scope the research MVP to lead vocal and require new accompanied data

## Status

Accepted

## Context

Task 007 and Task 007B rejected two deterministic vocal-fusion routes on
sealed Vocadito evidence. Task 007C then rejected Basic Pitch on an
instrumental full mix. GAME on the selected `vocal_quality_a` stem remains the
strongest observed lead-vocal baseline, but the old private songs, every
Vocadito singer, and both MedleyDB Sample tracks have already been used for
development, listening, correction, or blind scoring. Reusing them cannot
produce a new artist- or singer-disjoint result.

The immediate product question is narrower than universal transcription:
whether a full accompanied recording with a clearly identifiable lead vocal
can yield a useful editable performance-timing melody after source separation.
That question needs new accompanied-vocal data. Solo-vocal Vocadito evidence
does not measure separation leakage, and the rejected instrumental route does
not answer it.

## Decision

Define the research MVP as `lead_vocal_main_melody_only`. Its retained baseline
is the pinned BS-Roformer `vocal_quality_a` separator output followed by the
pinned GAME medium worker. The output is one canonical performance-timing
voice-note track. This scope makes no automatic instrumental, multi-track,
production, or Gate 4 claim.

Admit [MIR-1K](https://zenodo.org/records/3532216) only as a private,
non-commercial research candidate using its
[official direct archive](http://mirlab.org/dataset/public/MIR-1K.zip):

- download and extract the official archive only in a Hyak Slurm compute
  allocation;
- record the observed archive SHA-256 because the upstream source publishes no
  checksum and the official direct transfer is HTTP;
- reject unsafe ZIP paths, symlinks, unexpected counts, unpaired audio/labels,
  or later file changes;
- use filenames and metadata only to freeze development, blind-test, and
  holdout identities before candidate inference or listening;
- require both singer and `SingerId_SongId` recording-group disjointness
  across splits, while explicitly leaving cross-singer composition identity
  unavailable;
- do not commit, redistribute, or authorize commercial/product use while the
  official license remains unclear.

All prior blind outputs remain diagnostic-only. They may explain the chosen
scope and retained baseline, but they cannot set thresholds, fit calibration,
select variants, choose excerpts, or become development data.

## Consequences

Task 007D is a data-admission and split-freeze task, not a model experiment.
No candidate inference begins until the private archive verifies and a
machine-checkable split manifest is frozen. A later task may run the single
retained baseline first on development and then on a pre-sealed blind subset.

MIR-1K provides frame-level pitch contours rather than human note-object
corrections. It can falsify pitch/voicing behavior on accompanied vocals, but
it cannot by itself pass Gate 4 or prove that manual note correction is faster.
Matched human correction evidence remains a separate requirement.
