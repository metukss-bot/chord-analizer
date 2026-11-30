"""Bi-directional Transformer for Chord recognition (BTC), inference only.

Port of the model in github.com/jayg996/BTC-ISMIR19 (Park et al., ISMIR 2019),
MIT License, Copyright (c) 2019 Jonggwon Park - see chordengine/BTC_LICENSE.
Only the layers needed to run the published checkpoints are kept; numpy/torch
calls were updated for current versions (np.float, torch.load weights_only).

The checkpoints (about 12 MB each) are downloaded on first use into
~/.cache/chordengine (override with CHORDENGINE_MODEL_DIR).
"""

from __future__ import annotations

import math
import os
import urllib.request
from pathlib import Path

import librosa
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

SR = 22050
HOP = 2048
N_BINS = 144
BINS_PER_OCTAVE = 24
TIMESTEP = 108
INST_LEN = 10.0                       # seconds per CQT chunk, as in training
FRAME_SEC = INST_LEN / TIMESTEP       # ~0.0926 s per model frame

_URL = "https://raw.githubusercontent.com/jayg996/BTC-ISMIR19/master/test/{}"
MODELS = {"large": ("btc_model_large_voca.pt", 170), "majmin": ("btc_model.pt", 25)}

_ROOTS = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
_QUALITIES = ["min", "maj", "dim", "aug", "min6", "maj6", "min7", "minmaj7", "maj7", "7",
              "dim7", "hdim7", "sus2", "sus4"]


def vocabulary(kind: str) -> list[tuple[int | None, str]]:
    """Index -> (root pitch class, BTC quality); root None for N / X."""
    if kind == "majmin":
        out = []
        for r in range(12):
            out += [(r, "maj"), (r, "min")]
        return out + [(None, "N")]
    out = [(i // 14, _QUALITIES[i % 14]) for i in range(168)]
    return out + [(None, "X"), (None, "N")]


# ---------------------------------------------------------------- model layers
def _bias_mask(n):
    m = torch.from_numpy(np.triu(np.full([n, n], -np.inf), 1)).float()
    return m.unsqueeze(0).unsqueeze(1)


def _timing_signal(length, channels, min_ts=1.0, max_ts=1.0e4):
    pos = np.arange(length)
    nts = channels // 2
    inc = math.log(max_ts / min_ts) / (nts - 1)
    inv = min_ts * np.exp(np.arange(nts).astype(np.float64) * -inc)
    st = pos[:, None] * inv[None]
    sig = np.concatenate([np.sin(st), np.cos(st)], axis=1)
    sig = np.pad(sig, [[0, 0], [0, channels % 2]])
    return torch.from_numpy(sig.reshape(1, length, channels)).float()


class _LayerNorm(nn.Module):
    def __init__(self, n, eps=1e-6):
        super().__init__()
        self.gamma = nn.Parameter(torch.ones(n))
        self.beta = nn.Parameter(torch.zeros(n))
        self.eps = eps

    def forward(self, x):
        return self.gamma * (x - x.mean(-1, keepdim=True)) / (x.std(-1, keepdim=True) + self.eps) + self.beta


class _MHA(nn.Module):
    def __init__(self, d_in, d_k, d_v, d_out, heads, bias_mask):
        super().__init__()
        self.heads = heads
        self.scale = (d_k // heads) ** -0.5
        self.bias_mask = bias_mask
        self.query_linear = nn.Linear(d_in, d_k, bias=False)
        self.key_linear = nn.Linear(d_in, d_k, bias=False)
        self.value_linear = nn.Linear(d_in, d_v, bias=False)
        self.output_linear = nn.Linear(d_v, d_out, bias=False)

    def _split(self, x):
        b, n, d = x.shape
        return x.view(b, n, self.heads, d // self.heads).permute(0, 2, 1, 3)

    def forward(self, x):
        q = self._split(self.query_linear(x)) * self.scale
        k = self._split(self.key_linear(x))
        v = self._split(self.value_linear(x))
        logits = q @ k.permute(0, 1, 3, 2)
        logits = logits + self.bias_mask[:, :, :logits.shape[-2], :logits.shape[-1]]
        ctx = torch.softmax(logits, -1) @ v
        b, h, n, d = ctx.shape
        return self.output_linear(ctx.permute(0, 2, 1, 3).reshape(b, n, h * d))


class _Conv(nn.Module):
    def __init__(self, d_in, d_out, k=3):
        super().__init__()
        self.pad = nn.ConstantPad1d((k // 2, (k - 1) // 2), 0)
        self.conv = nn.Conv1d(d_in, d_out, kernel_size=k)

    def forward(self, x):
        return self.conv(self.pad(x.permute(0, 2, 1))).permute(0, 2, 1)


class _FFN(nn.Module):
    def __init__(self, d_in, d_filter, d_out):
        super().__init__()
        self.layers = nn.ModuleList([_Conv(d_in, d_filter), _Conv(d_filter, d_out)])

    def forward(self, x):
        for layer in self.layers:  # the original applies ReLU after every layer
            x = F.relu(layer(x))
        return x


class _Block(nn.Module):
    def __init__(self, hidden, d_k, d_v, d_filter, heads, mask):
        super().__init__()
        self.multi_head_attention = _MHA(hidden, d_k, d_v, hidden, heads, mask)
        self.positionwise_convolution = _FFN(hidden, d_filter, hidden)
        self.layer_norm_mha = _LayerNorm(hidden)
        self.layer_norm_ffn = _LayerNorm(hidden)

    def forward(self, x):
        x = x + self.multi_head_attention(self.layer_norm_mha(x))
        return x + self.positionwise_convolution(self.layer_norm_ffn(x))


class _BiLayer(nn.Module):
    def __init__(self, hidden, d_k, d_v, d_filter, heads, n):
        super().__init__()
        self.attn_block = _Block(hidden, d_k, d_v, d_filter, heads, _bias_mask(n))
        self.backward_attn_block = _Block(hidden, d_k, d_v, d_filter, heads,
                                          torch.transpose(_bias_mask(n), 2, 3))
        self.linear = nn.Linear(hidden * 2, hidden)

    def forward(self, x):
        return self.linear(torch.cat([self.attn_block(x), self.backward_attn_block(x)], dim=2))


class _Encoder(nn.Module):
    def __init__(self, feat, hidden, layers, heads, d_k, d_v, d_filter, n):
        super().__init__()
        self.timing_signal = _timing_signal(n, hidden)
        self.embedding_proj = nn.Linear(feat, hidden, bias=False)
        self.self_attn_layers = nn.Sequential(*[_BiLayer(hidden, d_k, d_v, d_filter, heads, n)
                                                for _ in range(layers)])
        self.layer_norm = _LayerNorm(hidden)

    def forward(self, x):
        h = self.embedding_proj(x) + self.timing_signal[:, :x.shape[1]]
        return self.layer_norm(self.self_attn_layers(h))


class _Output(nn.Module):
    def __init__(self, hidden, n_out):
        super().__init__()
        self.output_projection = nn.Linear(hidden, n_out)
        # Present in the checkpoints but unused at inference.
        self.lstm = nn.LSTM(hidden, hidden // 2, batch_first=True, bidirectional=True)

    def forward(self, h):
        return self.output_projection(h)


class BTC(nn.Module):
    def __init__(self, n_chords):
        super().__init__()
        self.self_attn_layers = _Encoder(N_BINS, 128, 8, 4, 128, 128, 128, TIMESTEP)
        self.output_layer = _Output(128, n_chords)

    def forward(self, x):
        return self.output_layer(self.self_attn_layers(x))


# ---------------------------------------------------------------- running it
_CACHE: dict[str, tuple[BTC, float, float]] = {}


def model_dir() -> Path:
    d = Path(os.environ.get("CHORDENGINE_MODEL_DIR", Path.home() / ".cache" / "chordengine"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_model(kind: str = "large"):
    if kind in _CACHE:
        return _CACHE[kind]
    fname, n = MODELS[kind]
    path = model_dir() / fname
    if not path.exists():
        tmp = path.with_suffix(".part")
        urllib.request.urlretrieve(_URL.format(fname), tmp)
        tmp.replace(path)
    ckpt = torch.load(path, map_location="cpu", weights_only=False)
    model = BTC(n)
    model.load_state_dict(ckpt["model"])
    model.eval()
    _CACHE[kind] = (model, float(ckpt["mean"]), float(ckpt["std"]))
    return _CACHE[kind]


def features(y: np.ndarray, sr: int = SR) -> np.ndarray:
    """Log-magnitude CQT, computed in 10 s chunks exactly like the training code."""
    if sr != SR:
        y = librosa.resample(y, orig_sr=sr, target_sr=SR)
    chunk = int(SR * INST_LEN)
    parts = []
    for start in range(0, max(len(y), 1), chunk):
        seg = y[start:start + chunk]
        if len(seg) < 2 * HOP:
            seg = np.pad(seg, (0, 2 * HOP - len(seg)))
        parts.append(librosa.cqt(seg, sr=SR, n_bins=N_BINS, bins_per_octave=BINS_PER_OCTAVE,
                                 hop_length=HOP))
    return np.log(np.abs(np.concatenate(parts, axis=1)) + 1e-6)  # (144, frames)


def frame_log_probs(y: np.ndarray, sr: int = SR, kind: str = "large") -> np.ndarray:
    """-> (n_frames, n_chords) log-probabilities, one row per FRAME_SEC."""
    model, mean, std = load_model(kind)
    feat = (features(y, sr).T - mean) / std
    n = feat.shape[0]
    pad = (-n) % TIMESTEP
    feat = np.pad(feat, ((0, pad), (0, 0)))
    x = torch.tensor(feat, dtype=torch.float32).view(-1, TIMESTEP, N_BINS)
    with torch.no_grad():
        logits = model(x).reshape(-1, model.output_layer.output_projection.out_features)
    return torch.log_softmax(logits, -1).numpy()[:n]
