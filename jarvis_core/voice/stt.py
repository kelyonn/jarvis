"""Speech-to-text: mlx-whisper (primary), faster-whisper via the bridge (fallback)."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import numpy as np

from jarvis_core.config import VoiceCfg
from jarvis_core.interfaces import STT, Transcript
from jarvis_core.paths import audit_log

log = logging.getLogger(__name__)

_HALLUCINATIONS = {
    "thank you", "thank you.", "thanks for watching", "thanks for watching!", "you", "bye", ".",
    "thank you for watching", "thank you for watching!", "subtitles by the amara.org community",
    "okay", "uh", "um", "hmm", "mm-hmm",
}


MAX_PROMPT_TERMS = 40  # Whisper reads at most ~224 tokens of prompt


def build_prompt(extra_terms: list[str] | None = None) -> str:
    """The vocabulary hint Whisper gets. It starts with the word list, not a phrase: on near-silence Whisper tends to
    repeat its prompt back, and a prompt that opens with "Hey Jarvis." produced fake wake words out of noise."""
    terms = ["Jarvis", "WhatsApp", "iMessage", "Gmail", "LinkedIn", "Spotify", "Nifty", "Sensex", "YouTube", "LeetCode", "GitHub",
             "Todoist", "Bluetooth", "DND"]
    terms += extra_terms or []
    terms = list(dict.fromkeys(t.strip() for t in terms if t and t.strip()))[:MAX_PROMPT_TERMS]
    return "Names and apps: " + ", ".join(terms) + "."


_OPENED_BY = {"open_app", "quit_app", "close_app", "focus_app", "switch_to_app", "hide_app"}


def vocabulary_terms(audit_file: Path | None = None, limit: int = 30) -> list[str]:
    """Apps and names this person actually uses, so Whisper hears "Dia" and not "dapp".

    Taken from the audit log (apps that were opened or closed successfully, most recent and most used first). Nothing
    leaves the Mac: the list only biases the on-device recogniser."""
    import collections
    import json

    path = audit_file or audit_log()
    counts: collections.Counter[str] = collections.Counter()
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400_000))
            lines = f.read().decode("utf-8", "ignore").splitlines()[1:]
    except OSError:
        return []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("kind") == "tool" and r.get("tool") in _OPENED_BY and r.get("ok"):
            m = re.match(r"(?:Opened|Asked) (.+?)(?: to quit)?\.?$", str(r.get("result") or ""))
            name = (m.group(1) if m else str((r.get("args") or {}).get("name") or "")).strip()
            if 1 < len(name) <= 24 and name.lower() not in {"the", "it", "this"}:
                counts[name] += 1
    return [n for n, _ in counts.most_common(limit)]


def filter_transcript(t: Transcript, audio_s: float) -> str:
    """Drop junk transcripts; return cleaned text or ''."""
    text = t.text.strip()
    if audio_s < 0.4 or not text:
        return ""
    low = re.sub(r"\s+", " ", text.lower()).strip()
    if low in _HALLUCINATIONS:
        return ""
    if t.no_speech_prob is not None and t.no_speech_prob > 0.8 and (t.avg_logprob or 0) < -1.0:
        return ""
    # Repetition loops ("the the the the ...")
    words = low.split()
    if len(words) >= 6 and len(set(words)) <= 2:
        return ""
    return text


class MlxWhisperSTT:
    def __init__(self, model: str, prompt: str | None = None) -> None:
        import mlx_whisper  # noqa: F401

        self.model = model
        self.prompt = prompt or build_prompt()
        self._warm = False

    def transcribe(self, pcm16: bytes, sample_rate: int = 16000) -> Transcript:
        import mlx_whisper

        audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        res = mlx_whisper.transcribe(
            audio,
            path_or_hf_repo=self.model,
            language="en",
            initial_prompt=self.prompt,
            condition_on_previous_text=False,
            temperature=0.0,
            verbose=None,
        )
        segs = res.get("segments") or []
        avg_lp = float(np.mean([s.get("avg_logprob", 0.0) for s in segs])) if segs else None
        nsp = float(np.max([s.get("no_speech_prob", 0.0) for s in segs])) if segs else None
        return Transcript(
            text=(res.get("text") or "").strip(),
            duration_s=len(audio) / sample_rate,
            avg_logprob=avg_lp,
            no_speech_prob=nsp,
        )

    def warm_up(self) -> None:
        if not self._warm:
            self.transcribe(np.zeros(16000, dtype=np.int16).tobytes())
            self._warm = True


def build_stt(cfg: VoiceCfg, extra_terms: list[str] | None = None) -> STT:
    if extra_terms is None:
        extra_terms = vocabulary_terms()
    prompt = build_prompt(extra_terms)
    if cfg.stt == "mlx-whisper":
        try:
            return MlxWhisperSTT(cfg.stt_model, prompt)
        except Exception as e:
            log.warning("mlx-whisper unavailable (%s); trying faster-whisper", e)
    from jarvis_core.adapters.services import FasterWhisperSTT

    return FasterWhisperSTT("small")


def has_repetition_loop(text: str, min_repeats: int = 3) -> bool:
    """Speech recognisers stuck on echo or silence repeat one phrase ("I'm not sure what I'm doing" x20).
    People do not say the same words three times running, so such a transcript is noise, not a request."""
    words = re.sub(r"[^a-z0-9' ]", " ", text.lower()).split()
    n = len(words)
    for size in range(1, 13):
        for start in range(0, n - size * min_repeats + 1):
            gram = words[start:start + size]
            reps = 1
            pos = start + size
            while words[pos:pos + size] == gram:
                reps += 1
                pos += size
            if reps >= min_repeats and size * reps >= max(6, n * 0.5):
                return True
    return False
