"""Score the engine on a real recording against a bar-by-bar chord chart.

usage: python -m tests.real_song <audio file> tests/data/<song>.json

The chart JSON lists one entry per bar; "G F" splits a bar evenly.
Audio is not stored in the repo (copyright), only the chart.
"""

from __future__ import annotations

import json
import sys

import numpy as np

from chordengine.analyze import NOTE_NAMES, analyze_file

_ENHARMONIC = {"Db": "C#", "D#": "Eb", "Gb": "F#", "G#": "Ab", "A#": "Bb"}


def load_truth(path: str):
    spec = json.load(open(path, encoding="utf-8"))
    bar = 60.0 / spec["bpm"] * spec["beats_per_bar"]
    t = spec["first_bar_time"]
    segs = []
    for cell in spec["bars"]:
        parts = cell.split()
        step = bar / len(parts)
        for p in parts:
            segs.append((t, t + step, p))
            t += step
    return spec, segs


def parse(label: str):
    """-> (root pc, quality, bass pc) ; None for N."""
    if label in ("N", "N.C."):
        return None
    main, _, bass = label.partition("/")
    name = main[:2] if len(main) > 1 and main[1] in "#b" else main[:1]
    q = main[len(name):]
    root = NOTE_NAMES.index(_ENHARMONIC.get(name, name))
    b = NOTE_NAMES.index(_ENHARMONIC.get(bass, bass)) if bass else root
    return root, q, b


def triad(q: str) -> str:
    if q.startswith("m") and not q.startswith("maj"):
        return "min"
    if q.startswith("sus"):
        return q
    return "maj"


def label_at(segs, t):
    for s, e, l in segs:
        if s <= t < e:
            return l
    return "N"


def evaluate(truth, pred, step=0.05):
    keys = ("root", "triad", "bass", "exact")
    hits = dict.fromkeys(keys, 0)
    n = 0
    for t in np.arange(truth[0][0], truth[-1][1], step):
        a, b = parse(label_at(truth, t)), parse(label_at(pred, t))
        n += 1
        if a is None or b is None:
            same = a is None and b is None
            for k in keys:
                hits[k] += same
            continue
        hits["root"] += a[0] == b[0]
        hits["triad"] += a[0] == b[0] and triad(a[1]) == triad(b[1])
        hits["bass"] += a[2] == b[2]
        hits["exact"] += a == b
    return {k: v / n for k, v in hits.items()}


def main():
    audio, chart = sys.argv[1], sys.argv[2]
    spec, truth = load_truth(chart)
    res = analyze_file(audio)
    pred = [(c.start, c.end, c.chord) for c in res.chords]
    scores = evaluate(truth, pred)
    print(spec["title"], " ".join(f"{k}={v:.1%}" for k, v in scores.items()))
    if "-v" in sys.argv:
        bar = 60.0 / spec["bpm"] * spec["beats_per_bar"]
        for i, cell in enumerate(spec["bars"]):
            s = spec["first_bar_time"] + i * bar
            got = [c for st, en, c in pred if en > s + 0.1 and st < s + bar - 0.1]
            print(f"m{spec['first_bar'] + i:<3d} {cell:10s} | {' '.join(got)}")


if __name__ == "__main__":
    main()
