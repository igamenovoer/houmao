"""Bounded service-side access to one explicitly selected CCCC Unix daemon."""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any, cast

from houmao_cccc.client import ProviderError


class NativeDaemon:
    """Exchange framed native operations without discovering another installation."""

    def __init__(self, home: Path, *, timeout: float = 10.0, max_bytes: int = 2_097_152) -> None:
        """Select an absolute home and finite connection budgets."""
        if not home.is_absolute() or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("An absolute CCCC home and finite deadline are required")
        if not 1024 <= max_bytes <= 16_777_216:
            raise ValueError("Invalid native frame limit")
        self.m_home: Path = home.resolve()
        self.m_timeout: float = timeout
        self.m_max_bytes: int = max_bytes

    def _socket(self) -> Path:
        """Read the selected descriptor and accept only its local Unix transport."""
        try:
            source = self.m_home / "daemon" / "ccccd.addr.json"
            if source.stat().st_size > 8192:
                raise ValueError("Oversized descriptor")
            descriptor = json.loads(source.read_bytes())
            if (
                not isinstance(descriptor, dict)
                or type(descriptor.get("v")) is not int
                or descriptor.get("v") != 1
                or descriptor.get("transport") != "unix"
            ):
                raise ValueError("Unsupported descriptor")
            path = Path(descriptor["path"])
            if not path.is_absolute() or path.parent.resolve() != self.m_home / "daemon":
                raise ValueError("Unexpected socket")
            return path
        except (OSError, ValueError, TypeError, KeyError):
            raise ProviderError("daemon_unavailable", retryable=True) from None

    async def _open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Connect to the configured socket within the configured deadline."""
        try:
            async with asyncio.timeout(self.m_timeout):
                return await asyncio.open_unix_connection(
                    str(self._socket()), limit=self.m_max_bytes
                )
        except (OSError, TimeoutError, ValueError):
            raise ProviderError("daemon_unavailable", retryable=True) from None

    async def _line(self, reader: asyncio.StreamReader) -> dict[str, Any]:
        """Decode one complete bounded object without exposing native error text."""
        raw = await reader.readline()
        if not raw.endswith(b"\n") or len(raw) > self.m_max_bytes:
            raise ValueError("Invalid native frame")
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError("Invalid native object")
        return value

    @staticmethod
    def _result(value: dict[str, Any]) -> dict[str, Any]:
        """Validate the response envelope and sanitize native failure codes."""
        if (
            type(value.get("v")) is not int
            or value.get("v") != 1
            or type(value.get("ok")) is not bool
        ):
            raise ValueError("Invalid native response")
        if value["ok"] is False:
            error = value.get("error")
            if not isinstance(error, dict):
                raise ValueError("Invalid native error")
            code = error.get("code")
            safe = {
                "actor_not_found",
                "group_not_found",
                "event_not_found",
                "permission_denied",
                "unknown_op",
                "invalid_args",
                "actor_not_running",
                "invalid_recipient",
                "peer_insight_required",
                "unknown_arguments",
            }
            raise ProviderError(
                code if isinstance(code, str) and code in safe else "native_operation_failed"
            )
        result = value.get("result")
        if not isinstance(result, dict):
            raise ValueError("Invalid native result")
        return result

    async def call(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        """Perform one operation with no reconnect or mutation replay."""
        writer: asyncio.StreamWriter | None = None
        sent = False
        try:
            raw = json.dumps({"v": 1, "op": op, "args": args}, allow_nan=False).encode() + b"\n"
            if len(raw) > self.m_max_bytes:
                raise ProviderError("payload_too_large", 422)
            async with asyncio.timeout(self.m_timeout):
                reader, writer = await self._open()
                sent = True
                writer.write(raw)
                await writer.drain()
                return self._result(await self._line(reader))
        except (OSError, TimeoutError, ValueError, TypeError):
            raise ProviderError(
                "daemon_unavailable",
                retryable=True,
                outcome="unknown" if sent else "not_sent",
            ) from None
        finally:
            if writer is not None:
                writer.close()
                try:
                    async with asyncio.timeout(self.m_timeout):
                        await writer.wait_closed()
                except (OSError, TimeoutError):
                    pass

    async def verify(
        self, group_id: str, group_generation: str, actor_id: str, actor_generation: str
    ) -> dict[str, Any]:
        """Verify registration continuity and a passive Actor without mutations."""
        ping = await self.call("ping", {})
        if type(ping.get("ipc_v")) is not int or ping["ipc_v"] != 1:
            raise ProviderError("native_incompatible", 503)
        group = (await self.call("group_show", {"group_id": group_id}))["group"]
        actors = (await self.call("actor_list", {"group_id": group_id, "by": "user"}))["actors"]
        actor = next((a for a in actors if a.get("id") == actor_id), None)
        if group.get("generation") != group_generation or actor is None:
            raise ProviderError("stale_binding", 409)
        generation = actor.get("generation") or "legacy:" + str(actor.get("created_at", ""))
        if generation != actor_generation:
            raise ProviderError("stale_binding", 409)
        if (
            actor.get("runtime") != "custom"
            or actor.get("enabled") is not False
            or actor.get("running") is not False
            or actor.get("command")
            or actor.get("profile_id")
            or actor.get("external_session_id")
            or actor.get("pid") is not None
            or actor.get("internal_kind")
        ):
            raise ProviderError("unsafe_actor", 409)
        return cast(dict[str, Any], group)

    async def events(self, group_id: str, actor_id: str) -> AsyncGenerator[dict[str, Any], None]:
        """Yield event hints on a dedicated bounded streaming connection."""
        reader, writer = await self._open()
        try:
            async with asyncio.timeout(self.m_timeout):
                writer.write(
                    json.dumps(
                        {
                            "v": 1,
                            "op": "events_stream",
                            "args": {
                                "group_id": group_id,
                                "by": actor_id,
                            },
                        }
                    ).encode()
                    + b"\n"
                )
                await writer.drain()
                self._result(await self._line(reader))
            while True:
                async with asyncio.timeout(45):
                    item = await self._line(reader)
                if item.get("t") == "event" and isinstance(item.get("event"), dict):
                    yield item["event"]
        except (OSError, TimeoutError, ValueError, TypeError):
            raise ProviderError("daemon_unavailable", retryable=True) from None
        finally:
            writer.close()
            try:
                async with asyncio.timeout(self.m_timeout):
                    await writer.wait_closed()
            except (OSError, TimeoutError):
                pass
