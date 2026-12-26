"""Everyday sentences that used to go to the wrong place, and questions that must be looked up rather than guessed."""

from __future__ import annotations

import pytest

from jarvis_core.brain.agent import _needs_lookup
from jarvis_core.brain.toolselect import fix_asr, match_categories
from jarvis_core.router import IntentRouter


@pytest.mark.parametrize("say", ["shut down the computer", "close the reddit tab", "close all my tabs", "switch to dark mode"])
def test_these_are_not_an_app_or_a_routine(say):
    m = IntentRouter.load().match(say)
    assert m is None or m.tool not in {"quit_app", "run_routine", "focus_app"}


def test_real_apps_and_routines_still_match():
    r = IntentRouter.load()
    assert r.match("close mactracker").args == {"name": "mactracker"}
    assert r.match("start work mode").args == {"name": "work"}
    assert r.match("switch to finder").tool == "focus_app"


@pytest.mark.parametrize("say", ["who won the last f1 race", "what page am I on", "what did we talk about yesterday",
                                 "what's the latest version of python", "how much does an iphone cost"])
def test_these_need_looking_up(say):
    assert _needs_lookup(say)


@pytest.mark.parametrize("say", ["tell me a joke", "what do you think about jazz", "explain recursion", "what's next"])
def test_plain_chat_does_not(say):
    assert not _needs_lookup(say)


async def test_what_did_i_miss_reads_the_held_alerts_once():
    from types import SimpleNamespace

    from jarvis_core.skills.briefing_tools import _brief_me

    class Svc:
        async def text(self, mode):
            return "Nothing else is new."

    queue = ["rain at three"]
    alerts = SimpleNamespace(queue=queue, summary=lambda: "Rain at three.")
    ctx = SimpleNamespace(services={"briefing": Svc(), "alerts": alerts})
    assert await _brief_me(ctx, {"mode": "delta"}) == "Rain at three. Nothing else is new."
    assert queue == [] and await _brief_me(ctx, {"mode": "delta"}) == "Nothing else is new."


def test_percentages_and_conversions_are_worked_out_not_guessed():
    r = IntentRouter.load()
    assert r.match("what is 18 percent of 2450").args == {"expression": "18% of 2450"}
    assert r.match("what's 12.5% of 80").args == {"expression": "12.5% of 80"}
    m = r.match("how many kilometres is 26 miles")
    assert m.tool == "convert_units" and m.args == {"value": "26", "from_unit": "miles", "to_unit": "kilometres"}
    assert r.match("convert 5 pounds to kg").args == {"value": "5", "from_unit": "pounds", "to_unit": "kg"}
    assert r.match("how many people are in 2 teams") is None


def test_leetcode_misheard():
    assert fix_asr("open leak code") == "open LeetCode" and IntentRouter.load().match(fix_asr("open leak code")) is not None


def test_saving_a_script_offers_the_file_tools():
    assert "files" in match_categories("write a python script that prints hello and save it")


async def test_a_signed_out_gmail_is_not_reported_as_no_new_mail():
    from types import SimpleNamespace

    from jarvis_core.skills.comms_tools import _read_messages, _search_messages

    state = {"why": ""}

    class Hub:
        def enabled_sources(self):
            return ["gmail"]

        async def unread(self, since=None, sources=None):
            state["why"] = "Google no longer accepts the saved sign-in."  # only known once it has tried
            return []

        def status(self):
            return {"gmail": (not state["why"], state["why"])}

    ctx = SimpleNamespace(services={"comms": Hub()})
    assert "no longer accepts" in await _read_messages(ctx, {"source": "gmail"})
    assert "couldn't check everything" in await _search_messages(ctx, {"query": "rent"})


def test_search_results_are_read_without_ads():
    from jarvis_core.adapters.services import parse_results

    page = (
        '<a class="result__a" href="https://duckduckgo.com/y.js?ad=1">Ad</a><a class="result__snippet" href="x">buy</a>'
        '<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fa.example%2Fp&amp;rut=1">No <b>snippet</b></a>'
        '<a rel="nofollow" class="result__a" href="https://b.example/">Tom &amp; Co</a><a class="result__snippet" href="x">It <b>won</b></a>')
    assert parse_results(page) == ["No snippet:  (https://a.example/p)", "Tom & Co: It won (https://b.example/)"]


async def test_the_briefing_does_not_say_no_new_email_when_gmail_is_signed_out():
    from datetime import datetime
    from types import SimpleNamespace

    from jarvis_core.briefing.collectors.comms import collect as collect_mail

    class Hub:
        why = "Google no longer accepts the saved sign-in."

        def enabled_sources(self):
            return ["gmail"]

        async def unread(self, since=None, sources=None):
            return []

        def status(self):
            return {"gmail": (not self.why, self.why)}

    hub = Hub()
    env = SimpleNamespace(services={"comms": hub}, now=lambda: datetime.now().astimezone())
    with pytest.raises(RuntimeError, match="no longer accepts"):
        await collect_mail(env, "email")
    hub.why = ""
    assert await collect_mail(env, "email") == []


def test_what_was_said_in_this_chat_needs_no_lookup():
    assert not _needs_lookup("what did I say my sister's name was?")
    assert _needs_lookup("what did I say on Monday about rent")


async def test_a_lookup_question_is_never_guessed_but_may_be_answered_from_this_chat(tmp_path):
    from jarvis_core.interfaces import TextDelta
    from tests.unit.test_skills import collect, make_agent

    guess = [TextDelta("It costs about 170 dollars.")]
    agent, _, _ = make_agent(tmp_path, tmp_path, [guess, guess])
    assert "won't guess" in await collect(agent.respond("how much does it cost?"))
    agent, _, _ = make_agent(tmp_path, tmp_path, [guess])
    agent._recent_categories.append({"web"})  # the turn before looked it up
    assert await collect(agent.respond("how much does it cost?")) == "It costs about 170 dollars."
