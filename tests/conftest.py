from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest

# Programs that act on the real Mac. A test that reaches one opened Calendar and Weather on screen; it must use a FakeRunner.
_REAL_MAC = {"open", "osascript", "shortcuts", "pkill", "killall", "pmset", "networksetup", "say", "screencapture"}


@pytest.fixture(autouse=True)
def no_real_mac(monkeypatch):
    """Refuse to run anything that would touch this Mac, and fail the test even if the code under test hid the error."""
    hits: list[str] = []

    def check(argv) -> None:
        argv = [str(a) for a in (argv if isinstance(argv, (list, tuple)) else [argv])]
        if argv and Path(argv[0]).name in _REAL_MAC:
            hits.append(" ".join(argv)[:160])
            raise FileNotFoundError(f"tests may not run {argv[0]}")

    real_exec, real_init = asyncio.create_subprocess_exec, subprocess.Popen.__init__

    async def guarded_exec(*argv, **kw):
        check(argv)
        return await real_exec(*argv, **kw)

    def guarded_init(self, args, *a, **kw):
        check(args)
        real_init(self, args, *a, **kw)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", guarded_exec)
    monkeypatch.setattr(subprocess.Popen, "__init__", guarded_init)
    yield
    assert not hits, f"this test tried to control the real Mac: {hits}"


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
