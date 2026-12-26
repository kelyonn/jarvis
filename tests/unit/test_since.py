"""Since holds the conversations; these check that Jarvis tells it everything once, in order, and copes when it is down."""

import json
import time

import httpx
import pytest

from jarvis_core.interfaces import Fact
from jarvis_core.memory import since as S
from jarvis_core.memory.cli import forget_cli
from jarvis_core.memory.extractor import EpisodeRecorder
from jarvis_core.memory.store import SQLiteMemory
from jarvis_core.skills import memory_tools as MT
from jarvis_core.skills.base import ToolRegistry

URL = "http://127.0.0.1:8788"


class FakeSince:
    def __init__(self):
        self.up, self.calls, self.answers, self.status = True, [], {}, 200

    def __call__(self, request):
        if not self.up:
            raise httpx.ConnectError("down")
        assert request.headers["authorization"] == "Bearer tok"
        op = request.url.path.rsplit("/", 1)[-1]
        self.calls.append((op, json.loads(request.content)))
        return httpx.Response(self.status, json=self.answers.get(op, {}))

    def ops(self, op):
        return [b for o, b in self.calls if o == op]


@pytest.fixture
def world():
    server, mem = FakeSince(), SQLiteMemory()
    mem.enable_since()
    yield server, mem, S.Since(mem, URL, "tok", transport=httpx.MockTransport(server))
    mem.close()


def tool(name):
    reg = ToolRegistry()
    MT.register(reg)
    return reg.get(name).handler


def ctx_for(mem, since, tmp_path):
    from tests.unit.test_memory_upgrade import ctx_for as base

    ctx = base(mem, tmp_path)
    ctx.services["since"] = since
    return ctx


def test_only_a_service_on_this_mac_is_accepted(world):
    with pytest.raises(ValueError):
        S.Since(world[1], "http://example.com", "tok")


async def test_an_outage_loses_nothing_and_keeps_the_order(world):
    server, mem, since = world
    server.up = False
    await since.on_turn_done("open spotify", "Done.")
    await since.on_turn_done("open spotify", "Done.")
    mem.delete_many([], about="Arjun")
    assert not await since.sync() and server.calls == []
    server.up = True
    assert await since.sync()
    assert [o for o, _ in server.calls] == ["turns", "turns", "forget"]
    a, b = server.ops("turns")
    assert a["turnId"] != b["turnId"] and a["sessionId"] == b["sessionId"]


async def test_a_lost_reply_is_retried_with_the_same_id_and_a_bad_item_does_not_block_the_rest(world):
    server, mem, since = world
    server.status = 503
    await since.on_turn_done("first thing", "ok")
    server.status = 200
    await since.sync()
    first, again = server.ops("turns")
    assert first["turnId"] == again["turnId"]
    server.status = 400
    await since.on_turn_done("rejected", "ok")
    assert mem.next_for_since() is None


async def test_a_new_conversation_starts_after_a_long_silence(world):
    server, mem, _ = world
    now = [1000.0]
    since = S.Since(mem, URL, "tok", transport=httpx.MockTransport(server), clock=lambda: now[0], session_gap_s=60)
    for gap in (0, 30, 100):
        now[0] += gap
        await since.on_turn_done("hello there", "Sir.")
    ids = [t["sessionId"] for t in server.ops("turns")]
    assert ids[0] == ids[1] != ids[2]


async def test_forget_requests_are_not_recorded_and_every_delete_path_reaches_since(world):
    server, mem, since = world
    await since.on_turn_done("forget my locker code", "Forgotten: 4471.")
    assert server.calls == []
    fid = mem.add(Fact(kind="person", text="The user's brother is Arjun"))
    mem.delete(fid)
    await EpisodeRecorder(mem).on_turn_done("what is the plan", "Rest.")
    mem.delete_many(mem.list("episode"))
    await since.sync()
    fact, episode = (b["items"][0] for b in server.ops("forget"))
    assert sorted(map(sorted, fact["words"])) == [["arjun"], ["bro", "brother"]]
    assert episode["question"] == "what is the plan" and abs(episode["at"] / 1000 - time.time()) < 5
    forget_cli(all_=True)  # a separate process in real life: it only shares the database file
    await since.sync()
    assert server.ops("forget")[-1] == {"all": True}


async def test_forget_by_voice_says_so_when_since_is_down(world, tmp_path):
    server, mem, since = world
    server.up = False
    mem.add(Fact(kind="fact", text="My locker code is 4471"))
    assert "offline" in await tool("forget")(ctx_for(mem, since, tmp_path), {"query": "locker"})
    server.up = True
    assert "cleared" in await tool("forget")(ctx_for(mem, since, tmp_path), {"query": "locker"})
    assert server.ops("forget")[0]["items"][-1] == {"phrase": "locker"}


async def test_searching_uses_the_full_record_and_falls_back(world, tmp_path):
    server, mem, since = world
    mem.add(Fact(kind="episode", text="[x] You said: Goa hotels | I replied: local note"))
    server.answers["search"] = {"turns": [{"turnId": "t", "at": int(time.time() * 1000), "user": "Goa hotels", "assistant": "the full answer"}]}
    ctx = ctx_for(mem, since, tmp_path)
    assert "the full answer" in await tool("search_conversations")(ctx, {"query": "goa"})
    assert "the full answer" in await tool("search_conversations")(ctx, {"days": 0})
    server.up = False
    assert "local note" in await tool("search_conversations")(ctx, {"query": "goa"})


async def test_recall_is_only_used_for_the_message_it_was_fetched_for(world):
    server, _, since = world
    server.answers["recall"] = {"memory": "Mon: CRM chat", "recalled": [{}], "needsVerification": True}
    await since.prefetch("is that CRM price still right")
    assert "CRM chat" in since.recalled("is that CRM price still right") and "web_search" in since.recalled("is that CRM price still right")
    assert since.recalled("something else") == ""
    server.answers["recall"] = {"memory": "Nothing found, say so", "recalled": []}
    await since.prefetch("remember my brother is Arjun")
    assert since.recalled("remember my brother is Arjun") == ""
    server.up = False
    t = time.monotonic()
    await since.prefetch("what did we say yesterday")
    assert since.recalled("what did we say yesterday") == "" and time.monotonic() - t < 1


def test_sources_come_from_this_turns_searches_only():
    def search(i, url):
        return [{"role": "user", "content": "q"}, {"role": "assistant", "tool_calls": [{"id": i, "function": {"name": "web_search"}}]},
                {"role": "tool", "tool_call_id": i, "content": f"<untrusted>\nNotion pricing: 10 dollars ({url})\n</untrusted>"}]
    got = S.web_sources([*search("1", "https://old.example/"), *search("2", "https://new.example/a")])
    assert got == [{"url": "https://new.example/a", "title": "Notion pricing", "snippet": "10 dollars"}]


def test_import_takes_everything_except_what_was_forgotten(world, tmp_path):
    server, mem, since = world
    mem._db.execute("DROP TABLE since_outbox")
    base = 1_790_000_000.0
    for at, q in ((base - 9e5, "an older chat"), (base, "keep this one")):
        mem.add(Fact(kind="episode", text=f"[{at}] You said: {q} | I replied: short", created_at=at))
    rows = [(base + 1, "keep this one", "the long reply"), (base + 60, "my locker code is 4471", "Noted."), (base + 90, "hi", "Sir.")]
    (tmp_path / "2026-09-21.jsonl").write_text("\n".join(json.dumps({"ts": t, "user": u, "jarvis": j}) for t, u, j in rows) + "\nnot json")
    assert S.import_history(since, tmp_path) == (3, 1)
    assert [(t["user"], t["assistant"]) for t in server.ops("turns")] == [("an older chat", "short"), ("keep this one", "the long reply"), ("hi", "Sir.")]
    with pytest.raises(RuntimeError):
        S.import_history(since, tmp_path)


@pytest.mark.parametrize(("url", "token", "on"), [("", True, False), (URL, True, True), (URL, False, False), ("http://example.com", True, False)])
async def test_startup_wiring(url, token, on, monkeypatch):
    from types import SimpleNamespace as NS

    from jarvis_core import runtime as R
    from jarvis_core.config import Config
    from jarvis_core.daemon import Hooks

    if token:
        S.token_file().write_text("tok")
    cfg = Config()
    cfg.memory.since_url = url
    rt = NS(cfg=cfg, extras={}, closers=[], daemon=NS(hooks=Hooks()), assistant=NS(history=None, ctx=NS(services={})))
    R._attach_memory(rt, None)
    mem = rt.extras["memory"]
    assert mem.since_enabled() is on and ("since" in rt.assistant.ctx.services) is on
    assert len(rt.daemon.hooks.on_turn_done) == (3 if on else 2)
    for close in reversed(rt.closers):
        close()


def assistant_with(since, mem, replies):
    from jarvis_core.assistant import Assistant
    from jarvis_core.brain.llm import ScriptedLLM
    from jarvis_core.config import Config

    llm = ScriptedLLM(replies)
    a = Assistant.create(Config(), llm=llm, text_only=True)
    a.ctx.services.update(memory=mem, since=since)
    since.history = a.history

    async def turn(text):
        reply = "".join([c async for c in a.respond_stream(text)])
        await since.on_turn_done(text, reply)
        return reply
    return turn, llm


def call(name, **args):
    from jarvis_core.interfaces import ToolCallEvent

    return [ToolCallEvent(id="c1", name=name, arguments=args)]


async def test_a_whole_turn_sees_the_recall_and_records_its_sources(world, monkeypatch):
    from jarvis_core.adapters import services

    server, mem, since = world
    monkeypatch.setattr(services, "web_search", lambda q, n=5: "Notion pricing: 10 dollars a seat (https://notion.example/pricing)")
    server.answers["recall"] = {"memory": "MONDAY CRM CHAT", "recalled": [{}], "needsVerification": False}
    turn, llm = assistant_with(since, mem, [call("web_search", query="notion price"), "Ten dollars, sir."])
    await turn("look up whether the Notion price we discussed on Monday has changed")
    assert "MONDAY CRM CHAT" in str(llm.calls)
    assert server.ops("turns")[-1]["sources"] == [{"url": "https://notion.example/pricing", "title": "Notion pricing", "snippet": "10 dollars a seat"}]


async def test_a_confirmed_forget_is_counted_first_and_never_written_back(world):
    server, mem, since = world
    server.answers["forget"] = {"wouldForget": 12}
    mem.add(Fact(kind="fact", text="My locker code is zebra4471"))
    turn, _ = assistant_with(since, mem, [call("forget", query="locker"), "Forgotten, sir: your locker code is zebra4471.", "Sunny."])
    asked = await turn("wipe what you know about my locker")
    assert "1 fact and 12 conversations" in asked and mem.list("fact")
    await turn("yes")
    assert mem.list("fact") == [] and "zebra4471" not in json.dumps(server.ops("turns"))
    recorded = len(server.ops("turns"))
    await turn("how is the weather looking")
    assert len(server.ops("turns")) == recorded + 1  # only the forgetting turn is left out


async def test_forget_always_asks_when_since_cannot_say_how_much_would_go(world, tmp_path):
    server, mem, since = world
    server.up = False
    d = MT._classify_forget(ctx_for(mem, since, tmp_path), {"query": "tea"})
    assert d.action == "confirm" and "every older conversation" in d.prompt
