"""Owner-bound CCCC chat routes and a supervised immediate receiver connection."""

from __future__ import annotations

import asyncio
import json
import math
import re
import secrets
import sqlite3
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, aclosing, asynccontextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Literal, cast

from fastapi import APIRouter, HTTPException, Query, Request
from houmao.gateway.plugins import (
    PluginChatInboxNotice,
    PluginContext,
    PluginDispatchError,
    PluginDispatchResult,
    PluginEvent,
    PluginPromptReadiness,
    plugin_request_caller,
    plugin_route_action,
)
from houmao.gateway.plugins.recovery import recovery_fields
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationError,
    field_validator,
    model_validator,
)

from houmao_cccc.client import ProviderClient, ProviderError
from houmao_cccc.configuration import CcccConfiguration, valid_group_assertion, validate_credentials
from houmao_cccc.delivery import DeliverySettings
from houmao_cccc.inbox import ChatInbox, InboxPage
from houmao_cccc.mail import MAIL_OPERATIONS, MailService
from houmao_cccc.models import MESSAGE_HANDLE
from houmao_cccc.notice import ChatNoticeStatus, NoticeWindow
from houmao_cccc.presentation import MessageEvidence
from houmao_cccc.projection import Preview
from houmao_cccc.progress import ProcessRequest, delivery_projection, record_processed
from houmao_cccc.references import ReferenceCodec, ReferenceError
from houmao_cccc.results import RESULTS
from houmao_cccc.trace import TRACE_PAGE_LIMIT, MessageTrace, TraceIntent

_CHAT_OPERATIONS = frozenset(
    {
        "binding",
        "capabilities",
        "members",
        "lease.acquire",
        "lease.renew",
        "lease.release",
        "chat.inbox.status",
        "chat.inbox.list",
        "chat.inbox.details",
        "chat.inbox.ack",
        "chat.notice.start",
        "chat.notice.settle",
        "lease.notice.next",
        "lease.stream",
        "lease.outcome",
        "chat.send",
        "chat.reply",
        "chat.retry",
        "chat.history",
        "chat.deliveries",
    }
)


class BindingRequest(BaseModel):
    """Require the caller's current binding before any connection or mutation."""

    model_config = ConfigDict(extra="forbid", strict=True)
    expected_binding_id: str = Field(min_length=1, max_length=256)


class SendRequest(BaseModel):
    """Send ordinary chat to explicitly selected CCCC recipients."""

    model_config = ConfigDict(extra="forbid", strict=True)
    operation_id: str = Field(
        min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$"
    )
    to: list[str] = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=65536)
    request_reply: bool = False

    @field_validator("text")
    @classmethod
    def _nonblank_text(cls, value: str) -> str:
        """Reject an empty operation without changing caller text."""

        if not value.strip():
            raise ValueError("Chat text must not be blank")
        value.encode("utf-8")
        return value

    @field_validator("to")
    @classmethod
    def _recipients(cls, values: list[str]) -> list[str]:
        """Keep qualified Actor addressing separate from email and other Groups."""

        if any(
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", v) is None
            and v not in {"@all", "@peers", "@foreman"}
            for v in values
        ):
            raise ValueError("Recipients must be explicit CCCC Actor identifiers")
        if len(set(values)) != len(values):
            raise ValueError("Recipients must not repeat")
        if any(v.lstrip("@") == "user" for v in values) and len(values) != 1:
            raise ValueError("Human and Actor audiences must be separate")
        return values


class ReplyRequest(BaseModel):
    """Reply through one opaque, owner-scoped message handle."""

    model_config = ConfigDict(extra="forbid", strict=True)
    operation_id: str = Field(
        min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$"
    )
    text: str = Field(min_length=1, max_length=65536)

    @field_validator("text")
    @classmethod
    def _nonblank_text(cls, value: str) -> str:
        """Reject blank replies without silently editing the message."""

        return SendRequest._nonblank_text(value)


class RetryRequest(BindingRequest):
    """Request a fresh sender-authorized attempt, separate from a stored send."""

    event_ref: str | None = Field(default=None, min_length=1, max_length=8192)
    handle: str | None = Field(default=None, min_length=1, max_length=128)
    actor_ids: list[str] = Field(min_length=1, max_length=100)
    allow_uncertain_retry: bool = False

    @model_validator(mode="after")
    def _single_target(self) -> RetryRequest:
        """Require one scoped reference to the original stored message."""
        if (self.handle is None) == (self.event_ref is None):
            raise ValueError("Select one original message handle or event reference.")
        return self

    @field_validator("actor_ids")
    @classmethod
    def _recipients(cls, values: list[str]) -> list[str]:
        """Validate concrete recipient selections before provider access."""

        return SendRequest._recipients(values)


class DeliveryUpdate(BaseModel):
    """Replace current-run settings only at the selected revision."""

    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)
    settings: DeliverySettings


_HANDLE_TTL_SECONDS = 3600.0
_HANDLE_LIMIT = 4096
_HISTORY_TARGET_GUIDANCE = "Select the exact message in authorized CCCC chat history."
_STAGING_COUNT = 32
_OFFER_FRAME_RESERVE_BYTES = 128
_TRACE_READ_ACTION = "plugin.cccc.messages.trace.read"


def _object(value: JsonValue) -> dict[str, JsonValue]:
    """Require a provider object before projecting its fields."""

    if not isinstance(value, dict):
        raise ProviderError("invalid_provider_response", 503, False)
    return value


def _string(value: JsonValue) -> str:
    """Require a finite nonempty provider identifier or content field."""

    if not isinstance(value, str) or not value:
        raise ProviderError("invalid_provider_response", 503, False)
    return value


class CcccPlugin:
    """Manage one immutable Actor connection without owning the agent body."""

    def __init__(self) -> None:
        """Prepare resource-free state; the host owns activation and workers."""

        self.m_context: PluginContext | None = None
        self.m_config: CcccConfiguration | None = None
        self.m_router: APIRouter = APIRouter()
        self.m_codec: ReferenceCodec | None = None
        self.m_client: ProviderClient | None = None
        self.m_active: bool = False
        self.m_want_connected: bool = False
        self.m_epoch: int = 0
        self.m_phase: str = "unattached"
        self.m_error_code: str | None = None
        self.m_provider_capabilities: dict[str, JsonValue] = {}
        self.m_lease: dict[str, JsonValue] | None = None
        self.m_change: asyncio.Event = asyncio.Event()
        self.m_transition: asyncio.Lock = asyncio.Lock()
        self.m_session_task: asyncio.Task[None] | None = None
        self.m_operations: set[asyncio.Task[object]] = set()
        self.m_mail: MailService | None = None
        self.m_inbox: ChatInbox | None = None
        self.m_desired: DeliverySettings = DeliverySettings()
        self.m_effective: DeliverySettings | None = None
        self.m_delivery_revision: int = 0
        self.m_delivery_change: asyncio.Event = asyncio.Event()
        self.m_rotate: asyncio.Event = asyncio.Event()
        self.m_notice_window: NoticeWindow | None = None
        self.m_connection_token: str | None = None
        self.m_handles: dict[str, tuple[str, float]] = {}
        self.m_message_evidence: MessageEvidence | None = None

    @classmethod
    def from_config(cls, context: PluginContext, config: CcccConfiguration) -> CcccPlugin:
        """Stage relative routes without reading private state or credentials."""

        plugin = cls()
        plugin.m_context = context
        plugin.m_config = config
        plugin.m_desired = config.delivery
        plugin.m_mail = MailService.from_plugin(plugin)
        plugin.m_inbox = ChatInbox.from_plugin(plugin)
        plugin._register_routes()
        return plugin

    @property
    def router(self) -> APIRouter:
        """Return the host-staged relative HTTP route collection."""

        return self.m_router

    def lifespan(self) -> AbstractAsyncContextManager[None]:
        """Open selected resources only during host-authorized activation."""

        return self._lifespan()

    @asynccontextmanager
    async def _lifespan(self) -> AsyncIterator[None]:
        """Initialize the selected client and supervise background connection."""

        context = self._context()
        self.m_codec = ReferenceCodec.from_context(context)
        self.m_client = self._new_client()
        self.m_active = True
        self.m_want_connected = True
        context.workers.start_soon("cccc-receiver", self._connection_worker)
        observe = getattr(context.events, "observe_model_input", None)
        if self._config().progress_endpoint is not None and callable(observe):
            try:
                evidence = MessageEvidence(context.state.path("message-evidence.sqlite3"), observe)
            except (OSError, sqlite3.Error):
                context.log("cccc_model_evidence_unavailable")
            else:
                self.m_message_evidence = evidence
                context.workers.start_soon("cccc-message-evidence", lambda: evidence.run(self))
        try:
            yield
        finally:
            self.m_active = False
            await self._retire()
            # The host revokes its public ports before exiting plugin lifespans.
            # Its final snapshot owns the disconnected status after this cleanup.
            self.m_phase = "disconnected"
            self.m_error_code = None
            self.m_message_evidence = None

    def _remember_body_page(
        self, request: Request, cursor: str | None, response: dict[str, JsonValue]
    ) -> None:
        """Track successful self detail response digests when the backend can verify input."""

        evidence = self.m_message_evidence
        if evidence is None:
            return
        caller = plugin_request_caller(request)
        if caller is None or caller.kind != "self":
            return
        try:
            evidence.remember(cursor, response)
        except (OSError, sqlite3.Error):
            self._context().log("cccc_model_evidence_unavailable")

    def _context(self) -> PluginContext:
        """Resolve the configured context without exposing implementation internals."""

        assert self.m_context is not None
        return self.m_context

    def _config(self) -> CcccConfiguration:
        """Resolve immutable settings after factory construction."""

        assert self.m_config is not None
        return self.m_config

    def _references(self) -> ReferenceCodec:
        """Require active-lifespan reference authority."""

        if self.m_codec is None:
            raise ProviderError("plugin_unavailable", 503, True)
        return self.m_codec

    def _new_client(self) -> ProviderClient:
        """Read only the selected credential document and validate fixed scope."""

        context = self._context()
        token = validate_credentials(
            self._config(), context.owner.agent_id, context.credentials.read()
        )
        return ProviderClient.from_config(self._config(), token)

    def _report(self, phase: str, error: ProviderError | None = None) -> None:
        """Publish content-free local and host connection snapshots."""

        self.m_phase = phase
        self.m_error_code = error.code if error else None
        state = "reconnecting" if phase == "connecting" else phase
        retry_at = None
        if error is not None and error.retry_after_seconds is not None:
            retry_at = (
                datetime.now(timezone.utc) + timedelta(seconds=error.retry_after_seconds)
            ).isoformat()
        self._context().report_connection(state, retry_at=retry_at)

    def _current(self, epoch: int) -> bool:
        """Fence work retired by disconnect, refresh, or host shutdown."""

        return self.m_active and self.m_want_connected and epoch == self.m_epoch

    async def _connection_worker(self) -> None:
        """Restore connectivity without replaying historical message payloads."""

        while self.m_active:
            if not self.m_want_connected:
                self.m_change.clear()
                if not self.m_want_connected and self.m_active:
                    await self.m_change.wait()
                continue
            epoch = self.m_epoch
            client = self.m_client
            if client is None:
                await self._pause(self._config().reconnect_delay_seconds)
                continue
            lease: dict[str, JsonValue] | None = None
            retry_delay = self._config().reconnect_delay_seconds
            rotate = False
            try:
                self._report("connecting")
                self.m_rotate.clear()
                await client.verify_binding()
                capabilities = await client.capabilities()
                self._validate_capabilities(capabilities)
                self.m_provider_capabilities = capabilities
                transport = self.m_desired.transport
                self._require_transport(capabilities, transport)
                lease = await client.request(
                    "lease.acquire",
                    {
                        "transport": transport,
                        "receiver": "gateway",
                        "chat_contract": "inbox_notices_v1",
                        "binding_tag": self._binding_tag(),
                    },
                )
                _string(lease.get("lease_id"))
                if type(lease.get("lease_generation")) not in (int, str):
                    raise ProviderError("invalid_provider_response", 503, False)
                if not self._current(epoch):
                    continue
                if transport != self.m_desired.transport:
                    continue
                self.m_lease = lease
                self.m_effective = self.m_desired
                self.m_notice_window = NoticeWindow(self.m_effective)
                self.m_connection_token = secrets.token_urlsafe(18)
                self._report("connected")
                self.m_session_task = asyncio.create_task(
                    self._receive_session(client, lease, epoch, self.m_notice_window)
                )
                await self.m_session_task
                rotate = self.m_rotate.is_set()
            except asyncio.CancelledError:
                if not self.m_active or epoch == self.m_epoch:
                    raise
            except ProviderError as exc:
                if self._current(epoch):
                    self._report("reconnecting" if exc.retryable else "degraded", exc)
                    if exc.retry_after_seconds is not None:
                        retry_delay = max(retry_delay, min(exc.retry_after_seconds, 45.0))
            except Exception:
                if self._current(epoch):
                    self._report("degraded", ProviderError("connection_failed", 503, True))
            finally:
                self.m_session_task = None
                self.m_connection_token = None
                self.m_effective = None
                self.m_notice_window = None
                self.m_handles.clear()
                self._signal_delivery_change()
                if lease is not None:
                    await self._release(client, lease)
                if epoch == self.m_epoch:
                    self.m_lease = None
            if self._current(epoch) and not rotate:
                await self._pause(retry_delay)

    def _validate_capabilities(self, capabilities: dict[str, JsonValue]) -> None:
        """Require qualified chat and receiver operations before intake."""

        operations = capabilities.get("operations")
        required = _CHAT_OPERATIONS - {"binding", "capabilities", "lease.stream"}
        if (
            type(capabilities.get("protocol_version")) is not int
            or capabilities.get("protocol_version") != 2
            or not isinstance(operations, list)
        ):
            raise ProviderError("receiver_incompatible", 503, False)
        if not self._supports_inbox(capabilities) or not required.issubset(
            {v for v in operations if isinstance(v, str)}
        ):
            raise ProviderError("receiver_incompatible", 503, False)
        limits = capabilities.get("limits")
        if not isinstance(limits, dict):
            raise ProviderError("receiver_incompatible", 503, False)
        for name in (
            "max_event_bytes",
            "max_history_limit",
            "max_response_bytes",
            "lease_seconds",
            "max_batch_messages",
            "max_batch_bytes",
            "max_handoff_seconds",
            "max_inbox_messages",
            "max_inbox_bytes",
            "default_inbox_messages",
            "default_inbox_bytes",
        ):
            value = limits.get(name)
            minimum = _OFFER_FRAME_RESERVE_BYTES if name == "max_batch_bytes" else 0
            if type(value) is not int or value <= minimum:
                raise ProviderError("receiver_incompatible", 503, False)

    @staticmethod
    def _supports_inbox(capabilities: dict[str, JsonValue]) -> bool:
        """Check the provider feature that replaces managed body offers."""

        features = capabilities.get("features")
        return isinstance(features, dict) and features.get("chat_inbox_notices_v1") is True

    def _inbox_qualified(self) -> bool:
        """Expose only a complete, negotiated inbox contract."""

        return self._supports_inbox(self.m_provider_capabilities)

    def _binding_tag(self) -> str:
        """Derive an opaque stable binding tag for provider decisions."""

        return sha256(self._context().binding_id.encode("utf-8")).hexdigest()

    @staticmethod
    def _require_transport(capabilities: dict[str, JsonValue], transport: str) -> None:
        """Verify provider qualification for the requested notice transport."""

        operations = capabilities.get("operations")
        if (
            not CcccPlugin._supports_inbox(capabilities)
            or not isinstance(operations, list)
            or "chat.inbox.status" not in operations
            or (transport == "push" and "lease.stream" not in operations)
        ):
            raise ProviderError("receiver_incompatible", 503, False)

    def _limits(self) -> dict[str, JsonValue]:
        """Expose only negotiated finite limits, constrained by local implementation."""

        config = self._config()
        defaults = {
            "max_event_bytes": config.max_event_bytes,
            "max_history_limit": 100,
            "max_response_bytes": config.max_response_bytes,
            "lease_seconds": 45,
            "max_batch_messages": _STAGING_COUNT,
            "max_batch_bytes": min(config.max_response_bytes, config.max_event_bytes),
            "max_handoff_seconds": 15,
        }
        limits = self.m_provider_capabilities.get("limits")
        if not isinstance(limits, dict):
            return dict(defaults)
        return {
            name: min(limit, value) if type(value := limits.get(name)) is int else limit
            for name, limit in defaults.items()
        }

    async def _pause(self, seconds: float) -> None:
        """Wait for a bounded reconnect delay or an explicit transition."""

        self.m_change.clear()
        try:
            await asyncio.wait_for(self.m_change.wait(), timeout=max(seconds, 0.01))
        except TimeoutError:
            pass

    async def _receive_session(
        self,
        client: ProviderClient,
        lease: dict[str, JsonValue],
        epoch: int,
        window: NoticeWindow,
    ) -> None:
        """Supervise one chat notice dispatcher and independent Mail notices."""

        transport = window.settings.transport
        intake_task = asyncio.create_task(self._observe_inbox(client, lease, epoch, window))
        notices = asyncio.create_task(self._notices(client, lease, epoch, transport))
        dispatch = asyncio.create_task(self._dispatch_notices(client, lease, epoch, window))
        rotation = asyncio.create_task(self.m_rotate.wait())
        tasks = [
            asyncio.create_task(self._renew(client, lease, epoch)),
            intake_task,
            notices,
            dispatch,
            rotation,
        ]
        try:
            done, _pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            if self.m_rotate.is_set():
                intake_task.cancel()
                notices.cancel()
                self._signal_delivery_change()
                try:
                    async with asyncio.timeout(self._config().request_timeout_seconds + 2.0):
                        await dispatch
                except TimeoutError:
                    pass
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    @staticmethod
    def _lease_arguments(lease: dict[str, JsonValue]) -> dict[str, JsonValue]:
        """Forward only provider-issued lease identity and generation."""

        return {"lease_id": lease["lease_id"], "lease_generation": lease["lease_generation"]}

    async def _renew(self, client: ProviderClient, lease: dict[str, JsonValue], epoch: int) -> None:
        """Keep the current lease alive without granting replacement authority."""

        while self._current(epoch):
            await asyncio.sleep(self._config().renew_interval_seconds)
            if self._current(epoch):
                await client.request("lease.renew", self._lease_arguments(lease))

    def _signal_delivery_change(self) -> None:
        """Wake all current lease workers without clearing another waiter's signal."""

        self.m_delivery_change.set()
        self.m_delivery_change = asyncio.Event()

    async def _wait_for_delivery_change(self, timeout: float) -> None:
        """Wait for changed capacity, settings, or a bounded timer."""

        try:
            async with asyncio.timeout(max(timeout, 0.001)):
                await self.m_delivery_change.wait()
        except TimeoutError:
            pass

    def _intaking(self, epoch: int) -> bool:
        """Reject new work once an orderly transport rotation has been requested."""

        return self._current(epoch) and not self.m_rotate.is_set()

    @staticmethod
    def _notice_status(result: dict[str, JsonValue]) -> ChatNoticeStatus:
        """Validate the bounded projection before using it for dispatch."""

        try:
            return ChatNoticeStatus.model_validate(result)
        except ValidationError:
            raise ProviderError("invalid_provider_response", 503, False) from None

    def _notice_arguments(self, lease: dict[str, JsonValue]) -> dict[str, JsonValue]:
        """Anchor a notice operation to the current lease and logical binding."""

        return {**self._lease_arguments(lease), "binding_tag": self._binding_tag()}

    async def _observe_inbox(
        self, client: ProviderClient, lease: dict[str, JsonValue], epoch: int, window: NoticeWindow
    ) -> None:
        """Reconcile the current snapshot, then observe push or scheduled poll changes."""

        loop = asyncio.get_running_loop()
        key = self._notice_arguments(lease)
        while self._intaking(epoch):
            result = await client.request("chat.inbox.status", key)
            status = self._notice_status(result)
            if window.observe(status, loop.time()):
                self._signal_delivery_change()
            if window.settings.transport == "pull":
                await self._wait_for_delivery_change(window.settings.pull_interval)
                continue
            assert window.observation is not None
            async with aclosing(
                client.offer_stream(
                    _string(lease.get("lease_id")),
                    cast(int | str, lease["lease_generation"]),
                    kind="chat_notice",
                    limit=32,
                    max_bytes=cast(int, self._limits()["max_batch_bytes"]),
                    after_sequence=window.observation.revision,
                )
            ) as stream:
                async for offer in stream:
                    if not self._intaking(epoch):
                        return
                    config = self._config()
                    status = self._notice_status(offer)
                    if (
                        offer.get("kind") != "chat_notice"
                        or offer.get("sequence") != status.revision
                        or offer.get("actor_id") != config.actor_id
                        or offer.get("actor_generation") != config.actor_generation
                        or offer.get("group_id") != config.group_id
                        or offer.get("lease_generation") != lease["lease_generation"]
                    ):
                        raise ProviderError("invalid_provider_response", 503, False)
                    if window.observe(status, loop.time()):
                        self._signal_delivery_change()

    async def _notices(
        self, client: ProviderClient, lease: dict[str, JsonValue], epoch: int, transport: str
    ) -> None:
        """Keep immediate Mail notice intake independent of chat credit and batching."""

        lease_args = self._lease_arguments(lease)
        if transport == "pull":
            while self._intaking(epoch):
                result = await client.request("lease.notice.next", lease_args)
                offer = result.get("offer")
                if self._intaking(epoch) and offer is not None:
                    await self._offer(client, lease, _object(offer), epoch)
                await self._wait_for_delivery_change(0.5)
            return
        lease_id = _string(lease.get("lease_id"))
        generation = cast(int | str, lease["lease_generation"])
        sequence = 0
        while self._intaking(epoch):
            async with aclosing(
                client.offer_stream(
                    lease_id,
                    generation,
                    kind="mail_notice",
                    limit=1,
                    max_bytes=cast(int, self._limits()["max_batch_bytes"]),
                    after_sequence=sequence,
                )
            ) as stream:
                async for offer in stream:
                    if not self._intaking(epoch):
                        return
                    current = offer.get("sequence")
                    if type(current) is not int or current <= 0:
                        raise ProviderError("invalid_offer", 422, False)
                    if current > sequence:
                        await self._offer(client, lease, offer, epoch)
                        sequence = current

    @staticmethod
    async def _decision(
        client: ProviderClient, operation: str, arguments: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Reconcile one ambiguous provider response using the original decision ID."""

        try:
            return await client.request(operation, arguments)
        except ProviderError as error:
            if not error.retryable and error.outcome != "unknown":
                raise
            return await client.request(operation, arguments)

    async def _dispatch_notices(
        self, client: ProviderClient, lease: dict[str, JsonValue], epoch: int, window: NoticeWindow
    ) -> None:
        """Dispatch one fresh count after the normal body readiness check."""

        loop = asyncio.get_running_loop()
        key = self._notice_arguments(lease)
        events = self._context().events
        while self._intaking(epoch):
            deadline = window.deadline
            if deadline is None or deadline > loop.time():
                await self._wait_for_delivery_change(
                    1.0 if deadline is None else deadline - loop.time()
                )
                continue
            try:
                readiness = await events.wait_until_ready(timeout_seconds=1.0)
            except PluginDispatchError as error:
                if error.error_code not in {"not_ready", "body_replaced"}:
                    raise
                await self._wait_for_delivery_change(0.1)
                continue
            if readiness is None or not self._intaking(epoch):
                continue
            status = self._notice_status(await client.request("chat.inbox.status", key))
            window.observe(status, loop.time())
            if not status.eligible or not self._intaking(epoch):
                continue
            dispatch_id = secrets.token_urlsafe(18)
            handoff_deadline = loop.time() + cast(int, self._limits()["max_handoff_seconds"])
            start = await self._decision(
                client,
                "chat.notice.start",
                {**key, "dispatch_id": dispatch_id, "watermark": status.watermark},
            )
            current = self._notice_status(start)
            window.observe(current, loop.time())
            disposition = start.get("outcome")
            if disposition in {"covered", "empty", "stale"}:
                continue
            if (
                disposition != "started"
                or start.get("dispatch_id") != dispatch_id
                or current.watermark != status.watermark
                or current.unread_count == 0
            ):
                raise ProviderError("invalid_provider_response", 503, False)
            window.dispatched(current.watermark)
            await self._handoff_notice(
                client, key, epoch, current, dispatch_id, readiness, handoff_deadline
            )
            fresh = self._notice_status(await client.request("chat.inbox.status", key))
            window.observe(fresh, loop.time())

    async def _handoff_notice(
        self,
        client: ProviderClient,
        key: dict[str, JsonValue],
        epoch: int,
        status: ChatNoticeStatus,
        dispatch_id: str,
        readiness: PluginPromptReadiness,
        handoff_deadline: float,
    ) -> None:
        """Settle only the registered wake-up, preserving ambiguous native admission."""

        key = {**key, "dispatch_id": dispatch_id}
        event = PluginEvent(
            source_event_id=f"cccc-chat-notice:{dispatch_id}",
            presentation=PluginChatInboxNotice(unread_count=status.unread_count),
        )
        outcome = "deferred"
        admission: PluginDispatchResult | None = None
        code: str | None = "connection_retired"
        retryable = True
        try:
            if self._intaking(epoch):
                timeout = min(
                    self._config().request_timeout_seconds,
                    handoff_deadline - asyncio.get_running_loop().time(),
                )
                if timeout > 0:
                    async with asyncio.timeout(timeout):
                        admission = await self._context().events.dispatch(
                            event, readiness=readiness
                        )
                    outcome, code, retryable = "accepted", None, False
                else:
                    code = "dispatch_timeout"
        except PluginDispatchError as error:
            if error.dispatch_outcome == "unknown":
                outcome = "uncertain"
            elif error.error_code in {"not_ready", "body_replaced", "plugin_unavailable"}:
                outcome = "deferred"
            else:
                outcome = "failed"
            code, retryable = error.error_code, error.retryable
        except TimeoutError:
            outcome, code, retryable = "uncertain", "dispatch_timeout", True
        except asyncio.CancelledError:
            try:
                async with asyncio.timeout(1.0):
                    await client.request(
                        "chat.notice.settle",
                        {
                            **key,
                            "outcome": "uncertain",
                            "error_code": "dispatch_cancelled",
                            "retryable": True,
                        },
                    )
            except (ProviderError, TimeoutError):
                pass
            raise
        except Exception:
            outcome, code, retryable = "uncertain", "dispatch_failed", True
        result = await self._decision(
            client,
            "chat.notice.settle",
            {**key, "outcome": outcome, "error_code": code, "retryable": retryable},
        )
        if (
            result.get("dispatch_id") != dispatch_id
            or result.get("outcome") != outcome
            or result.get("watermark") != status.watermark
        ):
            raise ProviderError("invalid_provider_response", 503, False)
        if (
            admission is not None
            and admission.native_admission == "queued"
            and admission.native_prompt_id is not None
            and self._intaking(epoch)
        ):
            await self._remember_queued_notice(client, key, status, admission.native_prompt_id)

    async def _remember_queued_notice(
        self,
        client: ProviderClient,
        notice: dict[str, JsonValue],
        dispatched: ChatNoticeStatus,
        admission_id: str,
    ) -> None:
        """Record exact IDs only when a stable snapshot belongs to the queued notice."""

        evidence = self.m_message_evidence
        if evidence is None:
            return
        scope = {key: val for key, val in notice.items() if key != "dispatch_id"}
        try:
            async with asyncio.timeout(1):
                before = self._notice_status(await client.request("chat.inbox.status", scope))
                if (
                    before.watermark != dispatched.watermark
                    or before.unread_count != dispatched.unread_count
                ):
                    return
                page = InboxPage.model_validate(
                    await client.request(
                        "chat.inbox.list",
                        {
                            "binding_tag": self._binding_tag(),
                            "limit": 10,
                            "max_bytes": 8192,
                        },
                    )
                )
                after = self._notice_status(await client.request("chat.inbox.status", scope))
            if before == after and page.unread_count == before.unread_count:
                evidence.remember_queued({item.event_id for item in page.messages}, admission_id)
        except (TimeoutError, ProviderError, ValidationError, OSError, sqlite3.Error):
            self._context().log("cccc_queue_evidence_unavailable")

    async def _offer(
        self,
        client: ProviderClient,
        lease: dict[str, JsonValue],
        offer: dict[str, JsonValue],
        epoch: int,
    ) -> None:
        """Dispatch one content-free Mail notice and settle its immediate outcome."""

        arguments = self._lease_arguments(lease)
        arguments["attempt_id"] = _string(offer.get("attempt_id"))
        arguments.update(outcome="failed", retryable=False, error_code="invalid_offer")
        try:
            event_id = _string(offer.get("event_id"))
            pending_count = offer.get("pending_count")
            remaining = offer.get("remaining_seconds")
            config = self._config()
            if (
                not self._current(epoch)
                or offer.get("kind") != "mail_notice"
                or self.m_mail is None
                or not self.m_mail.qualified()
                or offer.get("group_id") != config.group_id
                or offer.get("actor_id") != config.actor_id
                or offer.get("actor_generation") != config.actor_generation
                or offer.get("lease_generation") != lease.get("lease_generation")
                or type(pending_count) is not int
                or not 0 <= pending_count <= 2147483647
                or type(remaining) not in (int, float)
                or not math.isfinite(cast(float, remaining))
                or cast(float, remaining) <= 0
            ):
                raise ProviderError("invalid_offer", 422, False)
            context = self._context()
            from houmao_cccc.managed import commands

            guidance = [
                row.scoped_example(context.instance_id)
                for row in commands.operations
                if row.operation_id in {"cccc-mail.peek", "cccc-mail.consume"}
            ]
            event = PluginEvent(
                source_event_id=event_id,
                text=f"CCCC deferred Mail has {pending_count} pending. " + " ".join(guidance),
                metadata={
                    "backend": "cccc-mail",
                    "kind": "mail_notice",
                    "pending_count": pending_count,
                },
            )
            max_event_bytes = cast(int, self._limits()["max_event_bytes"])
            if len(event.model_dump_json().encode("utf-8")) > max_event_bytes:
                raise ProviderError("event_too_large", 422, False)
            async with asyncio.timeout(min(cast(float, remaining), config.request_timeout_seconds)):
                await self._context().events.dispatch(event)
            if not self._current(epoch):
                raise ProviderError("connection_retired", 503, True, outcome="unknown")
            arguments.update(outcome="accepted", retryable=False, error_code=None)
        except PluginDispatchError as exc:
            outcome = (
                "uncertain"
                if exc.dispatch_outcome == "unknown"
                else "refused"
                if exc.status_code == 409
                else "failed"
            )
            arguments.update(outcome=outcome, retryable=exc.retryable, error_code=exc.error_code)
        except ProviderError as exc:
            arguments.update(
                outcome="uncertain" if exc.outcome == "unknown" else "failed",
                retryable=exc.retryable,
                error_code=exc.code,
            )
        except TimeoutError:
            arguments.update(outcome="uncertain", retryable=True, error_code="dispatch_timeout")
        except asyncio.CancelledError:
            arguments.update(outcome="uncertain", retryable=True, error_code="dispatch_cancelled")
            try:
                async with asyncio.timeout(1.0):
                    await client.request("lease.outcome", arguments)
            except Exception:
                pass
            raise
        except Exception:
            arguments.update(outcome="uncertain", retryable=True, error_code="dispatch_failed")
        await client.request("lease.outcome", arguments)

    async def _release(self, client: ProviderClient, lease: dict[str, JsonValue]) -> None:
        """Best-effort release of this process's lease, without forced takeover."""

        try:
            async with asyncio.timeout(1.0):
                await client.request("lease.release", self._lease_arguments(lease))
        except Exception:
            pass

    async def _retire(self) -> None:
        """Revoke the local epoch and drain live work before closing the client."""

        self.m_want_connected = False
        self.m_epoch += 1
        self.m_change.set()
        self._signal_delivery_change()
        session = self.m_session_task
        if session is not None:
            session.cancel()
            await asyncio.gather(session, return_exceptions=True)
        current = asyncio.current_task()
        operations = [task for task in self.m_operations if task is not current]
        for operation in operations:
            operation.cancel()
        if operations:
            await asyncio.gather(*operations, return_exceptions=True)
        client, self.m_client = self.m_client, None
        lease, self.m_lease = self.m_lease, None
        if client is not None:
            if lease is not None:
                await self._release(client, lease)
            await client.aclose()

    async def _call(
        self, operation: str, arguments: dict[str, JsonValue], *, mutation: bool = False
    ) -> dict[str, JsonValue]:
        """Perform one current-binding call without mutation retry or rebind."""

        client = self.m_client
        epoch = self.m_epoch
        token = self.m_connection_token
        if (
            client is None
            or token is None
            or self.m_phase != "connected"
            or not self._intaking(epoch)
        ):
            raise ProviderError("receiver_unavailable", 503, True)
        task = cast(asyncio.Task[object], asyncio.current_task())
        self.m_operations.add(task)
        try:
            result = await client.request(operation, arguments)
            if not self._intaking(epoch) or token != self.m_connection_token:
                raise ProviderError(
                    "connection_retired", 503, True, outcome="unknown" if mutation else "not_sent"
                )
            return result
        except asyncio.CancelledError:
            if not self._current(epoch):
                raise ProviderError(
                    "connection_retired", 503, True, outcome="unknown" if mutation else "not_sent"
                ) from None
            raise
        finally:
            self.m_operations.discard(task)

    def _expect_binding(self, binding_id: str) -> None:
        """Refuse stale selection before service reads or mutation."""

        if binding_id != self._context().binding_id:
            raise HTTPException(409, detail={"error_code": "binding_conflict", "retryable": False})

    def _mint_handle(self, event_id: str) -> str:
        """Issue a bounded gateway-run and receiver-generation scoped message handle."""

        now = asyncio.get_running_loop().time()
        while self.m_handles:
            oldest = next(iter(self.m_handles))
            if len(self.m_handles) < _HANDLE_LIMIT and self.m_handles[oldest][1] > now:
                break
            del self.m_handles[oldest]
        handle = f"msg_{self._context().instance_id}.{secrets.token_urlsafe(12)}"
        self.m_handles[handle] = event_id, now + _HANDLE_TTL_SECONDS
        return handle

    def _handle_event_id(self, handle: str) -> str:
        """Resolve a live handle without interpreting provider-controlled input as an ID."""

        if MESSAGE_HANDLE.fullmatch(handle) is None:
            raise HTTPException(422, detail=recovery_fields("invalid_message_handle", False))
        entry = self.m_handles.get(handle)
        if (
            entry is None
            or entry[1] <= asyncio.get_running_loop().time()
            or self.m_connection_token is None
            or self.m_rotate.is_set()
        ):
            raise HTTPException(
                409,
                detail={
                    **recovery_fields("message_handle_stale", False),
                    "guidance": _HISTORY_TARGET_GUIDANCE,
                },
            )
        return entry[0]

    @staticmethod
    async def _without_body(request: Request) -> None:
        """Reject extraneous wire fields on a marker that selects only a path handle."""
        async for chunk in request.stream():
            if chunk:
                raise HTTPException(422, detail=recovery_fields("unexpected_body", False))

    @staticmethod
    def _queries(request: Request, allowed: set[str]) -> None:
        """Reject unsupported ordinary query inputs rather than accepting overrides."""

        if set(request.query_params) - allowed:
            raise HTTPException(422, detail=recovery_fields("unsupported_query", False))

    def _event_id(self, event_ref: str) -> str:
        """Validate an event targeting handle before issuing provider access."""

        try:
            value = self._references().decode(event_ref, "event")
            return _string(_object(value).get("event_id"))
        except (ReferenceError, ProviderError):
            raise HTTPException(
                422,
                detail={
                    **recovery_fields("reference_scope_error", False),
                    "guidance": _HISTORY_TARGET_GUIDANCE,
                },
            ) from None

    def _decorate_event(self, value: JsonValue) -> dict[str, JsonValue]:
        """Preserve native event provenance and attach an owner-scoped handle."""

        event = dict(_object(value))
        event_id = _string(event.get("id"))
        event["event_id"] = event_id
        event["event_ref"] = self._references().encode("event", {"event_id": event_id})
        if self.m_connection_token is not None:
            event["handle"] = self._mint_handle(event_id)
        return event

    def _decorate_result(self, result: dict[str, JsonValue]) -> dict[str, JsonValue]:
        """Attach current binding and scoped targeting without changing native facts."""

        projected = dict(result)
        projected.update(backend="cccc-chat", binding_id=self._context().binding_id)
        if projected.get("event") is not None:
            projected["event"] = self._decorate_event(projected["event"])
        if "deliveries" in projected:
            receipts = projected["deliveries"]
            if not isinstance(receipts, list):
                raise ProviderError("invalid_provider_response")
            projected["deliveries"] = [self._project_delivery(receipt) for receipt in receipts]
        return projected

    @staticmethod
    def _project_delivery(receipt: JsonValue) -> dict[str, JsonValue]:
        """Project exact recipient evidence without returning its inbox count."""

        fields = {
            "id",
            "attempt_id",
            "event_id",
            "actor_id",
            "actor_generation",
            "lease_generation",
            "sequence",
            "state",
            "retryable",
            "error_code",
            "record_kind",
            "inbox_state",
            "retrieved",
        }
        incoming = _object(receipt)
        projected: dict[str, JsonValue] = {
            key: value for key, value in incoming.items() if key in fields
        }
        if (notice := incoming.get("notice")) is not None:
            summary = _object(notice)
            watermark = summary.get("watermark")
            if type(watermark) is not int or watermark < 0:
                raise ProviderError("invalid_provider_response")
            projected["notice"] = {
                "dispatch_id": _string(summary.get("dispatch_id")),
                "outcome": _string(summary.get("outcome")),
                "watermark": watermark,
            }
            if projected.get("record_kind") == "notice":
                projected["notice"] = {
                    **_object(projected["notice"]),
                    **{key: summary[key] for key in ("retryable", "error_code") if key in summary},
                }
        return projected

    def _stored_result(
        self, result: dict[str, JsonValue], operation_id: str
    ) -> dict[str, JsonValue]:
        """Require provider storage evidence and preserve ambiguity on malformed replies."""

        try:
            if result.get("stored") is not True or not isinstance(result.get("event"), dict):
                raise ProviderError("invalid_provider_response")
            projected = self._decorate_result(result)
        except (ProviderError, ReferenceError):
            raise ProviderError("invalid_provider_response", 503, True, outcome="unknown") from None
        projected["operation_id"] = operation_id
        return projected

    def _trace_store(self) -> MessageTrace:
        """Resolve private evidence storage inside the selected binding."""

        try:
            return MessageTrace.from_context(self._context(), self._config())
        except (OSError, ValueError):
            raise ProviderError("message_trace_unavailable", 503, True) from None

    def _trace_begin(
        self,
        request: Request | None,
        operation: str,
        operation_id: str,
        *,
        event_id: str | None = None,
        parent_event_id: str | None = None,
        evidence_kind: str | None = None,
        arguments: dict[str, JsonValue] | None = None,
    ) -> TraceIntent:
        """Reserve a durable operation using the gateway's admitted caller."""

        context = self._context()
        resource = f"plugin:{context.instance_id}:{context.binding_id}"
        caller = plugin_request_caller(request, resource=resource) if request is not None else None
        if request is not None and caller is None:
            raise ProviderError("message_trace_authority_required", 403)
        return self._trace_store().begin(
            caller,
            operation,
            operation_id,
            event_id=event_id,
            parent_event_id=parent_event_id,
            evidence_kind="provider_inbox_ack" if operation == "ack" else evidence_kind,
            arguments=arguments,
        )

    def _trace_finish(
        self, intent: TraceIntent, event_id: str, outcome: dict[str, JsonValue]
    ) -> None:
        """Retain signed evidence of a validated provider or harness outcome."""

        try:
            self._trace_store().finish(intent, event_id, outcome)
        except ProviderError as exc:
            raise ProviderError(
                exc.code, exc.status_code, exc.retryable, outcome="unknown"
            ) from None

    async def _chat_mutation(
        self,
        request: Request,
        operation: Literal["send", "reply"],
        operation_id: str,
        arguments: dict[str, JsonValue],
        *,
        parent_event_id: str | None = None,
    ) -> dict[str, JsonValue]:
        """Correlate native chat and use read-only recovery when its event is known."""

        trace = self._trace_store()
        intent = self._trace_begin(
            request, operation, operation_id, parent_event_id=parent_event_id, arguments=arguments
        )
        if not intent.created:
            recovered = trace.committed_event(intent)
            if recovered is None:
                raise ProviderError("operation_pending", 409, outcome="unknown")
            return {
                "status": "stored",
                "handle": self._mint_handle(recovered),
                "operation_id": operation_id,
            }
        result = await self._call(f"chat.{operation}", arguments, mutation=True)
        try:
            event = _object(result.get("event"))
            data = _object(event.get("data"))
            event_id = _string(event.get("id"))
            if (
                result.get("stored") is not True
                or event.get("by") != self._config().actor_id
                or event.get("kind") != "chat.message"
                or data.get("reply_to") != parent_event_id
                or data.get("text") != arguments["text"]
            ):
                raise ProviderError("invalid_provider_response")
        except ProviderError:
            raise ProviderError("invalid_provider_response", 503, outcome="unknown") from None
        self._trace_finish(intent, event_id, {"stored": True, "event_id": event_id})
        if self.m_inbox is not None:
            self.m_inbox.m_projection.remember(
                event_id, Preview.from_text(_string(data.get("text")))
            )
        return {
            "status": "stored",
            "handle": self._mint_handle(event_id),
            "operation_id": operation_id,
        }

    async def reconcile(self, request: Request, operation_id: str) -> dict[str, JsonValue]:
        """Resolve the original write using only its trace or retained native evidence."""

        self._queries(request, set())
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", operation_id):
            raise HTTPException(422, detail={"error_code": "invalid_operation_id"})
        context = self._context()
        caller = plugin_request_caller(
            request, resource=f"plugin:{context.instance_id}:{context.binding_id}"
        )
        if caller is None:
            raise HTTPException(403, detail={"error_code": "operation_forbidden"})
        try:
            record = self._trace_store().lookup(operation_id, caller)
            unknown: dict[str, JsonValue] = {
                "status": "unknown",
                "operation_id": operation_id,
                "coverage": "no_local_intent",
            }
            if record is None:
                return unknown
            intent, facts, event_id = record
            # Even a saved decision belongs only to the original provider registration.
            binding = await self._call("binding", {})
            config = self._config()
            if any(
                binding.get(k) != getattr(config, k)
                for k in ("group_id", "actor_id", "actor_generation")
            ):
                raise ProviderError("registration_changed", 409)
            if event_id is None:
                before = None
                unknown["coverage"] = "incomplete"
                for _ in range(64):
                    args: dict[str, JsonValue] = {
                        "limit": 1,
                        "max_bytes": self._limits()["max_response_bytes"],
                    }
                    if before:
                        args["before_event_id"] = before
                    try:
                        history = await self._call("chat.history", args)
                    except ProviderError as exc:
                        if exc.code == "content_limit":
                            break
                        raise
                    events = history.get("messages")
                    if (
                        not isinstance(events, list)
                        or len(events) > 1
                        or not isinstance(history.get("has_more"), bool)
                    ):
                        raise ProviderError("invalid_provider_response")
                    if not events:
                        if history["has_more"]:
                            raise ProviderError("invalid_provider_response")
                        unknown["coverage"] = "complete"
                        break
                    event = _object(events[0])
                    data = _object(event.get("data"))
                    cursor = _string(event.get("id"))
                    refs = data.get("refs")
                    if (
                        event.get("by") == config.actor_id
                        and event.get("kind") == "chat.message"
                        and data.get("client_id")
                        == f"external:{config.actor_generation}:chat.{facts['operation']}:{operation_id}"
                        and data.get("reply_to") == facts.get("parent_event_id")
                        and isinstance(refs, list)
                        and any(
                            isinstance(ref, dict)
                            and ref.get("source") == "external_receiver"
                            and ref.get("operation_id") == operation_id
                            and isinstance(ref.get("fingerprint"), str)
                            and ref["fingerprint"] == facts.get("receiver_fingerprint")
                            for ref in refs
                        )
                    ):
                        event_id = cursor
                        self._trace_finish(intent, event_id, {"stored": True, "event_id": event_id})
                        break
                    if not history["has_more"]:
                        unknown["coverage"] = "complete"
                        break
                    if cursor == before:
                        raise ProviderError("invalid_provider_response")
                    before = cursor
            if event_id is None:
                return unknown
            self._trace_store().sign_committed(intent)
            return {
                "status": "stored",
                "operation_id": operation_id,
                "handle": self._mint_handle(event_id),
            }
        except ProviderError as exc:
            raise HTTPException(exc.status_code, detail=exc.to_detail()) from None

    def _retire_route(self, path: str, method: str, action: str, replacement: str) -> None:
        """Give migration guidance without opening handles, reading bodies, or dispatching."""

        async def retired() -> None:
            """Report the supported invocation without reflecting a retired input."""
            raise HTTPException(
                410,
                detail={
                    "error_code": "retired_operation",
                    "dispatch_outcome": "not_sent",
                    "help_command": "houmao-mgr agents self " + replacement + " --help",
                },
            )

        self.m_router.add_api_route(
            path,
            retired,
            methods=[method],
            include_in_schema=False,
            openapi_extra=plugin_route_action("plugin.cccc." + action),
        )

    def _register_routes(self) -> None:
        """Stage namespace-relative HTTP operations for host validation."""

        self.m_router.add_api_route(
            "/binding",
            self.binding,
            methods=["GET"],
            openapi_extra=plugin_route_action("plugin.cccc.binding.read"),
        )
        self.m_router.add_api_route(
            "/capabilities",
            self.capabilities,
            methods=["GET"],
            openapi_extra=plugin_route_action("plugin.cccc.capabilities.read"),
        )
        self.m_router.add_api_route(
            "/chat/members",
            self.members,
            methods=["GET"],
            response_model=RESULTS["chat.members"],
            response_model_exclude_unset=True,
            openapi_extra=plugin_route_action("plugin.cccc.members.read"),
        )
        self.m_router.add_api_route(
            "/discovery",
            self.discovery,
            methods=["GET"],
            openapi_extra=plugin_route_action("plugin.cccc.discovery.read"),
        )
        self.m_router.add_api_route(
            "/delivery",
            self.delivery_settings,
            methods=["GET"],
            openapi_extra=plugin_route_action("plugin.cccc.delivery.read"),
        )
        self.m_router.add_api_route(
            "/delivery",
            self.update_delivery,
            methods=["PUT"],
            openapi_extra=plugin_route_action("plugin.cccc.delivery.update"),
        )
        self.m_router.add_api_route(
            "/connection/connect",
            self.connect,
            methods=["POST"],
            openapi_extra=plugin_route_action("plugin.cccc.connection.connect"),
        )
        self.m_router.add_api_route(
            "/connection/disconnect",
            self.disconnect,
            methods=["POST"],
            openapi_extra=plugin_route_action("plugin.cccc.connection.disconnect"),
        )
        self.m_router.add_api_route(
            "/connection/reconnect",
            self.reconnect,
            methods=["POST"],
            openapi_extra=plugin_route_action("plugin.cccc.connection.reconnect"),
        )
        self.m_router.add_api_route(
            "/connection/refresh-credentials",
            self.refresh_credentials,
            methods=["POST"],
            openapi_extra=plugin_route_action("plugin.cccc.connection.refresh-credentials"),
        )
        self.m_router.add_api_route(
            "/chat/messages",
            self.send,
            methods=["POST"],
            response_model=RESULTS["chat.send"],
            response_model_exclude_unset=True,
            openapi_extra=plugin_route_action("plugin.cccc.chat.send"),
        )
        self.m_router.add_api_route(
            "/chat/messages/{handle}/replies",
            self.reply,
            methods=["POST"],
            response_model=RESULTS["chat.reply"],
            response_model_exclude_unset=True,
            openapi_extra=plugin_route_action("plugin.cccc.chat.reply"),
        )
        self.m_router.add_api_route(
            "/chat/retry",
            self.retry,
            methods=["POST"],
            openapi_extra=plugin_route_action("plugin.cccc.chat.retry"),
        )
        self.m_router.add_api_route(
            "/chat/operations/{operation_id}",
            self.reconcile,
            methods=["GET"],
            response_model=RESULTS["operations.reconcile"],
            response_model_exclude_unset=True,
            openapi_extra=plugin_route_action("plugin.cccc.chat.operations.read"),
        )
        self.m_router.add_api_route(
            "/chat/messages/{handle}/progress",
            self.progress,
            methods=["GET"],
            response_model=RESULTS["chat.progress"],
            response_model_exclude_unset=True,
            openapi_extra=plugin_route_action("plugin.cccc.chat.deliveries.read"),
        )
        self.m_router.add_api_route(
            "/chat/deliveries/inspect",
            self.deliveries,
            methods=["GET"],
            openapi_extra=plugin_route_action("plugin.cccc.chat.deliveries.inspect"),
        )
        self.m_router.add_api_route(
            "/chat/messages/{handle}/processed",
            self.mark_processed,
            methods=["PUT"],
            response_model=RESULTS["chat.mark-processed"],
            response_model_exclude_unset=True,
            openapi_extra=plugin_route_action("plugin.cccc.chat.processed"),
        )
        self.m_router.add_api_route(
            "/messages/{handle}/trace",
            self.message_trace,
            methods=["GET"],
            openapi_extra=plugin_route_action(_TRACE_READ_ACTION),
        )
        for path, method, permission, replacement in (
            ("/members", "GET", "members.read", "chat members"),
            ("/chat/send", "POST", "chat.send", "chat send"),
            ("/chat/reply", "POST", "chat.reply", "chat reply"),
            ("/chat/ack", "POST", "chat.inbox.ack", "chat mark-read"),
            ("/chat/processed", "POST", "chat.processed", "chat mark-processed"),
            ("/chat/deliveries", "GET", "chat.deliveries.read", "chat progress"),
            ("/messages/{handle}", "GET", "messages.read", "chat get-body"),
            ("/mail/read", "POST", "mail.read", "cccc-mail consume"),
        ):
            self._retire_route(path, method, permission, replacement)
        assert self.m_mail is not None
        self.m_router.include_router(self.m_mail.router)
        assert self.m_inbox is not None
        self.m_router.include_router(self.m_inbox.router)

    async def binding(self, request: Request) -> dict[str, JsonValue]:
        """Read a safe maintained binding snapshot without provider requests."""

        self._queries(request, set())
        config = self._config()
        return {
            "agent_id": self._context().owner.agent_id,
            "runtime_session_id": self._context().owner.runtime_session_id,
            "instance_id": self._context().instance_id,
            "binding_id": self._context().binding_id,
            "group_id": config.group_id,
            "actor_id": config.actor_id,
            "actor_generation": config.actor_generation,
            "connection": self.m_phase,
            "error_code": self.m_error_code,
        }

    async def capabilities(self, request: Request) -> dict[str, JsonValue]:
        """Project effective qualified capabilities without provider health calls."""

        self._queries(request, set())
        provider_operations = self.m_provider_capabilities.get("operations", [])
        effective: list[JsonValue] = (
            [v for v in provider_operations if isinstance(v, str) and v in _CHAT_OPERATIONS]
            if isinstance(provider_operations, list)
            else []
        )
        assert self.m_mail is not None
        mail = self.m_mail.capabilities()
        if mail["qualified"] is True:
            effective.extend(sorted(MAIL_OPERATIONS))
        assert self.m_inbox is not None
        inbox_qualified = self._inbox_qualified()
        return {
            "backend": "cccc-chat",
            "binding_id": self._context().binding_id,
            "available": self.m_phase == "connected",
            "protocol_version": 2,
            "operations": effective,
            "limits": self._limits(),
            "recipient_scope": "bound-group",
            "modes": ["send", "request_reply"],
            "mail": mail,
            "chat_inbox": inbox_qualified,
            "chat_inbox_limits": dict(self.m_inbox.limits()),
            "success_means": (
                "provider storage, recipient availability, notices, and acknowledgment "
                "are recorded separately"
            ),
        }

    async def members(
        self, request: Request, expected_group_id: str | None = None
    ) -> dict[str, JsonValue]:
        """Return public Actor-visible membership without private runtime settings."""

        self._queries(request, {"expected_group_id"})
        if expected_group_id is not None:
            assertions = request.query_params.getlist("expected_group_id")
            if len(assertions) != 1 or not valid_group_assertion(expected_group_id):
                raise HTTPException(422, detail={"error_code": "invalid_group_assertion"})
            if expected_group_id != self._config().group_id:
                raise HTTPException(
                    409,
                    detail={
                        "error_code": "group_conflict",
                        "guidance": "Select the intended Group using the gateway URL and instance.",
                    },
                )
        try:
            connection_token = self.m_connection_token
            result = await self._call("members", {})
            if connection_token is None or connection_token != self.m_connection_token:
                raise ProviderError("connection_retired", 503, True)
            members = result.get("members")
            if not isinstance(members, list):
                raise ProviderError("invalid_provider_response", 503, False)
            allowed = {"id", "title", "role", "enabled", "receive_status"}
            return {
                "members": [{k: v for k, v in _object(m).items() if k in allowed} for m in members],
            }
        except ProviderError as exc:
            raise HTTPException(exc.status_code, detail=exc.to_detail()) from None

    async def discovery(self, request: Request) -> dict[str, JsonValue]:
        """Return the validated Actor scope and operations for direct calls."""

        self._queries(request, set())
        if self.m_phase != "connected" or self.m_rotate.is_set():
            raise HTTPException(
                503, detail={"error_code": "receiver_unavailable", "retryable": True}
            )
        config = self._config()
        operations = self.m_provider_capabilities.get("operations")
        assert isinstance(operations, list)
        return {
            "endpoint": config.endpoint,
            "group_id": config.group_id,
            "actor_id": config.actor_id,
            "actor_generation": config.actor_generation,
            "protocol_version": 2,
            "operations": [name for name in operations if isinstance(name, str)],
        }

    def _delivery_state(self) -> dict[str, JsonValue]:
        """Report desired settings separately from settings held by the live session."""

        effective = self.m_effective
        transition = "applying"
        if effective == self.m_desired and not self.m_rotate.is_set():
            transition = "active"
        elif self.m_phase in {"disconnected", "degraded"}:
            transition = self.m_phase
        return {
            "revision": self.m_delivery_revision,
            "desired": self.m_desired.model_dump(mode="json"),
            "effective": effective.model_dump(mode="json") if effective else None,
            "transition": transition,
            "error_code": self.m_error_code,
        }

    async def delivery_settings(self, request: Request) -> dict[str, JsonValue]:
        """Read the current instance's desired and effective settings."""

        self._queries(request, set())
        return self._delivery_state()

    async def update_delivery(self, update: DeliveryUpdate) -> dict[str, JsonValue]:
        """Apply a same-lease policy edit or request an orderly transport switch."""

        async with self.m_transition:
            if update.revision != self.m_delivery_revision:
                raise HTTPException(409, detail={"error_code": "delivery_revision_conflict"})
            if not self.m_active:
                raise HTTPException(503, detail={"error_code": "plugin_unavailable"})
            try:
                self._require_transport(self.m_provider_capabilities, update.settings.transport)
            except ProviderError as exc:
                raise HTTPException(exc.status_code, detail=exc.to_detail()) from None
            if update.settings != self.m_desired:
                self.m_delivery_revision += 1
                self.m_desired = update.settings
                if self.m_effective is not None:
                    if self.m_effective.transport != update.settings.transport:
                        self.m_rotate.set()
                        self._signal_delivery_change()
                    elif not self.m_rotate.is_set():
                        assert self.m_notice_window is not None
                        self.m_notice_window.reconfigure(
                            update.settings, asyncio.get_running_loop().time()
                        )
                        self.m_effective = update.settings
                        self._signal_delivery_change()
                self.m_change.set()
            return self._delivery_state()

    async def _change_connection(self, body: BindingRequest, connect: bool) -> dict[str, JsonValue]:
        """Serialize owner-selected connection transitions without account replacement."""

        self._expect_binding(body.expected_binding_id)
        if not self.m_active:
            raise HTTPException(503, detail={"error_code": "plugin_unavailable"})
        async with self.m_transition:
            try:
                candidate = self._new_client() if connect else None
            except ValueError:
                raise HTTPException(
                    422, detail={"error_code": "credential_binding_invalid"}
                ) from None
            await self._retire()
            self.m_client = candidate
            self.m_want_connected = connect
            self._report("reconnecting" if connect else "disconnected")
            self.m_change.set()
        return {"binding_id": self._context().binding_id, "connection": self.m_phase}

    async def connect(self, body: BindingRequest) -> dict[str, JsonValue]:
        """Connect only the configured owner/Actor using the selected source."""

        self._expect_binding(body.expected_binding_id)
        if self.m_want_connected and self.m_phase == "connected":
            return {"binding_id": self._context().binding_id, "connection": self.m_phase}
        return await self._change_connection(body, True)

    async def disconnect(self, body: BindingRequest) -> dict[str, JsonValue]:
        """Retire intake and live operations while preserving immutable selection."""

        return await self._change_connection(body, False)

    async def reconnect(self, body: BindingRequest) -> dict[str, JsonValue]:
        """Reconnect the same Actor without lease takeover or payload replay."""

        return await self._change_connection(body, True)

    async def refresh_credentials(self, body: BindingRequest) -> dict[str, JsonValue]:
        """Reread only the selected source after validating identical owner scope."""

        return await self._change_connection(body, True)

    async def send(self, request: Request, body: SendRequest) -> dict[str, JsonValue]:
        """Create or reconcile one owner-bound provider chat event."""

        self._queries(request, set())
        if body.request_reply and {"@all", "@peers"}.intersection(body.to):
            raise HTTPException(
                422,
                detail={
                    **recovery_fields("concrete_recipients_required", False),
                    "guidance": "Use chat members and repeat --to with concrete Actor IDs.",
                },
            )
        token = self.m_connection_token
        if token is None or self.m_rotate.is_set():
            raise HTTPException(409, detail=recovery_fields("stale_connection_token", False))
        try:
            return await self._chat_mutation(
                request,
                "send",
                body.operation_id,
                {
                    "operation_id": body.operation_id,
                    "to": list(body.to),
                    "text": body.text,
                    "mode": "request_reply" if body.request_reply else "send",
                },
            )
        except ProviderError as exc:
            detail = exc.to_detail()
            detail["operation_id"] = body.operation_id
            raise HTTPException(exc.status_code, detail=detail) from None

    async def reply(
        self, request: Request, handle: str, body: ReplyRequest
    ) -> dict[str, JsonValue]:
        """Reply using a scoped handle while preserving native event ancestry."""

        self._queries(request, set())
        event_id = self._handle_event_id(handle)
        try:
            return await self._chat_mutation(
                request,
                "reply",
                body.operation_id,
                {
                    "operation_id": body.operation_id,
                    "event_id": event_id,
                    "text": body.text,
                    "mode": "send",
                },
                parent_event_id=event_id,
            )
        except ProviderError as exc:
            detail = exc.to_detail()
            detail["operation_id"] = body.operation_id
            raise HTTPException(exc.status_code, detail=detail) from None

    async def retry(self, body: RetryRequest) -> dict[str, JsonValue]:
        """Request one new delivery attempt without repeating a stored send."""

        self._expect_binding(body.expected_binding_id)
        if body.handle is not None:
            event_id = self._handle_event_id(body.handle)
        else:
            assert body.event_ref is not None
            event_id = self._event_id(body.event_ref)
        try:
            result = await self._call(
                "chat.retry",
                {
                    "event_id": event_id,
                    "binding_tag": self._binding_tag(),
                    "actor_ids": list(body.actor_ids),
                    "allow_uncertain_retry": body.allow_uncertain_retry,
                },
                mutation=True,
            )
            return self._decorate_result(result)
        except ProviderError as exc:
            raise HTTPException(exc.status_code, detail=exc.to_detail()) from None

    async def message_trace(
        self,
        request: Request,
        handle: str,
        cursor: str | None = Query(default=None, max_length=8192),
        limit: int = Query(default=10, ge=1, le=TRACE_PAGE_LIMIT),
    ) -> dict[str, JsonValue]:
        """Inspect bounded signed evidence under the dedicated route permission."""

        self._queries(request, {"cursor", "limit"})
        context = self._context()
        if (
            plugin_request_caller(
                request,
                action=_TRACE_READ_ACTION,
                resource=f"plugin:{context.instance_id}:{context.binding_id}",
            )
            is None
        ):
            raise HTTPException(403, detail={"error_code": "message_trace_authority_required"})
        event_id = self._handle_event_id(handle)
        after = 0
        try:
            if cursor is not None:
                target = _object(self._references().decode(cursor, "trace"))
                if target.get("event_id") != event_id or type(target.get("after")) is not int:
                    raise ReferenceError("Trace cursor scope changed")
                after = cast(int, target["after"])
            rows = self._trace_store().inspect(event_id, after=after, limit=limit)
            page_size = min(limit, len(rows))
            while True:
                records: list[JsonValue] = [record for _, record in rows[:page_size]]
                next_cursor = (
                    self._references().encode(
                        "trace", {"event_id": event_id, "after": rows[page_size - 1][0]}
                    )
                    if 0 < page_size < len(rows)
                    else None
                )
                response: dict[str, JsonValue] = {
                    "event_id": event_id,
                    "state": "available" if records else "historical_evidence_unavailable",
                    "records": records,
                    "next_cursor": next_cursor,
                }
                if len(json.dumps(response, separators=(",", ":")).encode()) <= (
                    self._config().max_response_bytes
                ):
                    return response
                if page_size <= 1:
                    raise ProviderError("message_trace_response_too_large", 422)
                page_size -= 1
        except ReferenceError:
            raise HTTPException(422, detail={"error_code": "reference_scope_error"}) from None
        except ProviderError as exc:
            raise HTTPException(exc.status_code, detail=exc.to_detail()) from None

    async def progress(
        self,
        request: Request,
        handle: str,
        limit: int = Query(default=50, ge=1, le=100),
        recipient: str | None = Query(default=None, max_length=128),
        cursor: str | None = Query(default=None, max_length=4096),
    ) -> dict[str, JsonValue]:
        """Expose authorized recipient facts for one path-scoped message."""
        return await self.deliveries(
            request, handle=handle, limit=limit, recipient=recipient, cursor=cursor
        )

    async def deliveries(
        self,
        request: Request,
        event_ref: str | None = None,
        handle: str | None = None,
        limit: int = Query(default=50, ge=1, le=100),
        recipient: str | None = Query(default=None, min_length=1, max_length=128),
        cursor: str | None = Query(default=None, min_length=1, max_length=4096),
    ) -> dict[str, JsonValue]:
        """Read authoritative handoff receipts without acknowledging another event."""

        self._queries(request, {"event_ref", "handle", "limit", "recipient", "cursor"})
        queries = request.query_params
        target_count = int(handle is not None) + int(event_ref is not None)
        if request.url.path.endswith("/progress"):
            self._queries(request, {"limit", "recipient", "cursor"})
        if (
            target_count != 1
            or (handle is not None and not 1 <= len(handle) <= 128)
            or (event_ref is not None and not 1 <= len(event_ref) <= 8192)
            or len(queries.getlist("recipient")) > 1
            or len(queries.getlist("cursor")) > 1
        ):
            raise HTTPException(
                422,
                detail={
                    **recovery_fields("invalid_delivery_target", False),
                    "guidance": "Supply exactly one message handle or scoped event reference.",
                },
            )
        if handle is not None:
            event_id = self._handle_event_id(handle)
        else:
            assert event_ref is not None
            event_id = self._event_id(event_ref)
        try:
            result = await self._call("chat.deliveries", {"event_id": event_id, "limit": limit})
            projected = await delivery_projection(
                self,
                event_id,
                result,
                recipient=recipient,
                cursor=cursor,
                inspect=request.url.path.endswith("/inspect"),
            )
            response: dict[str, JsonValue] = {
                "handle": handle,
                "progress": projected["progress"],
                "deliveries": [
                    self._project_delivery(receipt)
                    for receipt in cast(list[JsonValue], projected["deliveries"])
                ],
                "has_more": projected.get("has_more"),
            }
            encoded = json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode()
            if len(encoded) > self._config().max_response_bytes:
                raise ProviderError("content_limit", 422)
            return response
        except ProviderError as exc:
            raise HTTPException(exc.status_code, detail=exc.to_detail()) from None

    async def mark_processed(self, request: Request, handle: str) -> dict[str, JsonValue]:
        """Report handling from the verified, addressed registration."""

        await self._without_body(request)
        self._queries(request, set())
        await record_processed(self, request, ProcessRequest(handle=handle))
        return {"handle": handle, "status": "processed"}
