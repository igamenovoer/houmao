"""Managed CCCC recipient progress lookup and reporting."""

from __future__ import annotations

import json
from hashlib import sha256
from typing import TYPE_CHECKING, Literal

from fastapi import HTTPException, Request
from houmao.gateway.plugins import plugin_request_caller
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from houmao_cccc.client import ProviderError
from houmao_cccc.references import ReferenceError

if TYPE_CHECKING:
    from houmao_cccc.plugin import CcccPlugin

_STAGES = ("queued", "presented", "processed")
_PAGE_SIZE = 20


class ProcessRequest(BaseModel):
    """Select the verified recipient's handled message."""

    model_config = ConfigDict(extra="forbid", strict=True)
    handle: str = Field(min_length=1, max_length=128)


def _object(value: JsonValue) -> dict[str, JsonValue]:
    """Return the object fields available from the selected source."""

    return value if isinstance(value, dict) else {}


def _rows(value: JsonValue) -> list[dict[str, JsonValue]]:
    """Select the object rows in a bounded upstream result."""

    return [_object(item) for item in value] if isinstance(value, list) else []


async def _service_request(
    plugin: CcccPlugin, route: str, body: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    """Use the provisioned gateway-only adapter credential and finite transport."""

    return await plugin._call("progress." + route, body, mutation=route != "status")


async def record_processed(
    plugin: CcccPlugin, request: Request, body: ProcessRequest
) -> dict[str, JsonValue]:
    """Record one logical self-reported observation without changing unread state."""

    caller = plugin_request_caller(request)
    if caller is None or caller.kind != "self":
        raise HTTPException(403, detail=ProviderError("permission_denied", 403).to_detail())
    event_id = plugin._handle_event_id(body.handle)
    try:
        # Verify the current provider grant before publishing under its Actor generation.
        await plugin._call("binding", {})
        await record(plugin, request, event_id, "processed", "agent_reported", event_id)
    except ProviderError as exc:
        raise HTTPException(exc.status_code, detail=exc.to_detail()) from None
    return {"event_id": event_id, "recorded": True}


async def record(
    plugin: CcccPlugin,
    request: Request | None,
    event_id: str,
    stage: Literal["queued", "presented", "processed"],
    evidence: Literal["agent_reported", "harness_observed"],
    source: str,
    *,
    source_ids: list[str] | None = None,
) -> dict[str, JsonValue]:
    """Publish explicitly correlated evidence from a trusted gateway path."""

    evidence_id = sha256(json.dumps([event_id, stage, evidence, source]).encode()).hexdigest()
    args: dict[str, JsonValue] = {
        "event_id": event_id,
        "stage": stage,
        "evidence_kind": evidence,
        "evidence_id": evidence_id,
    }
    if evidence == "harness_observed":
        if plugin.m_lease is None:
            raise ProviderError("stale_lease", 409)
        args.update(plugin._lease_arguments(plugin.m_lease))
    intent = plugin._trace_begin(
        request,
        "progress",
        evidence_id,
        event_id=event_id,
        evidence_kind=evidence,
        arguments={
            **args,
            "correlation_id": source,
            "source_ids": list(source_ids[:64]) if source_ids is not None else [source],
            "source_count": len(source_ids) if source_ids is not None else 1,
        },
    )
    result = await _service_request(plugin, "observations", args)
    if result.get("event_id") != event_id or result.get("recorded") is not True:
        raise ProviderError("invalid_provider_response", 503, False, "unknown")
    plugin._trace_finish(intent, event_id, result)
    return result


async def delivery_projection(
    plugin: CcccPlugin,
    event_id: str,
    result: dict[str, JsonValue],
    *,
    recipient: str | None,
    cursor: str | None,
    inspect: bool,
) -> dict[str, JsonValue]:
    """Return authorized attempt and milestone data with independent coverage."""

    attempts = _rows(result.get("deliveries"))
    status = await _service_request(plugin, "status", {"event_id": event_id, "inspect": inspect})
    sender = status.get("sender") is True
    rows = _rows(status.get("rows"))
    allowed = {
        (row.get("actor_id"), row.get("actor_generation"))
        for row in rows
        if isinstance(row.get("actor_id"), str) and isinstance(row.get("actor_generation"), str)
    }
    scope_unavailable = not status and not sender and not rows and result.get("has_more") is True
    if not sender and not rows and not inspect and not scope_unavailable:
        raise ProviderError("event_not_found", 404)
    if recipient is not None:
        rows = [row for row in rows if row.get("actor_id") == recipient]
        allowed = {key for key in allowed if key[0] == recipient}
        own_unknown_scope = scope_unavailable and recipient == plugin._config().actor_id
        sender_unknown_scope = not status and sender and result.get("has_more") is True
        if not allowed and not (own_unknown_scope or sender_unknown_scope):
            raise ProviderError("event_not_found", 404)
    restricted = not sender and not inspect or recipient is not None
    if restricted:
        attempts = [
            item
            for item in attempts
            if isinstance(item.get("actor_id"), str)
            and isinstance(item.get("actor_generation"), str)
            and (item.get("actor_id"), item.get("actor_generation")) in allowed
        ]
    # Attempts remain in native creation order. Keep the newest available inbox fact per row.
    inbox_facts: dict[tuple[str, str], dict[str, JsonValue]] = {}
    for item in attempts:
        actor, generation = item.get("actor_id"), item.get("actor_generation")
        if isinstance(actor, str) and isinstance(generation, str):
            facts = inbox_facts.setdefault((actor, generation), {})
            if not facts and "inbox_state" in item:
                state = item["inbox_state"]
                facts.update(inbox_state=state, retrieved=item.get("retrieved"))
                if state in ("available_unread", "available_read"):
                    facts["acknowledged"] = state == "available_read"
    counts = dict.fromkeys(_STAGES, 0)
    for row in rows:
        actor, generation = row.get("actor_id"), row.get("actor_generation")
        if isinstance(actor, str) and isinstance(generation, str):
            row["inbox"] = inbox_facts.get((actor, generation), {})
        milestones = _object(row.get("milestones"))
        for stage in _STAGES:
            if stage in milestones:
                counts[stage] += 1
    roster = sha256(
        json.dumps(
            [[row.get("actor_id"), row.get("actor_generation")] for row in rows],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    target: dict[str, JsonValue] = {
        "event_id": event_id,
        "recipient": recipient,
        "inspect": inspect,
        "roster": roster,
    }
    offset = 0
    if cursor is not None:
        try:
            decoded = _object(plugin._references().decode(cursor, "progress"))
        except ReferenceError:
            raise ProviderError("cursor_stale", 409) from None
        index = decoded.pop("offset", None)
        if decoded != target or type(index) is not int or not 0 < index < len(rows):
            raise ProviderError("cursor_stale", 409)
        offset = index
    visible = rows[offset : offset + _PAGE_SIZE]
    next_offset = offset + len(visible)
    next_cursor = (
        plugin._references().encode("progress", {**target, "offset": next_offset})
        if next_offset < len(rows)
        else None
    )
    native_coverage = "unavailable"
    if status.get("native_available") is True:
        observed_native_rows = sum(bool(_object(row.get("native"))) for row in rows)
        if observed_native_rows == len(rows):
            native_coverage = "available"
        elif observed_native_rows:
            native_coverage = "partial"
    projected: dict[str, JsonValue] = {
        **result,
        "deliveries": list(attempts),
        "progress": {
            "recipient_count": len(rows),
            "counts": dict(counts),
            "coverage": {
                "recipients": (
                    "original_registrations"
                    if status
                    else "unavailable"
                    if scope_unavailable
                    else "attempts_only"
                ),
                "native": native_coverage,
                "vendor": "complete" if status.get("vendor_complete") is True else "incomplete",
                "attempts_truncated": None if scope_unavailable else result.get("has_more") is True,
            },
            "recipients": list(visible),
            "next_cursor": next_cursor,
        },
    }
    if restricted:
        # Upstream truncation cannot prove there are more rows for this registration.
        projected["has_more"] = None if result.get("has_more") is True else False
    return projected
