from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def jarvis_home(tmp_path, monkeypatch):
    """Isolate every test in its own ~/.jarvis."""
    home = tmp_path / "jarvis_home"
    monkeypatch.setenv("JARVIS_HOME", str(home))
    monkeypatch.delenv("NIM_API_KEY", raising=False)
    # The Google adapter migrates tokens from ~/.openjarvis; point that at an empty folder so tests never pick up
    # (or copy) the real sign-in on this machine.
    from jarvis_core.adapters import google

    monkeypatch.setattr(google, "_LEGACY_DIR", tmp_path / "openjarvis_legacy")
    # On a Mac with Todoist connected, tests must never find the real key (or read real to-dos).
    from jarvis_core.adapters import todoist

    monkeypatch.setattr(todoist.secrets, "get_secret", _without_todoist(todoist.secrets.get_secret))
    return home


def _without_todoist(real):
    return lambda name, **kw: None if name == "TODOIST_API_TOKEN" else real(name, **kw)


@pytest.fixture
def apps_dir(tmp_path) -> Path:
    d = tmp_path / "Applications"
    d.mkdir()
    for n in ["Google Chrome", "Spotify", "Visual Studio Code", "WhatsApp", "Notes", "Safari", "System Settings"]:
        (d / f"{n}.app").mkdir()
    return d
