"""Expose bounded, explicitly selected CCCC chat through the owning gateway."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Literal, cast

from fastapi import APIRouter, HTTPException, Query, Request
from houmao.gateway.plugins import plugin_route_action
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from houmao_cccc.client import ProviderError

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

    @classmethod
    def from_plugin(cls, plugin: CcccPlugin) -> ChatInbox:
        """Declare the managed inbox routes and their distinct action scopes."""

        inbox = cls()
        inbox.m_plugin = plugin
        inbox.m_router.add_api_route(
            "/chat/inbox",
            inbox.headers,
            methods=["GET"],
            openapi_extra=plugin_route_action("plugin.cccc.chat.inbox.read"),
        )
        inbox.m_router.add_api_route(
            "/messages/{handle}",
            inbox.details,
            methods=["GET"],
            openapi_extra=plugin_route_action("plugin.cccc.messages.read"),
        )
        inbox.m_router.add_api_route(
            "/chat/ack",
            inbox.acknowledge,
            methods=["POST"],
            openapi_extra=plugin_route_action("plugin.cccc.chat.inbox.ack"),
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
        """List a bounded page of the selected registration's unread headers."""

        plugin = self._plugin()
        plugin._queries(request, {"limit", "max_bytes", "cursor"})
        self._require()
        limits = self.limits()
        count = min(
            limit if limit is not None else limits["default_inbox_messages"],
            limits["max_inbox_messages"],
        )
        budget = self._byte_budget(max_bytes)
        arguments: dict[str, JsonValue] = {
            "binding_tag": plugin._binding_tag(),
            "limit": count,
            "max_bytes": budget,
            "per_event_overhead_bytes": self._handle_reserve(),
        }
        if cursor is not None:
            arguments["cursor"] = cursor
        try:
            page = InboxPage.model_validate(await plugin._call("chat.inbox.list", arguments))
            event_ids = [item.event_id for item in page.messages]
            if (
                len(event_ids) > min(count, page.unread_count)
                or len(set(event_ids)) != len(event_ids)
                or (page.cursor is not None) != page.has_more
                or (page.has_more and (not event_ids or page.cursor == cursor))
            ):
                raise ProviderError("invalid_provider_response")
            result = page.model_dump(mode="json", exclude={"messages"})
            result["messages"] = [
                {**item.model_dump(mode="json"), "handle": plugin._mint_handle(item.event_id)}
                for item in page.messages
            ]
            return self._checked_response(result, budget)
        except (ValidationError, UnicodeEncodeError):
            raise self._error(ProviderError("invalid_provider_response")) from None
        except ProviderError as exc:
            raise self._error(exc) from None

    async def details(
        self,
        request: Request,
        handle: str,
        max_bytes: int | None = Query(default=None, ge=1, le=_MAX_RESPONSE_BYTES),
        cursor: str | None = Query(default=None, min_length=1, max_length=_MAX_CURSOR_LENGTH),
    ) -> dict[str, JsonValue]:
        """Open one named immutable event independently of the unread queue."""

        plugin = self._plugin()
        plugin._queries(request, {"max_bytes", "cursor"})
        event_id = plugin._handle_event_id(handle)
        self._require()
        budget = self._byte_budget(max_bytes)
        guidance: dict[str, JsonValue] = {
            "ack_command": "houmao-cccc chat ack --handle HANDLE",
            "processed_command": "houmao-cccc chat mark-processed --handle HANDLE",
            "deliveries_command": "houmao-cccc chat deliveries --handle HANDLE",
        }
        reserve = self._handle_reserve() + _response_size(guidance) - 1
        try:
            detail = await self._provider_detail(event_id, budget, cursor, reserve)
            result = detail.model_dump(mode="json", exclude={"receipt"})
            result.update(guidance, handle=handle)
            response = self._checked_response(result, budget)
            plugin._remember_body_page(request, cursor, response)
            return response
        except ProviderError as exc:
            raise self._error(exc) from None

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
