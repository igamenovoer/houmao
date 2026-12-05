"""Minimal bidirectional JSON-RPC transport protocol shared by native backends."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from pathlib import Path
import subprocess
from typing import Any, Final, Literal, Protocol, TypeAlias


JsonRpcFraming: TypeAlias = Literal["acp", "codex"]
ServerRequestId: TypeAlias = str | int


class _PendingServerRequestType:
    """Sentinel indicating that a server request stays pending without an auto-reply."""

    def __repr__(self) -> str:
        """Return a stable diagnostic representation."""

        return "SERVER_REQUEST_PENDING"


SERVER_REQUEST_PENDING: Final[_PendingServerRequestType] = _PendingServerRequestType()
ServerRequestOutcome: TypeAlias = dict[str, Any] | _PendingServerRequestType
RequestHandler: TypeAlias = Callable[[str, dict[str, Any]], ServerRequestOutcome]
ServerRequestHandler: TypeAlias = Callable[
    [ServerRequestId, str, dict[str, Any]], ServerRequestOutcome
]


class JsonRpcTransport(Protocol):
    """Minimal bidirectional JSON-RPC transport backed by one owned native worker."""

    @property
    def process(self) -> subprocess.Popen[str]:
        """Return the exact owned child process."""
        ...

    @property
    def diagnostics(self) -> str:
        """Return bounded private stderr diagnostics."""
        ...

    @property
    def process_birth_token(self) -> str | None:
        """Return the immutable birth identity captured when the worker started."""
        ...

    @property
    def healthy(self) -> bool:
        """Report whether the owned process and protocol reader remain usable."""
        ...

    def request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        before_write: Callable[[], None] | None = None,
    ) -> Future[dict[str, Any]]:
        """Send one JSON-RPC request once and return its correlated future."""
        ...

    def notify(self, method: str, params: dict[str, Any]) -> None:
        """Send one JSON-RPC notification without waiting for a response."""
        ...

    def next_notification(self, *, timeout: float = 0.0) -> dict[str, Any] | None:
        """Read one queued notification when notification retention is enabled."""
        ...

    def close(self, *, timeout: float = 2.0) -> None:
        """Close the transport cleanly and reap the owned process tree."""
        ...


class JsonRpcTransportFactory(Protocol):
    """Callable factory creating one owned bidirectional JSON-RPC transport."""

    def __call__(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        request_handler: RequestHandler | None = None,
        server_request_handler: ServerRequestHandler | None = None,
        frame_sink: Callable[[str], None] | None = None,
        stderr_sink: Callable[[str], None] | None = None,
        secret_values: Sequence[str] = (),
        retain_notifications: bool = True,
        write_timeout: float | None = None,
        framing: JsonRpcFraming = "codex",
        notification_sink: Callable[[dict[str, Any], int], None] | None = None,
    ) -> JsonRpcTransport:
        """Start and return an owned JSON-RPC transport."""
        ...
