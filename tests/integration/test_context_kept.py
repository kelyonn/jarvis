"""Jarvis keeps the thread: a reply that is cut off never damages the chat, and every turn reaches memory."""

from __future__ import annotations

import asyncio

from fakes import Rig

from jarvis_core.brain.history import ConversationHistory
from jarvis_core.interfaces import ToolCallEvent
from jarvis_core.skills.base import Tool, obj
from jarvis_core.state import State


def _texts(rig):
    return [(m["role"], m.get("content")) for m in rig.assistant.history.messages() if not m.get("tool_calls")]


async def _until(cond, timeout=3.0):
    for _ in range(int(timeout / 0.01)):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition never became true")


async def test_stopping_a_slow_tool_keeps_the_previous_answer_and_leaves_a_valid_history():
    rig = await Rig(replies=["Elephants are large, sir.", [ToolCallEvent("c1", "slow", {})], "Fine now, sir."]).start()
    started = asyncio.Event()

    async def slow(ctx, a):
        started.set()
        await asyncio.sleep(30)

    rig.assistant.registry.register(Tool("slow", "slow", obj(), slow, category="memory", timeout_s=60))
    done = []

    async def hook(user, reply):
        done.append((user, reply))

    rig.hooks.on_turn_done.append(hook)
    try:
        rig.daemon.on_text_input("tell me about elephants")
        await rig.wait_state(State.FOLLOW_UP)
        rig.daemon.on_text_input("what do you remember about giraffes")
        await asyncio.wait_for(started.wait(), 3)
        await rig.daemon.cancel_everything()
        await _until(lambda: len(done) == 2)
        assert ("assistant", "Elephants are large, sir.") in _texts(rig)
        msgs = rig.assistant.history.messages()
        assert [m["role"] for m in msgs[-4:]] == ["user", "assistant", "tool", "assistant"]  # the call has its result
        assert msgs[-2]["tool_call_id"] == "c1" and "interrupted" in msgs[-1]["content"]
        assert done[1][0] == "what do you remember about giraffes"  # memory still hears what you said
    finally:
        await rig.stop()


async def test_typing_again_really_stops_the_first_reply():
    rig = await Rig(replies=["First answer here, sir.", "Second answer here, sir."], auto_finish=False).start()
    try:
        rig.daemon.on_text_input("tell me about elephants")
        await rig.wait_state(State.SPEAKING)
        first = rig.daemon._turn_task
        rig.daemon.on_text_input("tell me about giraffes")
        await _until(lambda: "Second answer here, sir." in rig.tts.spoken)
        assert first is not None and first.cancelled()
        assert _texts(rig)[:3] == [("user", "tell me about elephants"), ("assistant", "First answer here, sir. [interrupted]"),
                                   ("user", "tell me about giraffes")]
        assert "interrupted your previous reply" in rig.llm.calls[-1]["messages"][0]["content"]
    finally:
        await rig.stop()


async def test_learning_does_not_hold_up_the_conversation():
    rig = await Rig(replies=["Noted, sir."]).start()
    gate = asyncio.Event()

    async def slow_hook(user, reply):
        await gate.wait()

    rig.hooks.on_turn_done.append(slow_hook)
    try:
        rig.daemon.on_text_input("tell me about elephants")
        await rig.wait_state(State.FOLLOW_UP)
    finally:
        gate.set()
        await rig.stop()


async def test_stopping_an_announcement_leaves_your_last_answer_alone():
    rig = await Rig(auto_finish=False).start()
    try:
        rig.assistant.history.add({"role": "user", "content": "hi"})
        rig.assistant.history.add({"role": "assistant", "content": "Good evening, sir."})
        caller = asyncio.create_task(rig.daemon.announce("Your brief is ready."))
        await _until(lambda: "Your brief is ready." in rig.tts.spoken)
        await rig.daemon.cancel_everything()
        assert await asyncio.wait_for(caller, 3) is True
        assert _texts(rig) == [("user", "hi"), ("assistant", "Good evening, sir."), ("assistant", "Your brief is ready. [interrupted]")]
    finally:
        await rig.stop()


async def test_typing_over_an_announcement_keeps_the_order_and_flags_only_that_turn():
    rig = await Rig(replies=["Elephants are large, sir.", "Giraffes are tall, sir."], auto_finish=False).start()
    try:
        caller = asyncio.create_task(rig.daemon.announce("Your brief is ready."))
        await _until(lambda: "Your brief is ready." in rig.tts.spoken)
        rig.daemon.on_text_input("tell me about elephants")
        await _until(lambda: "Elephants are large, sir." in rig.tts.spoken)
        assert await asyncio.wait_for(caller, 3) is True
        assert _texts(rig)[:2] == [("assistant", "Your brief is ready. [interrupted]"), ("user", "tell me about elephants")]
        assert "interrupted your previous reply" in rig.llm.calls[-1]["messages"][0]["content"]
        assert rig.assistant.agent.interrupted is False
    finally:
        await rig.stop()


def test_a_turn_stopped_before_it_added_anything_does_not_rewrite_the_last_one(tmp_path):
    h = ConversationHistory(path=tmp_path / "c.json")
    h.add({"role": "user", "content": "open todoist"})
    h.add({"role": "assistant", "content": "28 to-dos."})
    h.close_interrupted("", "show more", h.messages()[-1])
    want = ["open todoist", "28 to-dos.", "show more", "[interrupted before I said anything]"]
    assert [m["content"] for m in h.messages()] == want
    assert [m["content"] for m in ConversationHistory(path=tmp_path / "c.json").messages()] == want  # and so is the saved copy
