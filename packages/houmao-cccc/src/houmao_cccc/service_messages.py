"""Native visibility checks, chat projections and durable send reconciliation."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from houmao_cccc.client import ProviderError
from houmao_cccc.native import NativeDaemon
from houmao_cccc.service_config import AuthenticatedClient, Binding
from houmao_cccc.service_protocol import invalid
from houmao_cccc.service_store import ServiceStore, caller_scope, digest, group_scope, registration

Data = dict[str, Any]


def fits(result: Data, args: Data, count: int = 0) -> bool:
    """Check the full compact wire envelope and the client's projection reserves."""
    size = len(
        json.dumps(
            {"ok": True, "result": result}, ensure_ascii=False, separators=(",", ":")
        ).encode()
    )
    return bool(
        size
        + args.get("response_overhead_bytes", 0)
        + count * args.get("per_event_overhead_bytes", 0)
        <= args.get("max_bytes", 262144)
    )


def generation(actor: Data) -> str:
    """Use the native generation convention for pre-UUID records."""
    return str(actor.get("generation") or "legacy:" + actor["created_at"])


def header(event: Data) -> Data:
    """Expose a bounded header for an immutable event."""
    data = event["data"]
    return dict(
        event_id=event["id"],
        sender=event["by"],
        timestamp=event["ts"],
        mode=data["message_mode"],
        body_bytes=len(data["text"].encode()),
    )


def projected(event: Data) -> Data:
    """Keep native provenance and content but exclude runtime and private fields."""
    data = event["data"]
    return {
        **{k: event[k] for k in ("id", "group_id", "ts", "kind", "by")},
        "data": {k: data[k] for k in ("message_mode", "to", "text", "reply_to") if k in data},
    }


@dataclass(frozen=True, slots=True)
class Messages:
    """Handle one request inside the coordinator's registration lock."""

    store: ServiceStore
    native: NativeDaemon
    client: AuthenticatedClient

    @property
    def binding(self) -> Binding:
        """Return the selected registration."""
        return self.client.binding

    @property
    def scope(self) -> str:
        """Identify the bound registration."""
        return registration(self.binding)

    @property
    def db(self) -> sqlite3.Connection:
        """Use the one active coordinator database."""
        return self.store.db

    @property
    def actor(self) -> str:
        """Select the verified Actor for IPC."""
        return self.binding.actor_id

    @property
    def group(self) -> str:
        """Select the pinned native Group."""
        return self.binding.group_id

    async def verify(self) -> Data:
        """Reject stale bindings before exposing private data or submitting work."""
        return await self.native.verify(
            self.group, self.binding.group_generation, self.actor, self.binding.actor_generation
        )

    async def call(self, op: str, **args: Any) -> Data:
        """Select the immutable group for a bounded native request."""
        return await self.native.call(op, {"group_id": self.group, **args})

    async def members(self) -> dict[str, Data]:
        """Read visible membership for generation checks and recipient resolution."""
        result = await self.call("actor_list", by=self.actor)
        return {a["id"]: a for a in result["actors"] if not a.get("internal_kind")}

    async def exact(self, event_id: str, *, mail: bool | None = None) -> Data:
        """Require the exact full ID in the current Actor's authorized history."""
        if not event_id:
            raise invalid()
        result = await self.call(
            "message_history", actor_id=self.actor, by=self.actor, event_id=event_id
        )
        items = result.get("messages", [])
        if len(items) != 1:
            raise ProviderError("event_not_found", 404)
        item: Data = items[0]
        if (
            item.get("group_id") != self.group
            or item.get("id") != event_id
            or item.get("kind") != "chat.message"
            or (mail is not None and (item["data"].get("message_mode") == "mail") != mail)
        ):
            raise ProviderError("event_not_found", 404)
        return item

    async def history(self, args: Data, *, mail: bool = False) -> Data:
        """Return bounded Actor-visible rows without consuming the inbox."""
        if "event_id" in args:
            page: Data = {
                "messages": [await self.exact(args["event_id"], mail=mail)],
                "has_more": False,
            }
        else:
            limit = args.get("limit", 50)
            before = args.get("before_event_id") or args.get("cursor")
            visible: list[Data] = []
            for _ in range(64):
                filters: Data = {"limit": limit if mail else max(limit, 10)}
                if before:
                    filters["before_event_id"] = before
                if mail:
                    filters["mode"] = "mail"
                native = await self.call(
                    "message_history", actor_id=self.actor, by=self.actor, **filters
                )
                events = native["messages"]
                if native["has_more"] and (not events or events[-1]["id"] == before):
                    raise ProviderError("cursor_stale", 409)
                for event in events:
                    if event["kind"] != "chat.message" or event["group_id"] != self.group:
                        raise ProviderError("receiver_incompatible")
                    if (event["data"]["message_mode"] == "mail") == mail:
                        visible.append(event)
                if len(visible) >= limit or not native["has_more"]:
                    page = {
                        "messages": visible[:limit],
                        "has_more": len(visible) > limit or native["has_more"],
                    }
                    break
                before = events[-1]["id"]
            else:
                raise ProviderError("history_event_unenumerable", 422)
        rows = [projected(e) for e in page["messages"]]
        result = {"messages": rows, "has_more": page["has_more"]}
        while not fits(result, args, len(rows)):
            if len(rows) <= 1:
                raise ProviderError("content_limit", 422)
            rows.pop()
            result["has_more"] = True
        return result

    async def enroll(self) -> None:
        """Start new inboxes after the current native ledger boundary."""
        state = self.store.one("SELECT owner FROM registrations WHERE scope=?", self.scope)
        if state:
            if state["owner"] != self.binding.agent_id:
                raise ProviderError("stale_binding", 409)
            return
        latest = await self.call("ledger_search", kind="all", limit=1)
        if not latest["events"]:
            raise ProviderError("receiver_incompatible")
        with self.db:
            self.db.execute(
                "INSERT INTO registrations(scope,owner,anchor) VALUES(?,?,?)",
                (self.scope, self.binding.agent_id, latest["events"][-1]["id"]),
            )

    async def sync(self) -> None:
        """Advance the inbox in append order, stopping at gaps or oversized pages."""
        anchor = self.store.state(self.scope)["anchor"]
        for _ in range(64):
            try:
                page = await self.call("ledger_search", kind="all", after=anchor, limit=100)
            except ProviderError as exc:
                if exc.code in {"event_not_found", "invalid_args", "native_operation_failed"}:
                    raise ProviderError("cursor_stale", 409) from None
                raise
            if not page["events"]:
                if page["has_more"]:
                    raise ProviderError("cursor_stale", 409)
                return
            seen = {anchor}
            incoming = []
            mail = ""
            for event in page["events"]:
                if event["group_id"] != self.group or not event["id"] or event["id"] in seen:
                    raise ProviderError("cursor_stale", 409)
                anchor = event["id"]
                seen.add(anchor)
                if event["kind"] != "chat.message" or event["by"] == self.actor:
                    continue
                data = event["data"]
                if self.actor not in data["to"] and "@all" not in data["to"]:
                    if not set(data["to"]) & {"@foreman", "@peers"}:
                        continue
                    try:
                        await self.exact(anchor)
                    except ProviderError as exc:
                        if exc.code == "event_not_found":
                            continue
                        raise
                if data["message_mode"] == "mail":
                    mail = anchor
                elif data["message_mode"] in ("send", "request_reply"):
                    incoming.append((self.scope, anchor))
            await self.verify()
            with self.db:
                added = self.db.executemany(
                    "INSERT OR IGNORE INTO inbox(scope,event) VALUES(?,?)", incoming
                ).rowcount
                self.db.execute(
                    """UPDATE registrations SET anchor=?,revision=revision+?,
                    mail_pending=CASE WHEN ?='' THEN mail_pending ELSE ? END WHERE scope=?""",
                    (anchor, added, mail, mail, self.scope),
                )
            if not page["has_more"]:
                return
        raise ProviderError("receiver_unavailable", 503, True)

    def snapshot(self) -> Data:
        """Return a count with a stable high watermark, including read entries."""
        row = self.store.state(self.scope)
        count, mark = self.db.execute(
            "SELECT count(*) FILTER(WHERE acknowledged=0),coalesce(max(seq),0) FROM inbox WHERE scope=?",
            (self.scope,),
        ).fetchone()
        return dict(
            unread_count=count,
            watermark=mark,
            revision=row["revision"],
            covered_watermark=row["covered"],
            retry_pending=bool(row["retry"]),
        )

    async def inbox(self, args: Data) -> Data:
        """Skip newly acknowledged copies while preserving the initial upper boundary."""
        snap = self.snapshot()
        after, upper = 0, snap["watermark"]
        if "cursor" in args:
            after, upper = self.store.resolve(self.client, "inbox", args["cursor"])
        limit = args.get("limit", 10)
        rows = self.db.execute(
            "SELECT seq,event FROM inbox WHERE scope=? AND seq>? AND seq<=? AND acknowledged=0 ORDER BY seq LIMIT ?",
            (self.scope, after, upper, limit + 1),
        ).fetchall()
        items: list[Data] = []
        result: Data = dict(
            messages=items, unread_count=snap["unread_count"], has_more=False, cursor=None
        )
        for row in rows[:limit]:
            event = await self.exact(row["event"], mail=False)
            items.append(header(event))
            if not fits({**result, "cursor": "x" * 32}, args, len(items)):
                items.pop()
                if not items:
                    raise ProviderError("content_limit", 422)
                break
        if len(rows) > len(items):
            result.update(
                has_more=True,
                cursor=self.store.issue(self.client, "inbox", [rows[len(items) - 1]["seq"], upper]),
            )
        return result

    async def details(self, args: Data) -> Data:
        """Split immutable content only at valid code point boundaries."""
        event_id = args.get("event_id", "")
        start = 0
        if "cursor" in args:
            selected, start = self.store.resolve(self.client, "details", args["cursor"])
            if selected != event_id:
                raise ProviderError("inbox_cursor_conflict", 409)
        event = await self.exact(event_id, mail=False)
        text = event["data"]["text"]
        result = header(event)
        addressed = self.store.one(
            "SELECT 1 FROM inbox WHERE scope=? AND event=?", self.scope, event_id
        )
        result.update(
            reply_to=event["data"].get("reply_to"),
            cursor=None,
            complete=True,
            text=text[start:],
            receipt="x" * 32 if addressed else None,
        )
        if fits(result, args):
            if addressed:
                result["receipt"] = self.store.issue(self.client, "ack", event_id)
                with self.db:
                    self.db.execute(
                        "UPDATE inbox SET retrieved=1 WHERE scope=? AND event=?",
                        (self.scope, event_id),
                    )
            return result
        result.update(complete=False, receipt=None, cursor="x" * 32)
        lo, hi = start, len(text)
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            result["text"] = text[start:mid]
            if fits(result, args):
                lo = mid
            else:
                hi = mid
        if lo == start:
            raise ProviderError("content_limit", 422)
        result.update(
            text=text[start:lo], cursor=self.store.issue(self.client, "details", [event_id, lo])
        )
        return result

    async def acknowledge(self, args: Data) -> Data:
        """Acknowledge one addressed copy, independently of Mail and presentation."""
        if ("receipt" in args) == ("event_id" in args):
            raise invalid()
        event = args.get("event_id") or self.store.resolve(self.client, "ack", args["receipt"])
        await self.exact(event, mail=False)
        if not self.store.one("SELECT 1 FROM inbox WHERE scope=? AND event=?", self.scope, event):
            raise ProviderError("message_not_addressed", 403)
        with self.db:
            if self.db.execute(
                "UPDATE inbox SET acknowledged=1 WHERE scope=? AND event=? AND acknowledged=0",
                (self.scope, event),
            ).rowcount:
                self.db.execute(
                    "UPDATE registrations SET revision=revision+1 WHERE scope=?", (self.scope,)
                )
        return {"event_id": event, "acknowledged": True}

    async def _audience(self, op: str, args: Data) -> dict[str, str]:
        """Resolve selectors once and freeze concrete registration generations."""
        targets = args.get("to")
        if op.endswith(".reply"):
            parent = await self.exact(args.get("event_id", ""), mail=op == "mail.reply")
            targets = [parent["by"]]
        if not targets:
            raise invalid()
        if len(targets) > 1 and any(name.startswith("@") or name == "user" for name in targets):
            raise ProviderError("invalid_recipient", 422)
        actors = await self.members()
        selected: dict[str, str] = {}
        for name in targets:
            if name == "user" and len(targets) == 1 and op.startswith("chat."):
                return {"user": "user"}
            if name in actors:
                selected[name] = generation(actors[name])
            elif name in ("@all", "@peers", "@foreman") and op == "chat.send":
                if args.get("mode") == "request_reply" and name != "@foreman":
                    raise ProviderError("invalid_recipient", 422)
                for key, a in actors.items():
                    if key != self.actor and (
                        name == "@all" or (name == "@foreman") == (a.get("role") == "foreman")
                    ):
                        selected[key] = generation(a)
            else:
                raise ProviderError("invalid_recipient", 422)
        if not selected or len(selected) > 100:
            raise ProviderError("invalid_recipient", 422)
        return selected

    async def _confirm(self, op_id: str, event: Data, meta: Data) -> bool:
        """Match original evidence before returning or reconstructing a receipt."""
        data = event["data"]
        audience = meta["audience"]
        if (
            event["by"] != self.actor
            or event["group_id"] != self.group
            or event["kind"] != "chat.message"
            or data.get("client_id") != meta["key"]
            or data.get("message_mode") != meta["mode"]
            or data.get("reply_to") != meta["parent"]
            or digest(data.get("text")) != meta["text"]
            or sorted(data.get("to", [])) != sorted(audience)
        ):
            return False
        await self.verify()
        actors = await self.members()
        if any(
            key != "user" and (key not in actors or generation(actors[key]) != value)
            for key, value in audience.items()
        ):
            return False
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO audience VALUES (?,?,?,?)",
                (group_scope(self.binding), event["id"], self.scope, json.dumps(audience)),
            )
            self.store.finish(self.client, op_id, {"event_id": event["id"]})
        return True

    async def send(self, op: str, args: Data) -> Data:
        """Submit one mutation or return its existing scoped decision."""
        op_id = args["operation_id"]
        mode = "mail" if op.startswith("mail.") else args.get("mode", "send")
        if not args.get("text") or mode not in (
            {"mail"} if op.startswith("mail.") else {"send", "request_reply"}
        ):
            raise invalid()
        previous = self.store.operation(self.client, op_id)
        if previous:
            if previous["action"] != op or previous["fingerprint"] != digest(args):
                raise ProviderError("operation_conflict", 409)
            if previous["status"] != "confirmed":
                raise ProviderError("operation_pending", 409, outcome="unknown")
            event = await self.exact(json.loads(previous["result"])["event_id"])
            return dict(stored=True, duplicate=True, consumed=False, event=projected(event))
        audience = await self._audience(op, args)
        key = "hm_" + digest([caller_scope(self.client), op_id])
        meta = dict(
            key=key,
            mode=mode,
            parent=args.get("event_id"),
            text=digest(args["text"]),
            audience=audience,
        )
        body = dict(
            text=args["text"], by=self.actor, to=list(audience), message_mode=mode, client_id=key
        )
        if meta["parent"]:
            body["reply_to"] = meta["parent"]
        await self.verify()
        if audience != await self._audience(op, args):
            raise ProviderError("registration_changed", 409)
        self.store.reserve(self.client, op, args, meta)
        try:
            result = await self.call("reply" if meta["parent"] else "message_send", **body)
            event = result["event"]
            if not await self._confirm(op_id, event, meta):
                raise ProviderError("operation_conflict", 409, outcome="unknown")
        except (ProviderError, ValueError, KeyError, TypeError, sqlite3.Error):
            raise ProviderError("operation_pending", 409, outcome="unknown") from None
        return dict(stored=True, duplicate=False, consumed=False, event=projected(event))

    async def reconcile(self, op_id: str) -> Data:
        """Search a bounded set of Actor-visible sends without mutation replay."""
        result: Data = {"status": "unknown", "operation_id": op_id}
        op = self.store.operation(self.client, op_id)
        if op is None or op["action"] not in {"chat.send", "chat.reply", "mail.send", "mail.reply"}:
            return result
        if op["status"] == "confirmed":
            return {**result, "status": "stored", **json.loads(op["result"])}
        metadata = json.loads(op["metadata"])
        filters: Data = {
            "actor_id": self.actor,
            "by": self.actor,
            "sender": self.actor,
            "limit": 20,
        }
        for _ in range(20):
            page = await self.call("message_history", **filters)
            for event in page["messages"]:
                if event["data"].get("client_id") == metadata["key"]:
                    if await self._confirm(op_id, event, metadata):
                        return {**result, "status": "stored", "event_id": event["id"]}
                    return result
            if not page["has_more"] or not page["messages"]:
                break
            filters["before_event_id"] = page["messages"][-1]["id"]
        return result
