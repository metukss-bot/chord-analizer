"""Export the BTC checkpoints to ONNX for the Android app (android/app/src/main/assets).

usage: cd engine && python -m tools.export_onnx ../android/app/src/main/assets
Needs torch + onnx. The input is one 10 s chunk: (batch, 108 frames, 144 CQT bins), already
normalised with the checkpoint mean/std (printed here; copied into ChordEngine.kt).
"""
import sys

import torch

from chordengine import btc


def main(out_dir: str) -> None:
    for kind in ("large", "majmin"):
        model, mean, std = btc.load_model(kind)
        x = torch.zeros(1, btc.TIMESTEP, btc.N_BINS)
        torch.onnx.export(model, x, f"{out_dir}/btc_{kind}.onnx", input_names=["x"], output_names=["logits"],
                          dynamic_axes={"x": {0: "b"}, "logits": {0: "b"}}, opset_version=17, dynamo=False)
        print(kind, "mean", mean, "std", std)


if __name__ == "__main__":
    main(sys.argv[1])
