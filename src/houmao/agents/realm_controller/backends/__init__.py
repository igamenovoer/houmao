"""Backend implementations for brain launch runtime."""

from typing import TYPE_CHECKING, Any

from .claude_headless import ClaudeHeadlessSession
from .codex_headless import CodexHeadlessSession
from .headless_base import HeadlessSessionState
from .kimi_headless import KimiHeadlessSession

if TYPE_CHECKING:
    from .codex_app_server_tui import CodexAppServerTuiSession, CodexAppServerTuiSessionState

__all__ = [
    "ClaudeHeadlessSession",
    "CodexAppServerTuiSession",
    "CodexAppServerTuiSessionState",
    "CodexHeadlessSession",
    "HeadlessSessionState",
    "KimiHeadlessSession",
]


def __getattr__(name: str) -> Any:
    """Lazily expose structured backends without introducing package import cycles."""

    if name in {"CodexAppServerTuiSession", "CodexAppServerTuiSessionState"}:
        from . import codex_app_server_tui

        return getattr(codex_app_server_tui, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
