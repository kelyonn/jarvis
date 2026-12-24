"""The WeSpeaker encoder: features, the encoder contract, and a verifier using it with its own voiceprint file."""

from __future__ import annotations

import numpy as np
import pytest

from jarvis_core.voice import wespeaker
from jarvis_core.voice.speaker_id import SpeakerVerifier


def tone(f=200.0, seconds=2.0, seed=0) -> bytes:
    t = np.arange(int(16000 * seconds)) / 16000
    rng = np.random.default_rng(seed)
    x = 0.3 * np.sin(2 * np.pi * f * t) + 0.1 * np.sin(2 * np.pi * 2.1 * f * t) + 0.01 * rng.standard_normal(t.size)
    return (x * 32767).astype(np.int16).tobytes()


class FakeSession:
    """Stands in for the onnx model: an embedding that depends on the features, so different audio differs."""

    def run(self, _outputs, inputs):
        feats = inputs["feats"][0]
        v = np.resize(feats.mean(axis=0), 256) + np.linspace(0, 1, 256)
        return [np.asarray([v], dtype=np.float32)]


def test_fbank_is_80_bands_per_10ms_frame():
    audio = np.frombuffer(tone(seconds=1.0), dtype=np.int16).astype(np.float32) / 32768.0
    f = wespeaker.fbank(audio)
    assert f.shape == (1 + (16000 - 400) // 160, 80) and np.isfinite(f).all()


def test_embedding_is_unit_length_and_too_short_or_silent_audio_is_not_judged():
    enc = wespeaker.WeSpeakerEncoder(FakeSession())
    e = enc.embed(tone())
    assert e.shape == (256,) and abs(float(np.linalg.norm(e)) - 1.0) < 1e-5
    assert enc.embed(tone(seconds=0.2)) is None
    assert enc.embed(b"\x00\x00" * 16000) is None


def test_a_verifier_with_this_encoder_uses_its_own_voiceprint_file(tmp_path):
    f = tmp_path / "vp.npy"
    v = SpeakerVerifier(wespeaker.WeSpeakerEncoder(FakeSession()), f)
    assert not v.enrolled
    v.enroll([tone(seed=i) for i in range(3)])
    assert f.exists() and SpeakerVerifier(wespeaker.WeSpeakerEncoder(FakeSession()), f).enrolled
    sim, _ = v.check(tone(seed=9))
    assert sim is not None and sim > 0.9
    v.forget()
    assert not f.exists()


@pytest.mark.skipif(not wespeaker.model_file().exists(), reason="the WeSpeaker model has not been downloaded")
def test_the_real_model_tells_a_voice_from_another():
    enc = wespeaker.WeSpeakerEncoder()
    a1, a2, b = enc.embed(tone(180, seed=1)), enc.embed(tone(180, seed=2)), enc.embed(tone(320, seed=3))
    assert float(a1 @ a2) > float(a1 @ b)
