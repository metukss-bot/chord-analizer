"""Score the engine on every charted real song.

usage: python -m tests.real_songs <audio dir> [--backend btc|classic] [--set key=value ...] [-v]

For each tests/data/<name>.json the recording <audio dir>/<name>.mp3 is analysed
(audio is not in the repo). Features are cached in <audio dir>/.features so that
decoder settings (--set) can be compared quickly.
"""

from __future__ import annotations

import glob
import os
import pickle
import sys

import librosa
import numpy as np

from chordengine import analyze as A
from tests.real_song import KEYS, bar_table, evaluate, load_truth

DATA = os.path.join(os.path.dirname(__file__), "data")


def features(audio_dir: str, name: str, backend: str):
    cache_dir = os.path.join(audio_dir, ".features")
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"{name}.{backend}.pkl")
    if os.path.exists(path):
        return pickle.load(open(path, "rb"))
    y, sr = librosa.load(os.path.join(audio_dir, name + ".mp3"), sr=A.SR, mono=True)
    feats = A.extract_features(y, sr, backend)
    pickle.dump(feats, open(path, "wb"))
    return feats


def run(audio_dir: str, backend: str, verbose: bool = False, only=None):
    rows = {}
    for chart in sorted(glob.glob(os.path.join(DATA, "*.json"))):
        name = os.path.splitext(os.path.basename(chart))[0]
        if only and name not in only:
            continue
        if not os.path.exists(os.path.join(audio_dir, name + ".mp3")):
            continue
        spec, truth = load_truth(chart)
        res = A.decode(features(audio_dir, name, backend))
        pred = [(c.start, c.end, c.chord) for c in res.chords]
        rows[name] = evaluate(truth, pred)
        if verbose:
            print(f"--- {spec['title']}")
            for m, cell, got in bar_table(spec, pred):
                print(f"m{m:<3d} {cell:28s} | {got}")
    return rows


def _parse_value(v: str):
    for cast in (int, float):
        try:
            return cast(v)
        except ValueError:
            pass
    return {"True": True, "False": False}.get(v, v)


def main():
    audio_dir = sys.argv[1]
    backend = "btc"
    args = sys.argv[2:]
    if "--backend" in args:
        backend = args[args.index("--backend") + 1]
    for i, a in enumerate(args):
        if a == "--set":
            k, v = args[i + 1].split("=")
            A.PARAMS[k] = _parse_value(v)
    rows = run(audio_dir, backend, "-v" in args)
    for name, s in rows.items():
        print(f"{name:14s}", " ".join(f"{k}={s[k]:6.1%}" for k in KEYS))
    mean = {k: np.mean([s[k] for s in rows.values()]) for k in KEYS}
    print(f"{'AVERAGE':14s}", " ".join(f"{k}={mean[k]:6.1%}" for k in KEYS))


if __name__ == "__main__":
    main()
