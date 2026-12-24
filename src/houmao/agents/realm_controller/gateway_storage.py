"""Gateway storage, discovery, and capability-publication helpers."""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Mapping, Protocol, Sequence, cast

from pydantic import JsonValue, ValidationError

from houmao.gateway.plugins import GatewayPluginConfiguration
from houmao.gateway.plugins.configuration import apply_plugin_config_overrides
from houmao.agents.realm_controller.errors import RetiredJoinedSessionError, SessionManifestError
from houmao.agents.realm_controller.gateway_models import (
    DEFAULT_GATEWAY_MAIL_NOTIFIER_CONTEXT_ERROR_POLICY,
    DEFAULT_GATEWAY_MAIL_NOTIFIER_MODE,
    DEFAULT_GATEWAY_MAIL_NOTIFIER_PRE_NOTIFICATION_CONTEXT_ACTION,
    GATEWAY_PROTOCOL_VERSION,
    BlueprintGatewayDefaults,
    GatewayAttachBackendMetadataCaoV1,
    GatewayAttachBackendMetadataHoumaoServerV1,
    GatewayAttachBackendMetadataWebV1,
    GatewayAttachBackendMetadataHeadlessV1,
    GatewayAttachBackendMetadataServiceV1,
    GatewayCurrentExecutionMode,
    GatewayDiagnosticLoggingConfigV1,
    GatewayDshCapabilitiesV1,
    GatewayAttachContractV1,
    GatewayCurrentInstanceV1,
    GatewayDesiredConfigV1,
    GatewayHealthResponseV1,
    GatewayHost,
    GatewayManifestV1,
    GatewayJsonObject,
    GatewayJsonValue,
    GatewayAdmissionState,
    GatewayMailNotifierMode,
    GatewayMailNotifierContextErrorPolicy,
    GatewayMailNotifierPreNotificationContextAction,
    GatewayMailNotifierStatusV1,
    GatewayProtocolVersion,
    GatewayStatusV1,
    GatewayExecutionState,
    GatewayTuiTrackingTimingConfigV1,
    GatewayTuiTrackingTimingInput,
    default_gateway_execution_mode_for_backend,
    format_gateway_validation_error,
    resolve_gateway_tui_tracking_timing_config,
)
from houmao.agents.realm_controller.managed_control import (
    MANAGED_SERVICE_BACKENDS,
    MANAGED_WEB_BACKENDS,
)
from houmao.agents.realm_controller.run_modes import MANAGED_HEADLESS_BACKENDS
from houmao.agents.realm_controller.native_surface import WebNativeSurfaceV1
from houmao.agents.realm_controller.manifest import (
    default_session_root,
    load_session_manifest,
    parse_session_manifest_payload,
    runtime_owned_session_root_from_manifest_path,
)
from houmao.agents.realm_controller.models import BackendKind, CaoParsingMode
from houmao.agents.realm_controller.session_authority import (
    ManifestSessionAuthority,
    resolve_manifest_session_authority,
)

AGENT_GATEWAY_ATTACH_PATH_ENV_VAR = "HOUMAO_GATEWAY_ATTACH_PATH"
AGENT_GATEWAY_ROOT_ENV_VAR = "HOUMAO_GATEWAY_ROOT"
AGENT_GATEWAY_HOST_ENV_VAR = "HOUMAO_AGENT_GATEWAY_HOST"
AGENT_GATEWAY_PORT_ENV_VAR = "HOUMAO_AGENT_GATEWAY_PORT"
AGENT_GATEWAY_STATE_PATH_ENV_VAR = "HOUMAO_GATEWAY_STATE_PATH"
AGENT_GATEWAY_PROTOCOL_VERSION_ENV_VAR = "HOUMAO_GATEWAY_PROTOCOL_VERSION"

_LIVE_GATEWAY_ENV_VARS: tuple[str, ...] = (
    AGENT_GATEWAY_HOST_ENV_VAR,
    AGENT_GATEWAY_PORT_ENV_VAR,
    AGENT_GATEWAY_STATE_PATH_ENV_VAR,
    AGENT_GATEWAY_PROTOCOL_VERSION_ENV_VAR,
)
_UNSET = object()


@dataclass(frozen=True)
class GatewayPaths:
    """Resolved filesystem layout for one session-owned gateway root."""

    session_root: Path
    gateway_root: Path
    gateway_manifest_path: Path
    attach_path: Path
    protocol_version_path: Path
    desired_config_path: Path
    state_path: Path
    queue_path: Path
    events_path: Path
    logs_dir: Path
    diagnostic_logs_dir: Path
    run_dir: Path
    current_instance_path: Path
    pid_path: Path
    log_path: Path
    diagnostic_log_path: Path


@dataclass(frozen=True)
class GatewayCapabilityPublication:
    """Inputs required to publish gateway capability for a tmux-backed session."""

    manifest_path: Path
    backend: BackendKind
    tool: str
    session_id: str
    tmux_session_name: str
    working_directory: Path
    backend_state: GatewayJsonObject
    agent_def_dir: Path | None = None
    blueprint_gateway_defaults: BlueprintGatewayDefaults | None = None


@dataclass(frozen=True)
class GatewayLiveBindings:
    """Live gateway listener bindings discovered from tmux env state."""

    host: GatewayHost
    port: int
    state_path: Path
    protocol_version: GatewayProtocolVersion


NotifyBlockRender = Literal["enabled", "disabled"]
NotifyBlockAuthMode = Literal["permissive-log", "required"]
NotifyBlockAuthVerifier = Literal["none", "shared-token"]


@dataclass(frozen=True)
class GatewayMailNotifierRecord:
    """Durable gateway-owned notifier configuration and runtime state."""

    enabled: bool
    interval_seconds: int | None
    mode: GatewayMailNotifierMode
    appendix_text: str
    context_error_policy: GatewayMailNotifierContextErrorPolicy
    pre_notification_context_action: GatewayMailNotifierPreNotificationContextAction
    last_poll_at_utc: str | None
    last_notification_at_utc: str | None
    last_notified_digest: str | None
    compacted_eligible_message_refs: tuple[str, ...]
    last_error: str | None
    notify_block_render: NotifyBlockRender = "enabled"
    notify_block_auth_mode: NotifyBlockAuthMode = "permissive-log"
    notify_block_auth_verifier: NotifyBlockAuthVerifier = "none"
    notify_block_shared_tokens: tuple[str, ...] = ()
    notify_block_per_message_chars: int = 512
    notify_block_total_chars: int = 2048
    scope_key: str = ""


GatewayNotifierAuditOutcome = Literal[
    "empty",
    "dedup_skip",
    "busy_skip",
    "enqueued",
    "pre_notification_context_error",
    "context_recovery_error",
    "poll_error",
]


@dataclass(frozen=True)
class GatewayNotifierAuditUnreadMessage:
    """Compact unread-message summary stored in notifier audit history."""

    message_ref: str
    thread_ref: str | None
    created_at_utc: str
    subject: str


@dataclass(frozen=True)
class GatewayNotifierAuditRenderedBlockEntry:
    """Per-rendered notify-block detail captured in notifier audit history."""

    message_ref: str
    rendered: bool
    auth_scheme: str
    auth_outcome: str
    auth_detail: str | None
    block_chars: int
    block_truncated: bool


@dataclass(frozen=True)
class GatewayNotifierAuditRecord:
    """Durable per-poll gateway notifier audit record."""

    audit_id: int
    poll_time_utc: str
    unread_count: int | None
    unread_digest: str | None
    unread_summary: tuple[GatewayNotifierAuditUnreadMessage, ...]
    request_admission: GatewayAdmissionState | None
    active_execution: GatewayExecutionState | None
    queue_depth: int | None
    outcome: GatewayNotifierAuditOutcome
    enqueued_request_id: str | None
    detail: str | None
    context_error_policy: GatewayMailNotifierContextErrorPolicy
    pre_notification_context_action: GatewayMailNotifierPreNotificationContextAction
    context_action_outcome: str | None
    degraded_tool_name: str | None
    degraded_error_type: str | None
    scope_key: str = ""
    rendered_block_entries: tuple[GatewayNotifierAuditRenderedBlockEntry, ...] = ()


class _TmuxEnvSetter(Protocol):
    """Callable protocol for tmux session environment publishers."""

    def __call__(self, *, session_name: str, env_vars: dict[str, str]) -> None:
        """Publish environment variables into one tmux session."""


def default_gateway_paths(
    *,
    runtime_root: Path,
    backend: str,
    session_id: str,
) -> GatewayPaths:
    """Return the session-owned gateway layout for a runtime-owned session."""

    session_root = default_session_root(runtime_root, backend, session_id).resolve()
    return gateway_paths_from_session_root(session_root=session_root)


def gateway_paths_from_manifest_path(manifest_path: Path) -> GatewayPaths | None:
    """Return gateway paths when the manifest uses the runtime-owned session layout."""

    session_root = runtime_owned_session_root_from_manifest_path(manifest_path.resolve())
    if session_root is None:
        return None
    return gateway_paths_from_session_root(session_root=session_root)


def gateway_paths_from_session_root(*, session_root: Path) -> GatewayPaths:
    """Return gateway layout paths rooted under one runtime-owned session directory."""

    gateway_root = (session_root / "gateway").resolve()
    run_dir = (gateway_root / "run").resolve()
    logs_dir = (gateway_root / "logs").resolve()
    diagnostic_logs_dir = (logs_dir / "diagnostics").resolve()
    return GatewayPaths(
        session_root=session_root.resolve(),
        gateway_root=gateway_root,
        gateway_manifest_path=(gateway_root / "gateway_manifest.json").resolve(),
        attach_path=(gateway_root / "attach.json").resolve(),
        protocol_version_path=(gateway_root / "protocol-version.txt").resolve(),
        desired_config_path=(gateway_root / "desired-config.json").resolve(),
        state_path=(gateway_root / "state.json").resolve(),
        queue_path=(gateway_root / "queue.sqlite").resolve(),
        events_path=(gateway_root / "events.jsonl").resolve(),
        logs_dir=logs_dir,
        diagnostic_logs_dir=diagnostic_logs_dir,
        run_dir=run_dir,
        current_instance_path=(run_dir / "current-instance.json").resolve(),
        pid_path=(run_dir / "gateway.pid").resolve(),
        log_path=(logs_dir / "gateway.log").resolve(),
        diagnostic_log_path=(diagnostic_logs_dir / "gateway-diagnostic.log").resolve(),
    )


def persist_gateway_desired_config(
    paths: GatewayPaths,
    *,
    backend: BackendKind,
    host_override: str | None = None,
    port_override: int | None = None,
    execution_mode_override: GatewayCurrentExecutionMode | None = None,
    tui_tracking_timing_overrides: GatewayTuiTrackingTimingInput | None = None,
    plugin_config: GatewayPluginConfiguration | None = None,
    plugin_config_overrides: dict[str, dict[str, JsonValue]] | None = None,
    blueprint_gateway_defaults: BlueprintGatewayDefaults | None = None,
) -> GatewayDesiredConfigV1:
    """Merge and atomically persist ``desired-config.json`` for one gateway root.

    Parameters
    ----------
    paths:
        Resolved gateway filesystem layout for the session.
    backend:
        Runtime backend kind used to choose the default gateway execution mode.
    host_override:
        Optional explicit listener host override (``"127.0.0.1"`` or ``"0.0.0.0"``).
    port_override:
        Optional explicit listener port override; ``0`` clears any pinned port for
        ephemeral assignment at start time.
    execution_mode_override:
        Optional explicit gateway execution mode override.
    tui_tracking_timing_overrides:
        Optional explicit TUI tracking timing overrides merged over existing config.
    plugin_config:
        Optional complete plugin configuration replacing any saved selection.
    plugin_config_overrides:
        Optional per-instance plugin config overrides applied to the selected plugins.
    blueprint_gateway_defaults:
        Optional blueprint-level gateway defaults used when no explicit or saved
        setting is present.

    Returns
    -------
    GatewayDesiredConfigV1
        Validated and persisted desired gateway configuration.
    """

    existing = (
        load_gateway_desired_config(paths.desired_config_path)
        if paths.desired_config_path.is_file()
        else None
    )
    resolved_host_raw: str | None
    if host_override is not None:
        resolved_host_raw = host_override
    elif existing is not None and existing.desired_host is not None:
        resolved_host_raw = existing.desired_host
    elif blueprint_gateway_defaults is not None:
        resolved_host_raw = blueprint_gateway_defaults.host
    else:
        resolved_host_raw = None
    if resolved_host_raw is not None and resolved_host_raw not in {"127.0.0.1", "0.0.0.0"}:
        raise SessionManifestError("Gateway host must resolve to exactly '127.0.0.1' or '0.0.0.0'.")
    resolved_host = cast(GatewayHost | None, resolved_host_raw)

    resolved_port: int | None
    if port_override is not None:
        if port_override < 0 or port_override > 65535:
            raise SessionManifestError("Gateway port must be between 1 and 65535.")
        resolved_port = None if port_override == 0 else port_override
    elif existing is not None and existing.desired_port is not None:
        resolved_port = existing.desired_port
    elif blueprint_gateway_defaults is not None:
        resolved_port = blueprint_gateway_defaults.port
    else:
        resolved_port = None

    if execution_mode_override is not None:
        resolved_execution_mode: GatewayCurrentExecutionMode = execution_mode_override
    elif existing is not None:
        resolved_execution_mode = existing.desired_execution_mode
    else:
        resolved_execution_mode = default_gateway_execution_mode_for_backend(backend)

    resolved_timings: GatewayTuiTrackingTimingConfigV1 | None
    if tui_tracking_timing_overrides is not None and (
        isinstance(tui_tracking_timing_overrides, GatewayTuiTrackingTimingConfigV1)
        or tui_tracking_timing_overrides.has_values()
    ):
        resolved_timings = resolve_gateway_tui_tracking_timing_config(
            explicit=tui_tracking_timing_overrides,
            desired=existing.desired_tui_tracking_timings if existing is not None else None,
        )
    else:
        resolved_timings = existing.desired_tui_tracking_timings if existing is not None else None

    resolved_diagnostic_logging: GatewayDiagnosticLoggingConfigV1 | None
    if existing is not None and existing.desired_diagnostic_logging is not None:
        resolved_diagnostic_logging = existing.desired_diagnostic_logging
    elif blueprint_gateway_defaults is not None:
        resolved_diagnostic_logging = blueprint_gateway_defaults.diagnostic_logging
    else:
        resolved_diagnostic_logging = None

    selected_plugins = (
        plugin_config
        if plugin_config is not None
        else (existing.desired_plugins if existing is not None else None)
    )
    if plugin_config_overrides:
        selected_plugins = apply_plugin_config_overrides(selected_plugins, plugin_config_overrides)

    desired_config = GatewayDesiredConfigV1(
        desired_host=resolved_host,
        desired_port=resolved_port,
        desired_execution_mode=resolved_execution_mode,
        desired_tui_tracking_timings=resolved_timings,
        desired_diagnostic_logging=resolved_diagnostic_logging,
        desired_plugins=selected_plugins,
    )
    write_gateway_desired_config(paths.desired_config_path, desired_config)
    return desired_config


def prepare_gateway_storage(
    *,
    manifest_path: Path,
    backend: BackendKind,
    tool: str,
    session_id: str,
    tmux_session_name: str,
    working_directory: Path,
    agent_def_dir: Path | None = None,
    host_override: str | None = None,
    port_override: int | None = None,
    execution_mode_override: GatewayCurrentExecutionMode | None = None,
    tui_tracking_timing_overrides: GatewayTuiTrackingTimingInput | None = None,
    plugin_config: GatewayPluginConfiguration | None = None,
    plugin_config_overrides: dict[str, dict[str, JsonValue]] | None = None,
    blueprint_gateway_defaults: BlueprintGatewayDefaults | None = None,
    clear_stale_attach_contract: bool = False,
) -> GatewayPaths:
    """Materialize non-live gateway metadata without creating live runtime artifacts.

    Writes ``gateway_manifest.json``, ``desired-config.json``, ``protocol-version.txt``,
    and initializes ``queue.sqlite`` if absent, while omitting ``attach.json``,
    ``current-instance.json``, ``gateway.pid``, and ``relaunch-continuity.json``.
    """

    paths = require_gateway_paths_for_runtime_owned_manifest(manifest_path)
    paths.gateway_root.mkdir(parents=True, exist_ok=True)
    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    paths.run_dir.mkdir(parents=True, exist_ok=True)
    _write_text(paths.protocol_version_path, GATEWAY_PROTOCOL_VERSION + "\n")
    _ensure_queue_database(paths.queue_path)
    if not paths.events_path.exists():
        _write_text(paths.events_path, "")
    if clear_stale_attach_contract and paths.attach_path.exists():
        paths.attach_path.unlink()

    desired_config = persist_gateway_desired_config(
        paths,
        backend=backend,
        host_override=host_override,
        port_override=port_override,
        execution_mode_override=execution_mode_override,
        tui_tracking_timing_overrides=tui_tracking_timing_overrides,
        plugin_config=plugin_config,
        plugin_config_overrides=plugin_config_overrides,
        blueprint_gateway_defaults=blueprint_gateway_defaults,
    )

    backend_metadata: (
        GatewayAttachBackendMetadataHeadlessV1 | GatewayAttachBackendMetadataServiceV1 | None
    )
    if backend in MANAGED_WEB_BACKENDS:
        backend_metadata = None
    elif backend in MANAGED_SERVICE_BACKENDS:
        backend_metadata = GatewayAttachBackendMetadataServiceV1(tool=tool)
    else:
        backend_metadata = GatewayAttachBackendMetadataHeadlessV1(
            session_id=session_id,
            tool=tool,
            native_capabilities=GatewayDshCapabilitiesV1() if backend == "dsh_headless" else None,
        )

    gateway_manifest = GatewayManifestV1(
        attach_identity=session_id,
        backend=backend,
        tmux_session_name=tmux_session_name,
        working_directory=str(working_directory.resolve()),
        backend_metadata=backend_metadata,
        manifest_path=str(manifest_path.resolve()),
        agent_def_dir=str(agent_def_dir.resolve()) if agent_def_dir is not None else None,
        runtime_session_id=session_id,
        native_surface=None,
        desired_host=desired_config.desired_host,
        desired_port=desired_config.desired_port,
    )
    write_gateway_manifest(paths.gateway_manifest_path, gateway_manifest)
    return paths


def ensure_gateway_capability(
    request: GatewayCapabilityPublication,
) -> GatewayPaths:
    """Materialize stable gateway assets for a runtime-owned tmux session."""

    paths = require_gateway_paths_for_runtime_owned_manifest(request.manifest_path)
    try:
        load_session_manifest(request.manifest_path)
    except RetiredJoinedSessionError:
        raise
    except SessionManifestError:
        # A new publication can bootstrap before a valid runtime manifest exists.
        pass
    paths.gateway_root.mkdir(parents=True, exist_ok=True)
    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    paths.run_dir.mkdir(parents=True, exist_ok=True)
    _write_text(paths.protocol_version_path, GATEWAY_PROTOCOL_VERSION + "\n")
    _ensure_queue_database(paths.queue_path)
    if not paths.events_path.exists():
        _write_text(paths.events_path, "")

    persist_gateway_desired_config(
        paths,
        backend=request.backend,
        blueprint_gateway_defaults=request.blueprint_gateway_defaults,
    )

    attach_contract = refresh_internal_gateway_publication(
        paths,
        publication_request=request,
    )

    status = _status_to_seed(paths=paths, attach_contract=attach_contract)
    if status is not None:
        write_gateway_status(paths.state_path, status)
    return paths


def resolve_internal_gateway_attach_contract(
    paths: GatewayPaths,
    *,
    publication_request: GatewayCapabilityPublication | None = None,
) -> GatewayAttachContractV1:
    """Resolve the internal attach contract from manifest-backed authority.

    The supported runtime contract is manifest-first. `attach.json` remains an
    internal derived artifact, so this helper rebuilds attach metadata from
    `manifest.json` and only falls back to the capability-publication request
    during bootstrap or fixture seeding when no valid manifest exists yet.
    """

    desired_config = (
        load_gateway_desired_config(paths.desired_config_path)
        if paths.desired_config_path.is_file()
        else None
    )
    existing_contract = _load_optional_attach_contract(paths.attach_path)

    try:
        return _build_manifest_backed_attach_contract(
            paths=paths,
            desired_config=desired_config,
            existing_contract=existing_contract,
        )
    except RetiredJoinedSessionError:
        raise
    except SessionManifestError:
        if publication_request is None:
            raise
        attach_contract = build_attach_contract(request=publication_request)
        return _preserve_existing_headless_managed_metadata(
            paths=paths,
            attach_contract=attach_contract,
        )


def refresh_internal_gateway_publication(
    paths: GatewayPaths,
    *,
    publication_request: GatewayCapabilityPublication | None = None,
) -> GatewayAttachContractV1:
    """Refresh internal attach and public gateway bookkeeping from manifest authority."""

    attach_contract = resolve_internal_gateway_attach_contract(
        paths,
        publication_request=publication_request,
    )
    write_attach_contract(paths.attach_path, attach_contract)
    try:
        current_instance = load_gateway_current_instance(paths.current_instance_path)
    except SessionManifestError:
        current_instance = None
    write_gateway_manifest(
        paths.gateway_manifest_path,
        build_gateway_manifest(
            attach_contract=attach_contract,
            current_instance=current_instance,
        ),
    )
    return attach_contract


def _build_manifest_backed_attach_contract(
    *,
    paths: GatewayPaths,
    desired_config: GatewayDesiredConfigV1 | None,
    existing_contract: GatewayAttachContractV1 | None,
) -> GatewayAttachContractV1:
    """Build the internal attach contract directly from manifest authority."""

    handle = load_session_manifest(paths.session_root / "manifest.json")
    payload = parse_session_manifest_payload(handle.payload, source=str(handle.path))
    authority = resolve_manifest_session_authority(
        manifest_path=handle.path,
        payload=payload,
    )

    tmux_session_name = authority.tmux_session_name
    if tmux_session_name is None:
        raise SessionManifestError(
            f"Manifest `{handle.path}` is missing tmux-backed session authority."
        )

    desired_host = (
        desired_config.desired_host
        if desired_config is not None and desired_config.desired_host is not None
        else (existing_contract.desired_host if existing_contract is not None else None)
    )
    desired_port = (
        desired_config.desired_port
        if desired_config is not None and desired_config.desired_port is not None
        else (existing_contract.desired_port if existing_contract is not None else None)
    )

    return GatewayAttachContractV1(
        attach_identity=_manifest_attach_identity(payload=payload, manifest_path=handle.path),
        backend=payload.backend,
        tmux_session_name=tmux_session_name,
        working_directory=(
            payload.interactive.working_directory
            if payload.interactive is not None and payload.interactive.working_directory is not None
            else payload.working_directory
        ),
        backend_metadata=_manifest_backed_attach_backend_metadata(
            backend=payload.backend,
            tool=payload.tool,
            runtime_session_id=payload.runtime.session_id,
            authority=authority,
            backend_state=payload.backend_state,
        ),
        manifest_path=str(handle.path.resolve()),
        agent_def_dir=payload.runtime.agent_def_dir,
        runtime_session_id=payload.runtime.session_id,
        native_surface=payload.native_surface,
        desired_host=desired_host,
        desired_port=desired_port,
    )


def _manifest_attach_identity(*, payload: object, manifest_path: Path) -> str:
    """Return the stable internal attach identity for one parsed manifest."""

    runtime = getattr(payload, "runtime", None)
    runtime_session_id = getattr(runtime, "session_id", None)
    for value in (
        runtime_session_id,
        getattr(payload, "agent_id", None),
        getattr(payload, "agent_name", None),
        getattr(payload, "tmux_session_name", None),
    ):
        if isinstance(value, str) and value.strip():
            return value
    return manifest_path.parent.name


def _manifest_backed_attach_backend_metadata(
    *,
    backend: BackendKind,
    tool: str,
    runtime_session_id: str | None,
    authority: ManifestSessionAuthority,
    backend_state: Mapping[str, object] | None = None,
) -> (
    GatewayAttachBackendMetadataHeadlessV1
    | GatewayAttachBackendMetadataCaoV1
    | GatewayAttachBackendMetadataHoumaoServerV1
    | GatewayAttachBackendMetadataWebV1
    | GatewayAttachBackendMetadataServiceV1
):
    """Build strict attach backend metadata from normalized manifest authority."""

    if backend in MANAGED_WEB_BACKENDS:
        return web_attach_metadata_from_state(backend_state or {}, backend=backend)
    if backend in MANAGED_SERVICE_BACKENDS:
        return GatewayAttachBackendMetadataServiceV1(tool=tool)
    if backend == "cao_rest":
        return GatewayAttachBackendMetadataCaoV1(
            api_base_url=_require_gateway_manifest_value(
                authority.attach.api_base_url,
                field_name="gateway_authority.attach.api_base_url",
            ),
            terminal_id=_require_gateway_manifest_value(
                authority.control.terminal_id,
                field_name="gateway_authority.control.terminal_id",
            ),
            profile_name=_require_gateway_manifest_value(
                authority.control.profile_name,
                field_name="gateway_authority.control.profile_name",
            ),
            profile_path=_require_gateway_manifest_value(
                authority.control.profile_path,
                field_name="gateway_authority.control.profile_path",
            ),
            parsing_mode=cast(
                CaoParsingMode,
                _require_gateway_manifest_value(
                    authority.control.parsing_mode,
                    field_name="gateway_authority.control.parsing_mode",
                ),
            ),
            tmux_window_name=authority.control.tmux_window_name,
        )

    if backend == "houmao_server_rest":
        return GatewayAttachBackendMetadataHoumaoServerV1(
            api_base_url=_require_gateway_manifest_value(
                authority.attach.api_base_url,
                field_name="gateway_authority.attach.api_base_url",
            ),
            session_name=_require_gateway_manifest_value(
                authority.attach.managed_agent_ref,
                field_name="gateway_authority.attach.managed_agent_ref",
            ),
            terminal_id=_require_gateway_manifest_value(
                authority.control.terminal_id,
                field_name="gateway_authority.control.terminal_id",
            ),
            parsing_mode=cast(
                CaoParsingMode,
                _require_gateway_manifest_value(
                    authority.control.parsing_mode,
                    field_name="gateway_authority.control.parsing_mode",
                ),
            ),
            tmux_window_name=authority.control.tmux_window_name,
        )

    return GatewayAttachBackendMetadataHeadlessV1(
        session_id=runtime_session_id,
        tool=tool,
        native_capabilities=GatewayDshCapabilitiesV1() if backend == "dsh_headless" else None,
        managed_api_base_url=authority.attach.api_base_url,
        managed_agent_ref=authority.attach.managed_agent_ref,
    )


def web_attach_metadata_from_state(
    state: Mapping[str, object], *, backend: BackendKind = "dsh_web"
) -> GatewayAttachBackendMetadataWebV1:
    """Project only token-free location and bound identity from native runtime state."""

    try:
        metadata: dict[str, object] = {
            "origin": state["origin"],
            "browser_url": state["browser_url"],
            "identity": state["web_identity"],
        }
        if backend == "kimi_web":
            metadata["tool"] = "kimi"
            metadata["resource_activation"] = None
            metadata["accounting_source"] = None
            metadata["supported_operations"] = [
                "prompt",
                "interrupt",
                "web_state",
                "web_history",
                "exact_resume",
                "admission_receipt",
                "native_home",
            ]
            metadata["unsupported_operations"] = [
                "raw_keys",
                "terminal_capture",
                "terminal_parser",
                "terminal_history",
                "terminal_tracking",
                "tui_timing",
                "external_host_adoption",
                "hot_code_hmr",
                "operator_admission_policies",
                "native_home_refresh",
            ]
        return GatewayAttachBackendMetadataWebV1.model_validate(metadata)
    except (KeyError, ValidationError) as exc:
        raise SessionManifestError("Owned Web runtime identity is unavailable") from exc


def _load_optional_attach_contract(path: Path) -> GatewayAttachContractV1 | None:
    """Load one attach contract when present and valid."""

    if not path.is_file():
        return None
    try:
        return load_attach_contract(path)
    except SessionManifestError:
        return None


def _preserve_existing_headless_managed_metadata(
    *,
    paths: GatewayPaths,
    attach_contract: GatewayAttachContractV1,
) -> GatewayAttachContractV1:
    """Preserve server-managed headless routing metadata across capability refresh."""

    if attach_contract.backend not in MANAGED_HEADLESS_BACKENDS:
        return attach_contract
    if not paths.attach_path.is_file():
        return attach_contract
    try:
        existing_contract = load_attach_contract(paths.attach_path)
    except SessionManifestError:
        return attach_contract
    if existing_contract.backend != attach_contract.backend:
        return attach_contract
    existing_metadata = existing_contract.backend_metadata
    next_metadata = attach_contract.backend_metadata
    if not isinstance(existing_metadata, GatewayAttachBackendMetadataHeadlessV1):
        return attach_contract
    if not isinstance(next_metadata, GatewayAttachBackendMetadataHeadlessV1):
        return attach_contract
    if (
        existing_metadata.managed_api_base_url is None
        or existing_metadata.managed_agent_ref is None
    ):
        return attach_contract
    return attach_contract.model_copy(
        update={
            "backend_metadata": next_metadata.model_copy(
                update={
                    "managed_api_base_url": existing_metadata.managed_api_base_url,
                    "managed_agent_ref": existing_metadata.managed_agent_ref,
                }
            )
        }
    )


def publish_stable_gateway_env(
    *,
    session_name: str,
    attach_path: Path,
    gateway_root: Path,
    set_env: _TmuxEnvSetter,
) -> None:
    """Publish stable gateway attachability pointers into tmux session env."""

    set_env(
        session_name=session_name,
        env_vars={
            AGENT_GATEWAY_ATTACH_PATH_ENV_VAR: str(attach_path.resolve()),
            AGENT_GATEWAY_ROOT_ENV_VAR: str(gateway_root.resolve()),
        },
    )


def publish_live_gateway_env(
    *,
    session_name: str,
    live_bindings: GatewayLiveBindings,
    set_env: _TmuxEnvSetter,
) -> None:
    """Publish live gateway listener bindings into tmux session env."""

    set_env(
        session_name=session_name,
        env_vars={
            AGENT_GATEWAY_HOST_ENV_VAR: live_bindings.host,
            AGENT_GATEWAY_PORT_ENV_VAR: str(live_bindings.port),
            AGENT_GATEWAY_STATE_PATH_ENV_VAR: str(live_bindings.state_path.resolve()),
            AGENT_GATEWAY_PROTOCOL_VERSION_ENV_VAR: live_bindings.protocol_version,
        },
    )


def live_gateway_env_var_names() -> tuple[str, ...]:
    """Return the live gateway env variable names."""

    return _LIVE_GATEWAY_ENV_VARS


def build_attach_contract(
    *,
    request: GatewayCapabilityPublication,
) -> GatewayAttachContractV1:
    """Build a strict attach contract from runtime-owned session state."""

    backend_metadata: (
        GatewayAttachBackendMetadataHeadlessV1
        | GatewayAttachBackendMetadataCaoV1
        | GatewayAttachBackendMetadataHoumaoServerV1
        | GatewayAttachBackendMetadataWebV1
        | GatewayAttachBackendMetadataServiceV1
    )
    if request.backend in MANAGED_WEB_BACKENDS:
        backend_metadata = web_attach_metadata_from_state(
            request.backend_state, backend=request.backend
        )
    elif request.backend in MANAGED_SERVICE_BACKENDS:
        backend_metadata = GatewayAttachBackendMetadataServiceV1(tool=request.tool)
    elif request.backend == "cao_rest":
        backend_metadata = GatewayAttachBackendMetadataCaoV1(
            api_base_url=_require_backend_state_string(
                request.backend_state,
                key="api_base_url",
            ),
            terminal_id=_require_backend_state_string(
                request.backend_state,
                key="terminal_id",
            ),
            profile_name=_require_backend_state_string(
                request.backend_state,
                key="profile_name",
            ),
            profile_path=_require_backend_state_string(
                request.backend_state,
                key="profile_path",
            ),
            parsing_mode=cast(
                CaoParsingMode,
                _require_backend_state_string(
                    request.backend_state,
                    key="parsing_mode",
                ),
            ),
            tmux_window_name=_optional_backend_state_string(
                request.backend_state,
                key="tmux_window_name",
            ),
        )
    elif request.backend == "houmao_server_rest":
        backend_metadata = GatewayAttachBackendMetadataHoumaoServerV1(
            api_base_url=_require_backend_state_string(
                request.backend_state,
                key="api_base_url",
            ),
            session_name=_require_backend_state_string(
                request.backend_state,
                key="session_name",
            ),
            terminal_id=_require_backend_state_string(
                request.backend_state,
                key="terminal_id",
            ),
            parsing_mode=cast(
                CaoParsingMode,
                _require_backend_state_string(
                    request.backend_state,
                    key="parsing_mode",
                ),
            ),
            tmux_window_name=_optional_backend_state_string(
                request.backend_state,
                key="tmux_window_name",
            ),
        )
    else:
        backend_metadata = GatewayAttachBackendMetadataHeadlessV1(
            session_id=_optional_backend_state_string(
                request.backend_state,
                key="session_id",
            ),
            tool=request.tool,
            native_capabilities=GatewayDshCapabilitiesV1()
            if request.backend == "dsh_headless"
            else None,
        )

    desired_host = None
    desired_port = None
    if request.blueprint_gateway_defaults is not None:
        desired_host = request.blueprint_gateway_defaults.host
        desired_port = request.blueprint_gateway_defaults.port

    return GatewayAttachContractV1(
        attach_identity=request.session_id,
        backend=request.backend,
        tmux_session_name=request.tmux_session_name,
        working_directory=str(request.working_directory.resolve()),
        backend_metadata=backend_metadata,
        manifest_path=str(request.manifest_path.resolve()),
        agent_def_dir=str(request.agent_def_dir.resolve())
        if request.agent_def_dir is not None
        else None,
        runtime_session_id=request.session_id,
        native_surface=(
            WebNativeSurfaceV1(
                origin=backend_metadata.origin,
                native_session_id=backend_metadata.identity.native_session_id,
            )
            if isinstance(backend_metadata, GatewayAttachBackendMetadataWebV1)
            else None
        ),
        desired_host=desired_host,
        desired_port=desired_port,
    )


def require_gateway_paths_for_runtime_owned_manifest(manifest_path: Path) -> GatewayPaths:
    """Return gateway paths or raise when a manifest is not runtime-owned."""

    paths = gateway_paths_from_manifest_path(manifest_path)
    if paths is None:
        raise SessionManifestError(
            "Gateway capability publication requires a runtime-owned session manifest "
            f"layout rooted at `<session-root>/manifest.json`, got `{manifest_path}`."
        )
    return paths


def load_attach_contract(path: Path) -> GatewayAttachContractV1:
    """Load and validate a strict attach contract."""

    payload = _load_json_mapping(path, missing_prefix="Gateway attach contract not found")
    try:
        return GatewayAttachContractV1.model_validate(payload)
    except ValidationError as exc:
        raise SessionManifestError(
            format_gateway_validation_error(
                f"Gateway attach contract validation failed for {path}",
                exc,
            )
        ) from exc


def write_attach_contract(path: Path, contract: GatewayAttachContractV1) -> None:
    """Persist an attach contract atomically."""

    _write_json(path, contract.model_dump(mode="json"))


def load_gateway_manifest(path: Path) -> GatewayManifestV1:
    """Load the derived outward-facing gateway bookkeeping payload."""

    payload = _load_json_mapping(path, missing_prefix="Gateway manifest not found")
    try:
        return GatewayManifestV1.model_validate(payload)
    except ValidationError as exc:
        raise SessionManifestError(
            format_gateway_validation_error(
                f"Gateway manifest validation failed for {path}",
                exc,
            )
        ) from exc


def write_gateway_manifest(path: Path, manifest: GatewayManifestV1) -> None:
    """Persist the derived gateway bookkeeping payload atomically."""

    _write_json(path, manifest.model_dump(mode="json"))


def load_gateway_status(path: Path) -> GatewayStatusV1:
    """Load a strict gateway status snapshot."""

    payload = _load_json_mapping(path, missing_prefix="Gateway state not found")
    try:
        return GatewayStatusV1.model_validate(payload)
    except ValidationError as exc:
        raise SessionManifestError(
            format_gateway_validation_error(
                f"Gateway status validation failed for {path}",
                exc,
            )
        ) from exc


def write_gateway_status(path: Path, status: GatewayStatusV1) -> None:
    """Persist the current gateway status atomically."""

    _write_json(path, status.model_dump(mode="json"))


def load_gateway_desired_config(path: Path) -> GatewayDesiredConfigV1:
    """Load persisted desired listener configuration."""

    payload = _load_json_mapping(path, missing_prefix="Gateway desired config not found")
    try:
        return GatewayDesiredConfigV1.model_validate(payload)
    except ValidationError as exc:
        raise SessionManifestError(
            format_gateway_validation_error(
                f"Gateway desired config validation failed for {path}",
                exc,
            )
        ) from exc


def write_gateway_desired_config(path: Path, config: GatewayDesiredConfigV1) -> None:
    """Persist desired listener configuration atomically."""

    _write_json(path, config.model_dump(mode="json"))


def load_gateway_current_instance(path: Path) -> GatewayCurrentInstanceV1:
    """Load current-instance run metadata."""

    payload = _load_json_mapping(path, missing_prefix="Gateway run state not found")
    try:
        return GatewayCurrentInstanceV1.model_validate(payload)
    except ValidationError as exc:
        raise SessionManifestError(
            format_gateway_validation_error(
                f"Gateway run-state validation failed for {path}",
                exc,
            )
        ) from exc


def write_gateway_current_instance(path: Path, payload: GatewayCurrentInstanceV1) -> None:
    """Persist current-instance run metadata atomically."""

    _write_json(path, payload.model_dump(mode="json"), private=True)
    _write_text(path.parent / "gateway.pid", f"{payload.pid}\n")


def verify_gateway_process(
    paths: GatewayPaths,
    instance: GatewayCurrentInstanceV1,
    *,
    agent_id: str | None,
    generation: str | None,
    context_id: str | None,
) -> bool:
    """Return whether this exact gateway lives, rejecting ambiguous or conflicting evidence."""

    from houmao.agents.realm_controller.backends.dispatch_control import (
        _dispatch_origin_birth_token,
    )
    from houmao.agents.realm_controller.owner_admission import owner_process_has_exited

    pid, birth = instance.pid, instance.process_birth_token
    endpoint = instance.endpoint_descriptor
    if (
        not birth
        or endpoint is None
        or endpoint.target.incarnation != generation
        or endpoint.target.owner.agent_id != agent_id
        or endpoint.target.owner.context_id != context_id
        or (paths.pid_path.exists() and read_pid_file(paths.pid_path) != pid)
    ):
        raise SessionManifestError("Predecessor gateway generation or process evidence conflicts")
    if owner_process_has_exited(pid, birth):
        return False
    if _dispatch_origin_birth_token(pid) != birth:
        raise SessionManifestError("Cannot verify the predecessor gateway process birth")
    proc = Path(f"/proc/{pid}")
    try:
        argv = (proc / "cmdline").read_bytes().split(b"\0")
        module = b"houmao.agents.realm_controller.gateway_service"
        if proc.stat().st_uid != os.geteuid() or argv[1:5] != [
            b"-m",
            module,
            b"--gateway-root",
            os.fsencode(paths.gateway_root),
        ]:
            raise SessionManifestError("Predecessor gateway process does not own the selected root")
    except OSError as exc:
        raise SessionManifestError("Cannot establish gateway process ownership") from exc
    return True


def build_gateway_manifest(
    *,
    attach_contract: GatewayAttachContractV1,
    current_instance: GatewayCurrentInstanceV1 | None = None,
) -> GatewayManifestV1:
    """Build one derived outward-facing gateway bookkeeping payload.

    The publication prefers manifest-backed authority when a valid manifest is
    available, but falls back to the attach contract so runtime capability
    publication remains resilient during fixture setup.
    """

    manifest_path = attach_contract.manifest_path
    backend_metadata = attach_contract.backend_metadata
    tmux_session_name = attach_contract.tmux_session_name
    agent_def_dir = attach_contract.agent_def_dir
    runtime_session_id = attach_contract.runtime_session_id

    if manifest_path is not None:
        try:
            handle = load_session_manifest(Path(manifest_path))
            payload = parse_session_manifest_payload(handle.payload, source=str(handle.path))
            authority = resolve_manifest_session_authority(
                manifest_path=handle.path,
                payload=payload,
            )
        except RetiredJoinedSessionError:
            raise
        except SessionManifestError:
            payload = None
            authority = None
        if payload is not None:
            tmux_session_name = payload.tmux_session_name or tmux_session_name
            agent_def_dir = payload.runtime.agent_def_dir or agent_def_dir
            runtime_session_id = payload.runtime.session_id or runtime_session_id
        if authority is not None:
            if payload is not None and payload.backend in MANAGED_WEB_BACKENDS:
                backend_metadata = web_attach_metadata_from_state(
                    payload.backend_state, backend=payload.backend
                )
            else:
                backend_metadata = _gateway_manifest_backend_metadata(
                    attach_contract=attach_contract,
                    authority=authority,
                )

    manifest = GatewayManifestV1(
        attach_identity=attach_contract.attach_identity,
        backend=attach_contract.backend,
        tmux_session_name=tmux_session_name,
        working_directory=attach_contract.working_directory,
        backend_metadata=backend_metadata,
        manifest_path=manifest_path,
        agent_def_dir=agent_def_dir,
        runtime_session_id=runtime_session_id,
        native_surface=(
            WebNativeSurfaceV1(
                origin=backend_metadata.origin,
                native_session_id=backend_metadata.identity.native_session_id,
            )
            if isinstance(backend_metadata, GatewayAttachBackendMetadataWebV1)
            else attach_contract.native_surface
        ),
        desired_host=attach_contract.desired_host,
        desired_port=attach_contract.desired_port,
        gateway_pid=current_instance.pid if current_instance is not None else None,
        gateway_host=current_instance.host if current_instance is not None else None,
        gateway_port=current_instance.port if current_instance is not None else None,
        gateway_protocol_version=(
            current_instance.protocol_version if current_instance is not None else None
        ),
        gateway_execution_mode=(
            current_instance.execution_mode if current_instance is not None else None
        ),
        gateway_tmux_window_id=(
            current_instance.tmux_window_id if current_instance is not None else None
        ),
        gateway_tmux_window_index=(
            current_instance.tmux_window_index if current_instance is not None else None
        ),
        gateway_tmux_pane_id=(
            current_instance.tmux_pane_id if current_instance is not None else None
        ),
    )
    return manifest


def refresh_gateway_manifest_publication(paths: GatewayPaths) -> GatewayManifestV1:
    """Regenerate `gateway_manifest.json` from manifest-backed internal authority."""

    refresh_internal_gateway_publication(paths)
    return load_gateway_manifest(paths.gateway_manifest_path)


def delete_gateway_current_instance(paths: GatewayPaths) -> None:
    """Remove ephemeral current-instance files if they exist."""

    for candidate in (paths.current_instance_path, paths.pid_path):
        try:
            candidate.unlink()
        except FileNotFoundError:
            continue


def read_gateway_mail_notifier_record(
    sqlite_path: Path, *, scope_key: str
) -> GatewayMailNotifierRecord:
    """Load the durable gateway notifier record."""

    with sqlite3.connect(sqlite_path) as connection:
        return _read_gateway_mail_notifier_record(connection, scope_key=scope_key)


def write_gateway_mail_notifier_record(
    sqlite_path: Path,
    *,
    scope_key: str,
    enabled: bool | object = _UNSET,
    interval_seconds: int | None | object = _UNSET,
    mode: GatewayMailNotifierMode | object = _UNSET,
    appendix_text: str | object = _UNSET,
    context_error_policy: GatewayMailNotifierContextErrorPolicy | object = _UNSET,
    pre_notification_context_action: (
        GatewayMailNotifierPreNotificationContextAction | object
    ) = _UNSET,
    last_poll_at_utc: str | None | object = _UNSET,
    last_notification_at_utc: str | None | object = _UNSET,
    last_notified_digest: str | None | object = _UNSET,
    compacted_eligible_message_refs: Sequence[str] | object = _UNSET,
    last_error: str | None | object = _UNSET,
    notify_block_render: NotifyBlockRender | object = _UNSET,
    notify_block_auth_mode: NotifyBlockAuthMode | object = _UNSET,
    notify_block_auth_verifier: NotifyBlockAuthVerifier | object = _UNSET,
    notify_block_shared_tokens: Sequence[str] | object = _UNSET,
    notify_block_per_message_chars: int | object = _UNSET,
    notify_block_total_chars: int | object = _UNSET,
) -> GatewayMailNotifierRecord:
    """Persist selected notifier fields and return the resulting durable record."""

    with sqlite3.connect(sqlite_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        record = _read_gateway_mail_notifier_record(connection, scope_key=scope_key)
        updated = GatewayMailNotifierRecord(
            scope_key=scope_key,
            enabled=record.enabled if enabled is _UNSET else bool(enabled),
            interval_seconds=(
                record.interval_seconds
                if interval_seconds is _UNSET
                else cast(int | None, interval_seconds)
            ),
            mode=record.mode if mode is _UNSET else cast(GatewayMailNotifierMode, mode),
            appendix_text=(
                record.appendix_text if appendix_text is _UNSET else cast(str, appendix_text)
            ),
            context_error_policy=(
                record.context_error_policy
                if context_error_policy is _UNSET
                else cast(GatewayMailNotifierContextErrorPolicy, context_error_policy)
            ),
            pre_notification_context_action=(
                record.pre_notification_context_action
                if pre_notification_context_action is _UNSET
                else cast(
                    GatewayMailNotifierPreNotificationContextAction,
                    pre_notification_context_action,
                )
            ),
            last_poll_at_utc=(
                record.last_poll_at_utc
                if last_poll_at_utc is _UNSET
                else cast(str | None, last_poll_at_utc)
            ),
            last_notification_at_utc=(
                record.last_notification_at_utc
                if last_notification_at_utc is _UNSET
                else cast(str | None, last_notification_at_utc)
            ),
            last_notified_digest=(
                record.last_notified_digest
                if last_notified_digest is _UNSET
                else cast(str | None, last_notified_digest)
            ),
            compacted_eligible_message_refs=(
                record.compacted_eligible_message_refs
                if compacted_eligible_message_refs is _UNSET
                else _normalize_gateway_mail_notifier_compacted_message_refs(
                    cast(Sequence[str], compacted_eligible_message_refs)
                )
            ),
            last_error=record.last_error if last_error is _UNSET else cast(str | None, last_error),
            notify_block_render=(
                record.notify_block_render
                if notify_block_render is _UNSET
                else cast(NotifyBlockRender, notify_block_render)
            ),
            notify_block_auth_mode=(
                record.notify_block_auth_mode
                if notify_block_auth_mode is _UNSET
                else cast(NotifyBlockAuthMode, notify_block_auth_mode)
            ),
            notify_block_auth_verifier=(
                record.notify_block_auth_verifier
                if notify_block_auth_verifier is _UNSET
                else cast(NotifyBlockAuthVerifier, notify_block_auth_verifier)
            ),
            notify_block_shared_tokens=(
                record.notify_block_shared_tokens
                if notify_block_shared_tokens is _UNSET
                else tuple(cast(Sequence[str], notify_block_shared_tokens))
            ),
            notify_block_per_message_chars=(
                record.notify_block_per_message_chars
                if notify_block_per_message_chars is _UNSET
                else int(cast(int, notify_block_per_message_chars))
            ),
            notify_block_total_chars=(
                record.notify_block_total_chars
                if notify_block_total_chars is _UNSET
                else int(cast(int, notify_block_total_chars))
            ),
        )
        _write_gateway_mail_notifier_record(connection, updated, scope_key=scope_key)
        connection.commit()
        return updated


def build_gateway_mail_notifier_status(
    *,
    record: GatewayMailNotifierRecord,
    supported: bool,
    support_error: str | None,
) -> GatewayMailNotifierStatusV1:
    """Build the structured HTTP status payload for the gateway notifier."""

    return GatewayMailNotifierStatusV1(
        enabled=record.enabled,
        interval_seconds=record.interval_seconds,
        mode=record.mode,
        appendix_text=record.appendix_text,
        context_error_policy=record.context_error_policy,
        pre_notification_context_action=record.pre_notification_context_action,
        notify_block_render=record.notify_block_render,
        notify_block_auth_mode=record.notify_block_auth_mode,
        notify_block_auth_verifier=record.notify_block_auth_verifier,
        notify_block_shared_tokens=list(record.notify_block_shared_tokens),
        notify_block_per_message_chars=record.notify_block_per_message_chars,
        notify_block_total_chars=record.notify_block_total_chars,
        supported=supported,
        support_error=support_error,
        last_poll_at_utc=record.last_poll_at_utc,
        last_notification_at_utc=record.last_notification_at_utc,
        last_error=record.last_error,
    )


def append_gateway_notifier_audit_record(
    sqlite_path: Path,
    *,
    scope_key: str,
    poll_time_utc: str,
    unread_count: int | None,
    unread_digest: str | None,
    unread_summary: Sequence[GatewayNotifierAuditUnreadMessage],
    request_admission: GatewayAdmissionState | None,
    active_execution: GatewayExecutionState | None,
    queue_depth: int | None,
    outcome: GatewayNotifierAuditOutcome,
    enqueued_request_id: str | None = None,
    detail: str | None = None,
    context_error_policy: GatewayMailNotifierContextErrorPolicy = (
        DEFAULT_GATEWAY_MAIL_NOTIFIER_CONTEXT_ERROR_POLICY
    ),
    pre_notification_context_action: GatewayMailNotifierPreNotificationContextAction = (
        DEFAULT_GATEWAY_MAIL_NOTIFIER_PRE_NOTIFICATION_CONTEXT_ACTION
    ),
    context_action_outcome: str | None = None,
    degraded_tool_name: str | None = None,
    degraded_error_type: str | None = None,
    rendered_block_entries: Sequence[GatewayNotifierAuditRenderedBlockEntry] = (),
) -> GatewayNotifierAuditRecord:
    """Append one notifier audit row and return the persisted record."""

    rendered_entries_tuple = tuple(rendered_block_entries)
    with sqlite3.connect(sqlite_path) as connection:
        _ensure_queue_schema(connection)
        connection.execute(
            """
            INSERT INTO gateway_notifier_audit (
                poll_time_utc,
                unread_count,
                unread_digest,
                unread_summary_json,
                request_admission,
                active_execution,
                queue_depth,
                outcome,
                enqueued_request_id,
                detail,
                context_error_policy,
                pre_notification_context_action,
                context_action_outcome,
                degraded_tool_name,
                degraded_error_type,
                rendered_block_entries_json,
                scope_key
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                poll_time_utc,
                unread_count,
                unread_digest,
                _serialize_gateway_notifier_unread_summary(unread_summary),
                request_admission,
                active_execution,
                queue_depth,
                outcome,
                enqueued_request_id,
                detail,
                context_error_policy,
                pre_notification_context_action,
                context_action_outcome,
                degraded_tool_name,
                degraded_error_type,
                _serialize_gateway_notifier_rendered_block_entries(rendered_entries_tuple),
                scope_key,
            ),
        )
        row = connection.execute("SELECT last_insert_rowid()").fetchone()
        connection.commit()
    if row is None:
        raise SessionManifestError(
            "Gateway notifier audit insert did not return a persistent audit row id."
        )
    return GatewayNotifierAuditRecord(
        audit_id=int(row[0]),
        scope_key=scope_key,
        poll_time_utc=poll_time_utc,
        unread_count=unread_count,
        unread_digest=unread_digest,
        unread_summary=tuple(unread_summary),
        request_admission=request_admission,
        active_execution=active_execution,
        queue_depth=queue_depth,
        outcome=outcome,
        enqueued_request_id=enqueued_request_id,
        detail=detail,
        context_error_policy=context_error_policy,
        pre_notification_context_action=pre_notification_context_action,
        context_action_outcome=context_action_outcome,
        degraded_tool_name=degraded_tool_name,
        degraded_error_type=degraded_error_type,
        rendered_block_entries=rendered_entries_tuple,
    )


def _serialize_gateway_notifier_rendered_block_entries(
    entries: Sequence[GatewayNotifierAuditRenderedBlockEntry],
) -> str:
    """Serialize per-rendered notify-block audit entries to JSON for storage."""

    return json.dumps(
        [
            {
                "message_ref": entry.message_ref,
                "rendered": entry.rendered,
                "auth_scheme": entry.auth_scheme,
                "auth_outcome": entry.auth_outcome,
                "auth_detail": entry.auth_detail,
                "block_chars": entry.block_chars,
                "block_truncated": entry.block_truncated,
            }
            for entry in entries
        ]
    )


def read_gateway_notifier_audit_records(
    sqlite_path: Path,
    *,
    limit: int | None = None,
) -> list[GatewayNotifierAuditRecord]:
    """Load notifier audit history in chronological order."""

    if limit is not None and limit <= 0:
        raise ValueError("limit must be positive when provided")
    if not sqlite_path.is_file():
        return []

    query = """
        SELECT
            audit_id,
            poll_time_utc,
            unread_count,
            unread_digest,
            unread_summary_json,
            request_admission,
            active_execution,
            queue_depth,
            outcome,
            enqueued_request_id,
            detail,
            context_error_policy,
            pre_notification_context_action,
            context_action_outcome,
            degraded_tool_name,
            degraded_error_type,
            rendered_block_entries_json,
            scope_key
        FROM gateway_notifier_audit
        ORDER BY audit_id DESC
    """
    parameters: tuple[int, ...] | tuple[()] = ()
    if limit is not None:
        query += " LIMIT ?"
        parameters = (limit,)

    with sqlite3.connect(sqlite_path) as connection:
        _ensure_queue_schema(connection)
        rows = connection.execute(query, parameters).fetchall()

    rows.reverse()
    return [_row_to_gateway_notifier_audit_record(row) for row in rows]


def build_offline_gateway_status(
    *,
    attach_contract: GatewayAttachContractV1,
    managed_agent_instance_epoch: int,
    desired_config: GatewayDesiredConfigV1 | None = None,
) -> GatewayStatusV1:
    """Build the offline or not-attached status snapshot for a gateway-capable session."""

    paths = require_gateway_paths_for_attach_contract(attach_contract)
    return GatewayStatusV1(
        attach_identity=attach_contract.attach_identity,
        backend=attach_contract.backend,
        tmux_session_name=attach_contract.tmux_session_name,
        gateway_health="not_attached",
        managed_agent_connectivity="unavailable",
        managed_agent_recovery="idle",
        request_admission="blocked_unavailable",
        terminal_surface_eligibility="unknown",
        native_surface=attach_contract.native_surface,
        native_surface_kind="web" if attach_contract.backend in MANAGED_WEB_BACKENDS else None,
        native_surface_eligibility="unknown",
        active_execution="idle",
        execution_mode=(
            desired_config.desired_execution_mode
            if desired_config is not None
            else default_gateway_execution_mode_for_backend(attach_contract.backend)
        ),
        queue_depth=queue_depth_from_sqlite(paths.queue_path),
        managed_agent_instance_epoch=managed_agent_instance_epoch,
    )


def _gateway_manifest_backend_metadata(
    *,
    attach_contract: GatewayAttachContractV1,
    authority: ManifestSessionAuthority,
) -> (
    GatewayAttachBackendMetadataHeadlessV1
    | GatewayAttachBackendMetadataCaoV1
    | GatewayAttachBackendMetadataHoumaoServerV1
    | GatewayAttachBackendMetadataWebV1
    | GatewayAttachBackendMetadataServiceV1
):
    """Rebuild outward-facing backend metadata from manifest authority when possible."""

    if attach_contract.backend in MANAGED_WEB_BACKENDS:
        return cast(GatewayAttachBackendMetadataWebV1, attach_contract.backend_metadata)
    if attach_contract.backend in MANAGED_SERVICE_BACKENDS:
        return cast(GatewayAttachBackendMetadataServiceV1, attach_contract.backend_metadata)
    if attach_contract.backend == "cao_rest":
        return GatewayAttachBackendMetadataCaoV1(
            api_base_url=_require_gateway_manifest_value(
                authority.attach.api_base_url,
                field_name="api_base_url",
            ),
            terminal_id=_require_gateway_manifest_value(
                authority.control.terminal_id,
                field_name="terminal_id",
            ),
            profile_name=_require_gateway_manifest_value(
                authority.control.profile_name,
                field_name="profile_name",
            ),
            profile_path=_require_gateway_manifest_value(
                authority.control.profile_path,
                field_name="profile_path",
            ),
            parsing_mode=cast(
                CaoParsingMode,
                _require_gateway_manifest_value(
                    authority.control.parsing_mode,
                    field_name="parsing_mode",
                ),
            ),
            tmux_window_name=authority.control.tmux_window_name,
        )
    if attach_contract.backend == "houmao_server_rest":
        return GatewayAttachBackendMetadataHoumaoServerV1(
            api_base_url=_require_gateway_manifest_value(
                authority.attach.api_base_url,
                field_name="api_base_url",
            ),
            session_name=_require_gateway_manifest_value(
                authority.attach.managed_agent_ref,
                field_name="managed_agent_ref",
            ),
            terminal_id=_require_gateway_manifest_value(
                authority.control.terminal_id,
                field_name="terminal_id",
            ),
            parsing_mode=cast(
                CaoParsingMode,
                _require_gateway_manifest_value(
                    authority.control.parsing_mode,
                    field_name="parsing_mode",
                ),
            ),
            tmux_window_name=authority.control.tmux_window_name,
        )
    return cast(
        GatewayAttachBackendMetadataHeadlessV1,
        attach_contract.backend_metadata,
    )


def _require_gateway_manifest_value(value: str | None, *, field_name: str) -> str:
    """Require one non-empty manifest-derived publication value."""

    if value is None or not value.strip():
        raise SessionManifestError(
            f"Manifest-backed gateway publication is missing `{field_name}`."
        )
    return value


def build_live_gateway_bindings(
    *,
    host: GatewayHost,
    port: int,
    state_path: Path,
) -> GatewayLiveBindings:
    """Build a live-binding dataclass for tmux env publication."""

    return GatewayLiveBindings(
        host=host,
        port=port,
        state_path=state_path.resolve(),
        protocol_version=GATEWAY_PROTOCOL_VERSION,
    )


def queue_depth_from_sqlite(sqlite_path: Path) -> int:
    """Return the number of queued or active requests in durable storage."""

    if not sqlite_path.is_file():
        return 0
    with sqlite3.connect(sqlite_path) as connection:
        row = connection.execute(
            """
            SELECT COUNT(*)
            FROM gateway_requests
            WHERE state IN ('accepted', 'running')
            """
        ).fetchone()
    if row is None:
        return 0
    return int(row[0])


def append_gateway_event(paths: GatewayPaths, payload: GatewayJsonObject) -> None:
    """Append one JSONL gateway event."""

    paths.events_path.parent.mkdir(parents=True, exist_ok=True)
    with paths.events_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, sort_keys=True) + "\n")


def gateway_health_response() -> GatewayHealthResponseV1:
    """Return the static gateway health payload."""

    return GatewayHealthResponseV1()


def generate_gateway_request_id() -> str:
    """Return a stable durable request identifier."""

    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%SZ")
    return f"gwreq-{timestamp}-{uuid.uuid4().hex[:8]}"


def now_utc_iso() -> str:
    """Return the current UTC timestamp formatted for persisted artifacts."""

    return datetime.now(UTC).isoformat(timespec="seconds")


def read_pid_file(path: Path) -> int | None:
    """Read a pidfile if present and valid."""

    try:
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    if not text:
        return None
    try:
        value = int(text)
    except ValueError:
        return None
    return value if value > 0 else None


def is_pid_running(pid: int) -> bool:
    """Return whether a process id currently exists."""

    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def require_gateway_paths_for_attach_contract(contract: GatewayAttachContractV1) -> GatewayPaths:
    """Resolve gateway paths from a runtime-owned attach contract."""

    if contract.manifest_path is None:
        raise SessionManifestError(
            "Gateway attach contract is missing runtime-owned `manifest_path`."
        )
    paths = gateway_paths_from_manifest_path(Path(contract.manifest_path))
    if paths is None:
        raise SessionManifestError(
            "Gateway attach contract points to a manifest that does not use the "
            "runtime-owned session-root layout."
        )
    return paths


def _status_to_seed(
    *,
    paths: GatewayPaths,
    attach_contract: GatewayAttachContractV1,
) -> GatewayStatusV1 | None:
    """Return an offline status snapshot when gateway state should be seeded or refreshed."""

    desired_config = (
        load_gateway_desired_config(paths.desired_config_path)
        if paths.desired_config_path.is_file()
        else None
    )
    if not paths.state_path.is_file():
        return build_offline_gateway_status(
            attach_contract=attach_contract,
            managed_agent_instance_epoch=0,
            desired_config=desired_config,
        )

    try:
        existing_status = load_gateway_status(paths.state_path)
    except SessionManifestError:
        return build_offline_gateway_status(
            attach_contract=attach_contract,
            managed_agent_instance_epoch=0,
            desired_config=desired_config,
        )

    live_pid = read_pid_file(paths.pid_path)
    if live_pid is not None and is_pid_running(live_pid):
        return None
    if existing_status.gateway_health == "not_attached":
        return None
    return build_offline_gateway_status(
        attach_contract=attach_contract,
        managed_agent_instance_epoch=existing_status.managed_agent_instance_epoch,
        desired_config=desired_config,
    )


def _ensure_queue_database(sqlite_path: Path) -> None:
    """Create the durable gateway queue schema when missing."""

    sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(sqlite_path) as connection:
        _ensure_queue_schema(connection)
        connection.commit()


def _ensure_queue_schema(connection: sqlite3.Connection) -> None:
    """Create or validate the durable gateway queue schema."""

    if _has_gateway_queue_tables(connection):
        _migrate_gateway_queue_schema(connection)
        _validate_current_gateway_queue_schema(connection)
    else:
        connection.executescript(_gateway_queue_schema_sql())
        _validate_current_gateway_queue_schema(connection)


def _migrate_gateway_queue_schema(connection: sqlite3.Connection) -> None:
    """Apply additive gateway queue schema migrations for notifier-owned tables."""

    notifier_columns = _sqlite_table_columns(connection, "gateway_mail_notifier")
    if notifier_columns and "scope_key" not in notifier_columns:
        raise ValueError(
            "Unsupported unscoped notifier state; back up and rebootstrap this gateway queue"
        )
    if notifier_columns:
        _add_column_if_missing(
            connection,
            table_name="gateway_mail_notifier",
            present_columns=notifier_columns,
            column_name="mode",
            definition="mode TEXT NOT NULL DEFAULT 'any_inbox'",
        )
        _add_column_if_missing(
            connection,
            table_name="gateway_mail_notifier",
            present_columns=notifier_columns,
            column_name="appendix_text",
            definition="appendix_text TEXT NOT NULL DEFAULT ''",
        )
        _add_column_if_missing(
            connection,
            table_name="gateway_mail_notifier",
            present_columns=notifier_columns,
            column_name="context_error_policy",
            definition="context_error_policy TEXT NOT NULL DEFAULT 'continue_current'",
        )
        _add_column_if_missing(
            connection,
            table_name="gateway_mail_notifier",
            present_columns=notifier_columns,
            column_name="pre_notification_context_action",
            definition="pre_notification_context_action TEXT NOT NULL DEFAULT 'none'",
        )
        _add_column_if_missing(
            connection,
            table_name="gateway_mail_notifier",
            present_columns=notifier_columns,
            column_name="compacted_eligible_message_refs_json",
            definition="compacted_eligible_message_refs_json TEXT NOT NULL DEFAULT '[]'",
        )
        _add_column_if_missing(
            connection,
            table_name="gateway_mail_notifier",
            present_columns=notifier_columns,
            column_name="notify_block_render",
            definition="notify_block_render TEXT NOT NULL DEFAULT 'enabled'",
        )
        _add_column_if_missing(
            connection,
            table_name="gateway_mail_notifier",
            present_columns=notifier_columns,
            column_name="notify_block_auth_mode",
            definition="notify_block_auth_mode TEXT NOT NULL DEFAULT 'permissive-log'",
        )
        _add_column_if_missing(
            connection,
            table_name="gateway_mail_notifier",
            present_columns=notifier_columns,
            column_name="notify_block_auth_verifier",
            definition="notify_block_auth_verifier TEXT NOT NULL DEFAULT 'none'",
        )
        _add_column_if_missing(
            connection,
            table_name="gateway_mail_notifier",
            present_columns=notifier_columns,
            column_name="notify_block_shared_tokens_json",
            definition="notify_block_shared_tokens_json TEXT NOT NULL DEFAULT '[]'",
        )
        _add_column_if_missing(
            connection,
            table_name="gateway_mail_notifier",
            present_columns=notifier_columns,
            column_name="notify_block_per_message_chars",
            definition="notify_block_per_message_chars INTEGER NOT NULL DEFAULT 512",
        )
        _add_column_if_missing(
            connection,
            table_name="gateway_mail_notifier",
            present_columns=notifier_columns,
            column_name="notify_block_total_chars",
            definition="notify_block_total_chars INTEGER NOT NULL DEFAULT 2048",
        )

    audit_columns = _sqlite_table_columns(connection, "gateway_notifier_audit")
    if audit_columns:
        audit_sql_row = connection.execute(
            """
            SELECT sql
            FROM sqlite_master
            WHERE type = 'table' AND name = 'gateway_notifier_audit'
            """
        ).fetchone()
        audit_sql = (
            "" if audit_sql_row is None or audit_sql_row[0] is None else str(audit_sql_row[0])
        )
        if (
            "context_error_policy" not in audit_columns
            or "pre_notification_context_action" not in audit_columns
            or "degraded_tool_name" not in audit_columns
            or "pre_notification_context_error" not in audit_sql
        ):
            _rebuild_gateway_notifier_audit_table(connection, present_columns=audit_columns)
        # Refresh after potential rebuild and add the rendered-block-entries column.
        audit_columns = _sqlite_table_columns(connection, "gateway_notifier_audit")
        if audit_columns:
            _add_column_if_missing(
                connection,
                table_name="gateway_notifier_audit",
                present_columns=audit_columns,
                column_name="rendered_block_entries_json",
                definition="rendered_block_entries_json TEXT NOT NULL DEFAULT '[]'",
            )


def _add_column_if_missing(
    connection: sqlite3.Connection,
    *,
    table_name: str,
    present_columns: set[str],
    column_name: str,
    definition: str,
) -> None:
    """Add one SQLite column when it is absent."""

    if column_name in present_columns:
        return
    connection.execute(f"ALTER TABLE {table_name} ADD COLUMN {definition}")
    present_columns.add(column_name)


def _rebuild_gateway_notifier_audit_table(
    connection: sqlite3.Connection,
    *,
    present_columns: set[str],
) -> None:
    """Rebuild notifier audit storage when CHECK constraints need widening."""

    old_table = "gateway_notifier_audit_old"
    connection.execute(f"DROP TABLE IF EXISTS {old_table}")
    connection.execute(f"ALTER TABLE gateway_notifier_audit RENAME TO {old_table}")
    connection.executescript(_gateway_notifier_audit_schema_sql())
    common_columns = [
        column_name
        for column_name in (
            "audit_id",
            "poll_time_utc",
            "unread_count",
            "unread_digest",
            "unread_summary_json",
            "request_admission",
            "active_execution",
            "queue_depth",
            "outcome",
            "enqueued_request_id",
            "detail",
            "context_error_policy",
            "pre_notification_context_action",
            "context_action_outcome",
            "degraded_tool_name",
            "degraded_error_type",
        )
        if column_name in present_columns
    ]
    if common_columns:
        joined = ", ".join(common_columns)
        connection.execute(
            f"""
            INSERT INTO gateway_notifier_audit ({joined})
            SELECT {joined}
            FROM {old_table}
            """
        )
    connection.execute(f"DROP TABLE {old_table}")


def _gateway_queue_schema_sql() -> str:
    """Return the current gateway durable queue SQLite schema."""

    return (
        """
    CREATE TABLE gateway_requests (
        request_id TEXT PRIMARY KEY,
        request_kind TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        state TEXT NOT NULL,
        accepted_at_utc TEXT NOT NULL,
        started_at_utc TEXT,
        finished_at_utc TEXT,
        managed_agent_instance_epoch INTEGER NOT NULL,
        error_detail TEXT,
        result_json TEXT
    );

    CREATE TABLE gateway_mail_notifier (
        scope_key TEXT PRIMARY KEY,
        enabled INTEGER NOT NULL DEFAULT 0,
        interval_seconds INTEGER,
        mode TEXT NOT NULL DEFAULT 'any_inbox' CHECK (mode IN ('any_inbox', 'unread_only')),
        appendix_text TEXT NOT NULL DEFAULT '',
        context_error_policy TEXT NOT NULL DEFAULT 'continue_current'
            CHECK (context_error_policy IN ('continue_current', 'clear_context')),
        pre_notification_context_action TEXT NOT NULL DEFAULT 'none'
            CHECK (pre_notification_context_action IN ('none', 'compact')),
        last_poll_at_utc TEXT,
        last_notification_at_utc TEXT,
        last_notified_digest TEXT,
        compacted_eligible_message_refs_json TEXT NOT NULL DEFAULT '[]',
        last_error TEXT,
        notify_block_render TEXT NOT NULL DEFAULT 'enabled'
            CHECK (notify_block_render IN ('enabled', 'disabled')),
        notify_block_auth_mode TEXT NOT NULL DEFAULT 'permissive-log'
            CHECK (notify_block_auth_mode IN ('permissive-log', 'required')),
        notify_block_auth_verifier TEXT NOT NULL DEFAULT 'none'
            CHECK (notify_block_auth_verifier IN ('none', 'shared-token')),
        notify_block_shared_tokens_json TEXT NOT NULL DEFAULT '[]',
        notify_block_per_message_chars INTEGER NOT NULL DEFAULT 512,
        notify_block_total_chars INTEGER NOT NULL DEFAULT 2048,
        updated_at_utc TEXT NOT NULL
    );

    """
        + _gateway_notifier_audit_schema_sql()
        + """
    """
    )


def _gateway_notifier_audit_schema_sql() -> str:
    """Return the current notifier audit table SQLite schema."""

    return """
    CREATE TABLE gateway_notifier_audit (
        audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
        poll_time_utc TEXT NOT NULL,
        unread_count INTEGER,
        unread_digest TEXT,
        unread_summary_json TEXT NOT NULL DEFAULT '[]',
        request_admission TEXT,
        active_execution TEXT,
        queue_depth INTEGER,
        outcome TEXT NOT NULL CHECK (
            outcome IN (
                'empty',
                'dedup_skip',
                'busy_skip',
                'enqueued',
                'pre_notification_context_error',
                'context_recovery_error',
                'poll_error'
            )
        ),
        enqueued_request_id TEXT,
        detail TEXT,
        context_error_policy TEXT NOT NULL DEFAULT 'continue_current',
        pre_notification_context_action TEXT NOT NULL DEFAULT 'none',
        context_action_outcome TEXT,
        degraded_tool_name TEXT,
        degraded_error_type TEXT,
        rendered_block_entries_json TEXT NOT NULL DEFAULT '[]',
        scope_key TEXT NOT NULL
    );
    """


def _has_gateway_queue_tables(connection: sqlite3.Connection) -> bool:
    """Return whether this database already contains gateway queue tables."""

    rows = connection.execute(
        """
        SELECT name
        FROM sqlite_master
        WHERE type = 'table'
          AND name IN ('gateway_requests', 'gateway_mail_notifier', 'gateway_notifier_audit')
        """
    ).fetchall()
    return bool(rows)


def _validate_current_gateway_queue_schema(connection: sqlite3.Connection) -> None:
    """Reject durable gateway storage that is not on the current schema."""

    required_columns = {
        "gateway_requests": (
            "request_id",
            "request_kind",
            "payload_json",
            "state",
            "accepted_at_utc",
            "started_at_utc",
            "finished_at_utc",
            "managed_agent_instance_epoch",
            "error_detail",
            "result_json",
        ),
        "gateway_mail_notifier": (
            "scope_key",
            "enabled",
            "interval_seconds",
            "mode",
            "appendix_text",
            "context_error_policy",
            "pre_notification_context_action",
            "last_poll_at_utc",
            "last_notification_at_utc",
            "last_notified_digest",
            "compacted_eligible_message_refs_json",
            "last_error",
            "updated_at_utc",
        ),
        "gateway_notifier_audit": (
            "audit_id",
            "poll_time_utc",
            "unread_count",
            "unread_digest",
            "unread_summary_json",
            "request_admission",
            "active_execution",
            "queue_depth",
            "outcome",
            "enqueued_request_id",
            "detail",
            "context_error_policy",
            "pre_notification_context_action",
            "context_action_outcome",
            "degraded_tool_name",
            "degraded_error_type",
            "rendered_block_entries_json",
        ),
    }
    for table_name, column_names in required_columns.items():
        present_columns = _sqlite_table_columns(connection, table_name)
        if not present_columns:
            raise SessionManifestError(_gateway_queue_incompatibility_error(table_name, "missing"))
        missing_columns = tuple(
            column_name for column_name in column_names if column_name not in present_columns
        )
        if missing_columns:
            joined = ", ".join(missing_columns)
            raise SessionManifestError(
                _gateway_queue_incompatibility_error(
                    table_name,
                    f"missing current column(s): {joined}",
                )
            )


def _sqlite_table_columns(connection: sqlite3.Connection, table_name: str) -> set[str]:
    """Return the column names present on one SQLite table."""

    return {
        str(row[1]) for row in connection.execute(f"PRAGMA table_info({table_name})").fetchall()
    }


def _gateway_queue_incompatibility_error(table_name: str, detail: str) -> str:
    """Return operator guidance for incompatible gateway queue storage."""

    return (
        f"Incompatible gateway durable storage schema for `{table_name}`: {detail}. "
        "Start with a fresh runtime session or recreate the gateway root; in-place gateway "
        "storage migrations are not supported before 1.0."
    )


def _serialize_gateway_notifier_unread_summary(
    unread_summary: Sequence[GatewayNotifierAuditUnreadMessage],
) -> str:
    """Serialize unread-summary rows for SQLite persistence."""

    payload = [
        {
            "message_ref": item.message_ref,
            "thread_ref": item.thread_ref,
            "created_at_utc": item.created_at_utc,
            "subject": item.subject,
        }
        for item in unread_summary
    ]
    return json.dumps(payload, sort_keys=True)


def _row_to_gateway_notifier_audit_record(
    row: sqlite3.Row | tuple[object, ...],
) -> GatewayNotifierAuditRecord:
    """Convert one SQLite row into a notifier audit record."""

    payload = json.loads(str(row[4]))
    if not isinstance(payload, list):
        raise SessionManifestError(
            "Gateway notifier audit unread_summary_json must decode to a list."
        )
    unread_summary = tuple(
        GatewayNotifierAuditUnreadMessage(
            message_ref=_require_json_string(item, key="message_ref"),
            thread_ref=_optional_json_string(item, key="thread_ref"),
            created_at_utc=_require_json_string(item, key="created_at_utc"),
            subject=_require_json_string(item, key="subject"),
        )
        for item in payload
    )
    audit_id = _require_sqlite_int(row[0], field_name="audit_id")
    unread_count = (
        None if row[2] is None else _require_sqlite_int(row[2], field_name="unread_count")
    )
    queue_depth = None if row[7] is None else _require_sqlite_int(row[7], field_name="queue_depth")
    return GatewayNotifierAuditRecord(
        audit_id=audit_id,
        poll_time_utc=str(row[1]),
        unread_count=unread_count,
        unread_digest=None if row[3] is None else str(row[3]),
        unread_summary=unread_summary,
        request_admission=None if row[5] is None else cast(GatewayAdmissionState, str(row[5])),
        active_execution=None if row[6] is None else cast(GatewayExecutionState, str(row[6])),
        queue_depth=queue_depth,
        outcome=cast(GatewayNotifierAuditOutcome, str(row[8])),
        enqueued_request_id=None if row[9] is None else str(row[9]),
        detail=None if row[10] is None else str(row[10]),
        context_error_policy=_require_gateway_mail_notifier_context_error_policy(row[11]),
        pre_notification_context_action=_require_gateway_mail_notifier_pre_notification_action(
            row[12]
        ),
        context_action_outcome=None if row[13] is None else str(row[13]),
        degraded_tool_name=None if row[14] is None else str(row[14]),
        degraded_error_type=None if row[15] is None else str(row[15]),
        rendered_block_entries=_parse_gateway_notifier_rendered_block_entries(row[16]),
        scope_key=str(row[17]),
    )


def _parse_gateway_notifier_rendered_block_entries(
    value: object,
) -> tuple[GatewayNotifierAuditRenderedBlockEntry, ...]:
    """Decode the per-rendered-block JSON column into typed entries."""

    if value is None:
        return ()
    raw = json.loads(str(value))
    if not isinstance(raw, list):
        return ()
    entries: list[GatewayNotifierAuditRenderedBlockEntry] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        entries.append(
            GatewayNotifierAuditRenderedBlockEntry(
                message_ref=str(item.get("message_ref", "")),
                rendered=bool(item.get("rendered", False)),
                auth_scheme=str(item.get("auth_scheme", "")),
                auth_outcome=str(item.get("auth_outcome", "")),
                auth_detail=(
                    None if item.get("auth_detail") is None else str(item.get("auth_detail"))
                ),
                block_chars=int(item.get("block_chars", 0)),
                block_truncated=bool(item.get("block_truncated", False)),
            )
        )
    return tuple(entries)


def _read_gateway_mail_notifier_record(
    connection: sqlite3.Connection, *, scope_key: str
) -> GatewayMailNotifierRecord:
    """Load the selected owner/channel/binding notifier row."""

    _ensure_queue_schema(connection)
    row = connection.execute(
        """
        SELECT
            enabled,
            interval_seconds,
            mode,
            appendix_text,
            context_error_policy,
            pre_notification_context_action,
            last_poll_at_utc,
            last_notification_at_utc,
            last_notified_digest,
            compacted_eligible_message_refs_json,
            last_error,
            notify_block_render,
            notify_block_auth_mode,
            notify_block_auth_verifier,
            notify_block_shared_tokens_json,
            notify_block_per_message_chars,
            notify_block_total_chars
        FROM gateway_mail_notifier
        WHERE scope_key = ?
        """,
        (scope_key,),
    ).fetchone()
    if row is None:
        record = GatewayMailNotifierRecord(
            scope_key=scope_key,
            enabled=False,
            interval_seconds=None,
            mode=DEFAULT_GATEWAY_MAIL_NOTIFIER_MODE,
            appendix_text="",
            context_error_policy=DEFAULT_GATEWAY_MAIL_NOTIFIER_CONTEXT_ERROR_POLICY,
            pre_notification_context_action=(
                DEFAULT_GATEWAY_MAIL_NOTIFIER_PRE_NOTIFICATION_CONTEXT_ACTION
            ),
            last_poll_at_utc=None,
            last_notification_at_utc=None,
            last_notified_digest=None,
            compacted_eligible_message_refs=(),
            last_error=None,
        )
        return record
    shared_tokens_value = row[14]
    shared_tokens: tuple[str, ...] = ()
    if shared_tokens_value:
        loaded = json.loads(str(shared_tokens_value))
        if isinstance(loaded, list):
            shared_tokens = tuple(str(item) for item in loaded if isinstance(item, str))
    return GatewayMailNotifierRecord(
        scope_key=scope_key,
        enabled=bool(int(row[0])),
        interval_seconds=None if row[1] is None else int(row[1]),
        mode=_require_gateway_mail_notifier_mode(row[2]),
        appendix_text=str(row[3]),
        context_error_policy=_require_gateway_mail_notifier_context_error_policy(row[4]),
        pre_notification_context_action=_require_gateway_mail_notifier_pre_notification_action(
            row[5]
        ),
        last_poll_at_utc=None if row[6] is None else str(row[6]),
        last_notification_at_utc=None if row[7] is None else str(row[7]),
        last_notified_digest=None if row[8] is None else str(row[8]),
        compacted_eligible_message_refs=_deserialize_gateway_mail_notifier_compacted_message_refs(
            row[9]
        ),
        last_error=None if row[10] is None else str(row[10]),
        notify_block_render=cast(NotifyBlockRender, str(row[11])),
        notify_block_auth_mode=cast(NotifyBlockAuthMode, str(row[12])),
        notify_block_auth_verifier=cast(NotifyBlockAuthVerifier, str(row[13])),
        notify_block_shared_tokens=shared_tokens,
        notify_block_per_message_chars=int(row[15]),
        notify_block_total_chars=int(row[16]),
    )


def _require_gateway_mail_notifier_mode(value: object) -> GatewayMailNotifierMode:
    """Return a validated gateway notifier mode from storage."""

    if value in {"any_inbox", "unread_only"}:
        return cast(GatewayMailNotifierMode, value)
    raise SessionManifestError(
        "Gateway mail notifier mode must be one of 'any_inbox' or 'unread_only'."
    )


def _require_gateway_mail_notifier_context_error_policy(
    value: object,
) -> GatewayMailNotifierContextErrorPolicy:
    """Return a validated notifier degraded-context policy from storage."""

    if value in {"continue_current", "clear_context"}:
        return cast(GatewayMailNotifierContextErrorPolicy, value)
    raise SessionManifestError(
        "Gateway mail notifier context_error_policy must be one of "
        "'continue_current' or 'clear_context'."
    )


def _require_gateway_mail_notifier_pre_notification_action(
    value: object,
) -> GatewayMailNotifierPreNotificationContextAction:
    """Return a validated notifier pre-notification context action from storage."""

    if value in {"none", "compact"}:
        return cast(GatewayMailNotifierPreNotificationContextAction, value)
    raise SessionManifestError(
        "Gateway mail notifier pre_notification_context_action must be one of 'none' or 'compact'."
    )


def _write_gateway_mail_notifier_record(
    connection: sqlite3.Connection,
    record: GatewayMailNotifierRecord,
    *,
    scope_key: str,
) -> None:
    """Persist the selected owner/channel/binding notifier row."""

    _ensure_queue_schema(connection)
    connection.execute(
        """
        INSERT INTO gateway_mail_notifier (
            scope_key,
            enabled,
            interval_seconds,
            mode,
            appendix_text,
            context_error_policy,
            pre_notification_context_action,
            last_poll_at_utc,
            last_notification_at_utc,
            last_notified_digest,
            compacted_eligible_message_refs_json,
            last_error,
            notify_block_render,
            notify_block_auth_mode,
            notify_block_auth_verifier,
            notify_block_shared_tokens_json,
            notify_block_per_message_chars,
            notify_block_total_chars,
            updated_at_utc
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(scope_key) DO UPDATE SET
            enabled = excluded.enabled,
            interval_seconds = excluded.interval_seconds,
            mode = excluded.mode,
            appendix_text = excluded.appendix_text,
            context_error_policy = excluded.context_error_policy,
            pre_notification_context_action = excluded.pre_notification_context_action,
            last_poll_at_utc = excluded.last_poll_at_utc,
            last_notification_at_utc = excluded.last_notification_at_utc,
            last_notified_digest = excluded.last_notified_digest,
            compacted_eligible_message_refs_json = excluded.compacted_eligible_message_refs_json,
            last_error = excluded.last_error,
            notify_block_render = excluded.notify_block_render,
            notify_block_auth_mode = excluded.notify_block_auth_mode,
            notify_block_auth_verifier = excluded.notify_block_auth_verifier,
            notify_block_shared_tokens_json = excluded.notify_block_shared_tokens_json,
            notify_block_per_message_chars = excluded.notify_block_per_message_chars,
            notify_block_total_chars = excluded.notify_block_total_chars,
            updated_at_utc = excluded.updated_at_utc
        """,
        (
            scope_key,
            int(record.enabled),
            record.interval_seconds,
            record.mode,
            record.appendix_text,
            record.context_error_policy,
            record.pre_notification_context_action,
            record.last_poll_at_utc,
            record.last_notification_at_utc,
            record.last_notified_digest,
            _serialize_gateway_mail_notifier_compacted_message_refs(
                record.compacted_eligible_message_refs
            ),
            record.last_error,
            record.notify_block_render,
            record.notify_block_auth_mode,
            record.notify_block_auth_verifier,
            json.dumps(list(record.notify_block_shared_tokens)),
            record.notify_block_per_message_chars,
            record.notify_block_total_chars,
            now_utc_iso(),
        ),
    )


def _normalize_gateway_mail_notifier_compacted_message_refs(
    compacted_message_refs: Sequence[str],
) -> tuple[str, ...]:
    """Return one deterministic compacted-message identity set."""

    normalized = {str(message_ref) for message_ref in compacted_message_refs}
    return tuple(sorted(normalized))


def _serialize_gateway_mail_notifier_compacted_message_refs(
    compacted_message_refs: Sequence[str],
) -> str:
    """Serialize compacted eligible message refs for SQLite persistence."""

    payload = list(_normalize_gateway_mail_notifier_compacted_message_refs(compacted_message_refs))
    return json.dumps(payload, sort_keys=True)


def _deserialize_gateway_mail_notifier_compacted_message_refs(
    payload_json: object,
) -> tuple[str, ...]:
    """Deserialize compacted eligible message refs from SQLite persistence."""

    payload = json.loads(str(payload_json))
    if not isinstance(payload, list):
        raise SessionManifestError(
            "Gateway mail notifier compacted_eligible_message_refs_json must decode to a list."
        )
    refs: list[str] = []
    for item in payload:
        if not isinstance(item, str):
            raise SessionManifestError(
                "Gateway mail notifier compacted_eligible_message_refs_json must contain strings."
            )
        refs.append(item)
    return _normalize_gateway_mail_notifier_compacted_message_refs(refs)


def _require_json_string(value: object, *, key: str) -> str:
    """Return one required JSON object string field."""

    if not isinstance(value, dict):
        raise SessionManifestError(
            "Gateway notifier audit unread_summary_json must contain JSON objects."
        )
    field_value = value.get(key)
    if not isinstance(field_value, str):
        raise SessionManifestError(
            f"Gateway notifier audit unread_summary_json is missing string field {key!r}."
        )
    return field_value


def _optional_json_string(value: object, *, key: str) -> str | None:
    """Return one optional JSON object string field."""

    if not isinstance(value, dict):
        raise SessionManifestError(
            "Gateway notifier audit unread_summary_json must contain JSON objects."
        )
    field_value = value.get(key)
    if field_value is None:
        return None
    if not isinstance(field_value, str):
        raise SessionManifestError(
            f"Gateway notifier audit unread_summary_json has non-string field {key!r}."
        )
    return field_value


def _require_sqlite_int(value: object, *, field_name: str) -> int:
    """Return one SQLite integer field with strict runtime validation."""

    if isinstance(value, bool) or not isinstance(value, int):
        raise SessionManifestError(
            f"Gateway notifier audit field {field_name!r} must be stored as an integer."
        )
    return value


def _load_json_mapping(path: Path, *, missing_prefix: str) -> GatewayJsonObject:
    """Load one JSON object from disk.

    Parameters
    ----------
    path:
        File expected to contain a top-level JSON object.
    missing_prefix:
        Error-message prefix used when the file is absent.

    Returns
    -------
    GatewayJsonObject
        Parsed JSON object payload.
    """

    if not path.is_file():
        raise SessionManifestError(f"{missing_prefix}: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SessionManifestError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise SessionManifestError(f"Expected top-level object in {path}")
    return cast(GatewayJsonObject, payload)


def _write_json(path: Path, payload: GatewayJsonObject, *, private: bool = False) -> None:
    """Atomically persist one JSON object to disk."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if private else 0o666)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def _write_text(path: Path, text: str) -> None:
    """Atomically persist plain text to disk."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temp_path.write_text(text, encoding="utf-8")
    temp_path.replace(path)


def _require_backend_state_string(
    payload: Mapping[str, GatewayJsonValue],
    *,
    key: str,
    fallback: str | None = None,
) -> str:
    """Read one required string field from backend-state JSON."""

    value = payload.get(key, fallback)
    if not isinstance(value, str) or not value.strip():
        raise SessionManifestError(
            f"Gateway attach metadata requires non-empty backend_state.{key!r}."
        )
    return value.strip()


def _optional_backend_state_string(
    payload: Mapping[str, GatewayJsonValue],
    *,
    key: str,
) -> str | None:
    """Read one optional string field from backend-state JSON."""

    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise SessionManifestError(
            f"Gateway attach metadata requires backend_state.{key!r} to be a non-empty "
            "string when present."
        )
    return value.strip()
