"""Score the engine on a real recording against a bar-by-bar chord chart.

usage: python -m tests.real_song <audio file> tests/data/<song>.json [-v]

Chart JSON (one entry per bar):
  "bars": ["G", "G/F", "Eb Dsus4", ...]   "G F" splits a bar evenly,
                                          "Gsus4@2" is a bar of 2 beats.
  Timing, either
    "bpm" + "first_bar_time"              constant tempo, or
    "beat_times"                          one time per chart beat (+ the end),
                                          for recordings whose tempo drifts.
  "transpose": n                          the chart is written n semitones below
                                          the recording (capo / detuned guitar).
Audio is not stored in the repo (copyright), only the chart.
"""

from __future__ import annotations

import json
import sys

import numpy as np

NOTE_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
_PC = {n: i for i, n in enumerate(NOTE_NAMES)}
_PC.update({"Db": 1, "D#": 3, "Gb": 6, "G#": 8, "A#": 10, "Cb": 11, "B#": 0, "E#": 5, "Fb": 4})

# Pitch classes of the chart qualities (used for alignment).
_INTERVALS = {
    "": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10), "maj7": (0, 4, 7, 11),
    "m7": (0, 3, 7, 10), "sus4": (0, 5, 7), "sus2": (0, 2, 7), "7sus4": (0, 5, 7, 10),
    "dim": (0, 3, 6), "dim7": (0, 3, 6, 9), "m7b5": (0, 3, 6, 10), "aug": (0, 4, 8),
    "6": (0, 4, 7, 9), "m6": (0, 3, 7, 9), "add2": (0, 2, 4, 7), "add9": (0, 2, 4, 7),
    "9": (0, 4, 7, 10, 2), "maj9": (0, 4, 7, 11, 2), "m9": (0, 3, 7, 10, 2),
    "9sus4": (0, 5, 7, 10, 2), "13": (0, 4, 7, 10, 9), "7b9": (0, 4, 7, 10, 1),
    "7#11": (0, 4, 7, 10, 6), "mmaj7": (0, 3, 7, 11),
}


def _split_root(s: str):
    name = s[:2] if len(s) > 1 and s[1] in "#b" else s[:1]
    return name, s[len(name):]


def parse_chart_label(label: str, transpose: int = 0):
    """'Ab7/C' -> (root pc, quality, bass pc); None for no chord."""
    if label in ("N", "N.C.", "X"):
        return None
    main, _, bass = label.partition("/")
    name, q = _split_root(main)
    q = q.replace("(", "").replace(")", "").replace("-5", "b5").replace("M7", "maj7")
    root = (_PC[name] + transpose) % 12
    b = (_PC[bass] + transpose) % 12 if bass else root
    return root, q, b


parse = parse_chart_label


def triad(q: str) -> str:
    if q.startswith(("dim", "m7b5")):
        return "min"
    if q.startswith("m") and not q.startswith("maj"):
        return "min"
    if q.startswith(("sus", "7sus", "9sus")):
        return "sus"
    return "maj"


def chord_pcs(p) -> set[int]:
    root, q, bass = p
    iv = _INTERVALS.get(q)
    if iv is None:  # unknown extension: fall back to its triad
        iv = _INTERVALS[{"min": "m", "sus": "sus4", "maj": ""}[triad(q)]]
    return {(root + i) % 12 for i in iv} | {bass}


def load_truth(path: str):
    spec = json.load(open(path, encoding="utf-8"))
    tr = spec.get("transpose", 0)
    cells = []  # (start beat, n beats, label)
    pos = 0.0
    bar_beats = []
    for cell in spec["bars"]:
        nb = spec["beats_per_bar"]
        if "@" in cell:
            cell, nb = cell.split("@")
            nb = float(nb)
        bar_beats.append(pos)
        parts = cell.split()
        for p in parts:
            cells.append((pos, nb / len(parts), p))
            pos += nb / len(parts)
    bar_beats.append(pos)
    if "beat_times" in spec:
        bt = np.asarray(spec["beat_times"], dtype=float)
        to_time = lambda b: float(np.interp(b, np.arange(len(bt)), bt))
    else:
        spb = 60.0 / spec["bpm"]
        to_time = lambda b: spec["first_bar_time"] + b * spb
    segs = []
    for s, n, lab in cells:
        p = parse_chart_label(lab, tr)
        name = "N" if p is None else NOTE_NAMES[p[0]] + p[1] + ("" if p[2] == p[0] else "/" + NOTE_NAMES[p[2]])
        segs.append((to_time(s), to_time(s + n), name))
    spec["_bar_starts"] = [to_time(b) for b in bar_beats]
    return spec, segs


def label_at(segs, t):
    for s, e, l in segs:
        if s <= t < e:
            return l
    return "N"


KEYS = ("root", "triad", "bass", "exact")


def evaluate(truth, pred, step=0.05):
    """Time-weighted agreement.
    root  - same root note
    triad - same root and major/minor/sus family
    bass  - same lowest note (slash chords)
    exact - same root, quality and bass as written in the chart
    """
    hits = dict.fromkeys(KEYS, 0)
    n = 0
    for t in np.arange(truth[0][0], truth[-1][1], step):
        a, b = parse(label_at(truth, t)), parse(label_at(pred, t))
        n += 1
        if a is None or b is None:
            same = a is None and b is None
            for k in KEYS:
                hits[k] += same
            continue
        hits["root"] += a[0] == b[0]
        hits["triad"] += a[0] == b[0] and triad(a[1]) == triad(b[1])
        hits["bass"] += a[2] == b[2]
        hits["exact"] += a == b
    return {k: v / n for k, v in hits.items()}


def bar_table(spec, pred):
    rows = []
    starts = spec["_bar_starts"]
    for i, cell in enumerate(spec["bars"]):
        s, e = starts[i], starts[i + 1]
        got = [c for st, en, c in pred if en > s + 0.1 and st < e - 0.1]
        rows.append((spec.get("first_bar", 1) + i, cell, " ".join(got)))
    return rows


def main():
    from chordengine.analyze import analyze_file

    audio, chart = sys.argv[1], sys.argv[2]
    spec, truth = load_truth(chart)
    res = analyze_file(audio)
    pred = [(c.start, c.end, c.chord) for c in res.chords]
    scores = evaluate(truth, pred)
    print(spec["title"], " ".join(f"{k}={v:.1%}" for k, v in scores.items()))
    if "-v" in sys.argv:
        for m, cell, got in bar_table(spec, pred):
            print(f"m{m:<3d} {cell:24s} | {got}")


if __name__ == "__main__":
    main()
