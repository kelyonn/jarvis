"""Hear "Hey Siri" and "Hey Jarvis" from a short transcript while Jarvis holds the mic. macOS stops Siri's own wake word
while any app records, so Jarvis spots that phrase itself, lets go of the mic and opens Siri. The speech model also
understands "Hey Jarvis" better than the small wake-word model does, so it backs that one up."""

from __future__ import annotations

import re
from collections import deque

from jarvis_core.voice.vad import VAD

_HEY_SIRI = re.compile(r"\b(?:hey|hay|hi|a)\W{0,3}(?:siri|siry|sirie|sirri|seri|serie|series|cyrie)\b", re.I)


_HEY_JARVIS = re.compile(r"\b(?:hey|hay|hi|a|ok|okay)\W{0,3}(?:jarvis|jarvas|jervis|jarvus|jarvice|garvis|charvis)\b", re.I)


def is_hey_siri(text: str) -> bool:
    return bool(_HEY_SIRI.search(text or ""))


def is_hey_jarvis(text: str) -> bool:
    return bool(_HEY_JARVIS.search(text or ""))


class SiriSpotter:
    """Cuts speech out of the idle mic stream and says when a short clip is worth transcribing.

    The first clip is due about ``min_s`` after speech starts (enough for "Hey Siri"), then every ``step_s`` up to
    ``max_decodes`` times, so Siri opens while the person is still finishing the phrase. Phrases longer than ``max_s``
    are ordinary talk and are dropped."""

    def __init__(self, vad: VAD, *, min_s: float = 0.8, step_s: float = 0.5, max_s: float = 2.8, max_decodes: int = 3,
                 speech_p: float = 0.5, end_ms: float = 500.0, preroll_frames: int = 15) -> None:
        self._vad = vad
        self.min_s, self.step_s, self.max_s, self.max_decodes = min_s, step_s, max_s, max_decodes
        self.speech_p, self.end_ms = speech_p, end_ms
        self._pre: deque[bytes] = deque(maxlen=preroll_frames)
        self.active = False
        self._buf = bytearray()
        self._silent_ms = 0.0
        self._next_at = min_s
        self._decodes = 0
        self._locked = False  # a monologue or a TV was dropped: nothing new starts until the room goes quiet

    def _end(self) -> None:
        self.active = False
        self._buf = bytearray()
        self._pre.clear()
        self._vad.reset()

    def feed(self, frame: bytes) -> bytes | None:
        probs = self._vad.feed(frame)
        speech = bool(probs) and max(probs) >= self.speech_p
        if self._locked:
            self._silent_ms = 0.0 if speech else self._silent_ms + len(frame) / 32.0
            if self._silent_ms >= self.end_ms:
                self._locked = False
            return None
        if not self.active:
            self._pre.append(frame)
            if speech:
                self.active = True
                self._buf = bytearray(b"".join(self._pre))
                self._silent_ms, self._next_at, self._decodes = 0.0, self.min_s, 0
            return None
        self._buf += frame
        self._silent_ms = 0.0 if speech else self._silent_ms + len(frame) / 32.0  # 16 kHz mono int16: 32 bytes per ms
        dur = len(self._buf) / 32000.0
        if dur > self.max_s:
            self._end()
            self._locked, self._silent_ms = True, 0.0
            return None
        if self._silent_ms >= self.end_ms:
            clip = bytes(self._buf) if self._decodes == 0 and dur >= 0.5 else None
            self._end()
            return clip
        if self._decodes < self.max_decodes and dur >= self._next_at:
            self._decodes += 1
            self._next_at += self.step_s
            return bytes(self._buf)
        return None
