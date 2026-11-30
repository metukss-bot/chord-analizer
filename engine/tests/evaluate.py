"""Score the engine on synthetic songs with known chords.

Metrics (time-weighted, like MIREX):
  root   : chord root correct
  majmin : root and major/minor correct (7ths folded into maj/min)
  exact  : full label correct
"""

from __future__ import annotations

import sys

import numpy as np

from chordengine.analyze import analyze_signal
from tests.synth import SR, make_song

CASES = [
    ("pop I-V-vi-IV in C", ["C", "G", "Am", "F"], 100),
    ("ballad in D", ["D", "A", "Bm", "G"], 72),
    ("rock in E", ["E", "B", "C#m", "A"], 130),
    ("minor in Am", ["Am", "F", "C", "G"], 110),
    ("jazz ii-V-I in Bb", ["Cm7", "F7", "Bbmaj7", "Bbmaj7"], 120),
    ("blues in A", ["A7", "D7", "A7", "E7"], 95),
    ("flat keys", ["Eb", "Ab", "Fm", "Bb"], 88),
    ("fast changes (2 beats)", ["C", "Am", "F", "G"], 90),
]


def _fold(label: str) -> str:
    if label == "N":
        return "N"
    if label.endswith("m7"):
        return label[:-2] + "m"
    if label.endswith("maj7"):
        return label[:-4]
    if label.endswith("7"):
        return label[:-1]
    return label


def _root(label: str) -> str:
    f = _fold(label)
    return f[:-1] if f.endswith("m") else f


def _label_at(segs, t):
    for s, e, l in segs:
        if s <= t < e:
            return l
    return "N"


def score(truth, pred, duration, step=0.05):
    ts = np.arange(0, truth[-1][1], step)
    r = m = x = 0
    for t in ts:
        a, b = _label_at(truth, t), _label_at(pred, t)
        r += _root(a) == _root(b)
        m += _fold(a) == _fold(b)
        x += a == b
    n = len(ts)
    return r / n, m / n, x / n


def main():
    rows = []
    for i, (name, prog, bpm) in enumerate(CASES):
        bpc = 2 if "2 beats" in name else 4
        y, truth = make_song(prog, bpm, beats_per_chord=bpc, seed=i)
        res = analyze_signal(y, SR, backend="classic" if "--classic" in sys.argv else "auto")
        pred = [(c.start, c.end, c.chord) for c in res.chords]
        r, m, x = score(truth, pred, res.duration)
        rows.append((name, r, m, x, res.key, res.bpm, bpm))
        got = " ".join(c.chord for c in res.chords[:8])
        print(f"{name:26s} root={r:5.1%} majmin={m:5.1%} exact={x:5.1%} "
              f"key={res.key:4s} bpm={res.bpm:5.1f}/{bpm}  | {got}")
    arr = np.array([[r, m, x] for _, r, m, x, *_ in rows])
    print(f"{'AVERAGE':26s} root={arr[:,0].mean():5.1%} majmin={arr[:,1].mean():5.1%} "
          f"exact={arr[:,2].mean():5.1%}")


if __name__ == "__main__":
    main()
