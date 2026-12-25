"""To-dos due today or overdue, from Todoist."""

from __future__ import annotations

from dataclasses import dataclass

from jarvis_core.adapters.todoist import NotConnected, client
from jarvis_core.briefing.env import Env

NAMED = 5  # how many are named; the rest are counted, and named in the next update


@dataclass(frozen=True)
class DueTodo:
    id: str
    title: str
    overdue: bool
    clock: str = ""  # "5:00 pm" when it is due at a time


async def collect(env: Env) -> list[DueTodo]:
    now = env.now()
    try:
        snap = await client(env.services).snapshot(now)
    except NotConnected:
        return []  # Todoist is optional
    return [DueTodo(t.id, t.title, t.overdue(now), t.clock())
            for t in snap.todos if t.due and t.due <= now.date()]


def describe(items: list[DueTodo]) -> str:
    if not items:
        return ""
    late = sum(i.overdue for i in items)
    today = len(items) - late
    counts = [f"{today} due today"] if today else []
    counts += [f"{late} overdue"] if late else []
    named = "; ".join(i.title + (" (overdue)" if i.overdue else f" at {i.clock}" if i.clock else "") for i in items[:NAMED])
    more = f"; and {len(items) - NAMED} more" if len(items) > NAMED else ""
    return f"To-dos: {' and '.join(counts)}: {named}{more}."
