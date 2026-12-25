"""Saying "stop" while Jarvis talks cuts it off on speakers; any other sound heard then is ignored."""

from __future__ import annotations

import asyncio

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


async def test_stop_is_still_caught_when_the_first_look_only_had_half_the_word():
    d = make("st")
    d.stt.texts = ["st", "stop"]
    d._stop_recheck_s = 0.01
    await d._stop_check()
    assert d.sm.state == State.IDLE and d.stt.calls == 2


async def test_second_look_does_nothing_once_jarvis_has_finished_talking():
    d = make("st")
    d.stt.texts = ["st", "stop"]
    d._stop_recheck_s = 0.05
    task = asyncio.create_task(d._stop_check())
    await asyncio.sleep(0.02)
    d.sm.go(State.IDLE)
    await task
    assert d.stt.calls == 1 and not d._stop_busy


async def test_the_second_clip_is_cut_on_time_even_when_the_first_check_is_slow():
    d = make("st")
    d._stop_recheck_s = 0.02
    clips = []

    async def slow(audio):
        clips.append(audio)
        await asyncio.sleep(0.1)
        d.preroll.clear()  # by now "stop" has left the recent audio
        return "stop" if len(clips) == 2 and audio else "st"

    d._transcribe = slow
    await d._stop_check()
    assert clips[1] and d.sm.state == State.IDLE


async def test_a_late_stop_does_not_cut_off_the_next_announcement():
    d = make("st")
    d.stt.texts = ["st", "stop"]
    d._stop_recheck_s = 0.05
    task = asyncio.create_task(d._stop_check())
    await asyncio.sleep(0.02)
    d._announce_task = asyncio.create_task(asyncio.sleep(1))  # the first one ended and another began
    await task
    assert d.sm.state == State.ANNOUNCING and not d._announce_task.cancelled()
    d._announce_task.cancel()


async def test_other_speech_while_announcing_is_ignored():
    d = make("what a lovely day")
    d.stt.texts = ["what a lovely day"] * 2
    d._stop_recheck_s = 0.01
    await d._stop_check()
    assert d.sm.state == State.ANNOUNCING
    assert not d._stop_busy


async def test_an_announcement_you_stopped_is_not_requeued():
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
