from datetime import datetime, timezone
from pathlib import Path

import pytest

from jarvis_core.brain.toolselect import match_categories
from jarvis_core.errors import SkillError
from jarvis_core.skills.base import ToolContext
from jarvis_core.skills.registry import build_registry
from jarvis_core.skills.utility import convert


def ctx_at(tmp_path: Path, when: datetime) -> ToolContext:
    from jarvis_core.config import Config

    return ToolContext(cfg=Config(), home_dir=tmp_path, clock=lambda: when)


def test_conversions_are_exact_where_it_matters():
    assert convert(1, "mile", "km")[0] == pytest.approx(1.609344)
    assert convert(100, "fahrenheit", "celsius")[0] == pytest.approx(37.7778, abs=1e-3)
    assert convert(0, "C", "K")[0] == pytest.approx(273.15)
    assert convert(5, "GB", "MB")[0] == pytest.approx(5000)
    assert convert(60, "mph", "km/h")[0] == pytest.approx(96.56, abs=0.01)


def test_nonsense_conversions_say_why():
    with pytest.raises(SkillError, match="different things"):
        convert(1, "kg", "miles")
    with pytest.raises(SkillError, match="don't know the unit"):
        convert(1, "flurbs", "km")


async def test_world_time_says_ahead_or_behind(tmp_path):
    reg = build_registry()
    here = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)
    ctx = ctx_at(tmp_path, here)
    out = await reg.get("world_time").handler(ctx, {"place": "Tokyo"})
    assert out == "It's 7:00 pm today in Tokyo, 9 hours ahead of you."
    out = await reg.get("world_time").handler(ctx, {"place": "Asia/Kolkata"})
    assert "3:30 pm" in out
    with pytest.raises(SkillError):
        await reg.get("world_time").handler(ctx, {"place": "Narnia"})


async def test_date_math(tmp_path):
    reg = build_registry()
    ctx = ctx_at(tmp_path, datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc))
    h = reg.get("date_math").handler
    assert "26 days until Friday, 8 January 2027" in await h(ctx, {"until": "2027-01-08"})
    assert "Monday, 25 January 2027" in await h(ctx, {"days": 43})
    assert "since" in await h(ctx, {"until": "2026-12-01"})
    with pytest.raises(SkillError):
        await h(ctx, {"until": "someday"})


async def test_recent_files_lists_newest_first_and_skips_partial_downloads(tmp_path):
    import os

    d = tmp_path / "Downloads"
    d.mkdir()
    for i, name in enumerate(["old.pdf", "new.pdf", "half.crdownload", ".hidden"]):
        p = d / name
        p.write_text("x")
        os.utime(p, (1000 + i, 1000 + i))
    reg = build_registry()
    ctx = ctx_at(tmp_path, datetime(2026, 12, 13, tzinfo=timezone.utc))
    out = await reg.get("recent_files").handler(ctx, {})
    assert out.index("new.pdf") < out.index("old.pdf") and "crdownload" not in out and ".hidden" not in out
    assert ctx.state["card"]["kind"] == "list"


def test_the_new_tools_are_offered_for_the_questions_they_answer():
    for q in ("convert 5 miles to km", "what time is it in Tokyo", "how many days until Christmas", "what did I just download"):
        assert "utility" in match_categories(q), q
