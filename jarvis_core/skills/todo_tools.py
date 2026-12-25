"""Your to-dos, read from Todoist. Read only: Jarvis cannot add, change or tick anything off here."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from rapidfuzz import fuzz, process

from jarvis_core import cards
from jarvis_core.adapters.todoist import Snapshot, Todo, TodoList, client
from jarvis_core.errors import SkillError
from jarvis_core.skills.base import E, S, Tool, ToolContext, ToolRegistry, obj

SPOKEN = 5  # to-dos read aloud; the card shows more
WHEN = ["any", "today", "tomorrow", "week", "overdue"]
_PAGE = "todo_page"  # what the card is showing, so "show more to-dos" can carry on


def _key(name: str) -> str:
    return " ".join(re.findall(r"\w+", name.lower().replace("'", "").replace("’", "")))


def find_list(snap: Snapshot, wanted: str) -> TodoList:
    """The list you named. Close is fine ("grocery" for Groceries), a wild guess is not."""
    want = _key(wanted)
    names = {p.id: _key(p.name) for p in snap.lists}
    for test in (lambda n: n == want, lambda n: bool(want) and n.startswith(want)):
        hits = [p for p in snap.lists if test(names[p.id])]
        if len(hits) > 1:
            raise SkillError(f"You have {len(hits)} lists like that, sir: {', '.join(p.name for p in hits[:6])}. Which one?")
        if hits:
            return hits[0]
    hit = process.extractOne(want, names, scorer=fuzz.ratio, score_cutoff=75) if want else None
    if hit is None:
        have = ", ".join(p.name for p in snap.lists[:6])
        raise SkillError(f"I couldn't find a to-do list called {wanted}, sir. You have {have}.")
    return next(p for p in snap.lists if p.id == hit[2])


def count(n: int) -> str:
    return f"{n} to-do{'' if n == 1 else 's'}"


def due_label(t: Todo, now: datetime) -> str:
    """Short, for the right-hand side of the card."""
    if t.due is None:
        return ""
    days = (t.due - now.date()).days
    if days < 0:
        return f"{-days}d late"
    clock = t.clock()
    if days == 0:
        return clock or "today"
    if days < 7:
        day = t.due.strftime("%a")
        return f"{day} {clock}" if clock else day
    return t.due.strftime("%-d %b" if t.due.year == now.year else "%-d %b %Y")


def spoken(t: Todo, now: datetime) -> str:
    if t.due is None:
        return t.title
    days = (t.due - now.date()).days
    if t.overdue(now):
        return f"{t.title}, overdue"
    at = f" at {t.clock()}" if t.at else ""
    day = "today" if days == 0 else "tomorrow" if days == 1 else t.due.strftime("%A") if days < 7 else t.due.strftime("%-d %B")
    return f"{t.title}, {day}{at}"


def pick(todos: list[Todo], when: str, now: datetime) -> list[Todo]:
    today = now.date()
    if when == "overdue":
        return [t for t in todos if t.overdue(now)]
    if when == "today":  # like Todoist's Today: what is late still needs doing today
        return [t for t in todos if t.due and t.due <= today]
    if when == "tomorrow":
        return [t for t in todos if t.due == today + timedelta(days=1)]
    if when == "week":
        return [t for t in todos if t.due and t.due < today + timedelta(days=7)]
    return todos


# ---- cards --------------------------------------------------------------------------------------------------------------


def items_card(todos: list[Todo], snap: Snapshot, heading: str, one_list: bool, seen: int, now: datetime) -> dict[str, Any]:
    """The next to-dos, when ``seen`` of them have been on a card already."""
    parents = {t.id: t.title for t in snap.todos}
    rows = []
    for t in todos[: cards.MAX_ITEMS]:
        under = [] if one_list else [snap.name_of(t.list_id)]
        if t.parent_id in parents:
            under.append(f"part of {parents[t.parent_id]}")
        if t.priority > 1:
            under.append(f"P{5 - t.priority}")
        rows.append({"title": t.title, "subtitle": " · ".join(u for u in under if u), "trailing": due_label(t, now),
                     "unread": t.overdue(now)})
    left = len(todos) - len(rows)
    note = f"{seen + 1} to {seen + len(rows)} of {seen + len(todos)}" if left or seen else ""
    acts = [cards.say(f"Show {min(left, cards.MAX_ITEMS)} more", "show more to-dos", True)] if left > 0 else []
    return {"kind": "list", "icon": "checklist", "kicker": f"Todoist · {heading}", "items": rows, "footnote": note,
            "actions": [*acts, cards.say("All lists", "show all my to-do lists")]}


def lists_card(snap: Snapshot, now: datetime) -> dict[str, Any]:
    rows = []
    for p in snap.lists:
        mine = [t for t in snap.todos if t.list_id == p.id]
        rows.append((p, mine))
    shown = rows
    if len(rows) > cards.MAX_ITEMS:  # no room for every list: the empty ones go first
        keep = {p.id for p, _ in sorted(rows, key=lambda r: -len(r[1]))[: cards.MAX_ITEMS]}
        shown = [r for r in rows if r[0].id in keep]
    late = len(pick(snap.todos, "overdue", now))
    due = len(pick(snap.todos, "today", now)) - late
    note = [f"{due} due today"] if due else []
    note += [f"{late} overdue"] if late else []
    items = [{"title": p.name, "subtitle": f"Next: {mine[0].title}" if mine else "Nothing open", "trailing": str(len(mine)),
              "unread": any(t.overdue(now) for t in mine)} for p, mine in shown]
    acts = [cards.say("Due today", "show my to-dos for today", True)] if due or late else []
    keys = [_key(p.name) for p in snap.lists]
    fullest = sorted((r for r in shown if r[1] and _key(r[0].name) and keys.count(_key(r[0].name)) == 1), key=lambda r: -len(r[1]))
    acts += [cards.say(p.name, f"show my {_key(p.name)} to-dos") for p, _ in fullest[: cards.MAX_ACTIONS - len(acts)]]
    hidden = len(rows) - len(shown)
    return {"kind": "list", "icon": "checklist", "kicker": "Todoist · all lists", "big": str(len(snap.todos)),
            "big_note": " · ".join(["open", *note]), "items": items, "actions": acts,
            "footnote": f"and {hidden} more list{'' if hidden == 1 else 's'}" if hidden else ""}


# ---- tools --------------------------------------------------------------------------------------------------------------


async def _snapshot(ctx: ToolContext) -> Snapshot:
    return await client(ctx.services).snapshot(ctx.clock())


async def _todo_lists(ctx: ToolContext, a: dict[str, Any]) -> str:
    snap, now = await _snapshot(ctx), ctx.clock()
    cards.post(ctx, lists_card(snap, now))
    if not snap.todos:
        return f"Nothing open in any of your {len(snap.lists)} to-do lists, sir."
    parts = [f"{p.name} has {n}" for p in snap.lists if (n := sum(t.list_id == p.id for t in snap.todos))]
    late = len(pick(snap.todos, "overdue", now))
    tail = f" {late} {'is' if late == 1 else 'are'} overdue." if late else ""
    empty = len(snap.lists) - len(parts)
    tail += f" {empty} more {'list is' if empty == 1 else 'lists are'} empty." if empty else ""
    return f"{count(len(snap.todos))} open: {', '.join(parts)}.{tail}"


def _heading(name: str, when: str, words: str) -> str:
    span = {"today": "today", "tomorrow": "tomorrow", "week": "next 7 days", "overdue": "overdue"}.get(when, "")
    return " · ".join(x for x in (name or ("" if span or words else "everything"), span, f"“{words}”" if words else "") if x)


async def _todo_items(ctx: ToolContext, a: dict[str, Any]) -> str:
    snap, now = await _snapshot(ctx), ctx.clock()
    when = a.get("when") or "any"
    words = str(a.get("search") or "").strip()
    chosen = find_list(snap, str(a["list"])) if str(a.get("list") or "").strip() else None
    todos = [t for t in snap.todos if chosen is None or t.list_id == chosen.id]
    todos = pick(todos, when, now)
    if words:
        todos = [t for t in todos if _key(words) in _key(t.title)]
    where = f" in {chosen.name}" if chosen else ""
    about = f" about {words}" if words else ""
    span = {"today": " for today", "tomorrow": " for tomorrow", "week": " in the next seven days", "overdue": ", overdue"}.get(when, "")
    ctx.state.pop(_PAGE, None)
    if not todos:
        if when == "overdue":
            return f"Nothing overdue{where}{about}, sir."
        return f"No open to-dos{where}{about}{span}, sir."
    ctx.state[_PAGE] = {"args": {k: a[k] for k in ("list", "when", "search") if a.get(k)},
                        "shown": {t.id for t in todos[: cards.MAX_ITEMS]}}
    cards.post(ctx, items_card(todos, snap, _heading(chosen.name if chosen else "", when, words), chosen is not None, 0, now))
    return _say(todos, now, f"{count(len(todos))}{where}{about}{span}")


async def _todo_more(ctx: ToolContext, a: dict[str, Any]) -> str:
    page = ctx.state.get(_PAGE)
    if not page:
        raise SkillError("There aren't any more to-dos to show, sir. Ask for a list first.")
    args, shown = page["args"], page["shown"]
    snap, now = await _snapshot(ctx), ctx.clock()
    chosen = find_list(snap, args["list"]) if args.get("list") else None
    when, words = args.get("when", "any"), args.get("search", "")
    todos = [t for t in pick(snap.todos, when, now) if (chosen is None or t.list_id == chosen.id) and _key(words) in _key(t.title)]
    todos = [t for t in todos if t.id not in shown]  # by id, so ticking one off meanwhile neither skips nor repeats any
    if not todos:
        ctx.state.pop(_PAGE, None)
        return "That's all of them, sir."
    cards.post(ctx, items_card(todos, snap, _heading(chosen.name if chosen else "", when, words), chosen is not None, len(shown), now))
    shown.update(t.id for t in todos[: cards.MAX_ITEMS])
    return _say(todos, now, "Next")


def _say(todos: list[Todo], now: datetime, opening: str) -> str:
    said = todos[:SPOKEN]
    rest = len(todos) - len(said)
    return f"{opening}: " + "; ".join(spoken(t, now) for t in said) + (f"; and {rest} more." if rest else ".")


def register(reg: ToolRegistry) -> None:
    ro = "Read only: Jarvis can't add, change or complete Todoist to-dos, so say so instead of making a reminder."
    reg.register(Tool(
        "todo_lists", f"All the user's to-do lists in Todoist, with how many to-dos are open in each. {ro}",
        obj(), _todo_lists, category="todos", untrusted_output=True))
    reg.register(Tool(
        "todo_items",
        "The user's to-dos from Todoist, soonest first. Use this, not reminder_list, for to-dos, tasks and what they have to do. "
        f"Every filter is optional. {ro}",
        obj({"list": S("Only this to-do list, e.g. 'Groceries'"),
             "when": E("today includes overdue; week is the next 7 days including overdue", WHEN),
             "search": S("Only to-dos containing these words")}),
        _todo_items, category="todos", untrusted_output=True))
    reg.register(Tool(
        "todo_more", "The next to-dos after the ones just shown.", obj(), _todo_more, category="todos", untrusted_output=True))
