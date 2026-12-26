"""Long-term conversation memory, kept by Since: a small service on this Mac that holds every dated exchange.

:class:`SQLiteMemory` still owns the facts, and answers alone whenever Since is off or down. Everything Since must be told
goes through an outbox table inside ``memory.db`` first, in order, so an outage loses nothing and a forget that happens
during one is still carried out.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from jarvis_core import paths
from jarvis_core.interfaces import Fact
from jarvis_core.logging_setup import redact
from jarvis_core.memory.extractor import _FORGET
from jarvis_core.memory.store import EPISODE_RE, SQLiteMemory, forget_items

log = logging.getLogger(__name__)

RECALL_TIMEOUT_S = 0.4  # it is on this Mac and answers in milliseconds; you must never wait on it to be spoken to
SYNC_EVERY_S = 60  # picks up what the Memory window and ``jarvisd forget`` queued
_RESULT_LINE = re.compile(r"^(?P<title>.*?): (?P<snippet>.*) \((?P<url>https?://\S+)\)$")


def token_file() -> Path:
    return paths.sub("since") / "token"


def local_tz() -> str:
    from jarvis_core.setup_wizard import detect_timezone

    return detect_timezone("UTC")


def web_sources(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The pages ``web_search`` returned in the latest turn, read back from the conversation."""
    start = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=0)
    turn = messages[start:]
    searches = {c.get("id") for m in turn for c in m.get("tool_calls") or [] if (c.get("function") or {}).get("name") == "web_search"}
    out: dict[str, dict[str, str]] = {}
    for m in turn:
        if m.get("role") == "tool" and m.get("tool_call_id") in searches:
            for line in str(m.get("content") or "").splitlines():
                if (hit := _RESULT_LINE.match(line.strip())) and len(hit["url"]) <= 2000:
                    out[hit["url"]] = {"url": hit["url"], "title": hit["title"][:500], "snippet": hit["snippet"][:4000]}
    return list(out.values())[:30]


class Since:
    def __init__(self, memory: SQLiteMemory, url: str, token: str, *, history=None, session_gap_s: float = 3600.0,
                 transport: httpx.BaseTransport | None = None, clock=time.time) -> None:
        if urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("memory.since_url must be on this Mac: it receives your private conversations")
        self.memory, self.history, self.session_gap_s, self._clock = memory, history, session_gap_s, clock
        self._http = httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=10, trust_env=False, transport=transport)
        self._sync_lock = threading.Lock()
        self._session, self._last_turn = "", 0.0
        self._tz = local_tz()
        self._recalled: tuple[str, str] = ("", "")
        self._task: asyncio.Task | None = None
        self.skip_turn = False  # set by the forget tool: this turn names what was just forgotten, even if you only said "yes"

    def _post(self, path: str, body: dict[str, Any], **kw) -> dict[str, Any]:
        r = self._http.post(f"/api/{path}", json=body, **kw)
        r.raise_for_status()
        return r.json()

    # ------------------------------------------------------------------ telling Since

    async def on_turn_done(self, user_text: str, reply: str) -> None:
        sources = web_sources(self.history.messages()) if self.history is not None else []
        user, said = redact(user_text).strip(), redact(reply).strip()
        skip, self.skip_turn = self.skip_turn, False
        if skip or not user or not said or _FORGET.search(user):
            return  # "Forgotten: your locker code is ..." must not itself be remembered
        now = self._clock()
        if not self._session or now - self._last_turn > self.session_gap_s:
            self._session = f"jarvis-{uuid.uuid4().hex}"
        self._last_turn = now
        self.memory.queue_since("turns", {
            "sessionId": self._session, "turnId": uuid.uuid4().hex, "at": int(now * 1000), "tz": self._tz,
            "user": user[:8000], "assistant": said[:20000], "sources": sources})
        await self.sync()

    async def sync(self) -> bool:
        """Deliver what is waiting, oldest first. True when nothing is left."""
        return await asyncio.to_thread(self._sync)

    def _sync(self) -> bool:
        with self._sync_lock:
            while (item := self.memory.next_for_since()) is not None:
                seq, op, body = item
                try:
                    self._post(op, body)
                except httpx.HTTPStatusError as e:
                    if e.response.status_code not in (400, 409):
                        log.warning("Since refused an update (%s); it will be tried again", e.response.status_code)
                        return False
                    log.error("Since can never accept this %s update (%s); skipping it", op, e.response.status_code)
                except (httpx.HTTPError, ValueError) as e:
                    log.debug("Since is not reachable (%s)", type(e).__name__)
                    return False
                self.memory.done_for_since(seq)
            return True

    async def on_ready(self) -> None:
        async def loop() -> None:
            while True:
                try:
                    await self.sync()
                except Exception:  # noqa: BLE001 - keep trying: a queued forget must not be stranded
                    log.warning("could not update Since", exc_info=True)
                await asyncio.sleep(SYNC_EVERY_S)

        self._task = asyncio.create_task(loop(), name="since-sync")

    # ------------------------------------------------------------------ asking Since

    async def prefetch(self, user_text: str) -> None:
        """Look up what this message refers to, before the (synchronous) prompt is built. Slow or down means no extra memory."""
        self._recalled = ("", "")
        try:
            r = await asyncio.wait_for(asyncio.to_thread(
                self._post, "recall", {"text": user_text[:8000], "tz": self._tz, "sessionId": self._session}, timeout=RECALL_TIMEOUT_S), RECALL_TIMEOUT_S)
        except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
            return
        if r.get("recalled"):
            check = "\nThey are asking whether this still holds: check with web_search before you say so." if r.get("needsVerification") else ""
            self._recalled = (user_text, f"Earlier conversations, as said on those dates (not necessarily true today):\n{r['memory']}{check}")

    def recalled(self, user_text: str) -> str:
        return self._recalled[1] if self._recalled[0] == user_text else ""

    async def episodes(self, query: str, since: float) -> list[Fact]:
        """Past exchanges in the same shape as the local ones: best first for a query, else newest first. Empty if Since can't say."""
        try:
            r = await asyncio.to_thread(self._post, "search", {"query": query[:500], "from": int(since * 1000), "limit": 5 if query else 500}, timeout=2.0)
        except (httpx.HTTPError, ValueError):
            return []
        cut = (300, 600) if query else (100, 100)
        found = [Fact(kind="episode", created_at=t["at"] / 1000, text=episode_text(t["at"] / 1000, t["user"][:cut[0]], t["assistant"][:cut[1]])) for t in r["turns"]]
        return found if query else found[::-1]

    def would_forget(self, facts: list[Fact], about: str) -> int | None:
        """How many past exchanges forgetting these would take. None when Since can't say."""
        try:
            return self._post("forget", {"dryRun": True, "items": forget_items(facts, about)}, timeout=RECALL_TIMEOUT_S)["wouldForget"]
        except (httpx.HTTPError, ValueError, KeyError):
            return None

    def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
        self._http.close()


def episode_text(at: float, user: str, said: str) -> str:
    return f"[{time.strftime('%a %d %b, %H:%M', time.localtime(at))}] You said: {user} | I replied: {said}"


# ---------------------------------------------------------------------- history from before Since


def past_turns(memory: SQLiteMemory, transcripts: Path) -> tuple[list[dict[str, Any]], int]:
    """Every exchange on record: whole transcripts where they exist, the one-line notes for older days. Also returns how many
    transcript turns were left out because their note is gone: a deleted note means you asked Jarvis to forget it."""
    notes = [(e.created_at, m["user"].strip(), m["said"].strip()) for e in memory.list("episode") if (m := EPISODE_RE.match(e.text))]
    turns, skipped, used = [], 0, set()
    first_note = min((n[0] for n in notes), default=float("inf"))
    for f in sorted(transcripts.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
                at, user, said = float(rec["ts"]), str(rec["user"]).strip(), str(rec["jarvis"]).strip()
            except (ValueError, KeyError, TypeError):
                continue
            if not user or not said or _FORGET.search(user) or said.startswith("Forgotten"):
                continue
            mine = {i for i, n in enumerate(notes) if abs(n[0] - at) < 120 and user.startswith(n[1])}
            used |= mine
            if not mine and len(user.split()) >= 3 and at >= first_note:
                skipped += 1
                continue
            turns.append((at, user, said))
    turns += [n for i, n in enumerate(notes) if i not in used and n[1] and n[2]]
    out, session, last = [], "", float("-inf")
    for at, user, said in sorted(turns):
        if at - last > 3600:
            session = f"jarvis-past-{int(at)}"
        last = at
        turn_id = "past-" + hashlib.sha1(f"{at}|{user}|{said}".encode()).hexdigest()[:24]
        out.append({"sessionId": session, "turnId": turn_id, "at": int(at * 1000), "tz": local_tz(), "user": user[:8000], "assistant": said[:20000]})
    return out, skipped


def import_history(since: Since, transcripts: Path | None = None) -> tuple[int, int]:
    """Copy past exchanges into Since, once, before live recording starts. Safe to run again if it fails part-way."""
    if since.memory.since_enabled():
        raise RuntimeError("live recording has already started, so importing now would store recent turns twice")
    turns, skipped = past_turns(since.memory, transcripts or paths.transcripts_dir())
    for t in turns:
        since._post("turns", t)
    since.memory.enable_since()
    return len(turns), skipped
