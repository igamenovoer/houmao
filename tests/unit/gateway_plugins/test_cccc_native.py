"""Exercise bounded Unix IPC framing and explicit endpoint selection."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from houmao_cccc.client import ProviderError
from houmao_cccc.native import NativeDaemon


@pytest.fixture
def ipc_home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Leave room for the daemon socket under worktree-local pytest roots."""
    return tmp_path_factory.mktemp("ipc")


def test_native_transport_bounded_frames_and_no_replay(ipc_home: Path) -> None:
    """A failed response never creates another request or leaks daemon details."""

    async def exercise() -> None:
        """Run a local protocol peer through valid and invalid response variants."""
        directory = ipc_home / "daemon"
        directory.mkdir()
        path = directory / "ccccd.sock"
        descriptor = directory / "ccccd.addr.json"
        descriptor.write_text(json.dumps({"v": 1, "transport": "unix", "path": str(path)}))
        calls: list[dict[str, Any]] = []
        response = b'{"v":1,"ok":true,"result":{"value":42}}\n'

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            """Consume one request and fragment one response on the stream."""
            calls.append(json.loads(await reader.readline()))
            writer.write(response[:10])
            await writer.drain()
            writer.write(response[10:])
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        async with await asyncio.start_unix_server(handle, path=str(path)):
            daemon = NativeDaemon(ipc_home, max_bytes=1024, timeout=0.2)
            assert await daemon.call("ping", {}) == {"value": 42}
            for response in [b"{broken}\n", b"{}\n", b"{}", b"[]\n", b"x" * 2048 + b"\n"]:
                before = len(calls)
                with pytest.raises(ProviderError):
                    await daemon.call("send", {"text": "private"})
                assert len(calls) == before + 1
            response = b'{"v":1,"ok":false,"error":{"code":"private secret","message":"secret"}}\n'
            with pytest.raises(ProviderError) as raised:
                await daemon.call("send", {})
            assert raised.value.code == "native_operation_failed"
            assert "private" not in str(raised.value)
            before = len(calls)
            with pytest.raises(ProviderError):
                await daemon.call("send", {"text": "x" * 2048})
            assert len(calls) == before
            for transport in [
                {"v": 1, "transport": "tcp", "host": "127.0.0.1", "port": 1234},
                {"v": 2, "transport": "unix", "path": str(path)},
                {"v": 1, "transport": "unix", "path": "/another/socket"},
            ]:
                descriptor.write_text(json.dumps(transport))
                with pytest.raises(ProviderError):
                    await daemon.call("ping", {})
                assert len(calls) == before

    asyncio.run(exercise())


def test_native_timeout_closes_without_resubmission(ipc_home: Path) -> None:
    """An unresponsive peer yields an uncertain response and one connection only."""

    async def exercise() -> None:
        """Wait for client EOF after withholding its response."""
        directory = ipc_home / "daemon"
        directory.mkdir()
        path = directory / "ccccd.sock"
        (directory / "ccccd.addr.json").write_text(
            json.dumps({"v": 1, "transport": "unix", "path": str(path)})
        )
        calls = 0
        closed = asyncio.Event()

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            """Count requests and confirm the timed-out client releases its socket."""
            nonlocal calls
            await reader.readline()
            calls += 1
            assert await reader.read() == b""
            writer.close()
            await writer.wait_closed()
            closed.set()

        async with await asyncio.start_unix_server(handle, path=str(path)):
            with pytest.raises(ProviderError) as raised:
                await NativeDaemon(ipc_home, timeout=0.05).call("send", {})
            assert raised.value.outcome == "unknown"
            await asyncio.wait_for(closed.wait(), 1)
            assert calls == 1

    asyncio.run(exercise())


def test_native_stream_uses_a_dedicated_connection(ipc_home: Path) -> None:
    """Heartbeat and unknown items remain transport hints on the stream."""

    async def exercise() -> None:
        """Serve an upgrade and a regular call on separate Unix connections."""
        directory = ipc_home / "daemon"
        directory.mkdir()
        path = directory / "ccccd.sock"
        (directory / "ccccd.addr.json").write_text(
            json.dumps({"v": 1, "transport": "unix", "path": str(path)})
        )
        requests: list[str] = []

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            """Emit one framed hint and close the stream from the test client."""
            op = json.loads(await reader.readline())["op"]
            requests.append(op)
            writer.write(b'{"v":1,"ok":true,"result":{}}\n')
            if op == "events_stream":
                writer.write(
                    b'{"t":"heartbeat"}\n{"t":"future"}\n{"t":"event","event":{"id":"e1"}}\n'
                )
            await writer.drain()
            await reader.read()
            writer.close()
            await writer.wait_closed()

        async with await asyncio.start_unix_server(handle, path=str(path)):
            daemon = NativeDaemon(ipc_home)
            stream = daemon.events("g", "a")
            assert await anext(stream) == {"id": "e1"}
            assert await daemon.call("ping", {}) == {}
            await stream.aclose()
            assert requests == ["events_stream", "ping"]

    asyncio.run(exercise())


def test_native_verification_is_read_only_and_rejects_unsafe_actors(ipc_home: Path) -> None:
    """Read-only attachment checks reject ownership, launch and generation changes."""

    async def exercise() -> None:
        """Supply controlled public native records through the normal call interface."""
        directory = ipc_home / "daemon"
        directory.mkdir()
        path = directory / "ccccd.sock"
        (directory / "ccccd.addr.json").write_text(
            json.dumps({"v": 1, "transport": "unix", "path": str(path)})
        )
        actor: dict[str, Any] = {
            "id": "a",
            "generation": "ag",
            "runtime": "custom",
            "enabled": False,
            "running": False,
            "command": [],
            "pid": None,
        }
        ops: list[str] = []

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            """Answer only read-only probes and retain their operation names."""
            op = json.loads(await reader.readline())["op"]
            ops.append(op)
            result = {
                "ping": {"ipc_v": 1},
                "group_show": {"group": {"generation": "gg"}},
                "actor_list": {"actors": [actor]},
            }[op]
            writer.write(json.dumps({"v": 1, "ok": True, "result": result}).encode() + b"\n")
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        async with await asyncio.start_unix_server(handle, path=str(path)):
            daemon = NativeDaemon(ipc_home)
            assert await daemon.verify("g", "gg", "a", "ag") == {"generation": "gg"}
            for field, value in [
                ("runtime", "codex"),
                ("enabled", True),
                ("running", True),
                ("command", ["/bin/true"]),
                ("profile_id", "p"),
                ("external_session_id", "s"),
                ("pid", 123),
                ("generation", "changed"),
            ]:
                original = actor.copy()
                actor[field] = value
                with pytest.raises(ProviderError):
                    await daemon.verify("g", "gg", "a", "ag")
                actor.clear()
                actor.update(original)
            assert set(ops) == {"ping", "group_show", "actor_list"}

    asyncio.run(exercise())
