# BioNeMo Evo2 1B Galaxy wrappers

Experimental tools for the [NVIDIA fine-tuning route](https://docs.nvidia.com/bionemo-framework/latest/main/examples/bionemo-evo2/fine-tuning-tutorial/):

1. `evo2_prepare.xml`: FASTA to train, validation, and test indexed data.
2. `evo2_convert.xml`: pinned public Savanna 1B checkpoint to NeMo2.
3. `evo2_train.xml`: one-GPU fine-tuning and TensorBoard scalar export.
4. `evo2_probe.xml`: reopen a trained checkpoint in a second GPU job for one
   update, without saving another large archive.

Training and checkpoint reuse declare exactly one CUDA device for Galaxy job
routing. The tested 1B configuration needs approximately 45 GB of GPU memory;
the device count alone does not guarantee that memory or expose a GPU inside
the container. Configure the Galaxy destination accordingly. Preparation and
conversion do not explicitly invoke CUDA, but the BioNeMo image imports GPU
libraries and their operation on a CPU-only host has not yet been tested.

The model source is revision `7217626d9f843e1830a5de1f5209c046570b6856`
of `arcinstitute/savanna_evo2_1b_base`, SHA-256
`7bb731473c99db72aba34e7b0df443f2f422e12b0669bea6d78415dc87057a08`
for its `.pt` file. Hugging Face metadata identifies its license as
Apache-2.0. The BioNeMo container is tagged `2.7.1`; the smoke run resolved
image digest `sha256:7d15abfbd648915c367ec14a1eef93d4aa40f3e346bacfe63c05f9269dabd678`.

Intermediate archives have stable top-level directories: `processed/` for
indexed data and `checkpoint/` for both starting and trained weights. The
training archive can be supplied to a later checkpoint consumer. Extraction
rejects traversal paths, links, and special files.

## Test status

- `python -m unittest discover -s . -p test_stage.py -v` passed five local
  helper tests.
- `preprocess_evo2` in the pinned GPU container passed with six tiny synthetic
  FASTA records; all six train/val/test `.bin` and `.idx` files were present
  in the archive.
- The local `evo2_prepare` Planemo test passed on a disposable Galaxy 26.1
  with GPU Docker and both Galaxy outputs checked.
- Direct conversion of the pinned source produced a 2.1 GB NeMo2 archive.
  The local `evo2_convert` Planemo test also passed on Galaxy 26.1, including
  its source-manifest and checkpoint-archive assertions.
- The companion four-step Format 2 workflow passed its Galaxy 26.1 Planemo
  smoke test with two training steps and one checkpoint reuse step on an
  L40S: one success, zero failures, errors, or skips. Galaxy reported four
  green jobs; assertions covered both checkpoint archives, manifests,
  indexed data, training and probe metrics, and resolved commands. The
  trained checkpoint archive was about 15.5 GB with optimizer state.

The standard GitHub Actions runner cannot run this repository's Planemo tests:
BioNeMo imports GPU-only Triton code even during preprocessing. `.tt_skip`
records this reason. Run the XML test with Planemo on a GPU-backed Galaxy and
record its test report in the PR. Conversion and training are much larger
GPU tests; `.lint_skip` documents the missing standalone training CI case.
