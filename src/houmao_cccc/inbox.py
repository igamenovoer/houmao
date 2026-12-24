"""Expose bounded, explicitly selected CCCC chat through the owning gateway."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Literal, cast

from fastapi import APIRouter, HTTPException, Query, Request
from houmao.gateway.plugins import plugin_route_action
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from houmao_cccc.client import ProviderError
from houmao_cccc.projection import ChatProjection, Preview
from houmao_cccc.references import ReferenceError
from houmao_cccc.results import RESULTS

if TYPE_CHECKING:
    from houmao_cccc.plugin import CcccPlugin

_MAX_TOKEN_LENGTH = 16384
_MAX_CURSOR_LENGTH = 8192
_MAX_MESSAGES = 100
_MAX_RESPONSE_BYTES = 1048576
_DEFAULT_MESSAGES = 10
_DEFAULT_RESPONSE_BYTES = 8192
_MAX_ACK_PAGES = 4096
_TOKEN = re.compile(r"[A-Za-z0-9_.~-]+")


class InboxAckRequest(BaseModel):
    """Select a live handle for one addressed copy."""

    model_config = ConfigDict(extra="forbid", strict=True)
    handle: str = Field(min_length=1, max_length=128)


class InboxHeader(BaseModel):
    """Validate the metadata that the selected provider exposes for one message."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    event_id: str = Field(min_length=1, max_length=512)
    sender: str = Field(min_length=1, max_length=256)
    timestamp: str = Field(min_length=1, max_length=64)
    mode: Literal["send", "request_reply"]
    body_bytes: int = Field(ge=0)


class InboxPage(BaseModel):
    """Validate a count and its ordered headers without accepting body content."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    unread_count: int = Field(ge=0)
    messages: list[InboxHeader] = Field(max_length=_MAX_MESSAGES)
    cursor: str | None = Field(min_length=1, max_length=_MAX_CURSOR_LENGTH)
    has_more: bool


class InboxDetail(InboxHeader):
    """Validate a bounded page of a selected immutable message."""

    text: str
    reply_to: str | None = Field(min_length=1, max_length=512)
    cursor: str | None = Field(min_length=1, max_length=_MAX_CURSOR_LENGTH)
    complete: bool
    receipt: str | None = Field(min_length=1, max_length=_MAX_TOKEN_LENGTH)


class InboxAck(BaseModel):
    """Validate a provider's acknowledgment of one event."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    event_id: str = Field(min_length=1, max_length=512)
    acknowledged: Literal[True]


def _response_size(value: dict[str, JsonValue]) -> int:
    """Measure the actual compact UTF-8 gateway JSON representation."""

    return len(
        json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    )


class ChatInbox:
    """Project provider-owned chat without depending on body admission."""

    def __init__(self) -> None:
        """Create a resource-free inbox service."""

        self.m_plugin: CcccPlugin | None = None
        self.m_router: APIRouter = APIRouter()
        self.m_projection: ChatProjection = ChatProjection(self)

    @classmethod
    def from_plugin(cls, plugin: CcccPlugin) -> ChatInbox:
        """Declare the managed inbox routes and their distinct action scopes."""

        inbox = cls()
        inbox.m_plugin = plugin
        for path, method, endpoint, effects in (
            ("/chat/inbox", "GET", inbox.headers, ("chat.inbox.read", "messages.read")),
            ("/chat/history", "GET", inbox.history, ("chat.history.read", "messages.read")),
            ("/chat/messages/{handle}", "GET", inbox.preview, ("messages.read",)),
            ("/chat/messages/{handle}/body", "GET", inbox.m_projection.body, ("messages.read",)),
            ("/chat/messages/{handle}/read", "PUT", inbox.mark_read, ("chat.inbox.ack",)),
        ):
            inbox.m_router.add_api_route(
                path,
                endpoint,
                methods=[method],
                response_model={
                    "/chat/inbox": RESULTS["chat.inbox"],
                    "/chat/history": RESULTS["chat.history"],
                    "/chat/messages/{handle}": RESULTS["chat.preview"],
                    "/chat/messages/{handle}/read": RESULTS["chat.mark-read"],
                }.get(path),
                response_model_exclude_unset=True,
                openapi_extra=plugin_route_action(*("plugin.cccc." + effect for effect in effects)),
            )
        return inbox

    @property
    def router(self) -> APIRouter:
        """Return namespace-relative routes for the plugin host."""

        return self.m_router

    def _plugin(self) -> CcccPlugin:
        """Resolve the plugin that owns these routes."""

        assert self.m_plugin is not None
        return self.m_plugin

    def limits(self) -> dict[str, int]:
        """Clamp provider bounds to the selected gateway's response budget."""

        plugin = self._plugin()
        advertised = plugin.m_provider_capabilities.get("limits")
        defaults = {
            "max_inbox_messages": _MAX_MESSAGES,
            "max_inbox_bytes": cast(int, plugin._limits()["max_response_bytes"]),
            "default_inbox_messages": _DEFAULT_MESSAGES,
            "default_inbox_bytes": _DEFAULT_RESPONSE_BYTES,
        }
        if isinstance(advertised, dict):
            for key, default in defaults.items():
                value = advertised.get(key)
                if type(value) is int and value > 0:
                    defaults[key] = min(default, value)
        defaults["default_inbox_messages"] = min(
            defaults["default_inbox_messages"], defaults["max_inbox_messages"]
        )
        defaults["default_inbox_bytes"] = min(
            defaults["default_inbox_bytes"], defaults["max_inbox_bytes"]
        )
        return defaults

    def _require(self) -> None:
        """Fail explicitly when current inbox data cannot be obtained."""

        plugin = self._plugin()
        if plugin.m_error_code == "receiver_incompatible":
            raise HTTPException(
                503, detail={"error_code": "receiver_incompatible", "retryable": False}
            )
        if not plugin.m_provider_capabilities or plugin.m_phase != "connected":
            raise HTTPException(
                503, detail={"error_code": "receiver_unavailable", "retryable": True}
            )
        if not plugin._inbox_qualified():
            raise HTTPException(
                422, detail={"error_code": "chat_inbox_unsupported", "retryable": False}
            )

    def _handle_reserve(self) -> int:
        """Measure the addition of a short gateway handle to a provider event."""

        handle = f"msg_{self._plugin()._context().instance_id}." + "x" * 16
        return _response_size({"handle": handle}) - 1

    def _byte_budget(self, max_bytes: int | None) -> int:
        """Apply the caller's ceiling and the effective provider ceiling."""

        limits = self.limits()
        return min(
            max_bytes if max_bytes is not None else limits["default_inbox_bytes"],
            limits["max_inbox_bytes"],
        )

    @staticmethod
    def _checked_response(value: dict[str, JsonValue], budget: int) -> dict[str, JsonValue]:
        """Reject an oversized complete response before exposing a partial result."""

        size = _response_size(value)
        if size > budget:
            raise HTTPException(422, detail={"error_code": "content_limit", "minimum_bytes": size})
        return value

    @staticmethod
    def _error(exc: ProviderError) -> HTTPException:
        """Expose only safe diagnostics from the receiver."""

        return HTTPException(exc.status_code, detail=exc.to_detail())

    async def headers(
        self,
        request: Request,
        limit: int | None = Query(default=None, ge=1, le=_MAX_MESSAGES),
        max_bytes: int | None = Query(default=None, ge=1, le=_MAX_RESPONSE_BYTES),
        cursor: str | None = Query(default=None, min_length=1, max_length=_MAX_CURSOR_LENGTH),
    ) -> dict[str, JsonValue]:
        """List addressed previews within the original unread snapshot and response budget."""

        try:
            return await self.page(request, "inbox", limit, max_bytes, cursor)
        except ProviderError as exc:
            raise self._error(exc) from None

    async def history(
        self,
        request: Request,
        limit: int | None = Query(default=None, ge=1, le=_MAX_MESSAGES),
        max_bytes: int | None = Query(default=None, ge=1, le=_MAX_RESPONSE_BYTES),
        cursor: str | None = Query(default=None, min_length=1, max_length=_MAX_CURSOR_LENGTH),
    ) -> dict[str, JsonValue]:
        """Read visible ordinary chat without advancing an unread cursor."""

        try:
            return await self.page(request, "history", limit, max_bytes, cursor)
        except ProviderError as exc:
            raise self._error(exc) from None

    async def preview(self, request: Request, handle: str) -> dict[str, JsonValue]:
        """Read one currently authorized projection."""

        self._plugin()._queries(request, set())
        self._require()
        try:
            return await self.m_projection.row(handle)
        except ProviderError as exc:
            raise self._error(exc) from None

    async def page(
        self,
        request: Request,
        kind: str,
        limit: int | None,
        max_bytes: int | None,
        cursor: str | None,
    ) -> dict[str, JsonValue]:
        """Validate continuation scope and expose complete rows with a resumable boundary."""

        plugin = self._plugin()
        plugin._queries(request, {"limit", "max_bytes", "cursor"})
        self._require()
        limits = self.limits()
        count = min(limit or limits["default_inbox_messages"], limits["max_inbox_messages"])
        budget = self._byte_budget(max_bytes)
        shape: dict[str, JsonValue] = {"limit": count, "bytes": budget, "kind": kind}
        position: str | None = None
        if cursor:
            try:
                decoded = plugin._references().decode(cursor, "message-page")
                if not isinstance(decoded, dict) or not isinstance(decoded.get("position"), str):
                    raise ReferenceError("Invalid position")
                position = cast(str, decoded.pop("position"))
                if decoded != shape:
                    raise ReferenceError("Query changed")
            except ReferenceError:
                raise ProviderError("cursor_stale", 409) from None

        def response(rows: list[JsonValue], after: str | None) -> dict[str, JsonValue]:
            """Render the same continuation bytes used to measure this response."""
            continuation = (
                plugin._references().encode("message-page", {**shape, "position": after})
                if after is not None
                else None
            )
            return {"messages": rows, "next_cursor": continuation}

        rows: list[JsonValue] = []
        seen: set[str] = set()
        for _ in range(min(count + 32, 128)):
            if kind == "inbox":
                arguments: dict[str, JsonValue] = {
                    "binding_tag": plugin._binding_tag(),
                    "limit": 1,
                    "max_bytes": limits["max_inbox_bytes"],
                }
                if position:
                    arguments["cursor"] = position
                try:
                    page = InboxPage.model_validate(
                        await plugin._call("chat.inbox.list", arguments)
                    )
                except ValidationError:
                    raise ProviderError("invalid_provider_response") from None
                if (
                    len(page.messages) > 1
                    or page.has_more != (page.cursor is not None)
                    or (page.has_more and not page.messages)
                ):
                    raise ProviderError("invalid_provider_response")
                selected = (
                    await self.m_projection.row(plugin._mint_handle(page.messages[0].event_id))
                    if page.messages
                    else None
                )
                after = page.cursor
            else:
                selected, after = await self._history_row(position, deferred=kind == "deferred")
            if after is not None and (after in seen or after == position):
                raise ProviderError("invalid_provider_response")
            if selected is not None:
                candidate = response([*rows, selected], after)
                if _response_size(candidate) > budget:
                    if not rows:
                        return self._checked_response(candidate, budget)
                    break
                rows.append(selected)
            position = after
            if position is None or len(rows) == count:
                break
            seen.add(position)
        return self._checked_response(response(rows, position), budget)

    async def _history_row(
        self, position: str | None, *, deferred: bool
    ) -> tuple[dict[str, JsonValue] | None, str | None]:
        """Fetch exactly one retained event so size refusals identify a real enumeration gap."""

        plugin = self._plugin()
        args: dict[str, JsonValue] = {
            "limit": 1,
            "max_bytes": plugin._limits()["max_response_bytes"],
        }
        if position:
            args["before_event_id"] = position
        try:
            result = await plugin._call("mail.history" if deferred else "chat.history", args)
        except ProviderError as exc:
            if exc.code == "content_limit":
                raise ProviderError("history_event_unenumerable", 422) from None
            raise
        events, more = result.get("messages"), result.get("has_more")
        if (
            not isinstance(events, list)
            or type(more) is not bool
            or len(events) > 1
            or (more and not events)
        ):
            raise ProviderError("invalid_provider_response")
        if not events:
            return None, None
        event = events[0]
        if (
            not isinstance(event, dict)
            or event.get("kind") != "chat.message"
            or not isinstance(event.get("data"), dict)
        ):
            raise ProviderError("invalid_provider_response")
        data = cast(dict[str, JsonValue], event["data"])
        event_id, sender, stamp = event.get("id"), event.get("by"), event.get("ts")
        if (
            not isinstance(event_id, str)
            or not event_id
            or not isinstance(sender, str)
            or not isinstance(stamp, str)
        ):
            raise ProviderError("invalid_provider_response")
        after = event_id if more else None
        mode = data.get("message_mode") or "send"
        if mode not in {"mail", "send", "request_reply"}:
            raise ProviderError("invalid_provider_response")
        if deferred != (mode == "mail"):
            return None, after
        text = data.get("text")
        if not isinstance(text, str):
            raise ProviderError("invalid_provider_response")
        if deferred:
            return {
                "sender": sender,
                "timestamp": stamp,
                "text": text,
                "event_ref": plugin._references().encode("event", {"event_id": event_id}),
            }, after
        preview = Preview.from_text(text)
        self.m_projection.remember(event_id, preview)
        row: dict[str, JsonValue] = {
            "handle": plugin._mint_handle(event_id),
            "sender": sender,
            "timestamp": stamp,
            "mode": mode,
            **preview.fields(),
        }
        parent = data.get("reply_to")
        if isinstance(parent, str) and parent:
            row["reply_to"] = plugin._mint_handle(parent)
        return row, after

    async def mark_read(self, request: Request, handle: str) -> dict[str, JsonValue]:
        """Mark the selected copy and expose its status without receipt or body."""

        async for chunk in request.stream():
            if chunk:
                raise HTTPException(
                    422, detail={"error_code": "unexpected_body", "dispatch_outcome": "not_sent"}
                )
        await self.acknowledge(request, InboxAckRequest(handle=handle))
        return {"status": "read", "handle": handle}

    async def _provider_detail(
        self, event_id: str, budget: int, cursor: str | None, response_reserve: int = 0
    ) -> InboxDetail:
        """Validate one bounded provider page while keeping its receipt private."""

        plugin = self._plugin()
        arguments: dict[str, JsonValue] = {
            "binding_tag": plugin._binding_tag(),
            "event_id": event_id,
            "max_bytes": budget,
            "response_overhead_bytes": response_reserve,
        }
        if cursor is not None:
            arguments["cursor"] = cursor
        try:
            detail = InboxDetail.model_validate(await plugin._call("chat.inbox.details", arguments))
            if (
                detail.event_id != event_id
                or len(detail.text.encode()) > detail.body_bytes
                or (detail.cursor is None) != detail.complete
                or (not detail.complete and (not detail.text or detail.cursor == cursor))
                or (
                    detail.receipt is not None
                    and (not detail.complete or _TOKEN.fullmatch(detail.receipt) is None)
                )
            ):
                raise ProviderError("invalid_provider_response")
            return detail
        except (ValidationError, UnicodeEncodeError):
            raise ProviderError("invalid_provider_response") from None

    async def _ack_receipt(self, event_id: str) -> str:
        """Follow a bounded chain of private pages until the provider can issue a receipt."""

        budget = self.limits()["max_inbox_bytes"]
        cursor = None
        body_bytes: int | None = None
        served_bytes = 0
        seen_cursors: set[str] = set()
        for _ in range(_MAX_ACK_PAGES):
            detail = await self._provider_detail(event_id, budget, cursor)
            if body_bytes is None:
                body_bytes = detail.body_bytes
            served_bytes += len(detail.text.encode())
            if detail.body_bytes != body_bytes or served_bytes > body_bytes:
                raise ProviderError("invalid_provider_response")
            cursor = detail.cursor
            if cursor is None:
                if served_bytes != body_bytes:
                    raise ProviderError("invalid_provider_response")
                if detail.receipt is None:
                    raise ProviderError("message_not_addressed", 403)
                return detail.receipt
            if cursor in seen_cursors:
                raise ProviderError("invalid_provider_response")
            seen_cursors.add(cursor)
        raise ProviderError("content_limit", 422)

    async def _acknowledge_event(self, event_id: str, receipt: str) -> dict[str, JsonValue]:
        """Commit one private receipt and confirm it names the selected event."""

        plugin = self._plugin()
        raw = await plugin._call(
            "chat.inbox.ack",
            {"binding_tag": plugin._binding_tag(), "receipt": receipt},
            mutation=True,
        )
        try:
            result = InboxAck.model_validate(raw)
            if result.event_id != event_id:
                raise ValueError("The result selects a different message")
            return result.model_dump(mode="json")
        except (ValueError, ValidationError):
            raise ProviderError("invalid_provider_response", outcome="unknown") from None

    async def acknowledge(self, request: Request, body: InboxAckRequest) -> dict[str, JsonValue]:
        """Commit or reconcile an acknowledgment under this exact logical binding."""

        plugin = self._plugin()
        plugin._queries(request, set())
        event_id = plugin._handle_event_id(body.handle)
        self._require()
        try:
            intent = plugin._trace_begin(request, "ack", event_id, event_id=event_id)
            receipt = await self._ack_receipt(event_id)
            plugin._handle_event_id(body.handle)
            try:
                result = await self._acknowledge_event(event_id, receipt)
            except ProviderError as exc:
                if exc.code != "inbox_receipt_expired" or exc.outcome != "not_sent":
                    raise
                receipt = await self._ack_receipt(event_id)
                plugin._handle_event_id(body.handle)
                result = await self._acknowledge_event(event_id, receipt)
            plugin._trace_finish(intent, event_id, result)
            return result
        except ProviderError as exc:
            raise self._error(exc) from None
