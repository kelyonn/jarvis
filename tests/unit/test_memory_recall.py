"""Earlier chats come back when they are relevant, stay gone once forgotten, and never push out facts."""

from __future__ import annotations

import pytest

from jarvis_core.interfaces import Fact
from jarvis_core.memory.extractor import EpisodeRecorder, Extractor
from jarvis_core.memory.store import SQLiteMemory


@pytest.fixture
def mem(tmp_path):
    m = SQLiteMemory(tmp_path / "m.db")
    yield m
    m.close()


async def _chat(mem, *turns):
    rec = EpisodeRecorder(mem)
    for user, reply in turns:
        await rec.on_turn_done(user, reply)


async def test_a_chat_is_recalled_by_subject_but_not_by_ordinary_words(mem):
    await _chat(mem, ("tell me about the Barcelona trip plan", "Three days in May, sir."),
                *[(f"open the app number {w}", "Opening it, sir.") for w in ("spotify", "notes", "mail", "safari", "music")])
    assert ["Barcelona" in f.text for f in mem.related_episodes("what did we say about Barcelona")] == [True]
    assert mem.related_episodes("open the app") == []


async def test_forgetting_a_fact_also_forgets_the_chats_that_say_it(mem):
    from jarvis_core.config import Config
    from jarvis_core.skills.base import ToolContext
    from jarvis_core.skills.memory_tools import _forget

    mem.add(Fact(kind="fact", text="My locker code is 4321"))
    await _chat(mem, ("remember that my locker code is 4321", "Noted, sir."), ("tell me about the Barcelona trip", "Three days, sir."),
                ("please forget my locker code", "Forgotten, sir: your locker code is 4321."))
    ctx = ToolContext(cfg=Config(), services={"memory": mem})
    assert "locker" in await _forget(ctx, {})  # "forget that"
    assert ["Barcelona" in f.text for f in mem.list()] == [True]


def test_when_memory_is_full_old_chats_go_before_facts(tmp_path):
    m = SQLiteMemory(tmp_path / "small.db", max_facts=3)
    m.add(Fact(kind="fact", text="I study at PES", created_at=1.0))
    for i in range(4):
        m.add(Fact(kind="episode", text=f"chat {i}", created_at=10.0 + i))
    assert len(m.list()) == 3 and [f.text for f in m.list("fact")] == ["I study at PES"]
    m.close()


@pytest.mark.parametrize("said, look", [
    ("I'm allergic to peanuts by the way", True), ("I’ve got an exam next month", True), ("I have two younger cousins", True),
    ("I started learning the guitar recently", True), ("what time is it in Tokyo", False),
])
def test_ordinary_ways_of_saying_something_about_yourself_are_noticed(mem, said, look):
    assert Extractor(mem, None).worth_a_look(said) is look


async def test_an_earlier_chat_reaches_the_prompt_mid_conversation(mem):
    from jarvis_core.assistant import Assistant
    from jarvis_core.brain.llm import ScriptedLLM
    from jarvis_core.config import Config

    await _chat(mem, ("tell me about the Barcelona trip plan", "Three days in May, sir."))
    a = Assistant.create(Config(), llm=ScriptedLLM(["ok"]), text_only=True)
    a.ctx.services["memory"] = mem
    for t in ("hello there", "how are you", "and Barcelona?"):
        a.history.add({"role": "user", "content": t})
    assert "Three days in May" in " ".join(a._prompt_context("and Barcelona?")["recent_talk"])
    assert a._prompt_context("how are you")["recent_talk"] == []
