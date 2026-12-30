"""Tests for portable Evo2 job inputs and early input failures."""

import hashlib
import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import evo2_stage as stage


class StageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.previous = Path.cwd()
        os.chdir(self.temp.name)

    def tearDown(self):
        os.chdir(self.previous)
        self.temp.cleanup()

    def test_prepare_writes_all_three_indexed_splits_and_manifest(self):
        Path("input.fa").write_text(">a\nACGT\n>b\nTGCA\n>c\nAAAA\n")

        def fake_preprocess(*command):
            self.assertEqual(command, ("preprocess_evo2", "--config", "preprocess.yml"))
            Path("processed").mkdir()
            for split in ("train", "val", "test"):
                for suffix in ("bin", "idx"):
                    (Path("processed") / f"evo2_byte-level_{split}.{suffix}").write_bytes(b"data")

        with patch.object(stage, "run", side_effect=fake_preprocess):
            stage.prepare(SimpleNamespace(fasta="input.fa", valid_split=.05,
                                          test_split=.05, seed=42, workers=1,
                                          nnn_filter=False, output="data.tar",
                                          manifest="manifest.json"))
        with tarfile.open("data.tar") as archive:
            names = archive.getnames()
        self.assertIn("processed/evo2_byte-level_train.bin", names)
        self.assertIn("processed/evo2_byte-level_val.idx", names)
        self.assertIn("processed/evo2_byte-level_test.bin", names)
        self.assertIn('"source_fasta_records": 3', Path("manifest.json").read_text())

    def test_short_fasta_rejected_before_expensive_command(self):
        Path("input.fa").write_text(">a\nACGT\n>b\nTGCA\n")
        with patch.object(stage, "run") as command:
            with self.assertRaisesRegex(ValueError, "at least three"):
                stage.prepare(SimpleNamespace(fasta="input.fa", valid_split=.05,
                                              test_split=.05, seed=42, workers=1,
                                              nnn_filter=False, output="data.tar",
                                              manifest="manifest.json"))
            command.assert_not_called()

    def test_archive_rejects_escape_and_links(self):
        for name, link in (("processed/../../escape", False), ("processed/link", True)):
            with self.subTest(name=name):
                with tarfile.open("input.tar", "w") as archive:
                    member = tarfile.TarInfo(name)
                    if link:
                        member.type = tarfile.SYMTYPE
                        member.linkname = "/etc/passwd"
                    else:
                        member.size = 1
                    archive.addfile(member, None if link else io.BytesIO(b"x"))
                with self.assertRaisesRegex(ValueError, "outside|special"):
                    stage.unpack_directory("input.tar", "processed")
                self.assertFalse(Path("escape").exists())

    def test_convert_pins_source_and_checks_file_digest(self):
        payload = b"pretend model"

        def fake_convert(*command):
            self.assertEqual(command[2:4], ("--model-path", stage.MODEL_FILENAME))
            self.assertTrue(command[1].endswith("evo2_convert_safe.py"))
            Path("checkpoint").mkdir()
            Path("checkpoint/model.ckpt").write_bytes(b"converted")

        with patch.object(stage.urllib.request, "urlopen", return_value=io.BytesIO(payload)), \
             patch.object(stage, "MODEL_SHA256", hashlib.sha256(payload).hexdigest()), \
             patch.object(stage, "run", side_effect=fake_convert):
            stage.convert(SimpleNamespace(output="checkpoint.tar", manifest="source.json"))
        with tarfile.open("checkpoint.tar") as archive:
            self.assertIn("checkpoint/model.ckpt", archive.getnames())
        self.assertIn(stage.MODEL_REVISION, Path("source.json").read_text())

    def test_convert_rejects_wrong_digest_before_conversion(self):
        with patch.object(stage.urllib.request, "urlopen", return_value=io.BytesIO(b"wrong")), \
             patch.object(stage, "run") as command:
            with self.assertRaisesRegex(ValueError, "checksum"):
                stage.convert(SimpleNamespace(output="checkpoint.tar", manifest="source.json"))
            command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
