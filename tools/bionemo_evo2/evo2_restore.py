"""Observe the pinned NeMo selective model-state restore during an Evo2 probe."""

import json
import sys
from pathlib import Path
from unittest.mock import patch


def probe(training, args):
    if not args.create_checkpoint_callback or args.save_top_k != 0 or args.save_last_checkpoint:
        raise ValueError("Expected an active checkpoint callback with checkpoint saving disabled")
    expected = Path(args.ckpt_dir).resolve(strict=True)
    strategy_type = training.nl.MegatronStrategy
    read_checkpoint = strategy_type.load_checkpoint
    apply_model_state = strategy_type.load_model_state_dict
    loaded = None
    applied = False

    def load_checkpoint(strategy, checkpoint_path, selective_restore=False):
        nonlocal loaded
        config = strategy.restore_config
        if (
            loaded is not None or not selective_restore or Path(checkpoint_path).resolve() != expected
            or config is None or not config.load_model_state or config.load_optim_state
        ):
            raise ValueError("Expected one selective model restore from the staged checkpoint")
        checkpoint = read_checkpoint(strategy, checkpoint_path, selective_restore=selective_restore)
        if not checkpoint.get("state_dict"):
            raise ValueError("Staged checkpoint returned no model state")
        loaded = checkpoint
        return checkpoint

    def load_model_state_dict(strategy, checkpoint, strict=True):
        nonlocal applied
        if loaded is None or checkpoint is not loaded or applied:
            raise ValueError("Model-state load did not use the staged checkpoint state")
        # Keep the distributed archive reader's settings. Require strict model
        # application separately so missing weights cannot pass under log_all.
        with patch.object(strategy, "ckpt_load_strictness", True):
            apply_model_state(strategy, checkpoint, strict=True)
        applied = True

    def save_checkpoint(strategy, *args, **kwargs):
        raise ValueError("The restore probe must not save a checkpoint")

    with (
        patch.object(strategy_type, "load_checkpoint", load_checkpoint),
        patch.object(strategy_type, "load_model_state_dict", load_model_state_dict),
        patch.object(strategy_type, "save_checkpoint", save_checkpoint),
    ):
        trainer = training.train(args)

    if not applied or trainer.global_step != 1:
        raise ValueError("Probe requires a completed model-state restore and one training step")
    return {
        "checkpoint_directory": str(args.ckpt_dir),
        "model_state_restored": True,
        "optimizer_state_restored": False,
        "training_steps": trainer.global_step,
    }


def main():
    from bionemo.evo2.run import train as training

    output, archive_sha256 = sys.argv[1:3]
    del sys.argv[1:3]
    evidence = probe(training, training.parse_args())
    evidence["checkpoint_sha256"] = archive_sha256
    Path(output).write_text(json.dumps(evidence, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
