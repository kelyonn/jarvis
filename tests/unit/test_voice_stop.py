"""Saying "stop" while Jarvis talks cuts it off on speakers; any other sound heard then is ignored."""

from __future__ import annotations

from fakes import FakeSTT, FakeTTS, FakeWake

from jarvis_core.assistant import Assistant
from jarvis_core.brain.llm import ScriptedLLM
from jarvis_core.config import Config
from jarvis_core.daemon import Daemon, Hooks
from jarvis_core.frontend import FakeFrontend
from jarvis_core.state import State
from jarvis_core.voice.vad import EnergyVAD


def make(heard: str):
    cfg = Config()
    cfg.activation.duck_media = False
    cfg.voice.speaker_verify = False  # no voiceprint in a test
    assistant = Assistant.create(cfg, llm=ScriptedLLM(["ok"]), text_only=True)
    d = Daemon(cfg, FakeFrontend(), assistant=assistant, stt=FakeSTT([heard]), tts=FakeTTS(), wake=FakeWake(),
               vad_factory=EnergyVAD, hooks=Hooks())
    d.sm.go(State.IDLE)
    d.sm.go(State.ANNOUNCING)
    d.preroll.push(b"\x10\x00" * 16000)
    return d


async def test_stop_while_announcing_cuts_it_off():
    d = make("stop")
    assert d._voice_stop_ok()
    await d._stop_check()
    assert d.sm.state == State.IDLE


async def test_other_speech_while_announcing_is_ignored():
    d = make("what a lovely day")
    await d._stop_check()
    assert d.sm.state == State.ANNOUNCING
    assert not d._stop_busy


async def test_an_announcement_you_stopped_is_not_requeued():
    import asyncio

    d = make("stop")
    d.sm.go(State.IDLE)
    gate = asyncio.Event()

    async def slow(text, **kw):
        await gate.wait()
        return text

    d.speaker.speak = slow
    task = asyncio.create_task(d.announce("battery is low", remember=False))
    await asyncio.sleep(0.05)
    await d.cancel_everything()
    assert await task is True
