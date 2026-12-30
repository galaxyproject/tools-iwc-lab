# BioNeMo Evo2 1B Galaxy wrappers

Experimental tools for the [NVIDIA fine-tuning route](https://docs.nvidia.com/bionemo-framework/latest/main/examples/bionemo-evo2/fine-tuning-tutorial/):

1. `evo2_prepare.xml`: FASTA to train, validation, and test indexed data.
2. `evo2_convert.xml`: pinned public Savanna 1B checkpoint to NeMo2.
3. `evo2_train.xml`: one-GPU fine-tuning and TensorBoard scalar export.
4. `evo2_probe.xml`: verify model-state restoration from a trained archive and
   run one GPU training step with checkpoint saves disabled.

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
Apache-2.0. The corrected probe pins BioNeMo `2.7.1` to the tested image digest
`sha256:7d15abfbd648915c367ec14a1eef93d4aa40f3e346bacfe63c05f9269dabd678`.

Intermediate archives have stable top-level directories: `processed/` for
indexed data and `checkpoint/` for both starting and trained weights. The
training archive can be supplied to a later checkpoint consumer. Extraction
rejects traversal paths, links, and special files.

## Checkpoint restoration gate

`evo2_probe` version `2.7.1+galaxy2` leaves BioNeMo's checkpoint callback active
and passes `--save-top-k 0 --no-save-last-checkpoint`. Those flags preserve the
selective restore path. The probe also intercepts NeMo checkpoint-save calls and
fails if one is requested. It runs one training step with at most one validation
batch. [BioNeMo v2.7.1 trainer](https://github.com/NVIDIA-BioNeMo/bionemo-recipes/blob/b4ea6f6b056fab00d0180c75f3701d3b8297d3ff/sub-packages/bionemo-evo2/src/bionemo/evo2/run/train.py#L1002-L1039) · [Pinned NeMo save callback](https://github.com/NVIDIA/NeMo/blob/29c230b8a3352bef2128ba2d226a327d52d05be3/nemo/lightning/pytorch/callbacks/model_checkpoint.py#L363-L398)

For a standalone smoke in the pinned image, use a fresh writable job directory
with space for the unpacked trained TAR. `--mock-data` uses BioNeMo's synthetic
input for the bounded step. The Galaxy wrapper supplies indexed data instead.

```sh
python /path/to/evo2_stage.py train --probe-only --mock-data \
  --checkpoint /path/to/evo2-trained-checkpoint.tar \
  --seq-length 8192 --micro-batch-size 1 --grad-acc-batches 1 --max-steps 1 \
  --restore-evidence restore.json --metrics metrics.tsv --command command.txt
```

Require a successful exit and `restore.json` containing `model_state_restored:
true`, `optimizer_state_restored: false`, `training_steps: 1`,
`checkpoint_directory: checkpoint`, and the SHA-256 of the input archive. For
the preserved reader-trained TAR, the expected digest is
`2449509e96a0498c4dffabd4c383531e5ab725490359bbe1162b47f697a7f1d3`. The probe
hashes the same open archive it extracts. Evidence requires a selective load
from the staged directory, successful application of that exact returned model
state, and the completed training step. The probe requests strict application.
NeMo retains its compatibility fallback for older Transformer Engine metadata.
[Pinned NeMo restore](https://github.com/NVIDIA/NeMo/blob/29c230b8a3352bef2128ba2d226a327d52d05be3/nemo/lightning/pytorch/strategies/megatron_strategy.py#L945-L1014) · [Pinned NeMo model-state application](https://github.com/NVIDIA/NeMo/blob/29c230b8a3352bef2128ba2d226a327d52d05be3/nemo/lightning/pytorch/strategies/_strategy_lib.py#L534-L609)

Before the standalone run, the installed BioNeMo and NeMo restore paths were
compared with the pinned source. The probe receipt covers restoration from the
trained archive in the probe. The corrected workflow run recorded the initial
training job's restore separately through NeMo load and completion messages.
[Runtime evidence](https://github.com/jmchilton/galaxy-field-guides/blob/main/planning/model-tuning/evo2-gpu-evidence.md)

## Test status

- From this directory, `python -m unittest discover -s . -p 'test_*.py' -v`
  exercises staging and the corrected restore gate with CPU fixtures.
- The corrected probe passed one standalone step with mock inputs in the
  digest-pinned image. On private Galaxy 26.2.rc1, a four-job workflow on
  S288C passed and the probe's trained-archive SHA-256 matched an independent
  server-side hash. The separate synthetic workflow fixture passed 1/1 in
  Planemo 0.75.48. [Workflow test](https://github.com/jmchilton/galaxy-field-guides/blob/main/planning/model-tuning/evo2-workflow-test.md)
- `preprocess_evo2` in the pinned GPU container passed with six tiny synthetic
  FASTA records; all six train/val/test `.bin` and `.idx` files were present
  in the archive.
- The local `evo2_prepare` Planemo test passed on a disposable Galaxy 26.1
  with GPU Docker and both Galaxy outputs checked.
- Direct conversion of the pinned source produced a 2.1 GB NeMo2 archive.
  The local `evo2_convert` Planemo test also passed on Galaxy 26.1, including
  its source-manifest and checkpoint-archive assertions.
- The companion four-step Format 2 workflow passed its Galaxy 26.1 Planemo
  smoke test with two training steps and one archive staging probe step on an
  L40S: one success, zero failures, errors, or skips. Galaxy reported four
  green jobs; assertions covered both checkpoint archives, manifests,
  indexed data, training and probe metrics, and resolved commands. The
  trained checkpoint archive was about 15.5 GB with optimizer state.

The standard GitHub Actions runner cannot run this repository's Planemo tests:
BioNeMo imports GPU-only Triton code even during preprocessing. `.tt_skip`
records this reason. Run the XML test with Planemo on a GPU-backed Galaxy and
record its test report in the PR. Conversion and training are much larger
GPU tests; `.lint_skip` documents the missing standalone training CI case.
