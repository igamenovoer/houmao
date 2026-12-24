"""Native Mail consumption with per-registration serialization and durable uncertainty."""

from __future__ import annotations

import json
import sqlite3

from houmao_cccc.client import ProviderError
from houmao_cccc.service_messages import Data, Messages, fits, projected
from houmao_cccc.service_store import digest


async def peek(request: Messages, limit: int) -> Data:
    """Read native Mail under the bound Actor without advancing its cursor."""
    result = await request.call("inbox_peek", by=request.actor, actor_id=request.actor, limit=limit)
    if (
        not isinstance(result["cursor"]["event_id"], str)
        or len(result["messages"]) > limit
        or any(
            e["data"]["message_mode"] != "mail" or e["group_id"] != request.group
            for e in result["messages"]
        )
    ):
        raise ProviderError("receiver_incompatible")
    return result


def _batch(request: Messages, args: Data, cursor: Data, rows: list[Data], more: bool) -> Data:
    """Construct the largest wire projection before a possible cursor advance."""
    result: Data = dict(
        messages=rows, cursor=cursor, has_more=more, count_accuracy="bounded", consumed=False
    )
    if "operation_id" in args:
        before = cursor["event_id"]
        after = rows[-1]["id"] if rows else before
        outcome = "consumed" if rows else "empty"
        result.update(
            outcome=outcome,
            consumed=bool(rows),
            receipt=dict(
                operation_id=args["operation_id"],
                actor_generation=request.binding.actor_generation,
                before_cursor=before,
                after_cursor=after,
                event_ids=[e["id"] for e in rows],
                outcome=outcome,
                read_event_id="x" * 64 if rows else "",
            ),
        )
        if rows:
            result["cursor"] = dict(event_id=after, ts=rows[-1]["ts"], updated_at="x" * 64)
    return result


async def mail(request: Messages, op: str, args: Data) -> Data:
    """Inspect, consume or reconcile one bounded prefix under the registration lock."""
    op_id = args.get("operation_id", "")
    store = request.store
    if op == "mail.cursor":
        return {"cursor": (await peek(request, 1))["cursor"]}
    if op == "mail.recover":
        return await _release(request, args)
    if op_id:
        prior = store.operation(request.client, op_id)
        if op == "mail.read-receipts":
            if prior and prior["action"] == "mail.read" and prior["status"] == "confirmed":
                return {"found": True, "receipt": json.loads(prior["result"])["receipt"]}
            unknown: Data = {"found": False, "operation_id": op_id, "outcome": "unknown"}
            if prior and prior["action"] == "mail.read":
                reservation = json.loads(prior["metadata"])
                unknown.update(
                    expected_cursor=reservation["before_cursor"],
                    selected_through=reservation["after_cursor"],
                    current_cursor=(await peek(request, 1))["cursor"]["event_id"],
                    recovery="review_required" if prior["status"] == "unknown" else "released",
                )
            return unknown
        if prior:
            if prior["action"] != "mail.read" or prior["fingerprint"] != digest(args):
                raise ProviderError("read_operation_conflict", 409)
            if prior["status"] != "confirmed":
                raise ProviderError("mail_read_unresolved", 409, outcome="unknown")
            return {
                **json.loads(prior["result"]),
                "outcome": "already_completed",
                "messages": [],
                "consumed": False,
                "has_more": False,
            }
        if store.one(
            "SELECT 1 FROM operations WHERE scope=? AND action='mail.read' AND status='unknown'",
            request.scope,
        ):
            raise ProviderError("mail_read_unresolved", 409)
    count = args.get("limit", 50)
    page = await peek(request, min(count + 1, 200))
    cursor = page["cursor"]
    if op_id and cursor["event_id"] != args.get("expected_cursor"):
        raise ProviderError("cursor_conflict", 409)
    rows = [projected(e) for e in page["messages"][:count]]
    while True:
        more = len(rows) < len(page["messages"]) or len(rows) == 200
        result = _batch(request, args, cursor, rows, more)
        if fits(result, args, len(rows)):
            break
        if len(rows) <= 1:
            raise ProviderError("content_limit", 422)
        rows.pop()
    if not op_id:
        return result
    receipt = result["receipt"]
    await request.verify()
    store.reserve(
        request.client,
        op,
        args,
        {k: v for k, v in receipt.items() if k not in {"outcome", "read_event_id"}},
    )
    try:
        if rows:
            native = await request.call(
                "inbox_read", actor_id=request.actor, by=request.actor, limit=len(rows)
            )
            if (
                [projected(e) for e in native["messages"]] != rows
                or native["cursor"]["event_id"] != receipt["after_cursor"]
                or native["event"]["by"] != request.actor
                or native["event"]["kind"] != "mail.read"
            ):
                raise ValueError("Unexpected native consumption")
            result["cursor"] = native["cursor"]
            receipt["read_event_id"] = native["event"]["id"]
            await request.verify()
            if not fits(result, args, len(rows)):
                raise ValueError("Native response exceeded budget")
        with request.db:
            store.finish(request.client, op_id, {"receipt": receipt, "cursor": result["cursor"]})
        return result
    except (KeyError, TypeError, ValueError, ProviderError, sqlite3.Error):
        raise ProviderError("mail_read_unresolved", 409, outcome="unknown") from None


async def _release(request: Messages, args: Data) -> Data:
    """Release a reviewed unknown read while permanently retiring its identity."""
    row = request.store.one(
        "SELECT rowid FROM operations WHERE scope=? AND op_id=? AND action='mail.read' AND status='unknown'",
        request.scope,
        args["operation_id"],
    )
    if row is None or (await peek(request, 1))["cursor"]["event_id"] != args.get("expected_cursor"):
        raise ProviderError("cursor_conflict", 409)
    with request.db:
        request.db.execute("UPDATE operations SET status='released' WHERE rowid=?", (row[0],))
    return {"operation_id": args["operation_id"], "released": True, "outcome": "unknown"}
