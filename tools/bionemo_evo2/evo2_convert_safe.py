#!/usr/bin/env python3
"""Invoke BioNeMo conversion with the pinned checkpoint's globals allowlisted.

The SHA-256 of the public Arc Institute checkpoint is checked by evo2_stage.py
before this entry point is called. PyTorch 2.6+ otherwise refuses its serialized
BytesIO and NumPy objects when BioNeMo calls torch.load with weights_only=True.
"""

import io

import numpy as np
import torch


def main():
    torch.serialization.add_safe_globals([
        io.BytesIO, np.core.multiarray._reconstruct, np.ndarray, np.dtype,
        np.dtypes.UInt32DType,
    ])
    from bionemo.evo2.utils.checkpoint.convert_to_nemo import main as convert_main
    convert_main()


if __name__ == "__main__":
    main()
