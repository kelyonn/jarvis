"""Hey Siri while Jarvis holds the mic: spot it, release the mic, open Siri."""

from __future__ import annotations

import asyncio

import numpy as np
from fakes import FakeSTT, FakeTTS, FakeWake

from jarvis_core.assistant import Assistant
from jarvis_core.brain.llm import ScriptedLLM
from jarvis_core.config import Config
from jarvis_core.daemon import Daemon, Hooks
from jarvis_core.frontend import FakeFrontend
from jarvis_core.state import State
from jarvis_core.voice.siri_spotter import SiriSpotter, is_hey_jarvis, is_hey_siri
from jarvis_core.voice.vad import EnergyVAD


def frame(level: int) -> bytes:
    return (np.ones(320) * level).astype(np.int16).tobytes()


def test_phrase_matching():
    for yes in ("Hey Siri", "hey, Siri.", "Hey Siri what's the weather", "hay siri", "Hi Siri"):
        assert is_hey_siri(yes), yes
    for no in ("Hey Jarvis", "say it to siri later", "series of events", "", "hey there"):
        assert not is_hey_siri(no), no


def test_hey_jarvis_matching():
    for yes in ("Hey Jarvis", "hey, Jarvis open Spotify", "Okay Jarvis.", "hay jarvas"):
        assert is_hey_jarvis(yes), yes
    for no in ("Hey Travis", "jarvis is a name", "hey there", ""):
        assert not is_hey_jarvis(no), no


def test_spotter_hands_out_a_clip_while_the_phrase_is_still_being_said():
    sp = SiriSpotter(EnergyVAD(), min_s=1.0, step_s=0.6)
    clips = [c for _ in range(200) if (c := sp.feed(frame(3000))) is not None]
    assert len(clips) == 3  # at ~1.0 s, 1.6 s, 2.2 s; then the 2.8 s cap drops it as ordinary talk
    assert len(clips[0]) >= 32000  # about a second of audio, including the pre-roll


def test_spotter_ignores_long_talk_and_silence():
    sp = SiriSpotter(EnergyVAD())
    assert all(sp.feed(frame(0)) is None for _ in range(200))
    for _ in range(300):
        sp.feed(frame(3000))
    assert not sp.active  # a monologue ended the segment at the cap...
    assert all(sp.feed(frame(3000)) is None for _ in range(300))  # ...and keeps being ignored while it goes on
    assert not sp.active


def test_short_phrase_gets_one_final_clip():
    sp = SiriSpotter(EnergyVAD())
    out = [sp.feed(frame(3000)) for _ in range(40)]  # 0.8 s of speech
    out += [sp.feed(frame(0)) for _ in range(40)]
    assert sum(c is not None for c in out) == 1


def make(monkeypatch, tmp_path, texts):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    cfg = Config()
    cfg.activation.duck_media = False
    cfg.activation.siri_hold_s = 1.0
    fe = FakeFrontend()
    a = Assistant.create(cfg, llm=ScriptedLLM(["ok"]), text_only=True)
    d = Daemon(cfg, fe, assistant=a, stt=FakeSTT(texts), tts=FakeTTS(), wake=FakeWake(), vad_factory=EnergyVAD, hooks=Hooks())
    d.sm.state = State.IDLE
    return d


async def test_hey_siri_releases_the_mic_then_takes_it_back(monkeypatch, tmp_path):
    d = make(monkeypatch, tmp_path, ["Hey Siri."])
    opened = []

    async def fake_exec(*args, **kw):
        opened.append(args)

        class P:
            async def wait(self):
                return 0

        return P()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    assert d._wants_capture()
    await d._siri_check(frame(3000) * 40)
    assert opened == [("open", "-a", "Siri")]
    assert not d._wants_capture()  # Siri has the mic
    await asyncio.sleep(1.2)
    assert d._wants_capture()  # and Jarvis gets it back


async def test_other_speech_does_nothing(monkeypatch, tmp_path):
    d = make(monkeypatch, tmp_path, ["what time is it"])
    await d._siri_check(frame(3000) * 40)
    assert d._wants_capture() and d._siri_until == 0.0 and d.sm.state == State.IDLE


async def test_hey_jarvis_the_wake_model_missed_still_wakes_it(monkeypatch, tmp_path):
    d = make(monkeypatch, tmp_path, ["Hey Jarvis, what time is it"])
    woken = []

    async def begin(trigger, preroll_ms=0, **kw):
        woken.append((trigger, preroll_ms))

    monkeypatch.setattr(d, "_begin_listening", begin)
    await d._siri_check(frame(3000) * 40)
    assert woken == [("wake", 2200)] and d._siri_until == 0.0


async def _handoff_with_windows(monkeypatch, tmp_path, windows, hold=5.0):
    d = make(monkeypatch, tmp_path, [])
    d.cfg.activation.siri_hold_s = hold
    seq = iter(windows)

    async def fake_window():
        return next(seq, windows[-1])

    now = [0.0]
    d._clock = lambda: now[0]
    d._siri_window_open = fake_window

    async def tick(_s):
        now[0] += _s

    monkeypatch.setattr(asyncio, "sleep", tick)
    start = now[0]
    d._siri_until = start + hold
    d._sync_capture()
    assert not d._wants_capture()
    await d._siri_watch(start, hold)
    return d, now[0] - start


async def test_mic_returns_when_siri_closes(monkeypatch, tmp_path):
    d, took = await _handoff_with_windows(monkeypatch, tmp_path, [False, True, True, True, False, False, False, False], hold=20.0)
    assert d._wants_capture() and took < 6.0


async def test_mic_returns_if_siri_never_shows(monkeypatch, tmp_path):
    d, took = await _handoff_with_windows(monkeypatch, tmp_path, [False], hold=20.0)
    assert d._wants_capture() and 6.0 <= took < 8.0


async def test_hold_is_the_upper_limit(monkeypatch, tmp_path):
    d, took = await _handoff_with_windows(monkeypatch, tmp_path, [True], hold=5.0)
    assert d._wants_capture() and took >= 5.0


async def test_no_window_info_keeps_the_fixed_hold(monkeypatch, tmp_path):
    d, took = await _handoff_with_windows(monkeypatch, tmp_path, [None], hold=5.0)
    assert d._wants_capture() and took >= 5.0


async def test_hey_siri_said_to_a_listening_jarvis_goes_to_siri(monkeypatch, tmp_path):
    d = make(monkeypatch, tmp_path, ["Hey, Siri."])
    opened, turns = [], []

    async def fake_exec(*args, **kw):
        opened.append(args)

        class P:
            async def wait(self):
                return 0

        return P()

    async def no_turn(text):
        turns.append(text)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(d, "_run_turn", no_turn)
    d._siri_window_open = lambda: asyncio.sleep(0, result=None)
    d.sm.state = State.LISTENING
    d._utt_trigger = "followup"
    await d._process_utterance(frame(3000) * 50)
    assert opened == [("open", "-a", "Siri")] and turns == []
