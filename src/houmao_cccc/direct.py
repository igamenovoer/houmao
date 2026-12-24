"""Use the authenticated CCCC gateway from an explicitly selected profile."""

from __future__ import annotations

import json
from hashlib import sha256
import os
import re
from pathlib import Path
from typing import Literal, cast
from urllib.parse import unquote

import httpx
from pydantic import JsonValue, ValidationError

from houmao.gateway.access import read_private_access_file
from houmao_cccc.client import ProviderClient, ProviderError
from houmao_cccc.configuration import (
    MAIL_DEFAULT_BYTES,
    MAIL_MAX_LIMIT,
    CcccConfiguration,
    validate_credentials,
)
from houmao_cccc.mail import (
    MailBatch,
    MailCursor,
    MailReadReceipt,
    mail_event_id,
    qualified_mail,
    validate_mail_read,
    validate_mail_receipt,
)
from houmao_cccc.models import JSON_OBJECT
from houmao_cccc.inbox import InboxDetail, InboxPage
from houmao_cccc.projection import Preview


def load_profile(name: str, timeout_seconds: float) -> tuple[CcccConfiguration, str, Path]:
    """Read a named private profile without depending on a managed runtime."""
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name) is None:
        raise ValueError("Invalid profile name")
    root = Path(
        os.environ.get(
            "HOUMAO_CCCC_PROFILE_DIR",
            str(
                Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
                / "houmao/cccc/profiles"
            ),
        )
    )
    source = root / (name + ".json")
    profile = JSON_OBJECT.validate_python(json.loads(read_private_access_file(source)))
    if profile.get("schema_version") != 2 or not isinstance(profile.get("agent_id"), str):
        raise ValueError("Invalid profile")
    keys = (
        "endpoint",
        "service_id",
        "binding_id",
        "group_id",
        "group_generation",
        "actor_id",
        "actor_generation",
    )
    config = CcccConfiguration.model_validate(
        {
            **{key: profile.get(key) for key in keys},
            "request_timeout_seconds": min(timeout_seconds, 60),
            "ca_bundle_path": profile.get("ca_bundle_path"),
        }
    )
    credential_ref = profile.get("credential_ref")
    if not isinstance(credential_ref, str) or not Path(credential_ref).is_absolute():
        raise ValueError("Invalid credential reference")
    credential = JSON_OBJECT.validate_python(
        json.loads(read_private_access_file(Path(credential_ref)))
    )
    return config, validate_credentials(config, cast(str, profile["agent_id"]), credential), source


def _provider_limit(limits: JsonValue, key: str) -> int:
    """Validate a negotiated positive bound."""
    value = limits.get(key) if isinstance(limits, dict) else None
    if type(value) is not int or value <= 0:
        raise ProviderError("receiver_incompatible")
    return value


def _bounded_selection(requested: JsonValue, default: int, maximum: int) -> int:
    """Select a requested bound within the negotiated maximum."""
    if requested is None:
        return min(default, maximum)
    if type(requested) is not int or not 1 <= requested <= maximum:
        raise ProviderError("content_limit", 422)
    return requested


async def _mail(
    client: ProviderClient,
    configuration: CcccConfiguration,
    capabilities: dict[str, JsonValue],
    route: str,
    body: dict[str, JsonValue],
) -> dict[str, JsonValue]:
    """Use the same qualified Mail contract with native Actor-scoped inputs."""

    qualified = qualified_mail(capabilities)
    if route == "status":
        return {
            "backend": "cccc-mail",
            "qualified": qualified,
            "available": qualified,
            "consumed": False,
        }
    if not qualified:
        raise ProviderError("mail_unsupported", 503)
    if route.startswith("reads/"):
        operation_id = unquote(route.removeprefix("reads/"))
        result = await client.request("mail.read-receipts", {"operation_id": operation_id})
        if type(result.get("found")) is not bool:
            raise ProviderError("invalid_provider_response")
        projection: dict[str, JsonValue] = {
            "operation_id": operation_id,
            "found": result["found"],
            "consumed": False,
            "outcome": "unknown",
        }
        if not result["found"] and result.get("recovery") in ("review_required", "released"):
            projection.update(
                {
                    k: result[k]
                    for k in ("expected_cursor", "selected_through", "current_cursor", "recovery")
                }
            )
        if result["found"]:
            try:
                receipt = MailReadReceipt.model_validate(result.get("receipt"))
                validate_mail_receipt(receipt, operation_id, configuration.actor_generation)
            except (ValueError, ValidationError):
                raise ProviderError("invalid_provider_response") from None
            projection.update(receipt=receipt.model_dump(mode="json"), outcome=receipt.outcome)
        return projection
    if route == "read" and "expected_cursor" not in body:
        cursor = (await client.request("mail.cursor", {})).get("cursor")
        body["expected_cursor"] = MailCursor.model_validate(cursor).event_id
    if route == "history":
        history = await client.request("mail.history", body)
        messages = history.get("messages")
        if not isinstance(messages, list):
            raise ProviderError("invalid_provider_response")
        for message in messages:
            if not isinstance(message, dict) or not isinstance(message.get("id"), str):
                raise ProviderError("invalid_provider_response")
            message["event_ref"] = (
                await client.request("mail.handle", {"event_id": message["id"]})
            ).get("handle")
        return history
    if route in {"peek", "read"}:
        return await _mail_batch(client, configuration, capabilities, route, body)
    if route == "reply":
        event_ref = body.pop("event_ref", None)
        resolved = await client.request("mail.handle", {"handle": event_ref})
        if not isinstance(resolved.get("event_id"), str):
            raise ProviderError("reference_scope_error", 409)
        body["event_id"] = resolved["event_id"]
    result = await client.request("mail." + route, body)
    try:
        if route == "cursor":
            MailCursor.model_validate(result.get("cursor"))
        else:
            event = result.get("event")
            if result.get("consumed") is not False or not isinstance(event, dict):
                raise ValueError("Invalid Mail mutation result")
            mail_event_id(event)
    except (ValueError, ValidationError):
        outcome: Literal["not_sent", "unknown"] = "not_sent" if route == "cursor" else "unknown"
        raise ProviderError("invalid_provider_response", outcome=outcome) from None
    if route in {"send", "reply"}:
        event = result["event"]
        assert isinstance(event, dict)
        return {
            "status": "stored",
            "operation_id": body["operation_id"],
            "event_ref": (await client.request("mail.handle", {"event_id": event["id"]})).get(
                "handle"
            ),
        }
    return result


async def _mail_batch(
    client: ProviderClient,
    configuration: CcccConfiguration,
    capabilities: dict[str, JsonValue],
    route: str,
    body: dict[str, JsonValue],
) -> dict[str, JsonValue]:
    """Read or inspect a bounded batch using native cursor and receipt semantics."""

    limits = capabilities.get("limits")
    count = _bounded_selection(
        body.get("limit"),
        configuration.mail_limit,
        min(MAIL_MAX_LIMIT, _provider_limit(limits, "max_mail_messages")),
    )
    budget = _bounded_selection(
        body.get("max_bytes"),
        MAIL_DEFAULT_BYTES,
        min(configuration.mail_max_bytes, _provider_limit(limits, "max_mail_response_bytes")),
    )
    # Reserve the complete profile projection before consuming a prefix.
    result = await client.request(
        "mail." + route,
        {**body, "limit": count, "max_bytes": budget, "per_event_overhead_bytes": 64},
    )
    try:
        batch = MailBatch.model_validate(result)
        if route == "read":
            validate_mail_read(
                batch,
                operation_id=cast(str, body["operation_id"]),
                actor_generation=configuration.actor_generation,
                expected_cursor=cast(str, body["expected_cursor"]),
                count=count,
            )
        else:
            if (
                batch.consumed
                or batch.receipt is not None
                or len(batch.messages) > count
                or (batch.has_more and not batch.messages)
            ):
                raise ValueError("Malformed non-consuming inspection")
            for event in batch.messages:
                mail_event_id(event)
    except (ValueError, ValidationError):
        outcome: Literal["not_sent", "unknown"] = "unknown" if route == "read" else "not_sent"
        raise ProviderError("invalid_provider_response", outcome=outcome) from None
    for event in batch.messages:
        event["event_ref"] = (
            await client.request("mail.handle", {"event_id": mail_event_id(event)})
        ).get("handle")
    result["messages"] = [dict(event) for event in batch.messages]
    return result


async def _handle(client: ProviderClient, event_id: str) -> str:
    """Mint a service-scoped handle for an authorized event."""
    value = (await client.request("chat.handle", {"event_id": event_id})).get("handle")
    if not isinstance(value, str):
        raise ProviderError("invalid_provider_response")
    return value


async def _body(
    client: ProviderClient, event_id: str, budget: int
) -> tuple[str, dict[str, JsonValue]]:
    """Verify all original pages before exposing a complete message."""
    chunks: list[str] = []
    cursor: str | None = None
    seen: set[str] = set()
    first: InboxDetail | None = None
    for _ in range(4096):
        args: dict[str, JsonValue] = {"event_id": event_id, "max_bytes": budget}
        if cursor is not None:
            args["cursor"] = cursor
        page = InboxDetail.model_validate(await client.request("chat.inbox.details", args))
        if first is None:
            first = page
        if page.event_id != event_id or page.model_dump(
            exclude={"text", "cursor", "complete", "receipt"}
        ) != first.model_dump(exclude={"text", "cursor", "complete", "receipt"}):
            raise ProviderError("invalid_provider_response")
        chunks.append(page.text)
        if sum(len(t.encode("utf-8")) for t in chunks) > first.body_bytes:
            raise ProviderError("invalid_provider_response")
        if page.complete:
            text = "".join(chunks)
            if len(text.encode("utf-8")) != first.body_bytes:
                raise ProviderError("invalid_provider_response")
            return text, {
                "sender": first.sender,
                "timestamp": first.timestamp,
                "mode": first.mode,
                **Preview.from_text(text).fields(),
            }
        cursor = page.cursor
        if cursor is None or cursor in seen:
            raise ProviderError("invalid_provider_response")
        seen.add(cursor)
    raise ProviderError("preview_fill_incomplete", 503)


async def invoke_profile(
    config: CcccConfiguration,
    credential: str,
    route: str,
    args: dict[str, JsonValue],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, JsonValue]:
    """Run one authorized operation through the shared service without a notice lease."""
    client = ProviderClient.from_config(config, credential, transport=transport)
    try:
        binding = await client.verify_binding()
        if route == "binding":
            return binding.model_dump(mode="json")
        capabilities = await client.capabilities()
        if route in {"capabilities", "discovery"}:
            return (
                capabilities
                if route == "capabilities"
                else {
                    **binding.model_dump(mode="json"),
                    "endpoint": config.endpoint,
                    "operations": capabilities.get("operations", []),
                }
            )
        grants = capabilities.get("operations")
        if not isinstance(grants, list):
            raise ProviderError("invalid_provider_response")
        # A missing handle grant must never be discovered after committing a write.
        if (route in {"chat.send", "chat.reply"} and "chat.handle" not in grants) or (
            route in {"mail.send", "mail.read", "mail.reply"} and "mail.handle" not in grants
        ):
            raise ProviderError("permission_denied", 403)
        if route.startswith("mail."):
            return await _mail(
                client, config, capabilities, route[5:].replace("receipt/", "reads/"), args
            )
        if route == "members":
            return await client.request("members", {})
        handle = args.pop("handle", None)
        if handle is not None:
            resolved = await client.request("chat.handle", {"handle": handle})
            event_id = resolved.get("event_id")
            if not isinstance(event_id, str):
                raise ProviderError("message_handle_stale", 409)
            args["event_id"] = event_id
        if route in {"chat.get-body", "chat.preview"}:
            text, preview = await _body(
                client, cast(str, args["event_id"]), config.max_response_bytes
            )
            return {"body": text} if route == "chat.get-body" else {"handle": handle, **preview}
        if route == "chat.mark-read":
            await client.request("chat.inbox.ack", args)
            return {"status": "read", "handle": handle}
        if route == "chat.progress":
            recipient = args.pop("recipient", None)
            cursor = args.pop("cursor", None)
            status = await client.request("progress.status", {**args, "inspect": False})
            rows = status.get("rows")
            if not isinstance(rows, list):
                raise ProviderError("invalid_provider_response")
            if recipient is not None:
                rows = [
                    row
                    for row in rows
                    if isinstance(row, dict) and row.get("actor_id") == recipient
                ]
                if not rows:
                    raise ProviderError("event_not_found", 404)
            identity = sha256(
                json.dumps([handle, recipient, rows], sort_keys=True).encode()
            ).hexdigest()
            offset = 0
            if cursor is not None:
                if not isinstance(cursor, str) or not re.fullmatch(
                    r"[a-f0-9]{64}:[0-9]{1,6}", cursor
                ):
                    raise ProviderError("cursor_stale", 409)
                scope, raw_offset = cursor.split(":")
                offset = int(raw_offset)
                if scope != identity or not 0 < offset < len(rows):
                    raise ProviderError("cursor_stale", 409)
            deliveries = await client.request("chat.deliveries", args)
            from houmao_cccc.plugin import CcccPlugin

            raw_attempts = deliveries.get("deliveries", [])
            if not isinstance(raw_attempts, list):
                raise ProviderError("invalid_provider_response")
            attempts = [
                CcccPlugin._project_delivery(item)
                for item in raw_attempts
                if isinstance(item, dict)
                and (recipient is None or item.get("actor_id") == recipient)
            ]
            counts = {
                stage: sum(
                    isinstance(row, dict)
                    and isinstance(row.get("milestones"), dict)
                    and stage in cast(dict[str, JsonValue], row["milestones"])
                    for row in rows
                )
                for stage in ("queued", "presented", "processed")
            }
            visible = rows[offset : offset + 20]
            next_offset = offset + len(visible)
            return {
                "handle": handle,
                "progress": {
                    "recipient_count": len(rows),
                    "counts": dict(counts),
                    "recipients": visible,
                    "next_cursor": identity + ":" + str(next_offset)
                    if next_offset < len(rows)
                    else None,
                    "coverage": {
                        "native": "available"
                        if status.get("native_available") is True
                        else "unavailable",
                        "vendor": "complete"
                        if status.get("vendor_complete") is True
                        else "incomplete",
                    },
                },
                "deliveries": list(attempts),
                "has_more": None
                if recipient is not None and deliveries.get("has_more")
                else deliveries.get("has_more", False),
            }
        if route in {"chat.send", "chat.reply"}:
            result = await client.request(route, args)
            event = result.get("event")
            if (
                not isinstance(event, dict)
                or not isinstance(event.get("id"), str)
                or result.get("stored") is not True
            ):
                raise ProviderError("invalid_provider_response", outcome="unknown")
            return {
                "status": "stored",
                "handle": await _handle(client, cast(str, event["id"])),
                "operation_id": args["operation_id"],
            }
        if route == "chat.reconcile":
            result = await client.request(route, args)
            event_id = result.pop("event_id", None)
            if isinstance(event_id, str):
                result["handle"] = await _handle(client, event_id)
            return result
        if route in {"chat.inbox", "chat.history"}:
            message_rows: list[JsonValue] = []
            if route == "chat.inbox":
                page = InboxPage.model_validate(await client.request("chat.inbox.list", args))
                events: list[tuple[str, str]] = [(m.event_id, m.mode) for m in page.messages]
                cursor = page.cursor
            else:
                if "cursor" in args:
                    args["before_event_id"] = args.pop("cursor")
                result = await client.request("chat.history", args)
                messages = result.get("messages", [])
                if not isinstance(messages, list):
                    raise ProviderError("invalid_provider_response")
                events = []
                for message in messages:
                    if not isinstance(message, dict):
                        raise ProviderError("invalid_provider_response")
                    data = message.get("data")
                    event_id = message.get("id")
                    if not isinstance(data, dict) or not isinstance(event_id, str):
                        raise ProviderError("invalid_provider_response")
                    events.append((event_id, str(data.get("message_mode", "send"))))
                cursor = events[-1][0] if events and result.get("has_more") else None
            for event_id, mode in events:
                if mode == "mail":
                    continue
                _, preview = await _body(client, event_id, config.max_response_bytes)
                message_rows.append({"handle": await _handle(client, event_id), **preview})
            output: dict[str, JsonValue] = {"messages": message_rows, "next_cursor": cursor}
            if route == "chat.inbox":
                output["unread_count"] = page.unread_count
            budget = args.get("max_bytes", config.max_response_bytes)
            if (
                type(budget) is not int
                or len(json.dumps(output, ensure_ascii=False).encode()) > budget
            ):
                raise ProviderError("content_limit", 422)
            return output
        raise ProviderError("unsupported_operation", 422)
    finally:
        await client.aclose()
