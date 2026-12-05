"""Resolve an agent's native entrypoint before preparing its execution state."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import logging
import os
from typing import TYPE_CHECKING, Final, Literal

from houmao.agents.realm_controller.errors import LaunchPlanError
from houmao.agents.realm_controller.native_surface import NativeSurfaceKind

if TYPE_CHECKING:
    from houmao.agents.realm_controller.models import BackendKind


_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

RunMode = Literal["headless", "service", "tui", "web"]
RunModeEntrypoint = Literal["project", "runtime", "passive_headless"]
RUN_MODES: Final[tuple[RunMode, ...]] = ("headless", "service", "tui", "web")

CODEX_LEGACY_TUI_TRACKING_ENV_VAR: Final[str] = "HOUMAO_CODEX_LEGACY_TUI_TRACKING"
_CODEX_LEGACY_TUI_TRUTHY_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
CODEX_LEGACY_TUI_TRACKING_WARNING: Final[str] = (
    "Legacy Codex TUI tracking (`local_interactive` / `codex_tui`) is deprecated and planned "
    "for retirement. Use the default `codex_app_server_tui` backend instead; "
    f"`{CODEX_LEGACY_TUI_TRACKING_ENV_VAR}=1` is retained only for historical replay and "
    "temporary fallback."
)

_TOOL_MODE_BACKENDS: Final[dict[str, dict[RunMode, BackendKind]]] = {
    "claude": {"headless": "claude_headless", "tui": "local_interactive"},
    "codex": {
        "headless": "codex_headless",
        "service": "codex_app_server",
        "tui": "codex_app_server_tui",
    },
    "dsh": {"headless": "dsh_headless", "service": "dsh_acp", "web": "dsh_web"},
    "hermes": {
        "tui": "hermes_tui",
        "service": "hermes_service",
        "headless": "hermes_headless",
    },
    "kimi": {
        "headless": "kimi_headless",
        "service": "kimi_acp",
        "tui": "local_interactive",
        "web": "kimi_web",
    },
}
_MODE_BY_BACKEND: Final[dict[BackendKind, RunMode]] = {
    backend: mode for modes in _TOOL_MODE_BACKENDS.values() for mode, backend in modes.items()
} | {"cao_rest": "tui", "houmao_server_rest": "tui"}
MANAGED_WEB_BACKENDS: Final[frozenset[BackendKind]] = frozenset(
    backend for backend, mode in _MODE_BY_BACKEND.items() if mode == "web"
)
MANAGED_SERVICE_BACKENDS: Final[frozenset[BackendKind]] = frozenset(
    backend for backend, mode in _MODE_BY_BACKEND.items() if mode == "service"
)
MANAGED_HEADLESS_BACKENDS: Final[frozenset[BackendKind]] = frozenset(
    backend for backend, mode in _MODE_BY_BACKEND.items() if mode == "headless"
)
MANAGED_STRUCTURED_TUI_BACKENDS: Final[frozenset[BackendKind]] = frozenset(
    {"hermes_tui", "codex_app_server_tui"}
)
_COMPATIBILITY_TUI_TOOLS: Final[dict[str, frozenset[str]]] = {
    "cao_rest": frozenset({"claude", "codex", "kimi"}),
    "houmao_server_rest": frozenset({"claude", "codex", "kimi", "kiro_cli", "q_cli"}),
}
_LEGACY_TUI_TOOLS: Final[dict[BackendKind, frozenset[str]]] = {
    "local_interactive": frozenset({"codex"}),
}
RUNTIME_OWNED_TMUX_BACKENDS: Final[tuple[BackendKind, ...]] = (
    "local_interactive",
    "codex_headless",
    "codex_app_server",
    "codex_app_server_tui",
    "claude_headless",
    "kimi_headless",
    "kimi_acp",
    "dsh_headless",
    "dsh_acp",
    "dsh_web",
    "hermes_headless",
    "hermes_service",
    "hermes_tui",
    "kimi_web",
    "cao_rest",
)


@dataclass(frozen=True)
class RunModeSelection:
    """A qualified native entrypoint and the human surface it is expected to expose."""

    tool: str
    mode: RunMode
    backend: BackendKind
    human_surface_kind: NativeSurfaceKind | None


@dataclass(frozen=True)
class GatewayBackendCapabilities:
    """Describe gateway tracking and timing policy for an existing backend."""

    mode: RunMode
    structured_tui: bool
    parser_backed_tui: bool
    manager_launch_timings: bool
    runtime_launch_timings: bool
    attach_timings: bool


def is_codex_legacy_tui_tracking_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Return whether the legacy Codex TUI tracking escape hatch is enabled.

    Parameters
    ----------
    env:
        Optional environment mapping to inspect. Defaults to ``os.environ``.

    Returns
    -------
    bool
        ``True`` when ``HOUMAO_CODEX_LEGACY_TUI_TRACKING`` is set to a truthy
        value (``1``, ``true``, ``yes``, or ``on``, case-insensitive).
    """

    source = os.environ if env is None else env
    raw = source.get(CODEX_LEGACY_TUI_TRACKING_ENV_VAR)
    if raw is None:
        return False
    return raw.strip().lower() in _CODEX_LEGACY_TUI_TRUTHY_VALUES


def is_legacy_codex_tui_backend(tool: str, backend: BackendKind) -> bool:
    """Return whether the given tool/backend pair is deprecated legacy Codex TUI tracking."""

    return tool == "codex" and backend == "local_interactive"


def codex_legacy_tui_tracking_rejection_message(*, action: str = "launch") -> str:
    """Return migration guidance when legacy Codex TUI tracking is blocked.

    Parameters
    ----------
    action:
        Lifecycle operation being rejected (for example ``"launch"`` or ``"relaunch"``).

    Returns
    -------
    str
        Operator-facing guidance referencing ``codex_app_server_tui`` and
        ``HOUMAO_CODEX_LEGACY_TUI_TRACKING=1``.
    """

    return (
        f"Legacy Codex TUI tracking (`local_interactive`) is deprecated and cannot "
        f"{action} by default. Use the default `codex_app_server_tui` backend "
        f"(launch fresh for existing legacy agents), or set "
        f"{CODEX_LEGACY_TUI_TRACKING_ENV_VAR}=1 only as a temporary legacy fallback."
    )


def emit_codex_legacy_tui_tracking_warning(
    *,
    context: str | None = None,
    logger: logging.Logger | None = None,
) -> str:
    """Log and return the canonical legacy Codex TUI tracking retirement warning.

    Parameters
    ----------
    context:
        Optional short operational context appended to the canonical warning text.
    logger:
        Optional logger instance to emit the warning on. Defaults to this module's logger.

    Returns
    -------
    str
        The exact warning text logged for operator surfacing.
    """

    cleaned_context = context.strip() if context is not None else ""
    message = (
        f"{CODEX_LEGACY_TUI_TRACKING_WARNING} ({cleaned_context})"
        if cleaned_context
        else CODEX_LEGACY_TUI_TRACKING_WARNING
    )
    (logger or _LOGGER).warning("%s", message)
    return message


def gateway_backend_capabilities(backend: BackendKind) -> GatewayBackendCapabilities:
    """Return backend facts used across launch, attach, and gateway startup."""

    mode = mode_for_backend(backend)
    structured_tui = backend in MANAGED_STRUCTURED_TUI_BACKENDS
    parser_backed_tui = mode == "tui" and not structured_tui
    return GatewayBackendCapabilities(
        mode=mode,
        structured_tui=structured_tui,
        parser_backed_tui=parser_backed_tui,
        manager_launch_timings=parser_backed_tui,
        runtime_launch_timings=parser_backed_tui or mode == "headless",
        attach_timings=not structured_tui and mode != "web",
    )


def mode_for_backend(backend: BackendKind) -> RunMode:
    """Return the mode belonging to a known backend identity."""

    try:
        return _MODE_BY_BACKEND[backend]
    except KeyError as exc:
        raise ValueError(f"Unknown runtime backend {backend!r}") from exc


def human_surface_for_mode(mode: RunMode) -> NativeSurfaceKind | None:
    """Return the kind of human surface associated with the selected entrypoint."""

    if mode == "tui":
        return "terminal"
    if mode == "web":
        return "web"
    return None


def validate_mode_binding(tool: str, mode: RunMode, backend: BackendKind) -> None:
    """Require a coherent tool, mode, and backend identity for a stored record."""

    if mode_for_backend(backend) == mode and (
        _TOOL_MODE_BACKENDS.get(tool, {}).get(mode) == backend
        or tool in _COMPATIBILITY_TUI_TOOLS.get(backend, ())
        or tool in _LEGACY_TUI_TOOLS.get(backend, ())
    ):
        return
    raise ValueError(f"Tool {tool!r}, mode {mode!r}, and backend {backend!r} do not agree.")


def resolve_run_mode(
    tool: str,
    *,
    mode: RunMode | None = None,
    backend: BackendKind | None = None,
    entrypoint: RunModeEntrypoint = "runtime",
    env: Mapping[str, str] | None = None,
) -> RunModeSelection:
    """Resolve a mode or explicit backend against the qualified launch matrix.

    Parameters
    ----------
    tool:
        Managed tool identifier (for example ``"codex"``, ``"claude"``, ``"hermes"``).
    mode:
        Optional explicit run mode override.
    backend:
        Optional explicit backend override.
    entrypoint:
        Birth surface selecting the default mode when ``mode`` and ``backend`` are omitted.
    env:
        Optional environment mapping checked for ``HOUMAO_CODEX_LEGACY_TUI_TRACKING``.
        Defaults to ``os.environ``.

    Returns
    -------
    RunModeSelection
        Qualified tool, mode, backend, and expected human surface kind.
    """

    tool_modes = _TOOL_MODE_BACKENDS.get(tool)
    if tool_modes is None:
        raise LaunchPlanError(f"No qualified managed run modes for tool {tool!r}.")
    if entrypoint == "passive_headless":
        if mode is not None and mode != "headless":
            raise LaunchPlanError("Passive headless launches require mode 'headless'.")
        mode = "headless"
    if backend is not None:
        try:
            backend_mode = mode_for_backend(backend)
            validate_mode_binding(tool, backend_mode, backend)
        except ValueError as exc:
            raise LaunchPlanError(str(exc)) from exc
        if mode is not None and mode != backend_mode:
            raise LaunchPlanError(
                f"Requested mode {mode!r} conflicts with backend {backend!r} "
                f"in mode {backend_mode!r}."
            )
        if is_legacy_codex_tui_backend(tool, backend):
            if not is_codex_legacy_tui_tracking_enabled(env):
                raise LaunchPlanError(codex_legacy_tui_tracking_rejection_message(action="launch"))
            emit_codex_legacy_tui_tracking_warning(context="explicit backend selection")
        mode = backend_mode
    if mode is None:
        if tool == "dsh":
            mode = "web"
        elif tool == "hermes":
            mode = "service"
        else:
            mode = "tui" if entrypoint == "project" else "headless"
    if backend is not None:
        selected_backend: BackendKind | None = backend
    elif tool == "codex" and mode == "tui" and is_codex_legacy_tui_tracking_enabled(env):
        emit_codex_legacy_tui_tracking_warning(context="environment fallback")
        selected_backend = "local_interactive"
    else:
        selected_backend = tool_modes.get(mode)
    if selected_backend is None:
        supported_modes = ", ".join(tool_modes)
        raise LaunchPlanError(
            f"Tool {tool!r} does not support mode {mode!r}. Supported modes: {supported_modes}."
        )
    return RunModeSelection(
        tool=tool,
        mode=mode,
        backend=selected_backend,
        human_surface_kind=human_surface_for_mode(mode),
    )
