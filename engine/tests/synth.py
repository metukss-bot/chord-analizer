"""Make synthetic band-like test songs with a known chord track."""

from __future__ import annotations

import numpy as np

from chordengine.analyze import NOTE_NAMES, QUALITIES

SR = 22050


def _note(freq: float, dur: float, rng: np.random.Generator, bright: float = 1.0) -> np.ndarray:
    t = np.arange(int(dur * SR)) / SR
    detune = 1 + rng.normal(0, 0.002)
    out = np.zeros_like(t)
    for h in range(1, 7):
        out += (bright ** (h - 1)) / h * np.sin(2 * np.pi * freq * detune * h * t)
    env = np.exp(-t * 1.8) * np.minimum(1, t / 0.01)
    return out * env


def _drum(kind: str, rng: np.random.Generator) -> np.ndarray:
    t = np.arange(int(0.2 * SR)) / SR
    if kind == "kick":
        return np.sin(2 * np.pi * (60 + 80 * np.exp(-t * 30)) * t) * np.exp(-t * 15)
    noise = rng.normal(0, 1, len(t))
    return noise * np.exp(-t * (25 if kind == "snare" else 60)) * (0.6 if kind == "snare" else 0.25)


def chord_notes(label: str) -> tuple[int, list[int]]:
    for q in sorted(QUALITIES, key=len, reverse=True):
        root_name = label[: len(label) - len(q)] if q else label
        if label.endswith(q) and root_name in NOTE_NAMES:
            root = NOTE_NAMES.index(root_name)
            return root, [root + i for i, _ in QUALITIES[q]]
    raise ValueError(label)


def make_song(progression: list[str], bpm: float, beats_per_chord: int = 4,
              repeats: int = 4, seed: int = 0, noise: float = 0.02):
    rng = np.random.default_rng(seed)
    beat = 60.0 / bpm
    seq = progression * repeats
    total = len(seq) * beats_per_chord * beat + 1.0
    y = np.zeros(int(total * SR))
    truth = []

    def add(sig, at):
        i = int(at * SR)
        j = min(len(y), i + len(sig))
        y[i:j] += sig[: j - i]

    for ci, label in enumerate(seq):
        start = ci * beats_per_chord * beat
        truth.append((start, start + beats_per_chord * beat, label))
        root, notes = chord_notes(label)
        for b in range(beats_per_chord):
            at = start + b * beat
            # "Piano/guitar" comping on each beat, voiced around C4.
            for n in notes:
                midi = 60 + (n % 12)
                if midi > 67:
                    midi -= 12
                add(0.18 * _note(440 * 2 ** ((midi - 69) / 12), beat * 0.95, rng, 0.6), at)
            # Bass plays the root on beats 1 and 3.
            if b % 2 == 0:
                bass_midi = 36 + root
                add(0.35 * _note(440 * 2 ** ((bass_midi - 69) / 12), beat * 1.9, rng, 0.4), at)
            add(_drum("kick" if b % 2 == 0 else "snare", rng), at)
            add(_drum("hat", rng), at + beat / 2)
    y += rng.normal(0, noise, len(y))
    y /= np.max(np.abs(y)) + 1e-9
    return y.astype(np.float32), truth
