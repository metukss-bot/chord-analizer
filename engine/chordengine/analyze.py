"""Chord recognition: audio file -> time-stamped chord segments.

Pipeline
  1. Load audio (mono, 22.05 kHz) and split harmonic / percussive parts.
  2. Track beats on the percussive part.
  3. Compute a CQT chroma on the harmonic part and a separate bass chroma.
  4. Average chroma per beat (half-beats, so quick changes are not lost).
  5. Score every beat against chord templates (12 roots x qualities + "N").
  6. Smooth the sequence with Viterbi decoding (chords tend to persist).
  7. Merge equal neighbours into segments and estimate the song key.
"""

from __future__ import annotations

import dataclasses
import json
import sys

import librosa
import numpy as np

SR = 22050
HOP = 512
NOTE_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]

# Intervals (semitones above the root) and a weight per chord tone.
QUALITIES: dict[str, list[tuple[int, float]]] = {
    "": [(0, 1.0), (4, 0.8), (7, 0.9)],                 # major
    "m": [(0, 1.0), (3, 0.8), (7, 0.9)],                # minor
    "7": [(0, 1.0), (4, 0.8), (7, 0.8), (10, 0.6)],     # dominant 7
    "maj7": [(0, 1.0), (4, 0.8), (7, 0.8), (11, 0.6)],  # major 7
    "m7": [(0, 1.0), (3, 0.8), (7, 0.8), (10, 0.6)],    # minor 7
    "sus4": [(0, 1.0), (5, 0.8), (7, 0.9)],             # suspended 4
}
# Prior per quality: triads are most common, so 7ths must "earn" their label.
QUALITY_PRIOR = {"": 0.0, "m": 0.0, "7": -0.1, "maj7": -0.1, "m7": -0.1, "sus4": -0.12}
NO_CHORD = "N"

# Tunable weights (see tests/real_song.py for how they were chosen).
PARAMS = {
    "treble_fmin": "C3",     # lowest note used for chord identity
    "tone_bass_w": 0.0,      # bass note is any chord tone
    "root_bass_w": 0.15,     # bass note is the root
    "slash_tone_w": 0.4,     # weight of the foreign bass note in a slash template
    "slash_prior": -0.08,    # slash chords (G/F) must beat plain chords clearly
    "slash_foreign_min": 0.6,  # bass strength for a non-chord-tone bass (G/F)
    "min_segment": 0.45,     # shorter chords are merged into the previous one (s)
}
# BTC backend (transformer chord model, see chordengine/btc.py). Values chosen on the
# 18 charted songs in tests/data (python -m tests.real_songs <audio dir>).
BTC_PARAMS = {
    "btc_model": "large",    # "large" (170 chords) or "majmin" (25)
    "btc_full_vocab": False,  # False folds 6ths, dim7, aug, sus2 into plain chords
    "btc_sharpen": 1.0,      # scale on log-probabilities before smoothing
    "btc_stay": 0.85,        # Viterbi self-transition probability
    "btc_majmin_w": 0.5,     # weight of the major/minor model's vote (ensemble)
    # Slash chords come from our bass line. slash_mode: "any" bass note, "tone"
    # (inversions such as C/E only) or "off"; slash_min: bass strength needed;
    # slash_root_max: the root must be this weak in the bass.
    "slash_mode": "tone",
    "slash_min": 0.8,
    "slash_root_max": 0.3,
}
PARAMS.update(BTC_PARAMS)
# The template backend keeps its original slash rule.
CLASSIC_SLASH = {"slash_mode": "any", "slash_min": 0.6, "slash_root_max": 0.5}

# Krumhansl-Kessler key profiles.
_MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


@dataclasses.dataclass
class ChordSegment:
    start: float
    end: float
    chord: str


@dataclasses.dataclass
class Analysis:
    duration: float
    bpm: float
    key: str
    beats: list[float]
    chords: list[ChordSegment]

    def to_dict(self) -> dict:
        return {
            "duration": round(self.duration, 3),
            "bpm": round(self.bpm, 1),
            "key": self.key,
            "beats": [round(b, 3) for b in self.beats],
            "chords": [
                {"start": round(c.start, 3), "end": round(c.end, 3), "chord": c.chord}
                for c in self.chords
            ],
        }


def _build_templates():
    """Chord states: every root x quality, plus slash chords (major/minor triad over a
    bass note that is not a chord tone, e.g. G/F). Inversions such as C/E are handled
    after decoding, because their bass note is already in the chord."""
    labels, rows, masks, priors, roots, basses = [], [], [], [], [], []

    def add(label, t, prior, root, bass):
        labels.append(label)
        rows.append(t / np.linalg.norm(t))
        masks.append((t > 0).astype(float))
        priors.append(prior)
        roots.append(root)
        basses.append(bass)

    for quality, tones in QUALITIES.items():
        for root in range(12):
            t = np.zeros(12)
            for interval, w in tones:
                t[(root + interval) % 12] = w
            add(NOTE_NAMES[root] + quality, t, QUALITY_PRIOR[quality], root, root)
    for quality in ("", "m"):
        for root in range(12):
            chord_pcs = {(root + i) % 12 for i, _ in QUALITIES[quality]}
            for bass in range(12):
                if bass in chord_pcs:
                    continue
                t = np.zeros(12)
                for interval, w in QUALITIES[quality]:
                    t[(root + interval) % 12] = w
                t[bass] = PARAMS["slash_tone_w"]
                add(f"{NOTE_NAMES[root]}{quality}/{NOTE_NAMES[bass]}", t,
                    QUALITY_PRIOR[quality] + PARAMS["slash_prior"], root, bass)
    return (labels, np.array(rows), np.array(masks), np.array(priors),
            np.array(roots), np.array(basses))


def rebuild_templates() -> None:
    """Recompute module tables after changing PARAMS or QUALITY_PRIOR."""
    global LABELS, TEMPLATES, TONE_MASKS, PRIORS, ROOTS, BASSES
    LABELS, TEMPLATES, TONE_MASKS, PRIORS, ROOTS, BASSES = _build_templates()


rebuild_templates()


def _viterbi(scores: np.ndarray, stay: float = 0.9) -> np.ndarray:
    """scores: (n_states, n_steps) log-likelihood-like. Returns best state path."""
    n_states, n_steps = scores.shape
    log_stay = np.log(stay)
    log_move = np.log((1 - stay) / (n_states - 1))
    delta = scores[:, 0].copy()
    back = np.zeros((n_states, n_steps), dtype=int)
    for t in range(1, n_steps):
        best_prev = int(np.argmax(delta))
        move = delta[best_prev] + log_move
        stay_score = delta + log_stay
        use_stay = stay_score >= move
        back[:, t] = np.where(use_stay, np.arange(n_states), best_prev)
        delta = np.where(use_stay, stay_score, move) + scores[:, t]
    path = np.zeros(n_steps, dtype=int)
    path[-1] = int(np.argmax(delta))
    for t in range(n_steps - 1, 0, -1):
        path[t - 1] = back[path[t], t]
    return path


def _absorb_blips(segments: list[ChordSegment], min_len: float = 0.45) -> list[ChordSegment]:
    """Merge very short segments into the previous one (passing notes, not changes)."""
    out: list[ChordSegment] = []
    for seg in segments:
        if out and seg.end - seg.start < min_len:
            out[-1].end = seg.end
        elif out and out[-1].chord == seg.chord:
            out[-1].end = seg.end
        else:
            out.append(seg)
    return out


def estimate_key(chroma: np.ndarray) -> str:
    profile = chroma.sum(axis=1)
    best, best_r = "C", -np.inf
    for root in range(12):
        for name, ref in (("", _MAJOR_PROFILE), ("m", _MINOR_PROFILE)):
            r = np.corrcoef(profile, np.roll(ref, root))[0, 1]
            if r > best_r:
                best, best_r = NOTE_NAMES[root] + name, r
    return best


def _beat_grid(y_perc: np.ndarray, sr: int, n_frames: int):
    tempo, beat_frames = librosa.beat.beat_track(y=y_perc, sr=sr, hop_length=HOP)
    bpm = float(np.atleast_1d(tempo)[0])
    # Half-beat grid; fall back to a fixed 0.25 s grid if beat tracking fails.
    if len(beat_frames) >= 4:
        beats = np.asarray(beat_frames)
        mids = ((beats[:-1] + beats[1:]) // 2)
        grid = np.unique(np.concatenate([[0], beats, mids]))
    else:
        grid = np.arange(0, n_frames, max(1, int(0.25 * sr / HOP)))
    return bpm, beat_frames, grid[grid < n_frames]


def btc_available() -> bool:
    try:
        import torch  # noqa: F401
    except ImportError:
        return False
    return True


def extract_features(y: np.ndarray, sr: int = SR, backend: str = "auto") -> dict:
    """Everything the decoder needs; kept apart so tuning can reuse it.

    backend: "btc" (transformer model, needs torch), "classic" (chroma templates)
    or "auto" (btc when torch is installed).
    """
    if backend == "auto":
        backend = "btc" if btc_available() else "classic"
    duration = len(y) / sr
    y_harm, y_perc = librosa.effects.hpss(y)
    n_frames = 1 + len(y) // HOP
    bpm, beat_frames, grid = _beat_grid(y_perc, sr, n_frames)

    # Treble (C3 and up) decides the chord; bass (E1-E3) decides the bass note.
    # Keeping them apart stops a moving bass line (G -> G/F -> C/E) from being
    # read as a change of root.
    chroma = librosa.feature.chroma_cqt(
        y=y_harm, sr=sr, hop_length=HOP, fmin=librosa.note_to_hz(PARAMS["treble_fmin"]), n_octaves=4,
        bins_per_octave=36,
    )
    bass = librosa.feature.chroma_cqt(
        y=y_harm, sr=sr, hop_length=HOP, fmin=librosa.note_to_hz("E1"), n_octaves=2,
        bins_per_octave=36,
    )
    rms = librosa.feature.rms(y=y_harm, hop_length=HOP)[0]
    n = min(chroma.shape[1], bass.shape[1], len(rms))
    feats = {
        "backend": backend, "duration": duration, "bpm": bpm, "sr": sr,
        "beat_frames": np.asarray(beat_frames), "grid": grid[grid < n],
        "chroma": chroma[:, :n], "bass": bass[:, :n], "rms": rms[:n],
    }
    if backend == "btc":
        from chordengine import btc
        feats["btc"] = {kind: btc.frame_log_probs(y, sr, kind=kind) for kind in ("large", "majmin")}
    return feats


# BTC quality -> (our label suffix, simpler suffix used when btc_full_vocab is off)
_BTC_QUALITY = {
    "maj": ("", ""), "min": ("m", "m"), "7": ("7", "7"), "maj7": ("maj7", "maj7"),
    "min7": ("m7", "m7"), "sus4": ("sus4", "sus4"), "sus2": ("sus2", ""), "maj6": ("6", ""),
    "min6": ("m6", "m"), "dim": ("dim", "dim"), "aug": ("aug", ""), "dim7": ("dim7", "dim"),
    "hdim7": ("m7b5", "m7b5"), "minmaj7": ("mmaj7", "m"),
}


def _btc_states(kind: str):
    """-> (labels, roots, matrix summing BTC classes into our states)."""
    from chordengine import btc
    vocab = btc.vocabulary(kind)
    full = PARAMS["btc_full_vocab"]
    labels, roots, cols, index = [], [], [], {}
    for k, (root, q) in enumerate(vocab):
        if root is None:
            lab, r = NO_CHORD, -1
        else:
            lab, r = NOTE_NAMES[root] + _BTC_QUALITY[q][0 if full else 1], root
        if lab not in index:
            index[lab] = len(labels)
            labels.append(lab)
            roots.append(r)
            cols.append([])
        cols[index[lab]].append(k)
    m = np.zeros((len(vocab), len(labels)))
    for j, ks in enumerate(cols):
        m[ks, j] = 1.0
    return labels, np.array(roots), m


def _family_matrix(labels, roots):
    """Map each state onto the 25 major/minor classes of the small BTC model."""
    m = np.zeros((25, len(labels)))
    for j, (lab, r) in enumerate(zip(labels, roots)):
        if r < 0:
            m[24, j] = 1.0
        else:
            q = lab[len(NOTE_NAMES[r]):]
            minor = (q.startswith("m") and not q.startswith("maj")) or q.startswith("dim")
            m[2 * r + int(minor), j] = 1.0
    return m


def _btc_scores(feats: dict, times: np.ndarray, bounds: np.ndarray):
    """Average BTC chord probabilities over each grid step -> (labels, roots, log-scores)."""
    from chordengine import btc
    kind = PARAMS["btc_model"]
    lp = feats["btc"][kind]
    labels, roots, m = _btc_states(kind)
    p = np.exp(lp) @ m                                      # (model frames, states)
    w = PARAMS["btc_majmin_w"]
    if w and kind == "large":
        pm = np.exp(feats["btc"]["majmin"])[:len(p)] @ _family_matrix(labels, roots)
        p = np.exp((np.log(p + 1e-6) + w * np.log(pm + 1e-6)) / (1 + w))
    centers = (np.arange(len(p)) + 0.5) * btc.FRAME_SEC
    idx = np.clip(np.searchsorted(centers, bounds), 0, len(p))
    cs = np.vstack([np.zeros((1, p.shape[1])), np.cumsum(p, axis=0)])
    out = np.zeros((len(times), p.shape[1]))
    for i in range(len(times)):
        a, b = idx[i], idx[i + 1]
        if b <= a:  # step shorter than a model frame: use the nearest frame
            a = min(int(np.searchsorted(centers, times[i])), len(p) - 1)
            b = a + 1
        out[i] = (cs[b] - cs[a]) / (b - a)
    return labels, roots, np.log(out.T + 1e-6)


def _is_chord_tone(label: str, root: int, pc: int) -> bool:
    q = label[len(NOTE_NAMES[root]):]
    third = 3 if (q.startswith("m") and not q.startswith("maj")) or q.startswith("dim") else 4
    tones = {0, third, 7}
    if "7" in q:
        tones.add(11 if "maj7" in q else 10)
    if q.startswith("sus4"):
        tones = {0, 5, 7}
    return (pc - root) % 12 in tones


def decode(feats: dict) -> Analysis:
    sr, duration, grid = feats["sr"], feats["duration"], feats["grid"]
    chroma, bass, rms = feats["chroma"], feats["bass"], feats["rms"]
    sync = librosa.util.sync(chroma, grid, aggregate=np.median)
    bass_sync = librosa.util.sync(bass, grid, aggregate=np.median)
    rms_sync = librosa.util.sync(rms[np.newaxis], grid, aggregate=np.mean)[0]
    bass_norm = bass_sync / (bass_sync.max(axis=0, keepdims=True) + 1e-9)
    times = librosa.frames_to_time(grid, sr=sr, hop_length=HOP)
    bounds = np.append(times, duration)

    if feats["backend"] == "btc":
        labels, state_roots, scores = _btc_scores(feats, times, bounds)
        path = _viterbi(scores * PARAMS["btc_sharpen"], stay=PARAMS["btc_stay"])
    else:
        norm = np.linalg.norm(sync, axis=0, keepdims=True) + 1e-9
        sim = TEMPLATES @ (sync / norm)                        # (n_chords, n_steps)
        # A bass note that is any chord tone supports the chord (inversions are fine);
        # the root gets a little extra.
        tone_support = (TONE_MASKS @ bass_norm) / TONE_MASKS.sum(axis=1, keepdims=True)
        sim = (sim + PARAMS["tone_bass_w"] * tone_support + PARAMS["root_bass_w"] * bass_norm[BASSES]
               + PRIORS[:, None])
        # "N" (no chord) for silent steps.
        silence = rms_sync < 0.05 * (np.percentile(rms_sync, 95) + 1e-9)
        n_score = np.where(silence, 1.5, 0.0)
        all_scores = np.vstack([sim, n_score[None, :]]) * 12.0   # sharpen
        labels = LABELS + [NO_CHORD]
        state_roots = np.append(ROOTS, -1)
        path = _viterbi(all_scores, stay=0.85)

    bass_path = _viterbi(bass_norm * 6.0, stay=0.8)
    sp = PARAMS if feats["backend"] == "btc" else {**PARAMS, **CLASSIC_SLASH}
    segments: list[ChordSegment] = []
    for i, state in enumerate(path):
        label = labels[state]
        root = int(state_roots[state])
        if label != NO_CHORD and "/" not in label:
            b = int(bass_path[i])
            # Slash chord when the bass clearly sits on a note other than the root.
            # Inversions (C/E) need a clear bass; a foreign bass note (G/F) needs more.
            mode, need, root_max = (sp["slash_mode"], sp["slash_min"], sp["slash_root_max"])
            if not _is_chord_tone(label, root, b):
                need = max(need, PARAMS["slash_foreign_min"])
            if (mode != "off" and b != root and bass_norm[b, i] > need
                    and bass_norm[root, i] < root_max
                    and (mode == "any" or _is_chord_tone(label, root, b))):
                label = f"{label}/{NOTE_NAMES[b]}"
        start, end = float(bounds[i]), float(bounds[i + 1])
        if segments and segments[-1].chord == label:
            segments[-1].end = end
        else:
            segments.append(ChordSegment(start, end, label))
    segments = _absorb_blips(segments, PARAMS["min_segment"])

    beat_times = librosa.frames_to_time(feats["beat_frames"], sr=sr, hop_length=HOP).tolist()
    return Analysis(duration, feats["bpm"], estimate_key(chroma), beat_times, segments)


def analyze_signal(y: np.ndarray, sr: int = SR, backend: str = "auto") -> Analysis:
    return decode(extract_features(y, sr, backend))


def analyze_file(path: str, backend: str = "auto") -> Analysis:
    y, sr = librosa.load(path, sr=SR, mono=True)
    return analyze_signal(y, sr, backend)


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        print("usage: python -m chordengine.analyze <audio file> [--classic]", file=sys.stderr)
        sys.exit(2)
    result = analyze_file(args[0], backend="classic" if "--classic" in sys.argv else "auto")
    print(f"key={result.key}  bpm={result.bpm:.0f}  duration={result.duration:.1f}s", file=sys.stderr)
    for c in result.chords:
        m, s = divmod(c.start, 60)
        print(f"{int(m)}:{s:05.2f}  {c.chord}", file=sys.stderr)
    json.dump(result.to_dict(), sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
