import json

from jarvis_core.skills.apps import _bare_app_name
from jarvis_core.voice.stt import MAX_PROMPT_TERMS, build_prompt, vocabulary_terms


def test_prompt_is_a_word_list_not_a_wake_phrase():
    p = build_prompt(["Dia"])
    assert not p.lower().startswith("hey jarvis")  # Whisper repeats its prompt back on noise
    assert "Dia" in p and "Jarvis" in p


def test_prompt_is_capped_and_deduplicated():
    p = build_prompt([f"App{i}" for i in range(200)] + ["Jarvis", "Jarvis"])
    assert p.count(",") + 1 <= MAX_PROMPT_TERMS
    assert p.count("Jarvis") == 1


def test_vocabulary_comes_from_apps_you_really_opened(tmp_path):
    log = tmp_path / "audit.log"
    rows = [
        {"kind": "tool", "tool": "open_app", "args": {"name": "dia"}, "ok": True, "result": "Opened Dia."},
        {"kind": "tool", "tool": "open_app", "args": {"name": "dia"}, "ok": True, "result": "Opened Dia."},
        {"kind": "tool", "tool": "open_app", "args": {"name": "dapp"}, "ok": False, "result": "Error: no"},
        {"kind": "tool", "tool": "quit_app", "args": {"name": "Spotify"}, "ok": True, "result": "Asked Spotify to quit."},
        {"kind": "tool", "tool": "web_search", "args": {"query": "x"}, "ok": True, "result": "y"},
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    assert vocabulary_terms(log) == ["Dia", "Spotify"]  # most used first; failures and other tools ignored


def test_vocabulary_survives_a_missing_log(tmp_path):
    assert vocabulary_terms(tmp_path / "nope.log") == []


def test_app_names_lose_spoken_filler():
    assert _bare_app_name("dia the browser") == "dia"
    assert _bare_app_name("Spotify app") == "Spotify"
    assert _bare_app_name("youtube on my browser") == "youtube"
    assert _bare_app_name("Visual Studio Code") == "Visual Studio Code"
