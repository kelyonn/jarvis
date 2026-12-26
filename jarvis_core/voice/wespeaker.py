"""WeSpeaker ResNet34 (VoxCeleb) speaker encoder: a drop-in alternative to the GE2E encoder in ``speaker_id``.

Same job: turn speech into a 256-number voiceprint. It runs on onnxruntime (CPU) from a 26 MB model that is downloaded
once from Hugging Face and checked against a pinned SHA-256. Input features are 80-band Kaldi-style log-mel filterbanks,
computed here with numpy. Approach adapted from OpenUltron (Apache 2.0); the model is CC BY 4.0 (WeSpeaker).

Scores sit lower than GE2E's: the owner lands around 0.35-0.55 and other voices near 0.1, so it needs its own thresholds
(see ``voice.speaker_model`` in the config).
"""

from __future__ import annotations

import hashlib
import logging
from functools import lru_cache
from pathlib import Path

import numpy as np

from jarvis_core import paths

log = logging.getLogger(__name__)

SR = 16000
URL = "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/voxceleb_resnet34_LM.onnx"
SHA256 = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"
MIN_SECONDS = 0.4


def model_file() -> Path:
    return paths.home() / "models" / "voxceleb_resnet34_LM.onnx"


def voiceprint_file() -> Path:
    return paths.home() / "voiceprint_wespeaker.npy"


def use_thresholds(v) -> None:
    """Switch the voice settings to this model's scale (its scores sit lower than GE2E's)."""
    v.speaker_threshold, v.speaker_wake_threshold = v.wespeaker_threshold, v.wespeaker_wake_threshold
    v.speaker_barge_threshold, v.speaker_grace_threshold = v.wespeaker_barge_threshold, v.wespeaker_grace_threshold
    v.speaker_adapt_min = min(v.speaker_adapt_min, 0.45)


@lru_cache(maxsize=1)
def _mel_bank() -> np.ndarray:
    """80 triangular mel filters over 256 FFT bins (20 Hz to 8 kHz), as Kaldi builds them."""

    def mel(f):
        return 1127.0 * np.log(1.0 + np.asarray(f) / 700.0)

    edges = np.linspace(mel(20.0), mel(SR / 2), 82)
    bins = mel(np.arange(256) * SR / 512)
    lo, mid, hi = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    return np.maximum(0.0, np.minimum((bins - lo) / (mid - lo), (hi - bins) / (hi - mid)))


def fbank(audio: np.ndarray) -> np.ndarray:
    """(frames, 80) log-mel features of 16 kHz float audio, mean-normalised per clip."""
    x = audio.astype(np.float64) * 32768.0
    n = 1 + (len(x) - 400) // 160
    frames = x[np.arange(400)[None, :] + 160 * np.arange(n)[:, None]]
    frames -= frames.mean(axis=1, keepdims=True)
    frames[:, 1:] -= 0.97 * frames[:, :-1].copy()
    frames[:, 0] *= 0.03
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85
    power = np.abs(np.fft.rfft(frames * window, 512)) ** 2
    feats = np.log(np.maximum(power[:, :256] @ _mel_bank().T, 1.19e-7))
    return (feats - feats.mean(axis=0)).astype(np.float32)


def ensure_model() -> Path:
    """The model file, downloading it once if needed (fixed URL, hash-checked). Raises RuntimeError if it cannot."""
    f = model_file()
    if f.exists():
        return f
    import httpx

    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".part")
    try:
        r = httpx.get(URL, follow_redirects=True, timeout=120)
        r.raise_for_status()
        tmp.write_bytes(r.content)
        if hashlib.sha256(tmp.read_bytes()).hexdigest() != SHA256:
            raise RuntimeError("the voice model download did not match its checksum")
        tmp.replace(f)
    except Exception as e:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"could not get the voice model: {e}") from e
    return f


class WeSpeakerEncoder:
    """Same ``embed(pcm16)`` contract as ``speaker_id.VoiceEncoder``: a unit-length 256 vector, or None if unjudgeable."""

    def __init__(self, session=None) -> None:
        if session is None:
            import onnxruntime as ort

            session = ort.InferenceSession(str(ensure_model()), providers=["CPUExecutionProvider"])
        self._session = session

    def embed(self, pcm16: bytes) -> np.ndarray | None:
        wav = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        if wav.size < SR * MIN_SECONDS or float(np.sqrt(np.mean(wav**2))) < 1e-4:
            return None
        out = self._session.run(None, {"feats": fbank(wav)[None]})[0][0]
        return (out / np.linalg.norm(out)).astype(np.float32)
