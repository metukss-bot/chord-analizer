"""Find where a bar-by-bar chart starts in a recording (and its exact tempo).

usage: python -m tests.fit_chart tests/data/<song>.json <song>.mp3 [--write] [--max-start=SEC]

--max-start limits the search to charts starting before SEC seconds (use it when
a song repeats the same chords later and the fit lands on the second pass).

Two candidates are tried and the better chroma fit wins:
  * constant tempo: bpm (sheet value +-5%, or 50-180 if unknown) and start time
  * beat tracker: chart beats are laid on detected beats, start beat searched
The score is the mean cosine between each chart chord's pitch-class template and the
recording's CQT chroma in that span (no chord engine involved).
"""
import json, sys
import numpy as np
import librosa

from tests.real_song import parse_chart_label, chord_pcs  # noqa: E402

SR, HOP = 22050, 512


def expand(spec):
    """-> list of (start_beat, n_beats, label) in chart beats."""
    out, b = [], 0.0
    bpb = spec["beats_per_bar"]
    for cell in spec["bars"]:
        nb = bpb
        if "@" in cell:
            cell, nb = cell.split("@"); nb = float(nb)
        parts = cell.split()
        for p in parts:
            out.append((b, nb / len(parts), p))
            b += nb / len(parts)
    return out, b


def templates(segs, transpose):
    T = []
    for _, _, lab in segs:
        p = parse_chart_label(lab, transpose)
        t = np.zeros(12)
        if p is not None:
            for pc in chord_pcs(p):
                t[pc] = 1.0
            t[p[0]] += 0.5
            t /= np.linalg.norm(t)
        T.append(t)
    return np.array(T)


MAXSTART = float(next((a.split("=")[1] for a in sys.argv if a.startswith("--max-start=")), 1e9))


def main():
    spec = json.load(open(sys.argv[1], encoding="utf-8"))
    y, sr = librosa.load(sys.argv[2], sr=SR, mono=True)
    yh, yp = librosa.effects.hpss(y)
    C = librosa.feature.chroma_cqt(y=yh, sr=sr, hop_length=HOP, bins_per_octave=36)
    C = C / (np.linalg.norm(C, axis=0, keepdims=True) + 1e-9)
    cs = np.concatenate([np.zeros((12, 1)), np.cumsum(C, axis=1)], axis=1)
    fps = sr / HOP
    nF = C.shape[1]
    segs, total_beats = expand(spec)
    tr = spec.get("transpose", 0)
    best = {}
    for dtr in (0, -1, 1):  # report if the recording is a semitone off the chart
        T = templates(segs, tr + dtr)
        sb = np.array([s for s, _, _ in segs]); nb = np.array([n for _, n, _ in segs])
        valid = np.linalg.norm(T, axis=1) > 0

        def score_frames(f0, f1):
            # f0,f1: (K, nseg) frame indices -> mean cosine per candidate
            f0 = np.clip(f0, 0, nF - 1)
            f1 = np.clip(np.maximum(f1, f0 + 1), 1, nF)
            S = (cs[:, f1] - cs[:, f0]) / (f1 - f0)  # (12, K, nseg)
            dots = np.einsum("ckn,nc->kn", S, T)
            w = (f1 - f0) * valid
            return (dots * w).sum(1) / w.sum(1)

        # constant tempo
        bpm0 = spec.get("bpm")
        bpms = np.arange(bpm0 * 0.95, bpm0 * 1.05, bpm0 * 0.0025) if bpm0 else np.arange(50, 180, 0.5)
        res = []
        for bpm in bpms:
            spb = 60.0 / bpm
            span = total_beats * spb
            t0s = np.arange(0, min(MAXSTART, max(0.1, len(y) / sr - span * 0.9)), 0.05)
            f0 = ((t0s[:, None] + sb[None] * spb) * fps).astype(int)
            f1 = ((t0s[:, None] + (sb + nb)[None] * spb) * fps).astype(int)
            sc = score_frames(f0, f1)
            k = int(np.argmax(sc))
            res.append((sc[k], bpm, t0s[k]))
        sc, bpm, t0 = max(res)
        best[("tempo", dtr)] = (sc, {"bpm": round(float(bpm), 3), "first_bar_time": round(float(t0), 3)})

        # beat tracker (handles drifting live tempo)
        if bpm0:
            _, bf = librosa.beat.beat_track(y=yp, sr=sr, hop_length=HOP, start_bpm=bpm0, tightness=200)
            bt = librosa.frames_to_time(bf, sr=sr, hop_length=HOP)
            if len(bt) > total_beats + 2:
                med = np.median(np.diff(bt))
                ext = np.concatenate([bt, bt[-1] + med * np.arange(1, int(total_beats) + 3)])
                ks = np.arange(0, max(1, int(np.searchsorted(bt, MAXSTART))))
                def at(beatpos, k):
                    i = np.floor(beatpos).astype(int); fr = beatpos - i
                    a = ext[np.minimum(k[:, None] + i[None], len(ext) - 2)]
                    b = ext[np.minimum(k[:, None] + i[None] + 1, len(ext) - 1)]
                    return a + fr[None] * (b - a)
                f0 = (at(sb, ks) * fps).astype(int); f1 = (at(sb + nb, ks) * fps).astype(int)
                sc2 = score_frames(f0, f1)
                k = int(np.argmax(sc2))
                beats = ext[k:k + int(np.ceil(total_beats)) + 1]
                best[("beats", dtr)] = (sc2[k], {"beat_times": [round(float(x), 3) for x in beats]})
    for k, (s, v) in sorted(best.items(), key=lambda kv: -kv[1][0]):
        brief = {a: (b if a != "beat_times" else f"{b[0]}..{b[-1]} ({len(b)})") for a, b in v.items()}
        print(f"{k[0]:6s} transpose{k[1]:+d}  score={s:.3f}  {brief}")
    (kind, dtr), (s, v) = max(best.items(), key=lambda kv: kv[1][0])
    if "--write" in sys.argv:
        for key in ("first_bar_time", "beat_times"):
            spec.pop(key, None)
        if dtr:
            print("!! best fit is transposed; not writing")
            return
        spec.update(v)
        spec["fit_score"] = round(float(s), 3)
        json.dump(spec, open(sys.argv[1], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("written", kind)


if __name__ == "__main__":
    main()
