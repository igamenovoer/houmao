"""Managed-agent commands for `houmao-mgr`."""

from __future__ import annotations

from houmao.gateway.access import GatewayLaunchSeed
from houmao.gateway.deployment import GatewayDeployment
from houmao.gateway.agent_commands import bare_commands
from houmao.gateway.plugins import GatewayPluginConfiguration

from collections.abc import Mapping
from dataclasses import dataclass, replace
import os
import json
import math
from pathlib import Path
from shlex import join as shell_join
import sys
from typing import Any, Literal, cast

from houmao.execution.tmux import tmux_server_scope
from houmao.execution.tmux_selection import (
    TmuxServerSelector,
    resolve_tmux_server,
)

import click
from pydantic import JsonValue

from houmao.agents.definition_parser import resolve_explicit_or_named_preset_path
from houmao.agents.brain_builder import (
    BuildRequest,
    BuildResult,
    PrivateSkillProjection,
    build_brain_home,
    validate_brain_inputs,
)
from houmao.agents.hermes_installation import load_prepared_hermes_installation
from houmao.agents.hermes_profile import (
    require_hermes_installation_context,
    require_hermes_profile_home,
)
from houmao.agents.launch_policy.models import OperatorPromptMode
from houmao.agents.managed_prompt_header import (
    ManagedHeaderPolicy,
    ManagedHeaderSectionName,
    ManagedHeaderSectionPolicy,
    compose_managed_launch_prompt_payload,
    managed_prompt_header_metadata,
    parse_managed_header_section_policy_assignments,
    resolve_managed_launch_identity,
    resolve_managed_prompt_header_decision,
    resolve_managed_prompt_header_section_decisions,
)
from houmao.agents.mailbox_runtime_models import MailboxesDeclarativeConfig
from houmao.agents.mailbox_runtime_support import parse_declarative_mailboxes_config
from houmao.agents.launch_profile_memo_seeds import (
    LaunchProfileMemoSeedApplication,
    apply_launch_profile_memo_seed,
)
from houmao.agents.agent_workspace import AgentMemoryPaths, resolve_agent_memory
from houmao.agents.instance_state import (
    InstancePreparationResult,
    InstanceStateStore,
    prepare_instance_state,
    render_instance_snapshot,
)
from houmao.agents.private_workspace import (
    PreparedPrivateWorkspace,
    PrivateWorkspace,
    prepare_private_workspace,
)
from houmao.agents.model_selection import ModelConfig
from houmao.agents.native_launch_resolver import (
    infer_launch_source_directory_from_agent_def_dir,
    resolve_effective_agent_def_dir,
    resolve_native_launch_target,
    resolve_preset_owner_agent_def_dir,
)
from houmao.agents.system_skills import (
    PROFILE_SYSTEM_SKILL_POLICY_MODES,
    SystemSkillError,
    SystemSkillSelectionPolicy,
    parse_system_skill_selection_policy,
)
from houmao.agents.realm_controller.agent_identity import AGENT_DEF_DIR_ENV_VAR, AgentIdMode
from houmao.agents.realm_controller.boundary_models import SessionManifestPayloadV4
from houmao.agents.realm_controller.gateway_models import (
    GatewayCurrentExecutionMode,
    GatewayTuiTrackingTimingOverridesV1,
)
from houmao.agents.realm_controller.native_refresh_models import (
    CommonPluginObservationV1,
    NativeRefreshResultV1,
)
from houmao.agents.realm_controller.gateway_storage import (
    gateway_paths_from_manifest_path,
    write_gateway_mail_notifier_record,
)
from houmao.agents.realm_controller.backends.tmux_runtime import (
    TmuxCommandError,
    attach_tmux_session as attach_tmux_session_shared,
)
from houmao.agents.realm_controller.backends.headless_output import (
    HeadlessDisplayDetail,
    HeadlessDisplayStyle,
)
from houmao.agents.realm_controller.launch_plan import (
    launch_surface_for_backend,
    resolve_codex_service_executable,
    validate_dsh_launch_version,
    validate_kimi_service_launch_version,
    validate_kimi_web_launch_version,
)
from houmao.agents.realm_controller.native_surface import (
    TerminalNativeSurfaceV1,
    WebNativeSurfaceV1,
)
from houmao.agents.realm_controller.run_modes import (
    CODEX_LEGACY_TUI_TRACKING_WARNING,
    RunMode,
    emit_codex_legacy_tui_tracking_warning,
    gateway_backend_capabilities,
    is_legacy_codex_tui_backend,
    resolve_run_mode,
)
from houmao.agents.realm_controller.gateway_relaunch import ensure_legacy_codex_relaunch_allowed
from houmao.agents.realm_controller.loaders import load_brain_manifest
from houmao.agents.realm_controller.manifest import (
    load_session_manifest,
    parse_session_manifest_payload,
)
from houmao.agents.realm_controller.runtime import (
    PreparedRuntimeSession,
    prepare_runtime_session,
    rebuild_stopped_session,
    start_runtime_session,
)
from houmao.agents.realm_controller.errors import (
    LaunchPlanError,
    LaunchPolicyResolutionError,
    RuntimeStartupRollbackError,
    SessionManifestError,
)
from houmao.agents.realm_controller.gateway_models import (
    GatewayChatSessionSelectorMode,
    GatewayChatSessionSelectorV1,
    GatewayPromptAdmissionPolicy,
)
from houmao.agents.realm_controller.models import (
    BackendKind,
    GatewayMode,
    RelaunchChatSessionSelection,
)
from houmao.agents.realm_controller.registry_storage import (
    load_managed_agent_record_by_agent_id,
)
from houmao.agents.realm_controller.self_manifest import resolve_self_manifest
from houmao.server.models import (
    HoumaoErrorDetail,
    HoumaoManagedAgentActionResponse,
    HoumaoManagedAgentStateResponse,
)
from houmao.execution.context import current_execution_binding, observed_local_binding
from houmao.owned_paths import (
    HOUMAO_GLOBAL_MAILBOX_DIR_ENV_VAR,
    HOUMAO_GLOBAL_RUNTIME_DIR_ENV_VAR,
    resolve_mailbox_root,
    resolve_registry_root,
    resolve_runtime_root,
)
from houmao.project.overlay import (
    PROJECT_OVERLAY_DIR_ENV_VAR,
    ProjectAwareLocalRoots,
    ensure_project_aware_local_roots,
    materialize_project_agent_catalog_projection,
)
from houmao.project.agent_definitions import load_instance_contract
from houmao.project.launch_profiles import ResolvedLaunchProfileMemoSeed

from .access import self_access_group, single_access_group
from .files import self_files_group, single_files_group
from .cleanup import cleanup_group, remove_agent_command
from .external import external_group
from .gateway import (
    gateway_group,
    terminal_entry_gateway_command,
    web_entry_gateway_command,
)
from .mail import mail_group
from .mailbox import mailbox_group
from .request import work_request_command
from .scopes import clone_scoped_command_tree
from .self_identity import identity_from_manifest
from .turn import turn_group
from .workspace import memory_group
from houmao.srv_ctrl.commands.agents.plugin_commands import install_managed_commands
from .instance_state import admin_instance_state_group, self_instance_state_group
from ..common import (
    ManagedAgentScopeContext,
    get_managed_agent_scope_context,
    managed_agent_selector_options,
    pair_port_option,
    resolve_prompt_text,
    resolve_managed_agent_selector,
    set_managed_agent_scope_context,
)
from ..output import emit
from ..invocation import SelectorUsageError
from ..renderers.receipts import emit_receipt
from ..project_aware_wording import (
    describe_mailbox_root_selection,
    describe_overlay_bootstrap,
    describe_overlay_root_selection_source,
    describe_runtime_root_selection,
)
from ..renderers.agents import (
    render_agent_list_fancy,
    render_agent_list_plain,
    render_agent_state_fancy,
    render_agent_state_plain,
    render_launch_completion_fancy,
    render_launch_completion_plain,
)
from ..managed_agents import (
    GatewayPromptControlCliError,
    _require_live_local_controller,
    interrupt_managed_agent,
    list_managed_agents,
    managed_agent_state_payload,
    managed_agent_state_policy_summary,
    managed_agent_native_home,
    managed_agent_common_plugin_state,
    open_managed_agent_browser,
    prompt_managed_agent,
    refresh_managed_agent,
    resolve_current_session_managed_agent_target,
    resolve_managed_agent_target,
    resolve_restart_managed_agent_target,
    resolve_start_managed_agent_target,
    restart_managed_agent,
    start_managed_agent,
    stop_managed_agent,
)

_DEFAULT_PROVIDER = "claude_code"
_PROVIDERS = frozenset(
    {
        "claude_code",
        "codex",
        "kimi",
        "dsh",
        "hermes",
    }
)
_JOIN_SUPPORTED_PROCESSES: dict[str, tuple[str, ...]] = {
    "claude": ("claude", "claude-code"),
    "codex": ("codex",),
    "kimi": ("kimi-code", "kimi"),
}
_RELAUNCH_CHAT_SESSION_MODES: tuple[str, ...] = ("new", "tool_last_or_new", "exact")


def _resolve_relaunch_chat_session_selection_or_click(
    *,
    mode: str | None,
    session_id: str | None,
) -> RelaunchChatSessionSelection | None:
    """Resolve optional relaunch chat-session CLI flags."""

    normalized_mode = mode.strip() if mode is not None else None
    normalized_session_id = session_id.strip() if session_id is not None else None
    if normalized_session_id == "":
        normalized_session_id = None
    if normalized_mode is None:
        if normalized_session_id is not None:
            raise click.ClickException("`--chat-session-id` requires `--chat-session-mode exact`.")
        return None
    if normalized_mode != "exact" and normalized_session_id is not None:
        raise click.ClickException(
            "`--chat-session-id` is only supported with `--chat-session-mode exact`."
        )
    if normalized_mode == "exact" and normalized_session_id is None:
        raise click.ClickException("`--chat-session-mode exact` requires `--chat-session-id`.")
    try:
        return RelaunchChatSessionSelection(
            mode=cast(Any, normalized_mode),
            session_id=normalized_session_id,
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc


_PROVIDER_BY_TOOL: dict[str, str] = {
    "claude": "claude_code",
    "codex": "codex",
    "kimi": "kimi",
}
_PRESET_FILE_SUFFIXES: tuple[str, ...] = (".yaml", ".yml")


@dataclass(frozen=True)
class LocalManagedAgentLaunchResult:
    """Resolved local launch controller plus project-aware root detail fields."""

    controller: Any
    memory: AgentMemoryPaths
    runtime_root: Path
    mailbox_root: Path
    runtime_root_detail: str
    mailbox_root_detail: str
    overlay_root: Path
    overlay_root_detail: str
    project_overlay_bootstrapped: bool
    overlay_bootstrap_detail: str
    memo_seed_application: LaunchProfileMemoSeedApplication | None = None


@dataclass(frozen=True)
class LocalManagedAgentPreparedResult:
    """Resolved local non-starting create/rebuild session plus root detail fields."""

    prepared: PreparedRuntimeSession
    memory: AgentMemoryPaths
    runtime_root: Path
    mailbox_root: Path
    runtime_root_detail: str
    mailbox_root_detail: str
    overlay_root: Path
    overlay_root_detail: str
    project_overlay_bootstrapped: bool
    overlay_bootstrap_detail: str
    memo_seed_application: LaunchProfileMemoSeedApplication | None = None


@dataclass(frozen=True)
class LocalManagedAgentLaunchCompletion:
    """Verified launch, create, or rebuild facts shared by the CLI and owner adapters."""

    manifest: SessionManifestPayloadV4
    payload: dict[str, Any]


class ManagedTmuxPreflightError(click.ClickException):
    """Report a rejected tmux selection before any agent mutation."""


def _load_brain_home_identity_from_manifest(
    brain_manifest: Mapping[str, Any],
    *,
    source: str,
) -> tuple[Path, str, Path]:
    """Return runtime-root and home identity fields from one brain manifest."""

    runtime_payload = brain_manifest.get("runtime")
    if not isinstance(runtime_payload, Mapping):
        raise RuntimeError(f"{source} is missing runtime metadata.")

    runtime_root_value = runtime_payload.get("runtime_root")
    home_id_value = runtime_payload.get("home_id")
    home_path_value = runtime_payload.get("home_path")
    if not isinstance(runtime_root_value, str) or not runtime_root_value.strip():
        raise RuntimeError(f"{source} stores invalid runtime.runtime_root.")
    if not isinstance(home_id_value, str) or not home_id_value.strip():
        raise RuntimeError(f"{source} stores invalid runtime.home_id.")
    if not isinstance(home_path_value, str) or not home_path_value.strip():
        raise RuntimeError(f"{source} stores invalid runtime.home_path.")
    return (
        Path(runtime_root_value).expanduser().resolve(),
        home_id_value,
        Path(home_path_value).expanduser().resolve(),
    )


def _reject_existing_agent_id_for_fresh_birth(
    *,
    agent_id: str,
    agent_name: str,
    verb: Literal["create", "launch"],
) -> None:
    """Refuse fresh `create` or `launch` when `agent_id` already exists in the registry."""

    existing = load_managed_agent_record_by_agent_id(agent_id)
    if existing is None:
        return
    state = existing.lifecycle.state
    if state == "active":
        raise RuntimeError(
            f"Managed agent `{agent_name}` (agent_id `{agent_id}`) already exists in state "
            f"`active`; `project agents {verb}` is for fresh agents only. Use "
            f"`houmao-mgr agents single --agent-id {agent_id} stop` + "
            f"`houmao-mgr project agents rebuild --agent-id {agent_id} ...` + `start` "
            "to keep its home, or "
            f"`houmao-mgr agents single --agent-id {agent_id} remove --force --purge` "
            f"before a fresh `project agents {verb}`."
        )
    if state == "stopped":
        raise RuntimeError(
            f"Managed agent `{agent_name}` (agent_id `{agent_id}`) already exists in state "
            f"`stopped`; `project agents {verb}` is for fresh agents only. Use "
            f"`houmao-mgr agents single --agent-id {agent_id} start` (or "
            f"`houmao-mgr project agents rebuild --agent-id {agent_id} ...` first) to reuse "
            "its home, or "
            f"`houmao-mgr agents single --agent-id {agent_id} remove --purge` "
            f"before a fresh `project agents {verb}`."
        )
    raise RuntimeError(
        f"Managed agent `{agent_name}` (agent_id `{agent_id}`) already has a `{state}` registry "
        f"record. Run `houmao-mgr agents single --agent-id {agent_id} remove --purge` before "
        f"reusing this agent_id with `project agents {verb}`."
    )


def _format_launch_policy_resolution_error(
    *,
    runtime_backend: str,
    error: LaunchPolicyResolutionError,
) -> str:
    """Return one operator-facing launch-policy compatibility failure message."""

    return (
        "Managed agent launch selected runtime backend "
        f"`{runtime_backend}`, but provider startup did not begin because launch-policy "
        "compatibility blocked startup "
        f"(requested_operator_prompt_mode={error.requested_operator_prompt_mode!r}, "
        f"tool={error.tool!r}, policy_backend={error.policy_backend!r}, "
        f"detected_version={error.detected_version!r}). "
        f"Detail: {error.detail}"
    )


def _caller_has_interactive_terminal() -> bool:
    """Return whether the CLI currently owns a usable interactive terminal."""

    return all(stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr))


def _validate_provider(provider: str) -> None:
    """Validate one managed launch provider id."""

    if provider not in _PROVIDERS:
        raise click.ClickException(
            f"Invalid provider `{provider}`. Available providers: {', '.join(sorted(_PROVIDERS))}."
        )


def _is_path_like_launch_selector(selector: str) -> bool:
    """Return whether one launch selector should resolve as an explicit preset path."""

    return (
        "/" in selector
        or "\\" in selector
        or selector.startswith(".")
        or selector.startswith("~")
        or selector.endswith(_PRESET_FILE_SUFFIXES)
    )


def _pinned_launch_source_env() -> dict[str, str]:
    """Return one source-resolution env mapping that ignores invocation overrides."""

    env = dict(os.environ)
    env.pop(AGENT_DEF_DIR_ENV_VAR, None)
    env.pop(PROJECT_OVERLAY_DIR_ENV_VAR, None)
    return env


def _materialize_source_agent_def_dir(*, project_roots: ProjectAwareLocalRoots) -> Path:
    """Resolve the effective agent-definition tree for one source context."""

    if project_roots.project_overlay is not None:
        return materialize_project_agent_catalog_projection(project_roots.project_overlay)
    return project_roots.agent_def_dir.resolve()


def _parse_stored_launch_profile_mailbox_or_click(
    payload: dict[str, Any] | None,
    *,
    profile_name: str,
) -> MailboxesDeclarativeConfig | None:
    """Parse one stored launch-profile mailbox payload or raise one CLI-facing error."""

    if payload is None:
        return None
    try:
        return parse_declarative_mailboxes_config(
            payload,
            source=f"launch dossier `{profile_name}`",
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc


def _normalize_model_name_or_click(value: str | None) -> str | None:
    """Return one optional non-empty model name."""

    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        raise click.ClickException("`--model` must not be empty.")
    return stripped


def _resolve_operator_prompt_mode_or_click(
    value: str | None,
    *,
    source: str,
) -> OperatorPromptMode | None:
    """Return one validated operator prompt mode from stored launch-profile state."""

    if value is None:
        return None
    if value not in {"as_is", "unattended"}:
        raise click.ClickException(
            f"{source} stores invalid launch.prompt_mode {value!r}; expected `as_is` or "
            "`unattended`."
        )
    return cast(OperatorPromptMode, value)


def _resolve_launch_profile_system_skill_policy_or_click(
    payload: object,
    *,
    source: str,
) -> SystemSkillSelectionPolicy | None:
    """Return one stored launch-profile system-skill policy or fail as Click error."""

    try:
        return parse_system_skill_selection_policy(
            payload,
            allowed_modes=PROFILE_SYSTEM_SKILL_POLICY_MODES,
            default_mode="inherit",
            source=source,
        )
    except SystemSkillError as exc:
        raise click.ClickException(str(exc)) from exc


def _managed_header_section_overrides_from_options(
    values: tuple[str, ...],
) -> dict[ManagedHeaderSectionName, ManagedHeaderSectionPolicy]:
    """Parse one-shot managed-header section overrides from CLI options."""

    try:
        return parse_managed_header_section_policy_assignments(
            values,
            source="`--managed-header-section`",
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc


def _seed_launch_profile_mail_notifier_appendix(
    *,
    controller: Any,
    appendix_text: str,
) -> None:
    """Persist a launch-profile mail-notifier appendix default into runtime gateway state."""

    paths = gateway_paths_from_manifest_path(Path(controller.manifest_path))
    if paths is None:
        raise SessionManifestError(
            "Launch-profile mail-notifier appendix defaults require runtime-owned gateway state."
        )
    paths.gateway_root.mkdir(parents=True, exist_ok=True)
    for channel in ("offline", "online"):
        binding = controller.launch_plan.mailboxes.binding_for(channel)
        if binding is not None:
            scope_key = json.dumps(
                [binding.agent_id, channel, binding.binding_id], separators=(",", ":")
            )
            write_gateway_mail_notifier_record(
                paths.queue_path, scope_key=scope_key, appendix_text=appendix_text
            )


def _merge_launch_skill_names(
    source_skill_names: list[str] | tuple[str, ...],
    registered_skill_names: tuple[str, ...],
) -> list[str]:
    """Return source skills plus launch-profile registered skills without duplicates."""

    if not registered_skill_names:
        return cast(list[str], source_skill_names)
    merged: list[str] = []
    seen: set[str] = set()
    for skill_name in (*source_skill_names, *registered_skill_names):
        if skill_name in seen:
            continue
        merged.append(skill_name)
        seen.add(skill_name)
    return merged


def _coerce_private_skill_projections(
    private_skills: tuple[Any, ...],
) -> tuple[PrivateSkillProjection, ...]:
    """Convert resolved launch-profile private skill records into build projections."""

    projections: list[PrivateSkillProjection] = []
    for private_skill in private_skills:
        mode = str(getattr(private_skill, "mode"))
        if mode not in {"copy", "symlink"}:
            raise ValueError(f"Unsupported launch-profile private skill mode: {mode}")
        projections.append(
            PrivateSkillProjection(
                name=str(getattr(private_skill, "name")),
                source_path=Path(getattr(private_skill, "source_path")).resolve(),
                mode=cast(Literal["copy", "symlink"], mode),
            )
        )
    return tuple(projections)


def _with_launch_profile_skill_provenance(
    *,
    launch_profile_provenance: dict[str, Any] | None,
    registered_skill_names: tuple[str, ...],
    private_skill_projections: tuple[PrivateSkillProjection, ...],
    effective_skill_names: list[str],
) -> dict[str, Any] | None:
    """Add launch-profile skill overlay provenance to a provenance payload."""

    if launch_profile_provenance is None:
        return None
    payload = dict(launch_profile_provenance)
    if not registered_skill_names and not private_skill_projections:
        return payload
    private_payloads = [
        {
            "name": private_skill.name,
            "resolved_path": str(private_skill.source_path),
            "mode": private_skill.mode,
        }
        for private_skill in private_skill_projections
    ]
    private_names = {private_skill.name for private_skill in private_skill_projections}
    payload["skills"] = {
        "registered": list(registered_skill_names),
        "private": private_payloads,
        "private_shadowed_names": sorted(private_names.intersection(effective_skill_names)),
    }
    return payload


def _validate_backend_launch_versions(
    *,
    tool: str,
    backend: BackendKind,
    validated_inputs: Any,
) -> None:
    """Validate backend-specific executable version floors before mutating runtime homes."""

    if validated_inputs is None:
        return
    executable = validated_inputs.adapter.launch_executable
    if tool == "dsh":
        validate_dsh_launch_version(executable=executable, backend=backend)
    elif backend == "kimi_web":
        validate_kimi_web_launch_version(executable=executable)
    elif backend == "codex_app_server":
        resolve_codex_service_executable(executable, backend="codex_app_server")
    elif backend == "codex_app_server_tui":
        resolve_codex_service_executable(executable, backend="codex_app_server_tui")
    elif backend == "kimi_acp":
        validate_kimi_service_launch_version(executable=executable)


def _settle_failed_hermes_build(result: BuildResult | None, failure: BaseException) -> str:
    """Release a failed launch's fresh build or report its retained ownership evidence."""

    if result is None or result.acquired_hermes_profile is None:
        return ""
    incomplete_runtime_cleanup = any(
        note.startswith("Incomplete launch cleanup:") for note in getattr(failure, "__notes__", ())
    )
    if isinstance(failure, RuntimeStartupRollbackError) or incomplete_runtime_cleanup:
        return f" Hermes build rollback remains pending. Evidence is at {result.manifest_path}."
    from houmao.srv_ctrl.commands.runtime_cleanup import rollback_acquired_hermes_build

    try:
        rollback_acquired_hermes_build(
            profile=result.acquired_hermes_profile,
            manifest_path=result.manifest_path,
            runtime_root=result.manifest_path.parent.parent,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        return f" Hermes build rollback is incomplete. Evidence is at {result.manifest_path}. {exc}"
    return ""


def launch_managed_agent_locally(
    *,
    agents: str,
    agent_name: str | None,
    agent_id: str | None,
    auth: str | None,
    session_name: str | None,
    mode: RunMode | None,
    provider: str,
    working_directory: Path,
    tmux_selector: TmuxServerSelector | None = None,
    source_working_directory: Path | None = None,
    source_agent_def_dir: Path | None = None,
    source_project_dir: Path | None = None,
    source_env: Mapping[str, str] | None = None,
    headless_display_style: HeadlessDisplayStyle,
    headless_display_detail: HeadlessDisplayDetail,
    launch_env_overrides: dict[str, str] | None = None,
    gateway_auto_attach: bool = True,
    gateway_admin_seed: GatewayLaunchSeed | None = None,
    gateway_plugins: GatewayPluginConfiguration | None = None,
    gateway_access_config: GatewayDeployment | None = None,
    gateway_host: str | None = None,
    gateway_port: int | None = None,
    gateway_execution_mode: GatewayCurrentExecutionMode | None = None,
    gateway_tui_tracking_timing_overrides: GatewayTuiTrackingTimingOverridesV1 | None = None,
    mailbox_transport: str | None = None,
    mailbox_root: Path | None = None,
    mailbox_account_dir: Path | None = None,
    declared_mailboxes: MailboxesDeclarativeConfig | None = None,
    operator_prompt_mode: OperatorPromptMode | None = None,
    persistent_env_records: dict[str, str] | None = None,
    launch_profile_model_config: ModelConfig | None = None,
    direct_model_config: ModelConfig | None = None,
    launch_profile_tool_params: Mapping[str, Any] | None = None,
    direct_tool_params: Mapping[str, Any] | None = None,
    prompt_overlay_mode: str | None = None,
    prompt_overlay_text: str | None = None,
    managed_header_override: bool | None = None,
    launch_profile_managed_header_policy: ManagedHeaderPolicy | None = None,
    managed_header_section_overrides: dict[ManagedHeaderSectionName, ManagedHeaderSectionPolicy]
    | None = None,
    launch_profile_managed_header_section_policy: dict[
        ManagedHeaderSectionName, ManagedHeaderSectionPolicy
    ]
    | None = None,
    launch_profile_provenance: dict[str, Any] | None = None,
    launch_profile_memo_seed: ResolvedLaunchProfileMemoSeed | None = None,
    launch_profile_mail_notifier_appendix_text: str | None = None,
    launch_profile_registered_skill_names: tuple[str, ...] = (),
    launch_profile_private_skills: tuple[Any, ...] = (),
    launch_profile_system_skill_policy: SystemSkillSelectionPolicy | None = None,
    agent_definition_deployment: dict[str, Any] | None = None,
    instance_runtime_values: Mapping[str, Any] | None = None,
    agent_id_mode: AgentIdMode | None = None,
) -> LocalManagedAgentLaunchResult:
    """Resolve, build, and start one fresh managed agent locally."""

    _validate_provider(provider)

    resolved_working_directory = working_directory.resolve()
    resolved_source_working_directory = (
        source_working_directory.resolve()
        if source_working_directory is not None
        else resolved_working_directory
    )
    resolved_source_agent_def_dir = (
        source_agent_def_dir.resolve() if source_agent_def_dir is not None else None
    )
    effective_source_env = dict(source_env) if source_env is not None else None

    resolved_backend_name = "unknown"
    acquired_hermes_build: BuildResult | None = None
    memo_seed_application: LaunchProfileMemoSeedApplication | None = None
    instance_preparation: InstancePreparationResult | None = None
    private_workspace: PreparedPrivateWorkspace | None = None
    effective_launch_env_overrides = dict(launch_env_overrides or {})
    try:
        if resolved_source_agent_def_dir is None and _is_path_like_launch_selector(agents):
            selector_path = Path(agents).expanduser()
            invocation_agent_def_dir = (
                resolved_source_working_directory
                if selector_path.is_absolute()
                else resolve_effective_agent_def_dir(
                    working_directory=resolved_source_working_directory
                )
            )
            preset_path = resolve_explicit_or_named_preset_path(
                agent_def_dir=invocation_agent_def_dir,
                selector=agents,
            )
            resolved_source_agent_def_dir = resolve_preset_owner_agent_def_dir(
                preset_path=preset_path
            )
            resolved_source_working_directory = infer_launch_source_directory_from_agent_def_dir(
                agent_def_dir=resolved_source_agent_def_dir
            )
            effective_source_env = _pinned_launch_source_env()
        project_roots = ensure_project_aware_local_roots(
            cwd=resolved_source_working_directory,
            project_dir=source_project_dir,
            env=effective_source_env,
        )
        effective_agent_def_dir = (
            resolved_source_agent_def_dir
            if resolved_source_agent_def_dir is not None
            else _materialize_source_agent_def_dir(project_roots=project_roots)
        )

        owner_env = os.environ if effective_source_env is None else effective_source_env
        owner_binding = current_execution_binding()
        resolved_runtime_root = resolve_runtime_root(
            explicit_root=owner_binding.runtime_root if owner_binding is not None else None,
            env=owner_env,
            default_root=project_roots.runtime_root,
        )
        shared_runtime_root = (
            resolved_runtime_root
            if owner_binding is not None
            or owner_env.get(HOUMAO_GLOBAL_RUNTIME_DIR_ENV_VAR, "").strip()
            else None
        )
        target = resolve_native_launch_target(
            selector=agents,
            provider=provider,
            working_directory=resolved_working_directory,
            agent_def_dir=effective_agent_def_dir,
        )
        effective_mailboxes = declared_mailboxes or target.preset.mailboxes
        explicit_mailbox_root = mailbox_root
        if explicit_mailbox_root is None and effective_mailboxes is not None:
            offline = effective_mailboxes.offline
            if offline is not None and offline.filesystem_root is not None:
                explicit_mailbox_root = resolved_runtime_root / offline.filesystem_root
        resolved_mailbox_root = resolve_mailbox_root(
            explicit_root=explicit_mailbox_root,
            env=owner_env,
            default_root=project_roots.mailbox_root,
        )
        shared_mailbox_root = (
            resolved_mailbox_root
            if explicit_mailbox_root is not None
            or owner_env.get(HOUMAO_GLOBAL_MAILBOX_DIR_ENV_VAR, "").strip()
            else None
        )
        selection = resolve_run_mode(target.tool, mode=mode, entrypoint="project", env=owner_env)
        prepared_hermes = None
        if selection.tool == "hermes":
            try:
                prepared_hermes = load_prepared_hermes_installation(owner=owner_binding)
            except (OSError, ValueError) as exc:
                raise click.ClickException(str(exc)) from exc
        resolved_backend = selection.backend
        resolved_backend_name = resolved_backend
        effective_skill_names = _merge_launch_skill_names(
            target.preset.skills,
            launch_profile_registered_skill_names,
        )
        private_skill_projections = _coerce_private_skill_projections(launch_profile_private_skills)
        effective_launch_profile_provenance = _with_launch_profile_skill_provenance(
            launch_profile_provenance=launch_profile_provenance,
            registered_skill_names=launch_profile_registered_skill_names,
            private_skill_projections=private_skill_projections,
            effective_skill_names=effective_skill_names,
        )
        effective_persistent_env_records = dict(target.preset.launch_env_records or {})
        if persistent_env_records is not None:
            effective_persistent_env_records.update(dict(persistent_env_records))
        managed_header_decision = resolve_managed_prompt_header_decision(
            launch_override=managed_header_override,
            stored_policy=launch_profile_managed_header_policy,
        )
        managed_header_section_decisions = resolve_managed_prompt_header_section_decisions(
            launch_overrides=managed_header_section_overrides,
            stored_policy=launch_profile_managed_header_section_policy,
        )
        managed_launch_identity = resolve_managed_launch_identity(
            tool=target.preset.tool,
            role_name=target.role_name,
            requested_agent_name=agent_name,
            requested_agent_id=agent_id,
            requested_agent_id_mode=agent_id_mode,
        )
        _reject_existing_agent_id_for_fresh_birth(
            agent_id=managed_launch_identity.agent_id,
            agent_name=managed_launch_identity.agent_name,
            verb="launch",
        )
        memory = resolve_agent_memory(
            overlay_root=project_roots.overlay_root,
            agent_id=managed_launch_identity.agent_id,
        )
        if prepared_hermes is not None:
            profile_owner = owner_binding or observed_local_binding(
                working_directory=resolved_working_directory,
                runtime_root=resolved_runtime_root,
                registry_root=resolve_registry_root(),
                tmux_socket=None,
            )
            require_hermes_installation_context(prepared_hermes.root, profile_owner.context_id)
        gateway_capabilities = gateway_backend_capabilities(resolved_backend)
        if (
            not gateway_capabilities.manager_launch_timings
            and gateway_tui_tracking_timing_overrides is not None
            and gateway_tui_tracking_timing_overrides.has_values()
        ):
            raise click.ClickException(
                "Hermes TUI uses native readiness and does not support parser timing overrides."
                if resolved_backend == "hermes_tui"
                else (
                    f"Structured TUI backend `{resolved_backend}` uses native readiness "
                    "and does not support parser timing overrides."
                )
                if gateway_capabilities.structured_tui
                else "Gateway TUI timing overrides require a terminal native surface."
            )
        build_request = BuildRequest(
            agent_def_dir=target.agent_def_dir,
            runtime_root=resolved_runtime_root,
            hermes_project_homes_dir=project_roots.runtime_root / "homes",
            tool=target.preset.tool,
            skills=effective_skill_names,
            private_skills=private_skill_projections,
            setup=target.preset.setup,
            auth=auth or target.preset.auth,
            preset_path=target.preset_path,
            preset_launch_overrides=target.preset.launch_overrides,
            preset_tool_params=target.preset.tool_params,
            launch_profile_tool_params=launch_profile_tool_params,
            direct_tool_params=direct_tool_params,
            preset_model_config=getattr(target.preset, "launch_model_config", None),
            launch_profile_model_config=launch_profile_model_config,
            direct_model_config=direct_model_config,
            source_system_skill_policy=getattr(
                target.preset,
                "launch_system_skill_policy",
                None,
            ),
            launch_profile_system_skill_policy=launch_profile_system_skill_policy,
            operator_prompt_mode=operator_prompt_mode or target.preset.operator_prompt_mode,
            persistent_env_records=effective_persistent_env_records,
            mailboxes=effective_mailboxes,
            extra=target.preset.extra,
            agent_name=managed_launch_identity.agent_name,
            agent_id=managed_launch_identity.agent_id,
        )
        validated_inputs = validate_brain_inputs(
            build_request,
            backend=launch_surface_for_backend(resolved_backend),
            launch_env_overrides=effective_launch_env_overrides,
            check_policy_version=False,
        )
        _validate_backend_launch_versions(
            tool=selection.tool,
            backend=resolved_backend,
            validated_inputs=validated_inputs,
        )
        try:
            resolved_tmux_server = resolve_tmux_server(
                tmux_selector, execution_binding=owner_binding, environment=owner_env
            )
        except (OSError, TmuxCommandError, ValueError) as exc:
            raise ManagedTmuxPreflightError(str(exc)) from None
        if launch_profile_memo_seed is not None:
            memo_seed_application = apply_launch_profile_memo_seed(
                paths=memory,
                memo_seed=launch_profile_memo_seed,
            )
        effective_role_prompt = target.role_prompt
        if agent_definition_deployment is not None:
            contract_path = Path(
                str(agent_definition_deployment["instance_contract_path"])
            ).resolve()
            instance_contract_digest = str(agent_definition_deployment["instance_contract_digest"])
            instance_contract = load_instance_contract(
                contract_path,
                expected_digest=instance_contract_digest,
            )
            instance_preparation = prepare_instance_state(
                state_db=memory.state_db,
                agent_id=managed_launch_identity.agent_id,
                deployment_id=str(agent_definition_deployment["deployment_id"]),
                instance_contract_digest=instance_contract_digest,
                contract=instance_contract,
                launch_values=instance_runtime_values or {},
            )
            if bool(agent_definition_deployment.get("private_workspace_enabled", False)):
                private_workspace = prepare_private_workspace(
                    project_root=project_roots.overlay_root.parent,
                    agent_id=managed_launch_identity.agent_id,
                    deployment_id=str(agent_definition_deployment["deployment_id"]),
                    definition_id=str(agent_definition_deployment["definition_id"]),
                    contract=instance_contract.private_workspace,
                    enabled=True,
                    workdir_mode=cast(
                        Literal["project-root", "private-root"],
                        str(
                            agent_definition_deployment.get(
                                "workspace_workdir_mode", "project-root"
                            )
                        ),
                    ),
                    state_store=InstanceStateStore(instance_preparation.state_db),
                )
                assert private_workspace is not None
                resolved_working_directory = private_workspace.execution_workdir
            effective_role_prompt = render_instance_snapshot(
                effective_role_prompt,
                instance_preparation.variable_snapshot,
            )
            if memory.memo_file.is_file():
                memo_text = memory.memo_file.read_text(encoding="utf-8")
                if "{{houmao.instance." in memo_text:
                    memory.memo_file.write_text(
                        render_instance_snapshot(
                            memo_text,
                            instance_preparation.variable_snapshot,
                        ),
                        encoding="utf-8",
                    )
        prompt_payload = compose_managed_launch_prompt_payload(
            base_prompt=effective_role_prompt,
            overlay_mode=prompt_overlay_mode,
            overlay_text=prompt_overlay_text,
            managed_header_enabled=managed_header_decision.enabled,
            agent_name=managed_launch_identity.agent_name,
            agent_id=managed_launch_identity.agent_id,
            memo_file=str(memory.memo_file),
            managed_header_section_decisions=managed_header_section_decisions,
        )
        build_result = build_brain_home(
            replace(
                build_request,
                validated_inputs=validated_inputs,
                role_prompt_override=prompt_payload.prompt,
                managed_prompt_header=managed_prompt_header_metadata(
                    decision=managed_header_decision,
                    identity=managed_launch_identity,
                    section_decisions=managed_header_section_decisions,
                ),
                houmao_system_prompt_layout=prompt_payload.layout,
                launch_profile_provenance=effective_launch_profile_provenance,
            )
        )
        if selection.tool == "hermes" and build_result.acquired_hermes_profile is not None:
            acquired_hermes_build = build_result
        if instance_preparation is not None:
            InstanceStateStore(instance_preparation.state_db).set_launch_state(
                instance_preparation.attempt_id, "starting"
            )
        controller = start_runtime_session(
            agent_def_dir=target.agent_def_dir,
            brain_manifest_path=build_result.manifest_path.resolve(),
            role_name=target.role_name,
            runtime_root=resolved_runtime_root,
            project_overlay_dir=project_roots.overlay_root,
            shared_runtime_root=shared_runtime_root,
            shared_mailbox_root=shared_mailbox_root,
            private_workspace_root=private_workspace.root
            if private_workspace is not None
            else None,
            memory_paths=memory,
            backend=resolved_backend,
            mode=selection.mode,
            working_directory=resolved_working_directory,
            agent_name=agent_name,
            agent_id=managed_launch_identity.agent_id,
            tmux_session_name=session_name,
            resolved_tmux_server=resolved_tmux_server,
            launch_env_overrides=effective_launch_env_overrides,
            gateway_auto_attach=gateway_auto_attach,
            gateway_admin_seed=gateway_admin_seed,
            gateway_plugins=gateway_plugins,
            gateway_access_config=gateway_access_config,
            gateway_host=gateway_host,
            gateway_port=gateway_port,
            gateway_execution_mode_override=(
                gateway_execution_mode
                if gateway_execution_mode is not None
                else "tmux_auxiliary_window"
                if gateway_auto_attach
                else None
            ),
            gateway_tui_tracking_timing_overrides=gateway_tui_tracking_timing_overrides,
            mailbox_transport=mailbox_transport,
            mailbox_root=resolved_mailbox_root,
            mailbox_account_dir=mailbox_account_dir,
            headless_display_style=headless_display_style if selection.mode == "headless" else None,
            headless_display_detail=headless_display_detail
            if selection.mode == "headless"
            else None,
        )
        acquired_hermes_build = None
        if gateway_auto_attach and launch_profile_mail_notifier_appendix_text is not None:
            _seed_launch_profile_mail_notifier_appendix(
                controller=controller,
                appendix_text=launch_profile_mail_notifier_appendix_text,
            )
        if instance_preparation is not None:
            InstanceStateStore(instance_preparation.state_db).set_launch_state(
                instance_preparation.attempt_id, "active"
            )
    except LaunchPolicyResolutionError as exc:
        raise click.ClickException(
            _format_launch_policy_resolution_error(
                runtime_backend=resolved_backend_name,
                error=exc,
            )
            + _settle_failed_hermes_build(acquired_hermes_build, exc)
        ) from exc
    except (
        OSError,
        LaunchPlanError,
        RuntimeError,
        SessionManifestError,
        ValueError,
    ) as exc:
        if instance_preparation is not None:
            try:
                state_store = InstanceStateStore(instance_preparation.state_db)
                state_store.set_launch_state(
                    instance_preparation.attempt_id,
                    "failed",
                    error=str(exc),
                )
                if private_workspace is not None and not private_workspace.reused:
                    try:
                        workspace_id = private_workspace.manifest.workspace_id
                        PrivateWorkspace(private_workspace.root).cleanup(confirmed=True)
                        state_store.clear_private_workspace_association(
                            expected_workspace_id=workspace_id
                        )
                    except (OSError, ValueError):
                        pass
            except (OSError, ValueError):
                pass
        detail = str(exc) + _settle_failed_hermes_build(acquired_hermes_build, exc)
        raise click.ClickException(detail) from exc
    except BaseException as exc:
        if incomplete := _settle_failed_hermes_build(acquired_hermes_build, exc):
            exc.add_note(incomplete.strip())
        raise

    return LocalManagedAgentLaunchResult(
        controller=controller,
        memory=memory,
        runtime_root=resolved_runtime_root,
        mailbox_root=resolved_mailbox_root,
        runtime_root_detail=(
            "Selected shared runtime root from the admitted execution binding."
            if owner_binding is not None
            else describe_runtime_root_selection(explicit_root=None, env=owner_env)
        ),
        mailbox_root_detail=(
            "Selected shared mailbox root from the explicit `--mail-root` override."
            if mailbox_root is not None
            else "Selected shared mailbox root from the launch configuration."
            if explicit_mailbox_root is not None
            else describe_mailbox_root_selection(explicit_root=None, env=owner_env)
        ),
        overlay_root=project_roots.overlay_root,
        overlay_root_detail=describe_overlay_root_selection_source(
            overlay_root_source=project_roots.overlay_root_source,
            overlay_discovery_mode=project_roots.overlay_discovery_mode,
        ),
        project_overlay_bootstrapped=project_roots.created_overlay,
        overlay_bootstrap_detail=describe_overlay_bootstrap(
            created_overlay=project_roots.created_overlay
        ),
        memo_seed_application=memo_seed_application,
    )


def create_managed_agent_locally(
    *,
    agents: str,
    agent_name: str | None,
    agent_id: str | None,
    auth: str | None,
    session_name: str | None,
    mode: RunMode | None,
    provider: str,
    working_directory: Path,
    tmux_selector: TmuxServerSelector | None = None,
    source_working_directory: Path | None = None,
    source_agent_def_dir: Path | None = None,
    source_project_dir: Path | None = None,
    source_env: Mapping[str, str] | None = None,
    headless_display_style: HeadlessDisplayStyle,
    headless_display_detail: HeadlessDisplayDetail,
    gateway_auto_attach: bool = True,
    gateway_admin_seed: GatewayLaunchSeed | None = None,
    gateway_plugins: GatewayPluginConfiguration | None = None,
    gateway_access_config: GatewayDeployment | None = None,
    gateway_host: str | None = None,
    gateway_port: int | None = None,
    gateway_execution_mode: GatewayCurrentExecutionMode | None = None,
    gateway_tui_tracking_timing_overrides: GatewayTuiTrackingTimingOverridesV1 | None = None,
    mailbox_transport: str | None = None,
    mailbox_root: Path | None = None,
    mailbox_account_dir: Path | None = None,
    declared_mailboxes: MailboxesDeclarativeConfig | None = None,
    operator_prompt_mode: OperatorPromptMode | None = None,
    persistent_env_records: dict[str, str] | None = None,
    launch_profile_model_config: ModelConfig | None = None,
    direct_model_config: ModelConfig | None = None,
    launch_profile_tool_params: Mapping[str, Any] | None = None,
    direct_tool_params: Mapping[str, Any] | None = None,
    prompt_overlay_mode: str | None = None,
    prompt_overlay_text: str | None = None,
    managed_header_override: bool | None = None,
    launch_profile_managed_header_policy: ManagedHeaderPolicy | None = None,
    managed_header_section_overrides: dict[ManagedHeaderSectionName, ManagedHeaderSectionPolicy]
    | None = None,
    launch_profile_managed_header_section_policy: dict[
        ManagedHeaderSectionName, ManagedHeaderSectionPolicy
    ]
    | None = None,
    launch_profile_provenance: dict[str, Any] | None = None,
    launch_profile_memo_seed: ResolvedLaunchProfileMemoSeed | None = None,
    launch_profile_mail_notifier_appendix_text: str | None = None,
    launch_profile_registered_skill_names: tuple[str, ...] = (),
    launch_profile_private_skills: tuple[Any, ...] = (),
    launch_profile_system_skill_policy: SystemSkillSelectionPolicy | None = None,
    agent_definition_deployment: dict[str, Any] | None = None,
    instance_runtime_values: Mapping[str, Any] | None = None,
    agent_id_mode: AgentIdMode | None = None,
) -> LocalManagedAgentPreparedResult:
    """Materialize a managed agent's home and stopped runtime state without starting processes."""

    _validate_provider(provider)

    resolved_working_directory = working_directory.resolve()
    resolved_source_working_directory = (
        source_working_directory.resolve()
        if source_working_directory is not None
        else resolved_working_directory
    )
    resolved_source_agent_def_dir = (
        source_agent_def_dir.resolve() if source_agent_def_dir is not None else None
    )
    effective_source_env = dict(source_env) if source_env is not None else None

    resolved_backend_name = "unknown"
    acquired_hermes_build: BuildResult | None = None
    memo_seed_application: LaunchProfileMemoSeedApplication | None = None
    instance_preparation: InstancePreparationResult | None = None
    private_workspace: PreparedPrivateWorkspace | None = None
    try:
        if resolved_source_agent_def_dir is None and _is_path_like_launch_selector(agents):
            selector_path = Path(agents).expanduser()
            invocation_agent_def_dir = (
                resolved_source_working_directory
                if selector_path.is_absolute()
                else resolve_effective_agent_def_dir(
                    working_directory=resolved_source_working_directory
                )
            )
            preset_path = resolve_explicit_or_named_preset_path(
                agent_def_dir=invocation_agent_def_dir,
                selector=agents,
            )
            resolved_source_agent_def_dir = resolve_preset_owner_agent_def_dir(
                preset_path=preset_path
            )
            resolved_source_working_directory = infer_launch_source_directory_from_agent_def_dir(
                agent_def_dir=resolved_source_agent_def_dir
            )
            effective_source_env = _pinned_launch_source_env()
        project_roots = ensure_project_aware_local_roots(
            cwd=resolved_source_working_directory,
            project_dir=source_project_dir,
            env=effective_source_env,
        )
        effective_agent_def_dir = (
            resolved_source_agent_def_dir
            if resolved_source_agent_def_dir is not None
            else _materialize_source_agent_def_dir(project_roots=project_roots)
        )

        owner_env = os.environ if effective_source_env is None else effective_source_env
        owner_binding = current_execution_binding()
        resolved_runtime_root = resolve_runtime_root(
            explicit_root=owner_binding.runtime_root if owner_binding is not None else None,
            env=owner_env,
            default_root=project_roots.runtime_root,
        )
        shared_runtime_root = (
            resolved_runtime_root
            if owner_binding is not None
            or owner_env.get(HOUMAO_GLOBAL_RUNTIME_DIR_ENV_VAR, "").strip()
            else None
        )
        target = resolve_native_launch_target(
            selector=agents,
            provider=provider,
            working_directory=resolved_working_directory,
            agent_def_dir=effective_agent_def_dir,
        )
        effective_mailboxes = declared_mailboxes or target.preset.mailboxes
        explicit_mailbox_root = mailbox_root
        if explicit_mailbox_root is None and effective_mailboxes is not None:
            offline = effective_mailboxes.offline
            if offline is not None and offline.filesystem_root is not None:
                explicit_mailbox_root = resolved_runtime_root / offline.filesystem_root
        resolved_mailbox_root = resolve_mailbox_root(
            explicit_root=explicit_mailbox_root,
            env=owner_env,
            default_root=project_roots.mailbox_root,
        )
        shared_mailbox_root = (
            resolved_mailbox_root
            if explicit_mailbox_root is not None
            or owner_env.get(HOUMAO_GLOBAL_MAILBOX_DIR_ENV_VAR, "").strip()
            else None
        )
        selection = resolve_run_mode(target.tool, mode=mode, entrypoint="project", env=owner_env)
        prepared_hermes = None
        if selection.tool == "hermes":
            try:
                prepared_hermes = load_prepared_hermes_installation(owner=owner_binding)
            except (OSError, ValueError) as exc:
                raise click.ClickException(str(exc)) from exc
        resolved_backend = selection.backend
        resolved_backend_name = resolved_backend
        effective_skill_names = _merge_launch_skill_names(
            target.preset.skills,
            launch_profile_registered_skill_names,
        )
        private_skill_projections = _coerce_private_skill_projections(launch_profile_private_skills)
        effective_launch_profile_provenance = _with_launch_profile_skill_provenance(
            launch_profile_provenance=launch_profile_provenance,
            registered_skill_names=launch_profile_registered_skill_names,
            private_skill_projections=private_skill_projections,
            effective_skill_names=effective_skill_names,
        )
        effective_persistent_env_records = dict(target.preset.launch_env_records or {})
        if persistent_env_records is not None:
            effective_persistent_env_records.update(dict(persistent_env_records))
        managed_header_decision = resolve_managed_prompt_header_decision(
            launch_override=managed_header_override,
            stored_policy=launch_profile_managed_header_policy,
        )
        managed_header_section_decisions = resolve_managed_prompt_header_section_decisions(
            launch_overrides=managed_header_section_overrides,
            stored_policy=launch_profile_managed_header_section_policy,
        )
        managed_launch_identity = resolve_managed_launch_identity(
            tool=target.preset.tool,
            role_name=target.role_name,
            requested_agent_name=agent_name,
            requested_agent_id=agent_id,
            requested_agent_id_mode=agent_id_mode,
        )
        _reject_existing_agent_id_for_fresh_birth(
            agent_id=managed_launch_identity.agent_id,
            agent_name=managed_launch_identity.agent_name,
            verb="create",
        )
        memory = resolve_agent_memory(
            overlay_root=project_roots.overlay_root,
            agent_id=managed_launch_identity.agent_id,
        )
        if prepared_hermes is not None:
            profile_owner = owner_binding or observed_local_binding(
                working_directory=resolved_working_directory,
                runtime_root=resolved_runtime_root,
                registry_root=resolve_registry_root(),
                tmux_socket=None,
            )
            require_hermes_installation_context(prepared_hermes.root, profile_owner.context_id)
        gateway_capabilities = gateway_backend_capabilities(resolved_backend)
        if (
            not gateway_capabilities.manager_launch_timings
            and gateway_tui_tracking_timing_overrides is not None
            and gateway_tui_tracking_timing_overrides.has_values()
        ):
            raise click.ClickException(
                "Hermes TUI uses native readiness and does not support parser timing overrides."
                if resolved_backend == "hermes_tui"
                else (
                    f"Structured TUI backend `{resolved_backend}` uses native readiness "
                    "and does not support parser timing overrides."
                )
                if gateway_capabilities.structured_tui
                else "Gateway TUI timing overrides require a terminal native surface."
            )
        build_request = BuildRequest(
            agent_def_dir=target.agent_def_dir,
            runtime_root=resolved_runtime_root,
            hermes_project_homes_dir=project_roots.runtime_root / "homes",
            tool=target.preset.tool,
            skills=effective_skill_names,
            private_skills=private_skill_projections,
            setup=target.preset.setup,
            auth=auth or target.preset.auth,
            preset_path=target.preset_path,
            preset_launch_overrides=target.preset.launch_overrides,
            preset_tool_params=target.preset.tool_params,
            launch_profile_tool_params=launch_profile_tool_params,
            direct_tool_params=direct_tool_params,
            preset_model_config=getattr(target.preset, "launch_model_config", None),
            launch_profile_model_config=launch_profile_model_config,
            direct_model_config=direct_model_config,
            source_system_skill_policy=getattr(
                target.preset,
                "launch_system_skill_policy",
                None,
            ),
            launch_profile_system_skill_policy=launch_profile_system_skill_policy,
            operator_prompt_mode=operator_prompt_mode or target.preset.operator_prompt_mode,
            persistent_env_records=effective_persistent_env_records,
            mailboxes=effective_mailboxes,
            extra=target.preset.extra,
            agent_name=managed_launch_identity.agent_name,
            agent_id=managed_launch_identity.agent_id,
        )
        validated_inputs = validate_brain_inputs(
            build_request,
            backend=launch_surface_for_backend(resolved_backend),
            launch_env_overrides={},
            check_policy_version=False,
        )
        _validate_backend_launch_versions(
            tool=selection.tool,
            backend=resolved_backend,
            validated_inputs=validated_inputs,
        )
        try:
            resolved_tmux_server = resolve_tmux_server(
                tmux_selector, execution_binding=owner_binding, environment=owner_env
            )
        except (OSError, TmuxCommandError, ValueError) as exc:
            raise ManagedTmuxPreflightError(str(exc)) from None
        if launch_profile_memo_seed is not None:
            memo_seed_application = apply_launch_profile_memo_seed(
                paths=memory,
                memo_seed=launch_profile_memo_seed,
            )
        effective_role_prompt = target.role_prompt
        if agent_definition_deployment is not None:
            contract_path = Path(
                str(agent_definition_deployment["instance_contract_path"])
            ).resolve()
            instance_contract_digest = str(agent_definition_deployment["instance_contract_digest"])
            instance_contract = load_instance_contract(
                contract_path,
                expected_digest=instance_contract_digest,
            )
            instance_preparation = prepare_instance_state(
                state_db=memory.state_db,
                agent_id=managed_launch_identity.agent_id,
                deployment_id=str(agent_definition_deployment["deployment_id"]),
                instance_contract_digest=instance_contract_digest,
                contract=instance_contract,
                launch_values=instance_runtime_values or {},
            )
            if bool(agent_definition_deployment.get("private_workspace_enabled", False)):
                private_workspace = prepare_private_workspace(
                    project_root=project_roots.overlay_root.parent,
                    agent_id=managed_launch_identity.agent_id,
                    deployment_id=str(agent_definition_deployment["deployment_id"]),
                    definition_id=str(agent_definition_deployment["definition_id"]),
                    contract=instance_contract.private_workspace,
                    enabled=True,
                    workdir_mode=cast(
                        Literal["project-root", "private-root"],
                        str(
                            agent_definition_deployment.get(
                                "workspace_workdir_mode", "project-root"
                            )
                        ),
                    ),
                    state_store=InstanceStateStore(instance_preparation.state_db),
                )
                assert private_workspace is not None
                resolved_working_directory = private_workspace.execution_workdir
            effective_role_prompt = render_instance_snapshot(
                effective_role_prompt,
                instance_preparation.variable_snapshot,
            )
            if memory.memo_file.is_file():
                memo_text = memory.memo_file.read_text(encoding="utf-8")
                if "{{houmao.instance." in memo_text:
                    memory.memo_file.write_text(
                        render_instance_snapshot(
                            memo_text,
                            instance_preparation.variable_snapshot,
                        ),
                        encoding="utf-8",
                    )
        prompt_payload = compose_managed_launch_prompt_payload(
            base_prompt=effective_role_prompt,
            overlay_mode=prompt_overlay_mode,
            overlay_text=prompt_overlay_text,
            managed_header_enabled=managed_header_decision.enabled,
            agent_name=managed_launch_identity.agent_name,
            agent_id=managed_launch_identity.agent_id,
            memo_file=str(memory.memo_file),
            managed_header_section_decisions=managed_header_section_decisions,
        )
        build_result = build_brain_home(
            replace(
                build_request,
                validated_inputs=validated_inputs,
                role_prompt_override=prompt_payload.prompt,
                managed_prompt_header=managed_prompt_header_metadata(
                    decision=managed_header_decision,
                    identity=managed_launch_identity,
                    section_decisions=managed_header_section_decisions,
                ),
                houmao_system_prompt_layout=prompt_payload.layout,
                launch_profile_provenance=effective_launch_profile_provenance,
            )
        )
        if selection.tool == "hermes" and build_result.acquired_hermes_profile is not None:
            acquired_hermes_build = build_result
        prepared = prepare_runtime_session(
            agent_def_dir=target.agent_def_dir,
            brain_manifest_path=build_result.manifest_path.resolve(),
            role_name=target.role_name,
            runtime_root=resolved_runtime_root,
            project_overlay_dir=project_roots.overlay_root,
            shared_runtime_root=shared_runtime_root,
            shared_mailbox_root=shared_mailbox_root,
            private_workspace_root=private_workspace.root
            if private_workspace is not None
            else None,
            memory_paths=memory,
            backend=resolved_backend,
            mode=selection.mode,
            working_directory=resolved_working_directory,
            agent_name=agent_name,
            agent_id=managed_launch_identity.agent_id,
            tmux_session_name=session_name,
            resolved_tmux_server=resolved_tmux_server,
            gateway_auto_attach=gateway_auto_attach,
            gateway_admin_seed=gateway_admin_seed,
            gateway_plugins=gateway_plugins,
            gateway_access_config=gateway_access_config,
            gateway_host=gateway_host,
            gateway_port=gateway_port,
            gateway_execution_mode_override=(
                gateway_execution_mode
                if gateway_execution_mode is not None
                else "tmux_auxiliary_window"
                if gateway_auto_attach
                else None
            ),
            gateway_tui_tracking_timing_overrides=gateway_tui_tracking_timing_overrides,
            mail_notifier_appendix_text=(
                launch_profile_mail_notifier_appendix_text if gateway_auto_attach else None
            ),
            mailbox_transport=mailbox_transport,
            mailbox_root=resolved_mailbox_root,
            mailbox_account_dir=mailbox_account_dir,
            headless_display_style=headless_display_style if selection.mode == "headless" else None,
            headless_display_detail=headless_display_detail
            if selection.mode == "headless"
            else None,
        )
        acquired_hermes_build = None
    except LaunchPolicyResolutionError as exc:
        raise click.ClickException(
            _format_launch_policy_resolution_error(
                runtime_backend=resolved_backend_name,
                error=exc,
            )
            + _settle_failed_hermes_build(acquired_hermes_build, exc)
        ) from exc
    except (
        OSError,
        LaunchPlanError,
        RuntimeError,
        SessionManifestError,
        ValueError,
    ) as exc:
        if instance_preparation is not None:
            try:
                state_store = InstanceStateStore(instance_preparation.state_db)
                state_store.set_launch_state(
                    instance_preparation.attempt_id,
                    "failed",
                    error=str(exc),
                )
                if private_workspace is not None and not private_workspace.reused:
                    try:
                        workspace_id = private_workspace.manifest.workspace_id
                        PrivateWorkspace(private_workspace.root).cleanup(confirmed=True)
                        state_store.clear_private_workspace_association(
                            expected_workspace_id=workspace_id
                        )
                    except (OSError, ValueError):
                        pass
            except (OSError, ValueError):
                pass
        detail = str(exc) + _settle_failed_hermes_build(acquired_hermes_build, exc)
        raise click.ClickException(detail) from exc
    except BaseException as exc:
        if incomplete := _settle_failed_hermes_build(acquired_hermes_build, exc):
            exc.add_note(incomplete.strip())
        raise

    return LocalManagedAgentPreparedResult(
        prepared=prepared,
        memory=memory,
        runtime_root=resolved_runtime_root,
        mailbox_root=resolved_mailbox_root,
        runtime_root_detail=(
            "Selected shared runtime root from the admitted execution binding."
            if owner_binding is not None
            else describe_runtime_root_selection(explicit_root=None, env=owner_env)
        ),
        mailbox_root_detail=(
            "Selected shared mailbox root from the explicit `--mail-root` override."
            if mailbox_root is not None
            else "Selected shared mailbox root from the launch configuration."
            if explicit_mailbox_root is not None
            else describe_mailbox_root_selection(explicit_root=None, env=owner_env)
        ),
        overlay_root=project_roots.overlay_root,
        overlay_root_detail=describe_overlay_root_selection_source(
            overlay_root_source=project_roots.overlay_root_source,
            overlay_discovery_mode=project_roots.overlay_discovery_mode,
        ),
        project_overlay_bootstrapped=project_roots.created_overlay,
        overlay_bootstrap_detail=describe_overlay_bootstrap(
            created_overlay=project_roots.created_overlay
        ),
        memo_seed_application=memo_seed_application,
    )


def rebuild_managed_agent_locally(
    *,
    agent_id: str,
    agents: str,
    agent_name: str | None,
    auth: str | None,
    session_name: str | None,
    mode: RunMode | None,
    provider: str,
    working_directory: Path | None,
    tmux_selector: TmuxServerSelector | None = None,
    source_working_directory: Path | None = None,
    source_agent_def_dir: Path | None = None,
    source_project_dir: Path | None = None,
    source_env: Mapping[str, str] | None = None,
    headless_display_style: HeadlessDisplayStyle | None = None,
    headless_display_detail: HeadlessDisplayDetail | None = None,
    gateway_mode: GatewayMode | None = None,
    gateway_admin_seed: GatewayLaunchSeed | None = None,
    gateway_plugins: GatewayPluginConfiguration | None = None,
    gateway_plugin_config_overrides: dict[str, dict[str, JsonValue]] | None = None,
    gateway_access_config: GatewayDeployment | None = None,
    gateway_host: str | None = None,
    gateway_port: int | None = None,
    gateway_execution_mode: GatewayCurrentExecutionMode | None = None,
    gateway_tui_tracking_timing_overrides: GatewayTuiTrackingTimingOverridesV1 | None = None,
    mailbox_transport: str | None = None,
    mailbox_root: Path | None = None,
    mailbox_account_dir: Path | None = None,
    declared_mailboxes: MailboxesDeclarativeConfig | None = None,
    operator_prompt_mode: OperatorPromptMode | None = None,
    persistent_env_records: dict[str, str] | None = None,
    launch_profile_model_config: ModelConfig | None = None,
    direct_model_config: ModelConfig | None = None,
    launch_profile_tool_params: Mapping[str, Any] | None = None,
    direct_tool_params: Mapping[str, Any] | None = None,
    prompt_overlay_mode: str | None = None,
    prompt_overlay_text: str | None = None,
    managed_header_override: bool | None = None,
    launch_profile_managed_header_policy: ManagedHeaderPolicy | None = None,
    managed_header_section_overrides: dict[ManagedHeaderSectionName, ManagedHeaderSectionPolicy]
    | None = None,
    launch_profile_managed_header_section_policy: dict[
        ManagedHeaderSectionName, ManagedHeaderSectionPolicy
    ]
    | None = None,
    launch_profile_provenance: dict[str, Any] | None = None,
    launch_profile_memo_seed: ResolvedLaunchProfileMemoSeed | None = None,
    launch_profile_mail_notifier_appendix_text: str | None = None,
    launch_profile_registered_skill_names: tuple[str, ...] = (),
    launch_profile_private_skills: tuple[Any, ...] = (),
    launch_profile_system_skill_policy: SystemSkillSelectionPolicy | None = None,
    agent_definition_deployment: dict[str, Any] | None = None,
    instance_runtime_values: Mapping[str, Any] | None = None,
) -> LocalManagedAgentPreparedResult:
    """Re-project Houmao-managed home files onto an existing `stopped` agent's preserved home."""

    _validate_provider(provider)
    normalized_agent_id = agent_id.strip()
    if not normalized_agent_id:
        raise click.ClickException("`--agent-id` must be a non-empty managed-agent ID.")

    existing_record = load_managed_agent_record_by_agent_id(normalized_agent_id)
    if existing_record is None:
        raise click.ClickException(
            f"Managed agent `{normalized_agent_id}` was not found in the shared registry."
        )
    if existing_record.lifecycle.state != "stopped":
        if existing_record.lifecycle.state == "active":
            raise click.ClickException(
                f"Cannot rebuild active managed agent `{normalized_agent_id}`. "
                f"Stop it first with `houmao-mgr agents single --agent-id {normalized_agent_id} stop`."
            )
        raise click.ClickException(
            f"Cannot rebuild managed agent `{normalized_agent_id}` in lifecycle state "
            f"`{existing_record.lifecycle.state}`."
        )

    existing_manifest_path = Path(existing_record.runtime.manifest_path).expanduser().resolve()
    try:
        existing_handle = load_session_manifest(existing_manifest_path)
        existing_manifest = parse_session_manifest_payload(
            existing_handle.payload, source=str(existing_handle.path)
        )
        existing_brain_manifest_path = (
            Path(existing_manifest.brain_manifest_path).expanduser().resolve()
        )
        existing_brain_manifest = load_brain_manifest(existing_brain_manifest_path)
        existing_runtime_root, existing_home_id, existing_home_path = (
            _load_brain_home_identity_from_manifest(
                existing_brain_manifest, source=str(existing_brain_manifest_path)
            )
        )
    except (OSError, RuntimeError, SessionManifestError) as exc:
        raise click.ClickException(
            f"Cannot rebuild managed agent `{normalized_agent_id}`: {exc}"
        ) from exc

    if gateway_mode is not None and existing_manifest.gateway_mode != gateway_mode:
        raise click.ClickException(
            f"Cannot change gateway_mode from `{existing_manifest.gateway_mode}` to "
            f"`{gateway_mode}` during rebuild. Use "
            f"`houmao-mgr agents single --agent-id {normalized_agent_id} remove --purge` "
            "followed by `project agents create` or `project agents launch`."
        )

    resolved_working_directory = (
        working_directory.resolve()
        if working_directory is not None
        else Path(existing_manifest.launch_plan.working_directory).expanduser().resolve()
    )
    resolved_source_working_directory = (
        source_working_directory.resolve()
        if source_working_directory is not None
        else resolved_working_directory
    )
    resolved_source_agent_def_dir = (
        source_agent_def_dir.resolve() if source_agent_def_dir is not None else None
    )
    effective_source_env = dict(source_env) if source_env is not None else None
    del launch_profile_memo_seed  # Rebuild preserves existing managed memory on disk.
    resolved_backend_name = "unknown"
    memo_seed_application: LaunchProfileMemoSeedApplication | None = None
    instance_preparation: InstancePreparationResult | None = None
    private_workspace: PreparedPrivateWorkspace | None = None

    try:
        if resolved_source_agent_def_dir is None and _is_path_like_launch_selector(agents):
            selector_path = Path(agents).expanduser()
            invocation_agent_def_dir = (
                resolved_source_working_directory
                if selector_path.is_absolute()
                else resolve_effective_agent_def_dir(
                    working_directory=resolved_source_working_directory
                )
            )
            preset_path = resolve_explicit_or_named_preset_path(
                agent_def_dir=invocation_agent_def_dir,
                selector=agents,
            )
            resolved_source_agent_def_dir = resolve_preset_owner_agent_def_dir(
                preset_path=preset_path
            )
            resolved_source_working_directory = infer_launch_source_directory_from_agent_def_dir(
                agent_def_dir=resolved_source_agent_def_dir
            )
            effective_source_env = _pinned_launch_source_env()
        project_roots = ensure_project_aware_local_roots(
            cwd=resolved_source_working_directory,
            project_dir=source_project_dir,
            env=effective_source_env,
        )
        effective_agent_def_dir = (
            resolved_source_agent_def_dir
            if resolved_source_agent_def_dir is not None
            else _materialize_source_agent_def_dir(project_roots=project_roots)
        )
        owner_env = os.environ if effective_source_env is None else effective_source_env
        owner_binding = current_execution_binding()
        resolved_runtime_root = resolve_runtime_root(
            explicit_root=owner_binding.runtime_root if owner_binding is not None else None,
            env=owner_env,
            default_root=project_roots.runtime_root,
        )
        shared_runtime_root = (
            resolved_runtime_root
            if owner_binding is not None
            or owner_env.get(HOUMAO_GLOBAL_RUNTIME_DIR_ENV_VAR, "").strip()
            else None
        )
        if existing_runtime_root != resolved_runtime_root:
            raise RuntimeError(
                "Managed agent rebuild requires matching runtime roots. Existing agent "
                f"`{normalized_agent_id}` uses runtime root `{existing_runtime_root}`, "
                f"but this rebuild resolved `{resolved_runtime_root}`."
            )
        if not existing_home_path.exists():
            raise RuntimeError(
                f"Cannot rebuild managed agent `{normalized_agent_id}` because its preserved "
                f"home `{existing_home_path}` is missing."
            )
        target = resolve_native_launch_target(
            selector=agents,
            provider=provider,
            working_directory=resolved_working_directory,
            agent_def_dir=effective_agent_def_dir,
        )
        if existing_record.identity.tool != target.preset.tool:
            raise RuntimeError(
                "Managed agent rebuild requires the same CLI tool family. Existing agent "
                f"`{normalized_agent_id}` uses tool `{existing_record.identity.tool}`, "
                f"but this rebuild resolved `{target.preset.tool}`."
            )
        effective_mailboxes = declared_mailboxes or target.preset.mailboxes
        explicit_mailbox_root = mailbox_root
        if explicit_mailbox_root is None and effective_mailboxes is not None:
            offline = effective_mailboxes.offline
            if offline is not None and offline.filesystem_root is not None:
                explicit_mailbox_root = resolved_runtime_root / offline.filesystem_root
        resolved_mailbox_root = resolve_mailbox_root(
            explicit_root=explicit_mailbox_root,
            env=owner_env,
            default_root=project_roots.mailbox_root,
        )
        shared_mailbox_root = (
            resolved_mailbox_root
            if explicit_mailbox_root is not None
            or owner_env.get(HOUMAO_GLOBAL_MAILBOX_DIR_ENV_VAR, "").strip()
            else None
        )
        effective_mode = mode if mode is not None else existing_manifest.mode
        selection = resolve_run_mode(
            target.tool, mode=effective_mode, entrypoint="project", env=owner_env
        )
        prepared_hermes = None
        if selection.tool == "hermes":
            try:
                prepared_hermes = load_prepared_hermes_installation(owner=owner_binding)
            except (OSError, ValueError) as exc:
                raise click.ClickException(str(exc)) from exc
            profile_owner = owner_binding or observed_local_binding(
                working_directory=resolved_working_directory,
                runtime_root=resolved_runtime_root,
                registry_root=resolve_registry_root(),
                tmux_socket=None,
            )
            require_hermes_installation_context(prepared_hermes.root, profile_owner.context_id)
            profile = existing_manifest.launch_plan.hermes_profile
            expected_link = project_roots.runtime_root / "homes" / existing_home_id
            if (
                profile is None
                or profile.prepared_root != prepared_hermes.root
                or profile.installation_build != prepared_hermes.evidence.build
                or profile.executable != Path(prepared_hermes.executable)
                or profile.context_id != profile_owner.context_id
                or profile.project_home_link != expected_link
            ):
                raise RuntimeError("The retained Hermes profile differs from the selected owner.")
            require_hermes_profile_home(profile, allow_missing_link=True)
        resolved_backend = selection.backend
        resolved_backend_name = resolved_backend
        effective_skill_names = _merge_launch_skill_names(
            target.preset.skills,
            launch_profile_registered_skill_names,
        )
        private_skill_projections = _coerce_private_skill_projections(launch_profile_private_skills)
        effective_launch_profile_provenance = _with_launch_profile_skill_provenance(
            launch_profile_provenance=launch_profile_provenance,
            registered_skill_names=launch_profile_registered_skill_names,
            private_skill_projections=private_skill_projections,
            effective_skill_names=effective_skill_names,
        )
        effective_persistent_env_records = dict(target.preset.launch_env_records or {})
        if persistent_env_records is not None:
            effective_persistent_env_records.update(dict(persistent_env_records))
        managed_header_decision = resolve_managed_prompt_header_decision(
            launch_override=managed_header_override,
            stored_policy=launch_profile_managed_header_policy,
        )
        managed_header_section_decisions = resolve_managed_prompt_header_section_decisions(
            launch_overrides=managed_header_section_overrides,
            stored_policy=launch_profile_managed_header_section_policy,
        )
        resolved_agent_name = agent_name or existing_record.agent_name
        managed_launch_identity = resolve_managed_launch_identity(
            tool=target.preset.tool,
            role_name=target.role_name,
            requested_agent_name=resolved_agent_name,
            requested_agent_id=existing_record.agent_id,
            requested_agent_id_mode=None,
        )
        memory = resolve_agent_memory(
            overlay_root=project_roots.overlay_root,
            agent_id=managed_launch_identity.agent_id,
        )
        gateway_capabilities = gateway_backend_capabilities(resolved_backend)
        if (
            not gateway_capabilities.manager_launch_timings
            and gateway_tui_tracking_timing_overrides is not None
            and gateway_tui_tracking_timing_overrides.has_values()
        ):
            raise click.ClickException(
                "Hermes TUI uses native readiness and does not support parser timing overrides."
                if resolved_backend == "hermes_tui"
                else (
                    f"Structured TUI backend `{resolved_backend}` uses native readiness "
                    "and does not support parser timing overrides."
                )
                if gateway_capabilities.structured_tui
                else "Gateway TUI timing overrides require a terminal native surface."
            )
        build_request = BuildRequest(
            agent_def_dir=target.agent_def_dir,
            runtime_root=resolved_runtime_root,
            hermes_project_homes_dir=project_roots.runtime_root / "homes",
            tool=target.preset.tool,
            skills=effective_skill_names,
            private_skills=private_skill_projections,
            setup=target.preset.setup,
            auth=auth or target.preset.auth,
            preset_path=target.preset_path,
            preset_launch_overrides=target.preset.launch_overrides,
            preset_tool_params=target.preset.tool_params,
            launch_profile_tool_params=launch_profile_tool_params,
            direct_tool_params=direct_tool_params,
            preset_model_config=getattr(target.preset, "launch_model_config", None),
            launch_profile_model_config=launch_profile_model_config,
            direct_model_config=direct_model_config,
            source_system_skill_policy=getattr(
                target.preset,
                "launch_system_skill_policy",
                None,
            ),
            launch_profile_system_skill_policy=launch_profile_system_skill_policy,
            operator_prompt_mode=operator_prompt_mode or target.preset.operator_prompt_mode,
            persistent_env_records=effective_persistent_env_records,
            mailboxes=effective_mailboxes,
            extra=target.preset.extra,
            agent_name=managed_launch_identity.agent_name,
            agent_id=managed_launch_identity.agent_id,
            home_id=existing_home_id,
            reuse_home=True,
        )
        validated_inputs = validate_brain_inputs(
            build_request,
            backend=launch_surface_for_backend(resolved_backend),
            launch_env_overrides={},
            check_policy_version=False,
        )
        _validate_backend_launch_versions(
            tool=selection.tool,
            backend=resolved_backend,
            validated_inputs=validated_inputs,
        )
        resolved_tmux_server = None
        if tmux_selector is not None:
            try:
                resolved_tmux_server = resolve_tmux_server(
                    tmux_selector, execution_binding=owner_binding, environment=owner_env
                )
            except (OSError, TmuxCommandError, ValueError) as exc:
                raise ManagedTmuxPreflightError(str(exc)) from None
        effective_role_prompt = target.role_prompt
        if agent_definition_deployment is not None:
            contract_path = Path(
                str(agent_definition_deployment["instance_contract_path"])
            ).resolve()
            instance_contract_digest = str(agent_definition_deployment["instance_contract_digest"])
            instance_contract = load_instance_contract(
                contract_path,
                expected_digest=instance_contract_digest,
            )
            instance_preparation = prepare_instance_state(
                state_db=memory.state_db,
                agent_id=managed_launch_identity.agent_id,
                deployment_id=str(agent_definition_deployment["deployment_id"]),
                instance_contract_digest=instance_contract_digest,
                contract=instance_contract,
                launch_values=instance_runtime_values or {},
            )
            if bool(agent_definition_deployment.get("private_workspace_enabled", False)):
                private_workspace = prepare_private_workspace(
                    project_root=project_roots.overlay_root.parent,
                    agent_id=managed_launch_identity.agent_id,
                    deployment_id=str(agent_definition_deployment["deployment_id"]),
                    definition_id=str(agent_definition_deployment["definition_id"]),
                    contract=instance_contract.private_workspace,
                    enabled=True,
                    workdir_mode=cast(
                        Literal["project-root", "private-root"],
                        str(
                            agent_definition_deployment.get(
                                "workspace_workdir_mode", "project-root"
                            )
                        ),
                    ),
                    state_store=InstanceStateStore(instance_preparation.state_db),
                )
                assert private_workspace is not None
                resolved_working_directory = private_workspace.execution_workdir
            effective_role_prompt = render_instance_snapshot(
                effective_role_prompt,
                instance_preparation.variable_snapshot,
            )
        prompt_payload = compose_managed_launch_prompt_payload(
            base_prompt=effective_role_prompt,
            overlay_mode=prompt_overlay_mode,
            overlay_text=prompt_overlay_text,
            managed_header_enabled=managed_header_decision.enabled,
            agent_name=managed_launch_identity.agent_name,
            agent_id=managed_launch_identity.agent_id,
            memo_file=str(memory.memo_file),
            managed_header_section_decisions=managed_header_section_decisions,
        )
        final_build_request = replace(
            build_request,
            validated_inputs=validated_inputs,
            role_prompt_override=prompt_payload.prompt,
            managed_prompt_header=managed_prompt_header_metadata(
                decision=managed_header_decision,
                identity=managed_launch_identity,
                section_decisions=managed_header_section_decisions,
            ),
            houmao_system_prompt_layout=prompt_payload.layout,
            launch_profile_provenance=effective_launch_profile_provenance,
        )
        prepared = rebuild_stopped_session(
            agent_id=existing_record.agent_id,
            brain_build_request=final_build_request,
            agent_def_dir=target.agent_def_dir,
            role_name=target.role_name,
            runtime_root=resolved_runtime_root,
            project_overlay_dir=project_roots.overlay_root,
            shared_runtime_root=shared_runtime_root,
            shared_mailbox_root=shared_mailbox_root,
            private_workspace_root=private_workspace.root
            if private_workspace is not None
            else None,
            memory_paths=memory,
            backend=resolved_backend,
            mode=selection.mode,
            working_directory=resolved_working_directory,
            agent_name=managed_launch_identity.agent_name,
            tmux_session_name=session_name,
            resolved_tmux_server=resolved_tmux_server,
            gateway_mode=gateway_mode,
            gateway_admin_seed=gateway_admin_seed,
            gateway_plugins=gateway_plugins,
            gateway_plugin_config_overrides=gateway_plugin_config_overrides,
            gateway_access_config=gateway_access_config,
            gateway_host=gateway_host,
            gateway_port=gateway_port,
            gateway_execution_mode_override=gateway_execution_mode,
            gateway_tui_tracking_timing_overrides=gateway_tui_tracking_timing_overrides,
            mail_notifier_appendix_text=(
                launch_profile_mail_notifier_appendix_text
                if existing_manifest.gateway_mode == "managed"
                else None
            ),
            mailbox_transport=mailbox_transport,
            mailbox_root=resolved_mailbox_root,
            mailbox_account_dir=mailbox_account_dir,
            headless_display_style=(
                headless_display_style if selection.mode == "headless" else None
            ),
            headless_display_detail=(
                headless_display_detail if selection.mode == "headless" else None
            ),
        )
    except LaunchPolicyResolutionError as exc:
        raise click.ClickException(
            _format_launch_policy_resolution_error(
                runtime_backend=resolved_backend_name,
                error=exc,
            )
        ) from exc
    except (
        OSError,
        LaunchPlanError,
        RuntimeError,
        SessionManifestError,
        ValueError,
    ) as exc:
        if instance_preparation is not None:
            try:
                InstanceStateStore(instance_preparation.state_db).set_launch_state(
                    instance_preparation.attempt_id,
                    "failed",
                    error=str(exc),
                )
            except (OSError, ValueError):
                pass
        raise click.ClickException(str(exc)) from exc

    return LocalManagedAgentPreparedResult(
        prepared=prepared,
        memory=memory,
        runtime_root=resolved_runtime_root,
        mailbox_root=resolved_mailbox_root,
        runtime_root_detail=(
            "Selected shared runtime root from the admitted execution binding."
            if owner_binding is not None
            else describe_runtime_root_selection(explicit_root=None, env=owner_env)
        ),
        mailbox_root_detail=(
            "Selected shared mailbox root from the explicit `--mail-root` override."
            if mailbox_root is not None
            else "Selected shared mailbox root from the launch configuration."
            if explicit_mailbox_root is not None
            else describe_mailbox_root_selection(explicit_root=None, env=owner_env)
        ),
        overlay_root=project_roots.overlay_root,
        overlay_root_detail=describe_overlay_root_selection_source(
            overlay_root_source=project_roots.overlay_root_source,
            overlay_discovery_mode=project_roots.overlay_discovery_mode,
        ),
        project_overlay_bootstrapped=project_roots.created_overlay,
        overlay_bootstrap_detail=describe_overlay_bootstrap(
            created_overlay=project_roots.created_overlay
        ),
        memo_seed_application=memo_seed_application,
    )


def build_local_prepared_completion(
    *,
    prepared_result: LocalManagedAgentPreparedResult,
    agent_name: str | None = None,
) -> LocalManagedAgentLaunchCompletion:
    """Describe one non-starting `create` or `rebuild` result without live attach handoff."""

    prepared = prepared_result.prepared
    handle = load_session_manifest(prepared.manifest_path)
    manifest = parse_session_manifest_payload(handle.payload, source=str(handle.path))
    memory = prepared_result.memory
    status = (
        "Managed agent rebuilt" if prepared.stop_reason == "rebuilt" else "Managed agent created"
    )
    payload: dict[str, Any] = {
        "status": status,
        "agent_name": prepared.agent_name or agent_name,
        "agent_id": prepared.agent_id,
        "tool": manifest.tool,
        "mode": manifest.mode,
        "gateway_mode": manifest.gateway_mode,
        "backend": manifest.backend,
        "lifecycle_state": prepared.lifecycle_state,
        "stop_reason": prepared.stop_reason,
        "has_started": prepared.has_started,
        "native_surface": None,
        "home_path": str(prepared.home_path),
        "manifest_path": str(prepared.manifest_path),
        "session_root": str(prepared.session_root),
        "tmux_session_name": prepared.tmux_session_name,
        "runtime_root": str(prepared_result.runtime_root),
        "runtime_root_detail": prepared_result.runtime_root_detail,
        "memory_root": str(memory.memory_root),
        "memo_file": str(memory.memo_file),
        "pages_dir": str(memory.pages_dir),
        "mailbox_root": str(prepared_result.mailbox_root),
        "mailbox_root_detail": prepared_result.mailbox_root_detail,
        "overlay_root": str(prepared_result.overlay_root),
        "overlay_root_detail": prepared_result.overlay_root_detail,
        "project_overlay_bootstrapped": prepared_result.project_overlay_bootstrapped,
        "overlay_bootstrap_detail": prepared_result.overlay_bootstrap_detail,
        "next_step": f"houmao-mgr agents single --agent-id {prepared.agent_id} start",
    }
    if prepared_result.memo_seed_application is not None:
        payload["memo_seed"] = prepared_result.memo_seed_application.to_payload()
    if prepared.gateway_desired_config_path is not None:
        payload["gateway_desired_config_path"] = str(prepared.gateway_desired_config_path)
    if manifest.gateway_mode == "bare":
        payload["gateway_detail"] = (
            "Bare session with same-host control. Gateway authorization, queues, and CCCC require a gatewayed launch."
        )
    warnings = [
        item.strip()
        for item in (*prepared.agent_identity_warnings, *prepared.startup_warnings)
        if isinstance(item, str) and item.strip()
    ]
    if not warnings and is_legacy_codex_tui_backend(manifest.tool, manifest.backend):
        warnings.append(CODEX_LEGACY_TUI_TRACKING_WARNING)
    if warnings:
        payload["warnings"] = list(dict.fromkeys(warnings))
    return LocalManagedAgentLaunchCompletion(manifest=manifest, payload=payload)


def build_local_launch_completion(
    *,
    launch_result: LocalManagedAgentLaunchResult,
    agent_name: str | None,
    session_name: str | None,
) -> LocalManagedAgentLaunchCompletion:
    """Read the saved runtime and describe its verified native interface."""

    controller = launch_result.controller
    handle = load_session_manifest(controller.manifest_path)
    manifest = parse_session_manifest_payload(handle.payload, source=str(handle.path))
    surface = manifest.native_surface
    memory = launch_result.memory
    payload = {
        "status": "Managed agent launch complete",
        "agent_name": controller.agent_identity or agent_name,
        "agent_id": controller.agent_id or "unknown",
        "tool": manifest.tool,
        "mode": manifest.mode,
        "gateway_mode": manifest.gateway_mode,
        "backend": manifest.backend,
        "native_surface": surface.model_dump(mode="json") if surface is not None else None,
        "tmux_session_name": controller.tmux_session_name or session_name or "unknown",
        "manifest_path": str(controller.manifest_path),
        "runtime_root": str(launch_result.runtime_root),
        "runtime_root_detail": launch_result.runtime_root_detail,
        "memory_root": str(memory.memory_root),
        "memo_file": str(memory.memo_file),
        "pages_dir": str(memory.pages_dir),
        "mailbox_root": str(launch_result.mailbox_root),
        "mailbox_root_detail": launch_result.mailbox_root_detail,
        "overlay_root": str(launch_result.overlay_root),
        "overlay_root_detail": launch_result.overlay_root_detail,
        "project_overlay_bootstrapped": launch_result.project_overlay_bootstrapped,
        "overlay_bootstrap_detail": launch_result.overlay_bootstrap_detail,
    }
    if launch_result.memo_seed_application is not None:
        payload["memo_seed"] = launch_result.memo_seed_application.to_payload()
    gateway_host = getattr(controller, "gateway_host", None)
    if gateway_host is not None:
        payload["gateway_host"] = gateway_host
    gateway_port = getattr(controller, "gateway_port", None)
    if gateway_port is not None:
        payload["gateway_port"] = gateway_port
    gateway_status = None
    gateway_status_loader = getattr(controller, "gateway_status", None)
    if gateway_host is not None and gateway_port is not None and callable(gateway_status_loader):
        try:
            gateway_status = gateway_status_loader()
        except (click.ClickException, RuntimeError, SessionManifestError):
            gateway_status = None
    if gateway_status is not None:
        payload["gateway_execution_mode"] = gateway_status.execution_mode
        if gateway_status.gateway_tmux_window_index is not None:
            payload["gateway_tmux_window_index"] = gateway_status.gateway_tmux_window_index
    if manifest.gateway_mode == "bare":
        payload["gateway_detail"] = (
            "Bare session with same-host control. Gateway authorization, queues, and CCCC require a gatewayed launch."
        )

    socket_path = manifest.tmux.socket_path if manifest.tmux is not None else None
    allow_start = manifest.tmux is None or manifest.tmux.server_allow_start is not False
    if isinstance(surface, TerminalNativeSurfaceV1):
        payload["terminal_handoff"] = "skipped_non_interactive"
        command = ["tmux", "-S", socket_path] if socket_path else ["tmux"]
        if not allow_start:
            command.append("-N")
        payload["attach_command"] = shell_join(
            [*command, "attach-session", "-t", surface.tmux_session_name]
        )
    elif isinstance(surface, WebNativeSurfaceV1):
        payload["browser_origin"] = surface.origin
        payload["native_session_id"] = surface.native_session_id
    else:
        payload["control_command"] = f"houmao-mgr agents single --agent-id {manifest.agent_id}"

    raw_warnings = getattr(controller, "startup_warnings", ())
    warnings = [
        item.strip()
        for item in (raw_warnings if isinstance(raw_warnings, (tuple, list)) else ())
        if isinstance(item, str) and item.strip()
    ]
    if not warnings and is_legacy_codex_tui_backend(manifest.tool, manifest.backend):
        warnings.append(CODEX_LEGACY_TUI_TRACKING_WARNING)
    if warnings:
        payload["warnings"] = list(dict.fromkeys(warnings))

    return LocalManagedAgentLaunchCompletion(manifest=manifest, payload=payload)


def render_local_launch_completion(*, completion: LocalManagedAgentLaunchCompletion) -> None:
    """Print a create, rebuild, or launch result; hand off to terminal only on live launch."""

    manifest = completion.manifest
    payload = dict(completion.payload)
    raw_warnings = payload.get("warnings")
    if isinstance(raw_warnings, list):
        for warning in raw_warnings:
            if isinstance(warning, str) and warning.strip():
                click.echo(f"Warning: {warning.strip()}", err=True)
    surface = manifest.native_surface
    is_stopped = payload.get("lifecycle_state") == "stopped"
    terminal_handoff = (
        not is_stopped
        and isinstance(surface, TerminalNativeSurfaceV1)
        and _caller_has_interactive_terminal()
    )
    if terminal_handoff:
        payload["terminal_handoff"] = "attach"
    emit(
        payload,
        plain_renderer=render_launch_completion_plain,
        fancy_renderer=render_launch_completion_fancy,
    )
    if terminal_handoff and isinstance(surface, TerminalNativeSurfaceV1):
        socket_path = manifest.tmux.socket_path if manifest.tmux is not None else None
        allow_start = manifest.tmux is None or manifest.tmux.server_allow_start is not False
        try:
            with tmux_server_scope(socket_path, allow_start=allow_start):
                attach_tmux_session_shared(session_name=surface.tmux_session_name)
        except RuntimeError as exc:
            raise click.ClickException(
                f"Managed agent launch succeeded, but tmux handoff failed: {exc}"
            ) from exc


def emit_local_launch_completion(
    *,
    launch_result: LocalManagedAgentLaunchResult,
    agent_name: str | None,
    session_name: str | None,
) -> None:
    """Render completion of a local native launch."""

    render_local_launch_completion(
        completion=build_local_launch_completion(
            launch_result=launch_result, agent_name=agent_name, session_name=session_name
        )
    )


@click.group(name="agents")
def agents_group() -> None:
    """Managed-agent operations split by global, single, self, and external scope."""


@click.group(name="global")
def agents_global_group() -> None:
    """Zero-or-many local managed-agent registry and fleet operations."""


@click.group(name="single")
@click.option(
    "--agent-id",
    default=None,
    help="Authoritative managed-agent ID. Choose one of --agent-id or --agent-name.",
)
@click.option(
    "--agent-name",
    default=None,
    help="Raw creation-time friendly managed-agent name. Do not include the `HOUMAO-` prefix.",
)
@click.option(
    "--target-tmux-session",
    default=None,
    help="Exact registry tmux alias for a local gateway command.",
)
@click.pass_context
def agents_single_group(
    ctx: click.Context,
    agent_id: str | None,
    agent_name: str | None,
    target_tmux_session: str | None,
) -> None:
    """Operations for exactly one explicitly selected local managed agent."""

    if target_tmux_session is not None:
        if ctx.invoked_subcommand != "gateway":
            raise SelectorUsageError(
                "`--target-tmux-session` requires a gateway command.", "--target-tmux-session"
            )
        if agent_id is not None or agent_name is not None:
            raise SelectorUsageError(
                "Use exactly one of `--agent-id`, `--agent-name`, or `--target-tmux-session`.",
                "--agent-id",
                "--agent-name",
                "--target-tmux-session",
            )
    selected_agent_id, selected_agent_name = resolve_managed_agent_selector(
        agent_id=agent_id,
        agent_name=agent_name,
        allow_missing=target_tmux_session is not None,
    )
    set_managed_agent_scope_context(
        ctx=ctx,
        scope_context=ManagedAgentScopeContext(
            scope="single",
            agent_id=selected_agent_id,
            agent_name=selected_agent_name,
            target_tmux_session=target_tmux_session,
        ),
    )


@click.group(name="self")
@click.pass_context
def agents_self_group(ctx: click.Context) -> None:
    """Operations for the caller's verified managed runtime.

    For selected-agent start, stop, restart, or remove, use
    `houmao-mgr agents single --agent-id <id> ...`.
    """

    set_managed_agent_scope_context(
        ctx=ctx,
        scope_context=ManagedAgentScopeContext(scope="self"),
    )


@agents_self_group.command(name="capabilities")
@click.option("--limit", type=click.IntRange(1, 100), default=50, show_default=True)
@click.option("--cursor", help="Continue a page from this caller and gateway.")
def self_capabilities(limit: int, cursor: str | None) -> None:
    """List authorized live operations, or the local operations of a bare session."""

    manifest = resolve_self_manifest()
    if manifest.payload.gateway_mode == "bare":
        emit(
            {
                "gateway_mode": "bare",
                "operations": [
                    {
                        "operation_id": op.operation_id,
                        "command": op.example,
                        "placement": op.placement,
                    }
                    for op in bare_commands()
                ],
                "unavailable": [
                    "chat",
                    "cccc-mail",
                    "inbound work",
                    "files",
                    "memory",
                    "reminders",
                    "mail-notifier",
                ],
                "next_cursor": None,
            }
        )
        return
    from houmao.srv_ctrl.commands.managed_agents import _require_live_gateway_client_for_controller

    client = _require_live_gateway_client_for_controller(manifest)
    emit(client.capabilities(limit=limit, cursor=cursor))


@agents_self_group.command(name="usage")
@click.option("--after", help="Continue after this usage observation.")
@click.option("--limit", type=click.IntRange(1, 100), default=100, show_default=True)
def self_usage(after: str | None, limit: int) -> None:
    """Inspect model usage recorded by this agent's gateway."""

    from houmao.srv_ctrl.commands.managed_agents import _require_live_gateway_client_for_controller

    client = _require_live_gateway_client_for_controller(resolve_self_manifest())
    emit(client.get_usage(after=after, limit=limit))


@agents_self_group.command(name="identity")
def self_identity_agent_command() -> None:
    """Show the current managed agent's verified manifest identity."""

    try:
        manifest = resolve_self_manifest()
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    emit(identity_from_manifest(manifest.path, manifest.payload))


def _surface_state_legacy_codex_warning(payload: Any) -> Any:
    """Surface legacy Codex deprecation diagnostics to stderr without duplicating logs."""

    if not isinstance(payload, HoumaoManagedAgentStateResponse):
        return payload
    backend = payload.identity.backend
    if backend is None or not is_legacy_codex_tui_backend(payload.identity.tool, backend):
        return payload
    existing = next(
        (
            item.message.strip()
            for item in payload.diagnostics
            if item.kind == "codex_legacy_tui_tracking_deprecated" and item.message.strip()
        ),
        None,
    )
    if existing is not None:
        click.echo(f"Warning: {existing}", err=True)
        return payload
    warning = emit_codex_legacy_tui_tracking_warning(context="managed agent state inspection")
    click.echo(f"Warning: {warning}", err=True)
    return payload.model_copy(
        update={
            "diagnostics": [
                *payload.diagnostics,
                HoumaoErrorDetail(
                    kind="codex_legacy_tui_tracking_deprecated",
                    message=warning,
                ),
            ]
        }
    )


def _collect_core_controller_warnings(
    controller: object, *, extra: str | None = None
) -> tuple[str, ...]:
    """Collect and drain distinct startup and operation warnings from one controller."""

    warnings: list[str] = []
    if isinstance(extra, str) and extra.strip():
        warnings.append(extra.strip())
    raw_startup = getattr(controller, "startup_warnings", ())
    if isinstance(raw_startup, (tuple, list)):
        warnings.extend(
            item.strip() for item in raw_startup if isinstance(item, str) and item.strip()
        )
    consume = getattr(controller, "consume_operation_warnings", None)
    if callable(consume):
        raw_ops = consume()
        if isinstance(raw_ops, (tuple, list)):
            warnings.extend(
                item.strip() for item in raw_ops if isinstance(item, str) and item.strip()
            )
    deduped: list[str] = []
    seen: set[str] = set()
    for text in warnings:
        key = (
            CODEX_LEGACY_TUI_TRACKING_WARNING
            if text.startswith(CODEX_LEGACY_TUI_TRACKING_WARNING)
            else text
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(text)
    return tuple(deduped)


@agents_self_group.command(name="state")
def self_state_agent_command() -> None:
    """Show current agent state. After gateway loss, inspect recorded evidence. Bare sessions report local state."""

    target = resolve_current_session_managed_agent_target()
    emit(
        _surface_state_legacy_codex_warning(managed_agent_state_payload(target)),
        plain_renderer=render_agent_state_plain,
        fancy_renderer=render_agent_state_fancy,
    )


@agents_self_group.command(name="prompt")
@click.option(
    "--prompt",
    default=None,
    help="Prompt text to submit. If omitted, piped stdin is used.",
)
@click.option(
    "--model",
    default=None,
    help="Request-scoped headless execution model override.",
)
@click.option(
    "--reasoning-level",
    type=click.IntRange(min=0),
    default=None,
    help="Request-scoped headless tool/model-specific reasoning preset index override (>=0).",
)
def self_prompt_agent_command(
    prompt: str | None,
    model: str | None,
    reasoning_level: int | None,
) -> None:
    """Submit the default prompt path to the current managed tmux session."""

    target = resolve_current_session_managed_agent_target()
    emit(
        prompt_managed_agent(
            target,
            prompt=resolve_prompt_text(prompt=prompt),
            model=model,
            reasoning_level=reasoning_level,
        )
    )


@agents_self_group.command(name="interrupt")
@click.option(
    "--pause-reminders/--no-pause-reminders",
    default=True,
    show_default=True,
    help=(
        "Pause unpaused gateway-owned in-memory reminders before cancellation settles "
        "(default: pause)."
    ),
)
def self_interrupt_agent_command(pause_reminders: bool) -> None:
    """Interrupt the current managed tmux session."""

    target = resolve_current_session_managed_agent_target()
    emit(interrupt_managed_agent(target, pause_reminders=pause_reminders))


@agents_self_group.command(name="restart")
@click.option(
    "--full",
    is_flag=True,
    help="Replace the body and allocate a fresh generation and self-signing key.",
)
@click.option(
    "--chat-session-mode",
    type=click.Choice(_RELAUNCH_CHAT_SESSION_MODES),
    default=None,
    help=(
        "Provider chat-session policy for this restart: new, tool_last_or_new, or exact. "
        "Omitting the flag uses the launch-profile restart policy when present, otherwise new."
    ),
)
@click.option(
    "--chat-session-id",
    default=None,
    help="Provider chat-session id to resume when --chat-session-mode exact is selected.",
)
def self_restart_agent_command(
    full: bool,
    chat_session_mode: str | None,
    chat_session_id: str | None,
) -> None:
    """Refresh the active tmux-backed surface for the current managed session."""

    chat_session = _resolve_relaunch_chat_session_selection_or_click(
        mode=chat_session_mode,
        session_id=chat_session_id,
    )
    _emit_current_session_restart(chat_session, full=full)


def _emit_current_session_restart(
    selection: RelaunchChatSessionSelection | None, *, full: bool = False
) -> None:
    """Restart the verified active current session using saved launch authority."""

    target = resolve_current_session_managed_agent_target()
    controller = _require_live_local_controller(target, operation="restart the current agent")
    legacy_warning: str | None = None
    launch_plan = getattr(controller, "launch_plan", None)
    plan_tool = getattr(launch_plan, "tool", None)
    plan_backend = getattr(launch_plan, "backend", None)
    if isinstance(plan_tool, str) and isinstance(plan_backend, str):
        try:
            legacy_warning = ensure_legacy_codex_relaunch_allowed(
                plan_tool,
                cast(BackendKind, plan_backend),
            )
        except SessionManifestError as exc:
            raise click.ClickException(str(exc)) from exc
    try:
        result = (
            controller.restart(chat_session=selection, full=full)
            if selection is not None or full
            else controller.restart()
        )
    except SessionManifestError as exc:
        raise click.ClickException(str(exc)) from exc
    warnings = _collect_core_controller_warnings(controller, extra=legacy_warning)
    for warning in warnings:
        click.echo(f"Warning: {warning}", err=True)
    payload: dict[str, Any] = {
        "success": result.status == "ok",
        "tracked_agent_id": (
            controller.agent_id or controller.agent_identity or controller.manifest_path.parent.name
        ),
        "detail": result.detail,
    }
    if warnings:
        payload["warnings"] = list(warnings)
    emit(payload)


@agents_group.command(name="list")
@pair_port_option()
@click.option(
    "--state",
    "lifecycle_state",
    type=click.Choice(("active", "stopped", "retired", "all")),
    default="active",
    show_default=True,
    help="Filter local registry-backed results by lifecycle state. Use `all` to include every lifecycle state.",
)
def list_agents_command(port: int | None, lifecycle_state: str) -> None:
    """List managed agents from the shared registry, optionally enriched by the server."""

    payload = (
        list_managed_agents(port=port)
        if lifecycle_state == "active"
        else list_managed_agents(port=port, lifecycle_state=cast(Any, lifecycle_state))
    )
    emit(
        payload,
        plain_renderer=render_agent_list_plain,
        fancy_renderer=render_agent_list_fancy,
    )


@agents_group.command(name="state")
@pair_port_option()
@managed_agent_selector_options
def state_agent_command(port: int | None, agent_id: str | None, agent_name: str | None) -> None:
    """Show the operational managed-agent summary view."""

    target = resolve_managed_agent_target(
        agent_id=agent_id, agent_name=agent_name, port=port, include_inactive=True
    )
    emit(
        _surface_state_legacy_codex_warning(managed_agent_state_payload(target)),
        plain_renderer=lambda payload: render_agent_state_plain(
            payload, owner_policy=managed_agent_state_policy_summary(target)
        ),
        fancy_renderer=lambda payload: render_agent_state_fancy(
            payload, owner_policy=managed_agent_state_policy_summary(target)
        ),
    )


def _common_check_succeeded(observation: CommonPluginObservationV1) -> bool:
    """Require confirmed common freshness and settled native readiness."""

    return (
        observation.freshness == "current"
        and observation.coverage_complete
        and observation.native_ready
        and observation.native_settled
    )


def _native_refresh_succeeded(result: NativeRefreshResultV1) -> bool:
    """Accept confirmed current scope or complete qualified future consumption."""

    if not result.native_ready or not result.native_settled:
        return False
    if result.outcome in {"already_current", "refreshed"}:
        return _common_check_succeeded(result.observation)
    if result.outcome != "automatic" or not result.observation.automatic:
        return False
    required = [item for item in result.observation.resources if item.required]
    return (
        result.observation.native_ready
        and result.observation.native_settled
        and {item.kind for item in required} == {"skills", "mcp"}
        and all(
            item.supported
            and (
                item.boundary in {"next_step", "next_turn", "next_load"}
                or (item.freshness == "current" and item.complete)
            )
            for item in required
        )
    )


def _finite_refresh_timeout(ctx: click.Context, param: click.Parameter, value: float) -> float:
    """Reject NaN before resolving authority or issuing a native request."""

    if not math.isfinite(value):
        raise click.BadParameter("must be finite", ctx=ctx, param=param)
    return value


@agents_group.command(name="home")
@pair_port_option()
@managed_agent_selector_options
def native_home_agent_command(
    port: int | None, agent_id: str | None, agent_name: str | None
) -> None:
    """Show the active agent's native home without rebuilding its material."""

    target = resolve_managed_agent_target(agent_id=agent_id, agent_name=agent_name, port=port)
    emit(
        managed_agent_native_home(target),
        plain_renderer=_render_native_home_plain,
    )


def _render_native_home_plain(payload: object) -> None:
    """Qualify foreign native homes in plain output as well as structured output."""

    home = cast(dict[str, Any], payload)
    context_id = home.get("identity", {}).get("execution_context_id")
    prefix = f"{context_id}:" if context_id else ""
    click.echo(f"{prefix}{home['home_dir']}")


@agents_group.command(name="refresh")
@click.option(
    "--check", "check_only", is_flag=True, help="Inspect common freshness without reload."
)
@click.option(
    "--timeout-seconds",
    type=click.FloatRange(min=0.0, max=120.0, min_open=True),
    default=30.0,
    show_default=True,
    callback=_finite_refresh_timeout,
    help="Bound one native refresh operation; refresh never restarts the agent.",
)
@pair_port_option()
@managed_agent_selector_options
def refresh_agent_command(
    port: int | None,
    agent_id: str | None,
    agent_name: str | None,
    check_only: bool,
    timeout_seconds: float,
) -> None:
    """Observe skills/MCP, then use qualified automatic behavior or native refresh."""

    target = resolve_managed_agent_target(agent_id=agent_id, agent_name=agent_name, port=port)
    if check_only:
        observation = managed_agent_common_plugin_state(target)
        emit(observation)
        succeeded = _common_check_succeeded(observation)
    else:
        result = refresh_managed_agent(target, timeout_seconds=timeout_seconds)
        emit(result)
        succeeded = _native_refresh_succeeded(result)
    if not succeeded:
        raise click.exceptions.Exit(1)


@agents_group.command(name="prompt")
@click.option(
    "--prompt",
    default=None,
    help="Prompt text to submit. If omitted, piped stdin is used.",
)
@click.option(
    "--model",
    default=None,
    help="Request-scoped headless execution model override.",
)
@click.option(
    "--reasoning-level",
    type=click.IntRange(min=0),
    default=None,
    help="Request-scoped headless tool/model-specific reasoning preset index override (>=0).",
)
@pair_port_option(help_text="Houmao server port override; skips registry discovery when set.")
@managed_agent_selector_options
def prompt_agent_command(
    port: int | None,
    prompt: str | None,
    model: str | None,
    reasoning_level: int | None,
    agent_id: str | None,
    agent_name: str | None,
) -> None:
    """Submit the default prompt path for one managed agent."""

    target = resolve_managed_agent_target(agent_id=agent_id, agent_name=agent_name, port=port)
    emit(
        prompt_managed_agent(
            target,
            prompt=resolve_prompt_text(prompt=prompt),
            model=model,
            reasoning_level=reasoning_level,
        )
    )


@agents_group.command(name="interrupt")
@click.option(
    "--pause-reminders/--no-pause-reminders",
    default=True,
    show_default=True,
    help=(
        "Pause unpaused gateway-owned in-memory reminders before cancellation settles "
        "(default: pause)."
    ),
)
@pair_port_option()
@managed_agent_selector_options
def interrupt_agent_command(
    pause_reminders: bool,
    port: int | None,
    agent_id: str | None,
    agent_name: str | None,
) -> None:
    """Interrupt one managed agent."""

    target = resolve_managed_agent_target(agent_id=agent_id, agent_name=agent_name, port=port)
    emit(interrupt_managed_agent(target, pause_reminders=pause_reminders))


@agents_group.command(name="open-browser")
@managed_agent_selector_options
def open_agent_browser_command(agent_id: str | None, agent_name: str | None) -> None:
    """Open the native browser for an active local Kimi Web owner."""

    target = resolve_managed_agent_target(agent_id=agent_id, agent_name=agent_name, port=None)
    result = open_managed_agent_browser(target)
    emit_receipt({"status": result.status, "action": result.action, "detail": result.detail})


def _emit_lifecycle_result(response: HoumaoManagedAgentActionResponse) -> None:
    """Render the owner's action once and convey its outcome to the invoking shell."""

    emit(response)
    if not response.success:
        click.get_current_context().exit(1)


@agents_group.command(name="stop")
@pair_port_option()
@managed_agent_selector_options
def stop_agent_command(port: int | None, agent_id: str | None, agent_name: str | None) -> None:
    """Stop one managed agent."""

    target = resolve_managed_agent_target(agent_id=agent_id, agent_name=agent_name, port=port)
    _emit_lifecycle_result(stop_managed_agent(target))


@agents_group.command(name="start")
@pair_port_option(help_text="Houmao server port override for explicit start")
@click.option(
    "--chat-session-mode",
    type=click.Choice(_RELAUNCH_CHAT_SESSION_MODES),
    default=None,
    help=(
        "Provider chat-session policy for this start: new, tool_last_or_new, or exact. "
        "Initial start of a freshly created agent defaults to new unless explicitly overridden."
    ),
)
@click.option(
    "--chat-session-id",
    default=None,
    help="Provider chat-session id to resume when --chat-session-mode exact is selected.",
)
@managed_agent_selector_options
def start_agent_command(
    port: int | None,
    chat_session_mode: str | None,
    chat_session_id: str | None,
    agent_id: str | None,
    agent_name: str | None,
) -> None:
    """Start one stopped managed agent (`stopped -> active`) on its preserved home."""

    chat_session = _resolve_relaunch_chat_session_selection_or_click(
        mode=chat_session_mode,
        session_id=chat_session_id,
    )
    selected_agent_id, selected_agent_name = resolve_managed_agent_selector(
        agent_id=agent_id,
        agent_name=agent_name,
    )
    target = resolve_start_managed_agent_target(
        agent_id=selected_agent_id,
        agent_name=selected_agent_name,
        port=port,
    )
    response = (
        start_managed_agent(target, chat_session=chat_session)
        if chat_session is not None
        else start_managed_agent(target)
    )
    _emit_lifecycle_result(response)


@agents_group.command(name="restart")
@click.option(
    "--full",
    is_flag=True,
    help="Replace the body and allocate a fresh generation and self-signing key.",
)
@pair_port_option(help_text="Houmao server port override for explicit restart")
@click.option(
    "--chat-session-mode",
    type=click.Choice(_RELAUNCH_CHAT_SESSION_MODES),
    default=None,
    help=(
        "Provider chat-session policy for this restart: new, tool_last_or_new, or exact. "
        "Omitting the flag uses the launch-profile restart policy when present, otherwise new."
    ),
)
@click.option(
    "--chat-session-id",
    default=None,
    help="Provider chat-session id to resume when --chat-session-mode exact is selected.",
)
@managed_agent_selector_options
def restart_agent_command(
    full: bool,
    port: int | None,
    chat_session_mode: str | None,
    chat_session_id: str | None,
    agent_id: str | None,
    agent_name: str | None,
) -> None:
    """Restart or recover one active managed agent without rebuilding its home."""

    chat_session = _resolve_relaunch_chat_session_selection_or_click(
        mode=chat_session_mode,
        session_id=chat_session_id,
    )
    selected_agent_id, selected_agent_name = resolve_managed_agent_selector(
        agent_id=agent_id,
        agent_name=agent_name,
    )
    target = resolve_restart_managed_agent_target(
        agent_id=selected_agent_id,
        agent_name=selected_agent_name,
        port=port,
    )
    response = (
        restart_managed_agent(target, chat_session=chat_session, full=full)
        if chat_session is not None or full
        else restart_managed_agent(target)
    )
    _emit_lifecycle_result(response)


def _require_single_scope_context() -> ManagedAgentScopeContext:
    """Return the inherited `agents single` target context."""

    scope_context = get_managed_agent_scope_context()
    if scope_context is None or scope_context.scope != "single":
        raise click.ClickException(
            "`agents single` commands require exactly one group-level `--agent-id` or "
            "`--agent-name` selector."
        )
    return scope_context


def _single_selector_injections() -> Mapping[str, Any]:
    """Return callback parameters for one selected-agent command."""

    scope_context = _require_single_scope_context()
    return {
        "agent_id": scope_context.agent_id,
        "agent_name": scope_context.agent_name,
    }


def _single_gateway_injections() -> Mapping[str, Any]:
    """Return callback parameters for one selected-agent gateway command."""

    return {
        **_single_selector_injections(),
        "current_session": False,
        "target_tmux_session": _require_single_scope_context().target_tmux_session,
    }


def _self_selectorless_injections() -> Mapping[str, Any]:
    """Return callback parameters for one current-session command."""

    return {
        "agent_id": None,
        "agent_name": None,
        "port": None,
    }


def _self_gateway_injections() -> Mapping[str, Any]:
    """Return callback parameters for one current-session gateway command."""

    return {
        "agent_id": None,
        "agent_name": None,
        "current_session": True,
        "target_tmux_session": None,
        "pair_port": None,
    }


@click.group(name="control")
def control_group() -> None:
    """Send verbatim operator input to the selected agent."""


@control_group.command(name="prompt")
@click.option("--text", help="Verbatim prompt text. Omit to read from stdin.")
@click.option(
    "--dispatch", type=click.Choice(("immediate", "queued")), default="immediate", show_default=True
)
@click.option(
    "--admission-policy",
    type=click.Choice(("ready-only", "if-no-pending", "always")),
    help="Select the gateway readiness policy. The gateway defaults to ready-only.",
)
@click.option(
    "--chat-session-mode",
    type=click.Choice(("auto", "new", "current", "tool_last_or_new", "exact")),
)
@click.option("--chat-session-id", help="Provider session ID for exact selection.")
@click.option("--model", help="Request-scoped headless model.")
@click.option(
    "--reasoning-level", type=click.IntRange(min=0), help="Request-scoped reasoning preset."
)
@click.option(
    "--turn-timeout-seconds",
    type=float,
    default=None,
    help=(
        "Optional wall-clock timeout in seconds for a service, codex_app_server_tui, "
        "or Web turn (default: unbounded)."
    ),
)
@click.option(
    "--inactivity-timeout-seconds",
    type=float,
    default=None,
    help=(
        "Optional idle-model timeout in seconds for a service, codex_app_server_tui, "
        "or DSH Web turn (pauses during active tools; default: unbounded)."
    ),
)
@pair_port_option()
def control_prompt_command(
    text: str | None,
    dispatch: Literal["immediate", "queued"],
    admission_policy: str | None,
    chat_session_mode: GatewayChatSessionSelectorMode | None,
    chat_session_id: str | None,
    model: str | None,
    reasoning_level: int | None,
    turn_timeout_seconds: float | None,
    inactivity_timeout_seconds: float | None,
    port: int | None,
) -> None:
    """Submit a prompt and return its gateway, native, or bare local receipt."""

    from houmao.agents.realm_controller.managed_control import validate_optional_service_timeout

    if (chat_session_mode == "exact") != (chat_session_id is not None):
        raise click.UsageError(
            "--chat-session-id and --chat-session-mode exact must be used together."
        )
    try:
        validated_turn_timeout = validate_optional_service_timeout(
            turn_timeout_seconds, field_name="--turn-timeout-seconds"
        )
        validated_inactivity_timeout = validate_optional_service_timeout(
            inactivity_timeout_seconds, field_name="--inactivity-timeout-seconds"
        )
    except ValueError as exc:
        raise click.BadParameter(str(exc)) from None
    selector = (
        GatewayChatSessionSelectorV1(mode=chat_session_mode, id=chat_session_id)
        if chat_session_mode
        else None
    )
    target = resolve_managed_agent_target(agent_id=None, agent_name=None, port=port)
    try:
        receipt = prompt_managed_agent(
            target,
            prompt=resolve_prompt_text(prompt=text),
            model=model,
            reasoning_level=reasoning_level,
            dispatch=dispatch,
            admission_policy=cast(GatewayPromptAdmissionPolicy, admission_policy.replace("-", "_"))
            if admission_policy
            else None,
            chat_session=selector,
            turn_timeout_seconds=validated_turn_timeout,
            inactivity_timeout_seconds=validated_inactivity_timeout,
        )
    except GatewayPromptControlCliError as exc:
        ctx = click.get_current_context()
        fields = {
            "code": exc.payload.error_code,
            "operation": "control.prompt",
            "dispatch_outcome": "not_sent",
            "admission_policy": exc.payload.admission_policy,
            "message": "Inspect the target state before submitting more input.",
        }
        click.echo(
            json.dumps({"error": fields})
            if ctx.obj["output"].style == "json"
            else fields["message"],
            err=True,
        )
        ctx.exit(1)
    emit_receipt(receipt)


@control_group.command(name="interrupt")
@click.option(
    "--dispatch", type=click.Choice(("immediate", "queued")), default="immediate", show_default=True
)
@click.option(
    "--pause-reminders/--no-pause-reminders",
    default=True,
    show_default=True,
    help=(
        "Pause unpaused gateway-owned in-memory reminders before cancellation settles "
        "(default: pause)."
    ),
)
@pair_port_option()
def control_interrupt_command(
    dispatch: Literal["immediate", "queued"],
    pause_reminders: bool,
    port: int | None,
) -> None:
    """Interrupt the selected agent using its supported dispatch policy."""

    target = resolve_managed_agent_target(agent_id=None, agent_name=None, port=port)
    emit_receipt(
        interrupt_managed_agent(
            target,
            dispatch=dispatch,
            pause_reminders=pause_reminders,
        )
    )


def _retired_leaf(group: click.Group, name: str, replacement: str) -> None:
    """Install a migration diagnostic that runs before parsing private arguments."""

    def explain() -> None:
        """Return the replacement leaf without resolving a target or dispatching."""

        raise click.ClickException(f"Retired command. Use {replacement}.")

    group.add_command(
        click.Command(
            name,
            callback=explain,
            hidden=True,
            context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
        )
    )


def _install_scoped_agents_commands() -> None:
    """Replace legacy root `agents` actions with explicit scoped command groups."""

    legacy_commands = dict(agents_group.commands)

    agents_global_group.add_command(legacy_commands["list"])

    selector_params = frozenset({"agent_id", "agent_name"})
    gateway_single_params = selector_params | frozenset({"current_session", "target_tmux_session"})
    selector_port_params = selector_params | frozenset({"port"})
    gateway_self_params = gateway_single_params | frozenset({"pair_port"})

    for command_name in (
        "state",
        "home",
        "refresh",
        "prompt",
        "interrupt",
        "open-browser",
        "start",
        "stop",
        "restart",
        "remove",
    ):
        agents_single_group.add_command(
            clone_scoped_command_tree(
                legacy_commands[command_name],
                remove_params=selector_params,
                inject_params=_single_selector_injections,
            )
        )
    single_gateway = clone_scoped_command_tree(
        legacy_commands["gateway"],
        remove_params=gateway_single_params,
        inject_params=_single_gateway_injections,
    )
    assert isinstance(single_gateway, click.Group)
    single_gateway.add_command(web_entry_gateway_command)
    single_gateway.add_command(terminal_entry_gateway_command)
    agents_single_group.add_command(single_gateway)
    for command_name in ("email", "turn", "memory"):
        agents_single_group.add_command(
            clone_scoped_command_tree(
                legacy_commands[command_name],
                remove_params=selector_params,
                inject_params=_single_selector_injections,
            )
        )
    for command_name in ("mailbox", "cleanup"):
        agents_single_group.add_command(
            clone_scoped_command_tree(
                legacy_commands[command_name],
                remove_params=selector_params,
                inject_params=_single_selector_injections,
            )
        )

    agents_self_group.add_command(
        clone_scoped_command_tree(
            legacy_commands["gateway"],
            remove_params=gateway_self_params,
            inject_params=_self_gateway_injections,
        )
    )
    for command_name in ("home", "refresh", "email", "turn", "memory"):
        agents_self_group.add_command(
            clone_scoped_command_tree(
                legacy_commands[command_name],
                remove_params=selector_port_params,
                inject_params=_self_selectorless_injections,
            )
        )
    agents_self_group.add_command(
        clone_scoped_command_tree(
            legacy_commands["mailbox"],
            remove_params=selector_params,
            inject_params=_self_selectorless_injections,
        )
    )

    agents_group.commands.clear()
    agents_single_group.add_command(control_group)
    agents_self_group.add_command(
        clone_scoped_command_tree(
            control_group,
            remove_params=frozenset({"port"}),
            inject_params=lambda: {"port": None},
        )
    )
    for scope in (agents_single_group, agents_self_group):
        gateway = scope.commands["gateway"]
        turn = scope.commands["turn"]
        assert isinstance(gateway, click.Group) and isinstance(turn, click.Group)
        for parent in (scope, gateway):
            _retired_leaf(parent, "prompt", "control prompt --text TEXT")
            _retired_leaf(parent, "interrupt", "control interrupt")
        _retired_leaf(turn, "submit", "control prompt --text TEXT")
        _retired_leaf(scope, "mail", "email --help")
    _retired_leaf(agents_single_group, "request", "work submit --text TEXT")
    _retired_leaf(
        agents_single_group,
        "relaunch",
        "`houmao-mgr agents single --agent-id <id> start` (for stopped agents) or "
        "`houmao-mgr agents single --agent-id <id> restart` (for active agents)",
    )
    _retired_leaf(agents_self_group, "relaunch", "`houmao-mgr agents self restart`")

    agents_group.add_command(agents_global_group)
    agents_group.add_command(agents_single_group)
    agents_group.add_command(agents_self_group)
    agents_group.add_command(legacy_commands["external"])


agents_group.add_command(gateway_group)
agents_group.add_command(cleanup_group)
agents_group.add_command(remove_agent_command)
agents_group.add_command(external_group)
agents_group.add_command(mail_group)
agents_group.add_command(mailbox_group)
agents_group.add_command(turn_group)
agents_group.add_command(memory_group)
_install_scoped_agents_commands()
agents_single_group.add_command(single_access_group)
_retired_leaf(single_access_group, "request", "houmao-mgr internals gateway call --help")
work_group = click.Group(
    "work", help="Submit attributed, quoted work to the selected Houmao agent."
)
work_group.add_command(work_request_command)
agents_single_group.add_command(work_group)
agents_single_group.add_command(single_files_group)
agents_self_group.add_command(self_access_group)
agents_self_group.add_command(self_files_group)
agents_single_group.add_command(admin_instance_state_group)
agents_self_group.add_command(self_instance_state_group)


install_managed_commands(agents_self_group)
