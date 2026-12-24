from jarvis_core import cards
from jarvis_core.frontend import FakeFrontend
from jarvis_core.ipc import protocol as P


async def test_ipc_card_action_say_becomes_typed_input():
    from jarvis_core.ipc.frontend import IPCFrontend

    typed = []

    class Ev:
        def on_text_input(self, t):
            typed.append(t)

    fe = IPCFrontend.__new__(IPCFrontend)
    fe.events = Ev()
    await fe._on_control(P.Control(P.CARD_ACTION, {"kind": "say", "value": "undo that"}))
    await fe._on_control(P.Control(P.CARD_ACTION, {"kind": "url", "value": "https://example.com"}))  # the Shell handles these
    assert typed == ["undo that"]


async def test_fake_frontend_records_cards_and_ignores_empty():
    fe = FakeFrontend()
    await fe.card({})
    await fe.card(cards.clean(cards.done_card("Moved 3 files", undo=True)))
    assert len(fe.cards) == 1 and fe.cards[0]["actions"][0]["value"] == "undo that"


# ---- one card per turn ----------------------------------------------------------------------------------------------


async def test_failed_first_guess_never_shows_an_error_card(tmp_path, apps_dir):
    """"open dapp" fails, the retry works: the window gets the working card only, not an error card first."""
    from test_skills import call, collect, make_agent

    fe = FakeFrontend()
    agent, _llm, ctx = make_agent(tmp_path, apps_dir, [
        [call("open_app", {"name": "nonexistent-thing"})],
        [call("open_app", {"name": "spotify"}, "c2")],
        "Spotify is open, sir.",
    ])
    ctx.frontend = fe
    await collect(agent.respond("open the spotify thing"))
    assert not any(c.get("tone") == "error" for c in fe.cards)


async def test_error_card_is_shown_when_nothing_worked(tmp_path, apps_dir):
    from test_skills import call, collect, make_agent

    fe = FakeFrontend()
    agent, _llm, ctx = make_agent(tmp_path, apps_dir, [
        [call("open_app", {"name": "nonexistent-thing"})],
        "I couldn't find that app, sir.",
    ])
    ctx.frontend = fe
    await collect(agent.respond("open the nonexistent thing"))
    assert len(fe.cards) == 1 and fe.cards[0]["tone"] == "error"


def test_confirming_after_an_unsure_transcript_is_a_legal_state_change():
    from jarvis_core.state import ALLOWED, State

    assert State.CONFIRMING in ALLOWED[State.TRANSCRIBING]
