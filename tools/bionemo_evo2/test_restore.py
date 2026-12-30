"""CPU-only tests for archive staging and the NeMo restore observation."""

import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import evo2_restore as restore
import evo2_stage as stage


class FakeStrategy:
    ckpt_load_strictness = "log_all"

    def __init__(self):
        self.restore_config = SimpleNamespace(load_model_state=True, load_optim_state=False)
        self.state = {"state_dict": {"weight": [1, 2]}}
        self.applied = None

    def load_checkpoint(self, checkpoint_path, selective_restore=False):
        assert self.ckpt_load_strictness == "log_all"
        return self.state

    def load_model_state_dict(self, checkpoint, strict=True):
        assert self.ckpt_load_strictness is True and strict is True
        self.applied = checkpoint

    def save_checkpoint(self, *args, **kwargs):
        raise AssertionError("The probe must intercept saves before they reach the backend")


class RestoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.checkpoint = Path(directory.name) / "checkpoint"
        self.checkpoint.mkdir()
        self.args = SimpleNamespace(
            ckpt_dir=self.checkpoint, create_checkpoint_callback=True,
            save_top_k=0, save_last_checkpoint=False,
        )
        self.strategy = FakeStrategy()
        self.training = SimpleNamespace(nl=SimpleNamespace(MegatronStrategy=FakeStrategy), train=Mock())

    def apply_checkpoint(self, args):
        read = self.strategy.load_checkpoint(args.ckpt_dir, selective_restore=True)
        self.strategy.load_model_state_dict(read, strict="log_all")
        return SimpleNamespace(global_step=1)

    def test_passes_after_exact_checkpoint_state_is_applied(self):
        self.training.train.side_effect = self.apply_checkpoint
        result = restore.probe(self.training, self.args)
        self.assertIs(self.strategy.applied, self.strategy.state)
        self.assertEqual(self.strategy.ckpt_load_strictness, "log_all")
        self.assertEqual(result, {
            "checkpoint_directory": str(self.checkpoint), "model_state_restored": True,
            "optimizer_state_restored": False, "training_steps": 1,
        })

    def test_one_step_without_model_restore_is_rejected(self):
        self.training.train.return_value = SimpleNamespace(global_step=1)
        with self.assertRaisesRegex(ValueError, "requires a completed model-state restore"):
            restore.probe(self.training, self.args)

    def test_wrong_path_nonselective_or_empty_reads_are_rejected(self):
        for path, selective in ((self.checkpoint / "other", True), (self.checkpoint, False)):
            with self.subTest(path=path, selective=selective):
                self.training.train.side_effect = lambda _, path=path, selective=selective: self.strategy.load_checkpoint(path, selective)
                with self.assertRaisesRegex(ValueError, "from the staged checkpoint"):
                    restore.probe(self.training, self.args)
        self.strategy.state = {"state_dict": {}}
        self.training.train.side_effect = self.apply_checkpoint
        with self.assertRaisesRegex(ValueError, "no model state"):
            restore.probe(self.training, self.args)

    def test_loading_a_different_state_is_rejected(self):
        def train(args):
            read = self.strategy.load_checkpoint(args.ckpt_dir, selective_restore=True)
            self.strategy.load_model_state_dict(dict(read))

        self.training.train.side_effect = train
        with self.assertRaisesRegex(ValueError, "did not use the staged checkpoint state"):
            restore.probe(self.training, self.args)

    def test_failed_model_application_does_not_write_evidence(self):
        output = self.checkpoint.parent / "evidence.json"
        self.training.train.side_effect = self.apply_checkpoint
        self.training.parse_args = Mock(return_value=self.args)
        modules = {"bionemo.evo2.run": SimpleNamespace(train=self.training)}
        with (
            patch.object(FakeStrategy, "load_model_state_dict", side_effect=RuntimeError("bad weights")),
            patch.dict(sys.modules, modules),
            patch.object(sys, "argv", ["evo2_restore.py", str(output), "fixture-sha256"]),
        ):
            with self.assertRaisesRegex(RuntimeError, "bad weights"):
                restore.main()
        self.assertFalse(output.exists())

    def test_checkpoint_saving_is_intercepted(self):
        self.training.train.side_effect = lambda _: self.strategy.save_checkpoint("unwanted")
        with self.assertRaisesRegex(ValueError, "must not save a checkpoint"):
            restore.probe(self.training, self.args)

    def test_standalone_probe_stages_and_passes_the_same_archive_digest(self):
        archive_path = self.checkpoint.parent / "fixture.tar"
        payload = b"fabricated checkpoint"
        with tarfile.open(archive_path, "w") as archive:
            member = tarfile.TarInfo("checkpoint/weights")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
        digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
        work = self.checkpoint.parent / "work"
        work.mkdir()
        self.training.parse_args = Mock(return_value=self.args)
        self.training.train.side_effect = self.apply_checkpoint
        metrics = Mock()
        metrics.Reload.return_value.Tags.return_value = {"scalars": []}

        def run(*command):
            self.assertEqual(Path(command[1]).name, "evo2_restore.py")
            self.assertEqual(command[2:4], ("evidence.json", digest))
            self.assertEqual(command[4], "--mock-data")
            self.assertEqual(command[-5:], ("--save-top-k", "0", "--no-save-last-checkpoint", "--limit-val-batches", "1"))
            self.assertEqual(Path("checkpoint/weights").read_bytes(), payload)
            self.args.ckpt_dir = "checkpoint"
            with patch.object(sys, "argv", list(command[1:])):
                restore.main()
            results = Path("training_results")
            results.mkdir()
            (results / "events.out.tfevents.mock").touch()

        modules = {
            "bionemo.evo2.run": SimpleNamespace(train=self.training),
            "tensorboard.backend.event_processing.event_accumulator": SimpleNamespace(EventAccumulator=lambda _: metrics),
        }
        previous = Path.cwd()
        os.chdir(work)
        self.addCleanup(os.chdir, previous)
        with (
            patch.object(stage, "run", side_effect=run),
            patch.dict(sys.modules, modules),
            patch.object(sys, "argv", [
                "evo2_stage.py", "train", "--probe-only", "--mock-data", "--checkpoint", str(archive_path),
                "--max-steps", "1", "--metrics", "metrics.tsv", "--command", "command.txt",
                "--restore-evidence", "evidence.json",
            ]),
        ):
            stage.main()
        evidence = json.loads(Path("evidence.json").read_text())
        self.assertEqual(evidence["checkpoint_sha256"], digest)
        self.assertTrue(evidence["model_state_restored"])
        self.assertEqual(evidence["checkpoint_directory"], "checkpoint")


if __name__ == "__main__":
    unittest.main()
