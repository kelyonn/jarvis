"""The menu's "Listen for Hey Jarvis" switch: off releases the mic when idle so "Hey Siri" works, and it sticks."""

from __future__ import annotations

from fakes import FakeSTT, FakeTTS, FakeWake

from jarvis_core.assistant import Assistant
from jarvis_core.brain.llm import ScriptedLLM
from jarvis_core.config import Config
from jarvis_core.daemon import Daemon, Hooks
from jarvis_core.frontend import FakeFrontend
from jarvis_core.state import State
from jarvis_core.voice.vad import EnergyVAD


def make(monkeypatch, tmp_path, mode="wake_word"):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    cfg = Config()
    cfg.activation.listen_mode = mode
    cfg.activation.duck_media = False
    fe = FakeFrontend()
    a = Assistant.create(cfg, llm=ScriptedLLM(["ok"]), text_only=True)
    d = Daemon(cfg, fe, assistant=a, stt=FakeSTT(), tts=FakeTTS(), wake=FakeWake(), vad_factory=EnergyVAD, hooks=Hooks())
    d.sm.state = State.IDLE
    return d, fe


async def test_menu_off_closes_the_idle_mic_and_it_persists(monkeypatch, tmp_path):
    d, fe = make(monkeypatch, tmp_path)
    assert d._wants_capture() and fe.options["wake_listening"] is True
    d.on_orb_click("wake_toggle")
    assert not d._wants_capture() and fe.options["wake_listening"] is False
    d2, _ = make(monkeypatch, tmp_path)  # a restart keeps the choice
    assert not d2._wants_capture()
    d2.on_orb_click("wake_toggle")
    assert d2._wants_capture()


async def test_menu_on_beats_hotkey_mode(monkeypatch, tmp_path):
    d, _ = make(monkeypatch, tmp_path, mode="hotkey")
    assert not d._wants_capture()
    d.on_orb_click("wake_toggle")
    assert d._wants_capture()
