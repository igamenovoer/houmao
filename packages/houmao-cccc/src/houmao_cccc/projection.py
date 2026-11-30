"""Project authorized chat events into previews or staged, byte-exact full reads."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import md5, sha256
from tempfile import TemporaryFile
from typing import TYPE_CHECKING, BinaryIO, cast

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from houmao.gateway.plugins import plugin_request_caller
from pydantic import JsonValue
import sqlite3
from starlette.background import BackgroundTask

from houmao_cccc.client import ProviderError

if TYPE_CHECKING:
    from houmao_cccc.inbox import ChatInbox, InboxDetail


@dataclass(frozen=True)
class Preview:
    """Cache the complete-body checksum, byte count and exact Unicode prefix."""

    prefix: str
    truncated: bool
    checksum: str
    size: int

    @classmethod
    def from_text(cls, text: str) -> Preview:
        """Project one complete native UTF-8 string without normalization."""

        data = text.encode("utf-8")
        return cls(
            text[:50], len(text) > 50, md5(data, usedforsecurity=False).hexdigest(), len(data)
        )

    def fields(self) -> dict[str, JsonValue]:
        """Return only authorized preview fields."""

        return {
            "preview": self.prefix,
            "preview_truncated": self.truncated,
            "body_md5": self.checksum,
        }


class ChatProjection:
    """Bound private fills and keep cached projections scoped to immutable provider events."""

    def __init__(self, inbox: ChatInbox) -> None:
        self.m_inbox: ChatInbox = inbox
        self.m_cache: OrderedDict[tuple[str, str, str], Preview] = OrderedDict()
        self.m_fills: asyncio.Semaphore = asyncio.Semaphore(4)

    def _scope(self, event_id: str) -> tuple[str, str, str]:
        """Pin the owner-bound instance and its currently qualified connection."""

        plugin = self.m_inbox._plugin()
        token = plugin.m_connection_token
        if token is None or plugin.m_rotate.is_set():
            raise ProviderError("connection_retired", 409)
        return plugin._context().binding_id, token, event_id

    def remember(self, event_id: str, value: Preview) -> None:
        """Store only a bounded projection under its validated current scope."""

        key = self._scope(event_id)
        self.m_cache[key] = value
        self.m_cache.move_to_end(key)
        if len(self.m_cache) > 1024:
            self.m_cache.popitem(last=False)

    async def collect(
        self, event_id: str, *, stream: BinaryIO | None = None
    ) -> tuple[InboxDetail, Preview]:
        """Verify current visibility, then hash every private page on a miss or full read."""

        if self.m_fills.locked():
            raise ProviderError("preview_busy", 503, True)
        async with self.m_fills:
            scope = self._scope(event_id)
            budget = self.m_inbox.limits()["max_inbox_bytes"]
            first = await self.m_inbox._provider_detail(event_id, budget, None)
            if self._scope(event_id) != scope:
                raise ProviderError("connection_retired", 409)
            cached = self.m_cache.get(scope)
            if stream is None and cached is not None and cached.size == first.body_bytes:
                self.m_cache.move_to_end(scope)
                return first, cached
            digest = md5(usedforsecurity=False)
            size = 0
            prefix = ""
            seen: set[str] = set()
            page = first
            identity = first.model_dump(exclude={"text", "cursor", "complete", "receipt"})
            for _ in range(4096):
                if (
                    self._scope(event_id) != scope
                    or page.model_dump(exclude={"text", "cursor", "complete", "receipt"})
                    != identity
                ):
                    raise ProviderError("reference_scope_error", 409)
                data = page.text.encode("utf-8")
                size += len(data)
                if size > first.body_bytes:
                    raise ProviderError("invalid_provider_response")
                digest.update(data)
                prefix += page.text[: 51 - len(prefix)]
                if stream is not None:
                    stream.write(data)
                if page.complete:
                    if size != first.body_bytes:
                        raise ProviderError("invalid_provider_response")
                    result = Preview(prefix[:50], len(prefix) > 50, digest.hexdigest(), size)
                    self.remember(event_id, result)
                    return first, result
                cursor = page.cursor
                if cursor is None or cursor in seen:
                    raise ProviderError("invalid_provider_response")
                seen.add(cursor)
                page = await self.m_inbox._provider_detail(event_id, budget, cursor)
            raise ProviderError("preview_fill_incomplete", 503, True)

    async def row(self, handle: str) -> dict[str, JsonValue]:
        """Project one current Actor-visible event without revealing provider receipts."""

        plugin = self.m_inbox._plugin()
        first, preview = await self.collect(plugin._handle_event_id(handle))
        row: dict[str, JsonValue] = {
            "handle": handle,
            "sender": first.sender,
            "timestamp": first.timestamp,
            "mode": first.mode,
            **preview.fields(),
        }
        if first.reply_to:
            row["reply_to"] = plugin._mint_handle(first.reply_to)
        return row

    async def body(self, request: Request, handle: str) -> StreamingResponse:
        """Stage and verify all UTF-8 bytes before publishing successful HTTP headers."""

        plugin = self.m_inbox._plugin()
        plugin._queries(request, set())
        event_id = plugin._handle_event_id(handle)
        self.m_inbox._require()
        stream = cast(BinaryIO, TemporaryFile(mode="w+b"))
        try:
            _, projection = await self.collect(event_id, stream=stream)
            plugin._handle_event_id(handle)
            stream.seek(0)
            caller = plugin_request_caller(request)
            if (
                caller is not None
                and caller.kind == "self"
                and plugin.m_message_evidence is not None
            ):
                digest = sha256(("managed-get-body\0" + handle + "\0").encode())
                while chunk := stream.read(65536):
                    digest.update(chunk)
                try:
                    plugin.m_message_evidence.remember_full(
                        event_id, digest.hexdigest(), projection.size
                    )
                except (sqlite3.Error, OSError):
                    plugin._context().log("cccc_model_evidence_unavailable")
                stream.seek(0)
        except ProviderError as exc:
            stream.close()
            raise HTTPException(exc.status_code, detail=exc.to_detail()) from None
        except BaseException:
            stream.close()
            raise

        def chunks() -> Iterator[bytes]:
            """Read only from the sealed file and close it on cancellation."""
            try:
                while chunk := stream.read(65536):
                    yield chunk
            finally:
                stream.close()

        return StreamingResponse(
            chunks(),
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Length": str(projection.size),
                "X-Houmao-Body-MD5": projection.checksum,
                "X-Houmao-Message-Handle": handle,
            },
            background=BackgroundTask(stream.close),
        )
