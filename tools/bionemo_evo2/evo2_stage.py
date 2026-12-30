#!/usr/bin/env python3
"""Stage Evo2 datasets and checkpoints as portable Galaxy tar datasets."""

import argparse
import csv
import hashlib
import json
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

import yaml


MODEL = "hf://arcinstitute/savanna_evo2_1b_base"
MODEL_REVISION = "7217626d9f843e1830a5de1f5209c046570b6856"
MODEL_FILENAME = "savanna_evo2_1b_base.pt"
MODEL_SHA256 = "7bb731473c99db72aba34e7b0df443f2f422e12b0669bea6d78415dc87057a08"
OUTPUT_PREFIX = "evo2"
DATA_PREFIX = "evo2_byte-level"


def run(*args):
    subprocess.run(args, check=True)


def require_fasta(path):
    records = 0
    bases = 0
    with path.open() as handle:
        for line in handle:
            if line.startswith(">"):
                records += 1
            elif line.strip():
                if records == 0:
                    raise ValueError("FASTA sequence appears before the first header")
                bases += len(line.strip())
    if records < 3 or bases == 0:
        raise ValueError("Evo2 preprocessing needs at least three nonempty FASTA records")


def pack_directory(source, destination, arcname=None):
    with tarfile.open(destination, "w", dereference=True) as archive:
        archive.add(source, arcname=arcname or source.name)


def unpack_directory(source, expected, *, fileobj=None):
    with tarfile.open(source, "r", fileobj=fileobj) as archive:
        members = archive.getmembers()
        if not members:
            raise ValueError("Empty archive")
        for member in members:
            path = Path(member.name)
            if path.is_absolute() or ".." in path.parts or path.parts[0] != expected:
                raise ValueError("Archive contains a path outside " + expected)
            if not (member.isfile() or member.isdir()):
                raise ValueError("Archive contains a link or special file")
        archive.extractall(".", members=members)
    return Path(expected)


def prepare(args):
    fasta = Path(args.fasta).resolve()
    require_fasta(fasta)
    if not (0 < args.valid_split < 1 and 0 < args.test_split < 1):
        raise ValueError("Validation and test fractions must be between zero and one")
    train_split = 1 - args.valid_split - args.test_split
    if train_split <= 0:
        raise ValueError("Validation and test fractions leave no training data")
    data_dir = Path("processed")
    config = [{
        "datapaths": [str(fasta)], "output_dir": str(data_dir.resolve()),
        "output_prefix": OUTPUT_PREFIX, "train_split": train_split,
        "valid_split": args.valid_split, "test_split": args.test_split,
        "overwrite": True, "embed_reverse_complement": True,
        "random_reverse_complement": 0.0, "random_lineage_dropout": 0.0,
        "include_sequence_id": False, "transcribe": "back_transcribe",
        "force_uppercase": False, "indexed_dataset_dtype": "uint8",
        "tokenizer_type": "Byte-Level", "vocab_file": None, "vocab_size": None,
        "merges_file": None, "pretrained_tokenizer_model": None,
        "special_tokens": None, "fast_hf_tokenizer": True, "append_eod": True,
        "enforce_sample_length": None, "ftfy": False,
        "workers": args.workers, "preproc_concurrency": 100000,
        "chunksize": 25, "drop_empty_sequences": True,
        "nnn_filter": args.nnn_filter, "seed": args.seed,
    }]
    Path("preprocess.yml").write_text(yaml.safe_dump(config, sort_keys=False))
    run("preprocess_evo2", "--config", "preprocess.yml")
    for split in ("train", "val", "test"):
        for suffix in ("bin", "idx"):
            if not (data_dir / f"{DATA_PREFIX}_{split}.{suffix}").is_file():
                raise ValueError(f"Missing {split}.{suffix} output from preprocess_evo2")
    pack_directory(data_dir, args.output)
    with fasta.open() as handle:
        record_count = sum(1 for line in handle if line.startswith(">"))
    Path(args.manifest).write_text(json.dumps({
        "source_fasta_records": record_count,
        "train_split": train_split, "valid_split": args.valid_split,
        "test_split": args.test_split, "seed": args.seed,
        "dataset_prefix": DATA_PREFIX, "software": "BioNeMo Framework 2.7.1",
    }, indent=2) + "\n")


def convert(args):
    url = ("https://huggingface.co/arcinstitute/savanna_evo2_1b_base/resolve/"
           + MODEL_REVISION + "/" + MODEL_FILENAME)
    model_file = Path(MODEL_FILENAME)
    if not model_file.is_file():
        with urllib.request.urlopen(url, timeout=120) as response, model_file.open("wb") as output:
            while chunk := response.read(8 * 1024 * 1024):
                output.write(chunk)
    digest = hashlib.sha256()
    with model_file.open("rb") as source:
        while chunk := source.read(8 * 1024 * 1024):
            digest.update(chunk)
    if digest.hexdigest() != MODEL_SHA256:
        model_file.unlink()
        raise ValueError("Downloaded model checksum differs from pinned source")
    run(sys.executable, str(Path(__file__).with_name("evo2_convert_safe.py")),
        "--model-path", MODEL_FILENAME,
        "--model-size", "1b", "--output-dir", "checkpoint")
    if not Path("checkpoint").is_dir() or not any(Path("checkpoint").rglob("*")):
        raise ValueError("Conversion produced no checkpoint files")
    pack_directory(Path("checkpoint"), args.output)
    Path(args.manifest).write_text(json.dumps({
        "source": MODEL, "revision": MODEL_REVISION,
        "file_sha256": MODEL_SHA256, "model_size": "1b",
        "software": "BioNeMo Framework 2.7.1",
    }, indent=2) + "\n")


def indexed_training_args(source):
    data_dir = unpack_directory(source, "processed")
    config = [
        {"dataset_prefix": str((data_dir / f"{DATA_PREFIX}_train").resolve()),
         "dataset_split": "train", "dataset_weight": 1.0},
        {"dataset_prefix": str((data_dir / f"{DATA_PREFIX}_val").resolve()),
         "dataset_split": "validation", "dataset_weight": 1.0},
        {"dataset_prefix": str((data_dir / f"{DATA_PREFIX}_test").resolve()),
         "dataset_split": "test", "dataset_weight": 1.0},
    ]
    for row in config:
        for suffix in ("bin", "idx"):
            if not Path(row["dataset_prefix"] + "." + suffix).is_file():
                raise ValueError("Missing indexed dataset: " + row["dataset_prefix"] + "." + suffix)
    Path("training_data.yml").write_text(yaml.safe_dump(config, sort_keys=False))
    return ["-d", "training_data.yml", "--dataset-dir", str(data_dir)]


def train(args):
    if args.probe_only and (Path("checkpoint").exists() or Path("training_results").exists()):
        raise ValueError("Restore probe requires fresh checkpoint and result directories")
    data_args = ["--mock-data"] if args.mock_data else indexed_training_args(args.data)
    if args.probe_only:
        with Path(args.checkpoint).open("rb") as archive:
            checkpoint_sha256 = hashlib.file_digest(archive, "sha256").hexdigest()
            archive.seek(0)
            checkpoint_dir = unpack_directory(args.checkpoint, "checkpoint", fileobj=archive)
    else:
        checkpoint_dir = unpack_directory(args.checkpoint, "checkpoint")
    command = [
        "train_evo2", *data_args,
        "--result-dir", "training_results", "--experiment-name", "evo2",
        "--model-size", "1b", "--devices", "1", "--num-nodes", "1",
        "--seq-length", str(args.seq_length),
        "--micro-batch-size", str(args.micro_batch_size),
        "--lr", str(args.learning_rate), "--min-lr", str(args.learning_rate * 0.99),
        "--warmup-steps", str(min(args.max_steps, 100)),
        "--grad-acc-batches", str(args.grad_acc_batches),
        "--max-steps", str(args.max_steps), "--ckpt-dir", str(checkpoint_dir),
        "--clip-grad", "250", "--wd", "0.001", "--attention-dropout", "0.01",
        "--hidden-dropout", "0.01", "--val-check-interval", str(max(1, min(args.max_steps, 50))),
        "--activation-checkpoint-recompute-num-layers", "5",
        "--create-tensorboard-logger",
        "--seed", str(args.seed),
    ]
    if args.probe_only:
        command = [
            sys.executable, str(Path(__file__).with_name("evo2_restore.py").resolve()),
            args.restore_evidence, checkpoint_sha256, *command[1:],
            "--save-top-k", "0", "--no-save-last-checkpoint", "--limit-val-batches", "1",
        ]
    else:
        command.extend(("--save-top-k", "0"))
    Path(args.command).write_text(" ".join(command) + "\n")
    run(*command)
    if not args.probe_only:
        checkpoints = sorted(Path("training_results").rglob("*-last"))
        checkpoints = [path for path in checkpoints if path.is_dir()]
        if not checkpoints:
            raise ValueError("Training produced no final checkpoint")
        pack_directory(checkpoints[-1], args.output, arcname="checkpoint")
    from tensorboard.backend.event_processing.event_accumulator import EventAccumulator
    events = list(Path("training_results").rglob("events.out.tfevents*"))
    if not events:
        raise ValueError("Training produced no TensorBoard event file")
    accumulator = EventAccumulator(str(events[-1])).Reload()
    with Path(args.metrics).open("w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t")
        writer.writerow(["metric", "step", "value"])
        for tag in accumulator.Tags()["scalars"]:
            for event in accumulator.Scalars(tag):
                writer.writerow([tag, event.step, event.value])


def main():
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="action", required=True)
    prep = subparsers.add_parser("prepare")
    prep.add_argument("--fasta", required=True)
    prep.add_argument("--valid-split", type=float, default=0.05)
    prep.add_argument("--test-split", type=float, default=0.05)
    prep.add_argument("--seed", type=int, default=12342)
    prep.add_argument("--workers", type=int, default=1)
    prep.add_argument("--nnn-filter", action="store_true")
    prep.add_argument("--output", required=True)
    prep.add_argument("--manifest", required=True)
    conversion = subparsers.add_parser("convert")
    conversion.add_argument("--output", required=True)
    conversion.add_argument("--manifest", required=True)
    training = subparsers.add_parser("train")
    data = training.add_mutually_exclusive_group(required=True)
    data.add_argument("--data")
    data.add_argument("--mock-data", action="store_true")
    training.add_argument("--checkpoint", required=True)
    training.add_argument("--seq-length", type=int, default=8192)
    training.add_argument("--micro-batch-size", type=int, default=2)
    training.add_argument("--learning-rate", type=float, default=0.000015)
    training.add_argument("--grad-acc-batches", type=int, default=4)
    training.add_argument("--max-steps", type=int, default=100)
    training.add_argument("--seed", type=int, default=1234)
    training.add_argument("--probe-only", action="store_true")
    training.add_argument("--restore-evidence")
    training.add_argument("--output")
    training.add_argument("--metrics", required=True)
    training.add_argument("--command", required=True)
    args = parser.parse_args()
    if args.action == "train" and args.mock_data and not args.probe_only:
        parser.error("--mock-data is only supported by the restore probe")
    if args.action == "train" and args.probe_only and (not args.restore_evidence or args.max_steps != 1):
        parser.error("the restore probe requires --restore-evidence and --max-steps 1")
    if args.action == "train" and not args.probe_only and not args.output:
        parser.error("train requires --output unless --probe-only is used")
    {"prepare": prepare, "convert": convert, "train": train}[args.action](args)


if __name__ == "__main__":
    main()
