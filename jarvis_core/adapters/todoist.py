"""Read-only Todoist: every list and every open to-do, through Todoist's own API (it works on the free plan).

The API key lives in the Keychain (``jarvisd todoist-setup``). This module only ever sends GET requests, so nothing here can
add, change or complete a to-do.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from typing import Any

import httpx

from jarvis_core import secrets
from jarvis_core.errors import SkillError

log = logging.getLogger(__name__)

API = "https://api.todoist.com/api/v1"
SECRET = "TODOIST_API_TOKEN"
KEY_PAGE = "https://app.todoist.com/app/settings/integrations"
PAGE_SIZE = 200  # the most Todoist returns at once
MAX_PAGES = 25
CACHE_S = 30.0  # long enough for "show my to-dos" then a button, short enough that a tick on your phone shows up


class TodoistError(SkillError):
    """Todoist could not be read; the message is safe to speak."""


class NotConnected(TodoistError):
    def __init__(self) -> None:
        super().__init__("Todoist isn't connected yet, sir. Run jarvisd todoist-setup in Terminal.")


@dataclass(frozen=True)
class TodoList:
    id: str
    name: str
    inbox: bool = False


@dataclass(frozen=True)
class Todo:
    id: str
    title: str
    list_id: str
    due: date | None = None
    at: datetime | None = None  # set when it is due at a time, in your time zone
    priority: int = 1  # as the API has it: 4 is what the Todoist app calls p1
    parent_id: str = ""
    order: int = 0

    def overdue(self, now: datetime) -> bool:
        """Same rule as Todoist: late once the day has passed, or the time has if it has one."""
        if self.at is not None:
            return self.at < now
        return self.due is not None and self.due < now.date()

    def clock(self) -> str:
        """ "5:00 pm", or nothing when it is due any time that day."""
        return self.at.strftime("%-I:%M %p").lower() if self.at else ""

    def sort_key(self) -> tuple:
        """Soonest first, no date last; then the most important; then your own order."""
        return (self.due or date.max, self.at.timestamp() if self.at else float("inf"), -self.priority, self.order)


@dataclass(frozen=True)
class Snapshot:
    lists: list[TodoList]
    todos: list[Todo]

    def name_of(self, list_id: str) -> str:
        return next((p.name for p in self.lists if p.id == list_id), "")


_LINK = re.compile(r"!?\[([^\]]+)\]\([^)]*\)")
_MARKS = re.compile(r"\*\*|__|~~|`")


def plain(text: str) -> str:
    """A to-do's text without its Markdown, for reading aloud and for the card."""
    text = _MARKS.sub("", _LINK.sub(r"\1", text))
    text = re.sub(r"(?<!\w)[*_](\S(?:[^*_]*\S)?)[*_](?!\w)", r"\1", text)
    return " ".join(text.split()).removeprefix("* ").strip()  # a leading "* " makes a to-do that cannot be ticked


def parse_due(due: Any, tz: tzinfo | None) -> tuple[date | None, datetime | None]:
    """Todoist sends a day, a local time with no zone, or a UTC time ending in Z."""
    raw = str(due.get("date") or "") if isinstance(due, dict) else ""
    if not raw:
        return None, None
    try:
        if "T" not in raw:
            return date.fromisoformat(raw), None
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        log.warning("unreadable Todoist due date")
        return None, None
    when = when.astimezone(tz) if when.tzinfo else when.replace(tzinfo=tz)
    return when.date(), when


def parse(projects: list[dict[str, Any]], tasks: list[dict[str, Any]], tz: tzinfo | None) -> Snapshot:
    rows = [p for p in projects if not p.get("is_archived") and not p.get("is_deleted")]
    rows.sort(key=lambda p: (not p.get("inbox_project"), p.get("child_order") or 0))
    lists = [TodoList(str(p["id"]), str(p.get("name") or "Untitled"), bool(p.get("inbox_project"))) for p in rows]
    todos = []
    for t in tasks:
        title = plain(str(t.get("content") or ""))
        if not title or t.get("checked") or t.get("is_deleted"):
            continue
        day, at = parse_due(t.get("due"), tz)
        todos.append(Todo(str(t["id"]), title, str(t.get("project_id") or ""), day, at, int(t.get("priority") or 1),
                          str(t.get("parent_id") or ""), int(t.get("child_order") or 0)))
    todos.sort(key=Todo.sort_key)
    return Snapshot(lists, todos)


class Todoist:
    def __init__(self, token: Callable[[], str | None] | None = None, http: httpx.AsyncClient | None = None) -> None:
        self._token = token or (lambda: secrets.get_secret(SECRET))
        self._http = http
        self._cached: tuple[float, str, Snapshot] | None = None

    def connected(self) -> bool:
        return bool(self._token())

    async def snapshot(self, now: datetime) -> Snapshot:
        """Every open to-do and the lists they are in."""
        token = await asyncio.to_thread(self._token)
        if not token:
            self._cached = None
            raise NotConnected()
        if self._cached and self._cached[1] == token and time.monotonic() - self._cached[0] < CACHE_S:
            return self._cached[2]
        own = self._http is None
        http = self._http or httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0))
        try:
            projects, tasks = await asyncio.gather(self._all(http, token, "projects"), self._all(http, token, "tasks"))
        finally:
            if own:
                await http.aclose()
        snap = parse(projects, tasks, now.tzinfo)
        self._cached = (time.monotonic(), token, snap)
        return snap

    async def _all(self, http: httpx.AsyncClient, token: str, what: str) -> list[dict[str, Any]]:
        """Every page of ``/projects`` or ``/tasks``. An item can move between pages while we read, so keep one of each."""
        found: dict[str, dict[str, Any]] = {}
        cursor = ""
        for _ in range(MAX_PAGES):
            params: dict[str, Any] = {"limit": PAGE_SIZE}
            if cursor:
                params["cursor"] = cursor
            data = await self._get(http, token, what, params)
            for row in data.get("results") or []:
                if isinstance(row, dict) and row.get("id"):
                    found[str(row["id"])] = row
            cursor = data.get("next_cursor") or ""
            if not cursor:
                return list(found.values())
        # Never pass off part of the list as all of it.
        raise TodoistError("You have more to-dos in Todoist than I can read, sir.")

    async def _get(self, http: httpx.AsyncClient, token: str, what: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            r = await http.get(f"{API}/{what}", params=params, headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as e:
            log.warning("todoist %s failed: %s", what, type(e).__name__)
            raise TodoistError("I couldn't reach Todoist, sir.") from e
        if r.status_code in (401, 403):
            raise TodoistError("Todoist didn't accept its key, sir. Run jarvisd todoist-setup in Terminal to enter it again.")
        if r.status_code == 429:
            raise TodoistError("Todoist is asking me to slow down, sir. Try again in a few minutes.")
        if r.status_code != 200:
            log.warning("todoist %s answered %s", what, r.status_code)
            raise TodoistError("Todoist isn't answering properly just now, sir.")
        try:
            data = r.json()
        except ValueError as e:
            raise TodoistError("Todoist sent something I couldn't read, sir.") from e
        return data if isinstance(data, dict) else {}


def client(services: dict[str, Any]) -> Todoist:
    """The one shared client, so the tools and the briefing use the same short cache."""
    found = services.get("todoist")
    if found is None:
        found = services["todoist"] = Todoist()
    return found
