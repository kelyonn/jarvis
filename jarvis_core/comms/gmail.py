"""Gmail: read unread mail and create *drafts*. Nothing here can send mail.

Only ``users.messages.list/get``, ``users.threads.get`` and ``users.drafts.create`` are used, and the
OAuth scope needed is ``gmail.modify`` (never ``gmail.send``).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any, Protocol

from jarvis_core.errors import SkillError
from jarvis_core.interfaces import Item

log = logging.getLogger(__name__)

API = "https://gmail.googleapis.com/gmail/v1/users/me"
DRAFT_SCOPES = ("gmail.modify", "gmail.compose")
PROMO_HINTS = ("unsubscribe", "no-reply", "noreply", "newsletter", "do-not-reply", "notifications@", "marketing")


class Session(Protocol):
    def connected(self) -> bool: ...
    def scopes(self) -> str: ...
    def request(self, method: str, url: str, **kw: Any): ...


def _headers(msg: dict[str, Any]) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in (msg.get("payload", {}).get("headers") or [])}


def _body_text(payload: dict[str, Any]) -> str:
    """Best-effort plain-text body from a Gmail message payload."""
    if not payload:
        return ""
    mime = payload.get("mimeType", "")
    data = (payload.get("body") or {}).get("data")
    if mime == "text/plain" and data:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    for part in payload.get("parts") or []:
        text = _body_text(part)
        if text:
            return text
    return ""


def parse_message(msg: dict[str, Any]) -> Item:
    h = _headers(msg)
    name, addr = parseaddr(h.get("from", ""))
    when = None
    if "date" in h:
        try:
            when = parsedate_to_datetime(h["date"])
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            when = None
    if when is None and msg.get("internalDate"):
        when = datetime.fromtimestamp(int(msg["internalDate"]) / 1000, tz=timezone.utc)
    return Item(
        "gmail", msg["id"], sender=name or addr, sender_id=addr.lower(), title=h.get("subject", "(no subject)"),
        body=(msg.get("snippet") or "").strip(), timestamp=when, thread_id=msg.get("threadId", ""),
        unread="UNREAD" in (msg.get("labelIds") or []),
        meta={"message_id": h.get("message-id", ""), "references": h.get("references", ""), "reply_to": h.get("reply-to", ""),
              "to": h.get("to", ""), "labels": msg.get("labelIds") or [], "list_unsubscribe": "list-unsubscribe" in h},
    )


def is_promotional(item: Item) -> bool:
    hay = f"{item.sender_id} {item.sender}".lower()
    return bool(item.meta.get("list_unsubscribe")) or any(h in hay for h in PROMO_HINTS)


def build_raw_message(*, to: str, subject: str, body: str, in_reply_to: str = "", references: str = "", sender: str = "") -> str:
    m = EmailMessage()
    m["To"] = to
    m["Subject"] = subject
    if sender:
        m["From"] = sender
    if in_reply_to:
        m["In-Reply-To"] = in_reply_to
        m["References"] = f"{references} {in_reply_to}".strip()
    m.set_content(body)
    return base64.urlsafe_b64encode(m.as_bytes()).decode()


def reply_subject(subject: str) -> str:
    return subject if subject.lower().startswith("re:") else f"Re: {subject}"


class GmailClient:
    name = "gmail"

    def __init__(self, session: Session) -> None:
        self.session = session
        self.disabled_reason = ""

    def check(self) -> tuple[bool, str]:
        try:
            if not self.session.connected():
                self.disabled_reason = "Gmail isn't connected (run `jarvisd setup` to sign in with Google)"
                return False, self.disabled_reason
        except Exception as e:
            self.disabled_reason = f"Gmail credentials unavailable ({e})"
            return False, self.disabled_reason
        self.disabled_reason = ""
        return True, ""

    def available(self) -> bool:
        return self.check()[0]

    def can_draft(self) -> bool:
        try:
            scopes = self.session.scopes()
        except Exception:
            return False
        return any(s in scopes for s in DRAFT_SCOPES)

    # -- sync helpers (run in a worker thread) ------------------------------------------------
    def _get(self, path: str, **params: Any) -> dict[str, Any]:
        r = self.session.request("GET", f"{API}/{path}", params=params)
        if r.status_code >= 400:
            raise SkillError(f"Gmail said {r.status_code}, sir.")
        return r.json()

    def _unread_sync(self, since: datetime | None, max_items: int) -> list[Item]:
        q = "is:unread in:inbox -category:promotions -category:social"
        if since:
            q += f" after:{int(since.timestamp())}"
        listing = self._get("messages", q=q, maxResults=max_items)
        out = []
        for ref in listing.get("messages", []):
            msg = self._get(f"messages/{ref['id']}", format="metadata",
                            metadataHeaders=["From", "Subject", "Date", "Message-ID", "References", "To", "Reply-To", "List-Unsubscribe"])
            out.append(parse_message(msg))
        return out

    def _thread_sync(self, thread_id: str, limit: int) -> list[dict[str, Any]]:
        data = self._get(f"threads/{thread_id}", format="full")
        out = []
        for msg in data.get("messages", [])[-limit:]:
            item = parse_message(msg)
            out.append({"item": item, "text": (_body_text(msg.get("payload", {})) or item.body).strip()})
        return out

    def _draft_sync(self, raw: str, thread_id: str | None) -> dict[str, Any]:
        body: dict[str, Any] = {"message": {"raw": raw}}
        if thread_id:
            body["message"]["threadId"] = thread_id
        r = self.session.request("POST", f"{API}/drafts", json=body)
        if r.status_code >= 400:
            raise SkillError(f"Gmail refused the draft ({r.status_code}), sir.")
        return r.json()

    # -- async API ---------------------------------------------------------------------------------
    async def unread(self, since: datetime | None = None, max_items: int = 15) -> list[Item]:
        return await asyncio.to_thread(self._unread_sync, since, max_items)

    async def thread(self, thread_id: str, limit: int = 6) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._thread_sync, thread_id, limit)

    async def search(self, query: str, max_items: int = 8) -> list[Item]:
        def run() -> list[Item]:
            listing = self._get("messages", q=query, maxResults=max_items)
            return [parse_message(self._get(f"messages/{r['id']}", format="metadata",
                                            metadataHeaders=["From", "Subject", "Date", "Message-ID"]))
                    for r in listing.get("messages", [])]

        return await asyncio.to_thread(run)

    async def create_draft(
        self, *, to: str, subject: str, body: str, thread_id: str | None = None, in_reply_to: str = "", references: str = ""
    ) -> dict[str, str]:
        if not self.can_draft():
            raise SkillError("Gmail drafts need the modify permission; please reconnect Google, sir.")
        raw = build_raw_message(to=to, subject=subject, body=body, in_reply_to=in_reply_to, references=references)
        res = await asyncio.to_thread(self._draft_sync, raw, thread_id)
        msg_id = (res.get("message") or {}).get("id", "")
        return {"draft_id": res.get("id", ""), "message_id": msg_id, "url": compose_url(msg_id or res.get("id", ""))}


BACKOFF_START_S = 300.0  # an account that fails is left alone for 5 minutes, then 10, 20 ... up to 6 hours
BACKOFF_MAX_S = 6 * 3600.0


class MultiGmail:
    """Several Gmail accounts behind the one :class:`GmailClient` interface. Unread mail and searches cover every account
    (each item says which one in ``meta["account"]``); a thread or reply goes back to the account it came from, and a
    brand-new email is drafted in the main account."""

    name = "gmail"

    def __init__(self, clients: dict[str, GmailClient]) -> None:
        if not clients:
            raise ValueError("MultiGmail needs at least one account")
        self.clients = clients
        self.primary = next(iter(clients))
        self._owner: dict[str, str] = {}  # thread / message id -> account label
        self.disabled_reason = ""
        self._down_until: dict[str, float] = {}  # account -> monotonic time before which it is not asked again
        self._fails: dict[str, int] = {}
        self._why: dict[str, str] = {}

    def check(self) -> tuple[bool, str]:
        results = {k: c.check() for k, c in self.clients.items()}
        if any(ok for ok, _ in results.values()):
            self.disabled_reason = ""
            return True, ""
        self.disabled_reason = "; ".join(f"{k}: {why}" for k, (_, why) in results.items())
        return False, self.disabled_reason

    @property
    def problem(self) -> str:
        """Why some (or all) accounts could not be read last time, so "no new mail" is never said about mail nobody looked at."""
        if not self._why:
            return ""
        reasons = "; ".join(dict.fromkeys(self._why.values()))
        return reasons if len(self._why) == len(self.clients) else f"{', '.join(self._why)}: {reasons}"

    def available(self) -> bool:
        return self.check()[0]

    def can_draft(self) -> bool:
        return any(c.can_draft() for c in self.clients.values())

    def _tag(self, label: str, items: list[Item]) -> list[Item]:
        for it in items:
            it.meta["account"] = label
            self._owner[it.id] = label
            if it.thread_id:
                self._owner[it.thread_id] = label
        return items

    async def _each(self, call: str, *args: Any, **kw: Any) -> list[Item]:
        async def one(label: str, c: GmailClient) -> list[Item]:
            if time.monotonic() < self._down_until.get(label, 0.0):
                return []  # failing; not asked again until its back-off ends (a dead sign-in was retried thousands of times)
            if not c.available():
                return []
            try:
                items = self._tag(label, await getattr(c, call)(*args, **kw))
                self._fails.pop(label, None)
                self._down_until.pop(label, None)
                self._why.pop(label, None)
                return items
            except Exception as e:  # noqa: BLE001 - one account being down must not hide the others
                n = self._fails[label] = self._fails.get(label, 0) + 1
                wait = min(BACKOFF_START_S * 2 ** (n - 1), BACKOFF_MAX_S)
                self._down_until[label] = time.monotonic() + wait
                self._why[label] = str(e) or e.__class__.__name__
                if n == 1:  # say it once, with what to do; the retries are quiet
                    log.warning("gmail account %s failed: %s (next try in %d min; if sign-in expired, run `jarvisd google`)",
                                label, e, wait // 60)
                else:
                    log.debug("gmail account %s still failing (%d): %s", label, n, e)
                return []

        batches = await asyncio.gather(*(one(k, c) for k, c in self.clients.items()))
        merged = [it for b in batches for it in b]
        merged.sort(key=lambda i: i.timestamp or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        return merged

    async def unread(self, since: datetime | None = None, max_items: int = 15) -> list[Item]:
        return (await self._each("unread", since, max_items))[:max_items * 2]

    async def search(self, query: str, max_items: int = 8) -> list[Item]:
        return (await self._each("search", query, max_items))[:max_items]

    async def thread(self, thread_id: str, limit: int = 6) -> list[dict[str, Any]]:
        order = [self._owner[thread_id]] if thread_id in self._owner else []
        order += [k for k in self.clients if k not in order]
        last: Exception | None = None
        for label in order:
            try:
                return await self.clients[label].thread(thread_id, limit)
            except Exception as e:  # noqa: BLE001 - not this account's thread: try the next
                last = e
        raise last or SkillError("I couldn't open that thread, sir.")

    async def create_draft(self, *, thread_id: str | None = None, account: str = "", **kw: Any) -> dict[str, str]:
        label = account if account in self.clients else self._owner.get(thread_id or "", self.primary)
        return await self.clients[label].create_draft(thread_id=thread_id, **kw)


def compose_url(message_id: str) -> str:
    return f"https://mail.google.com/mail/u/0/#drafts?compose={message_id}"
