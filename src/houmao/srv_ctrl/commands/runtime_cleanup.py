"""Runtime and managed-session cleanup helpers for `houmao-mgr`."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import UTC, datetime
import os
from pathlib import Path

import click

from houmao.agents.hermes_profile import HermesProfileBinding
from houmao.agents.hermes_profile_cleanup import (
    preview_hermes_profile_cleanup,
    preview_hermes_project_link,
    require_hermes_profile_quiescent,
    settle_hermes_profile_cleanup,
    unlink_hermes_project_home,
)
from houmao.agents.realm_controller.backends.hermes_native import hermes_profile_lifecycle_lock
from houmao.agents.realm_controller.backends.tmux_runtime import (
    tmux_session_exists,
)
from houmao.execution.tmux import TmuxCommandError, tmux_server_scope
from houmao.agents.realm_controller.boundary_models import (
    SessionManifestPayloadV4,
    SessionManifestTmuxSectionV1,
)
from houmao.agents.realm_controller.errors import (
    LaunchPlanError,
    RetiredJoinedSessionError,
    SessionManifestError,
)
from houmao.agents.realm_controller.gateway_storage import gateway_paths_from_session_root
from houmao.agents.realm_controller.loaders import load_brain_manifest
from houmao.agents.realm_controller.manifest import (
    _session_manifest_lock,
    load_session_manifest,
    parse_session_manifest_payload,
    runtime_owned_session_root_from_manifest_path,
)
from houmao.agents.realm_controller.owner_admission import (
    guard_owner_operation,
    owner_operation_guard_exists,
    OwnerAdmissionError,
)
from houmao.agents.realm_controller.runtime import settle_saved_execution
from houmao.agents.realm_controller.registry_models import ManagedAgentRegistryRecordV3
from houmao.agents.realm_controller.registry_storage import (
    managed_lifecycle_lock,
    load_managed_agent_record_by_agent_id,
    prepare_managed_removal,
    require_unreserved_session,
    cancel_intact_removal,
    finalize_managed_removal,
    finish_committed_removal,
    record_path_for_agent_id,
    load_external_managed_agent_record_by_agent_id,
    resolve_cleanup_managed_agent_record_by_agent_id,
    resolve_cleanup_managed_agent_records_by_name,
    resolve_external_managed_agent_records_by_name,
)
from houmao.agents.realm_controller.terminal_recovery import (
    recorded_tmux_binding,
    require_owned_degraded_tmux_session,
    require_same_recovery_manifest,
    require_same_recovery_record,
    terminal_inspection_unavailable,
)
from houmao.execution.context import require_owner_tmux_socket
from houmao.owned_mutation import require_owned_mutation_path
from houmao.owned_paths import HOUMAO_GLOBAL_RUNTIME_DIR_ENV_VAR
from houmao.project.overlay import (
    ensure_project_aware_local_roots,
    resolve_project_aware_runtime_root,
)

from .cleanup_support import CleanupAction, build_cleanup_payload, remove_path
from .managed_agents import _list_registry_records, _probe_recorded_terminal
from .project_aware_wording import describe_runtime_root_selection


class CleanupResolutionError(RuntimeError):
    """Raised when a cleanup target cannot be resolved safely."""


@dataclass(frozen=True)
class ResolvedManagedSessionCleanupTarget:
    """Resolved local managed-session cleanup authority."""

    manifest_path: Path
    session_root: Path
    payload: SessionManifestPayloadV4 | None
    resolution: dict[str, object]
    registry_record: ManagedAgentRegistryRecordV3 | None = None
    parse_error: str | None = None


@dataclass(frozen=True)
class RuntimeSessionEnvelope:
    """One runtime-owned session envelope discovered under the runtime root."""

    session_root: Path
    manifest_path: Path
    payload: SessionManifestPayloadV4 | None
    parse_error: str | None
    tmux_session_name: str | None
    live: bool
    retirement: RetiredJoinedSessionError | None = None


def _resolve_effective_runtime_root(runtime_root: Path | None) -> Path:
    """Resolve one runtime root using the project-aware maintained-command contract."""

    cwd = Path.cwd().resolve()
    if runtime_root is None and not os.environ.get(HOUMAO_GLOBAL_RUNTIME_DIR_ENV_VAR):
        ensure_project_aware_local_roots(cwd=cwd)
    return resolve_project_aware_runtime_root(cwd=cwd, explicit_root=runtime_root)


def _runtime_root_resolution_payload(runtime_root: Path | None) -> dict[str, object]:
    """Return one structured cleanup resolution payload for runtime-root selection."""

    return {
        "authority": "runtime_root",
        "runtime_root_detail": describe_runtime_root_selection(explicit_root=runtime_root),
    }


def resolve_managed_session_cleanup_target(
    *,
    agent_id: str | None,
    agent_name: str | None,
    manifest_path: Path | None,
    session_root: Path | None,
) -> ResolvedManagedSessionCleanupTarget:
    """Resolve one managed-session cleanup authority from selectors or paths."""

    from .agents.gateway import (
        _read_current_session_agent_id,
        _resolve_current_session_manifest,
        _try_current_tmux_session_name,
    )

    selected_authorities = [
        label
        for label, value in (
            ("agent_id", agent_id),
            ("agent_name", agent_name),
            ("manifest_path", manifest_path),
            ("session_root", session_root),
        )
        if value is not None
    ]
    if len(selected_authorities) > 1:
        joined = ", ".join(f"`{name}`" for name in selected_authorities)
        raise CleanupResolutionError(f"Use exactly one cleanup authority, got {joined}.")

    if manifest_path is not None:
        return _load_cleanup_target_from_manifest_path(
            manifest_path=manifest_path,
            authority="manifest_path",
        )
    if session_root is not None:
        return _load_cleanup_target_from_session_root(
            session_root=session_root,
            authority="session_root",
            authority_value=str(session_root.absolute()),
        )
    if agent_id is not None or agent_name is not None:
        record = _resolve_local_cleanup_registry_record(
            agent_id=agent_id,
            agent_name=agent_name,
        )
        if record is None:
            _raise_if_external_cleanup_selector(agent_id=agent_id, agent_name=agent_name)
            stopped_target = _resolve_stopped_cleanup_target_from_runtime_root(
                agent_id=agent_id,
                agent_name=agent_name,
            )
            if stopped_target is not None:
                return stopped_target
            if agent_id is not None:
                selector = f"`--agent-id {agent_id}`"
            else:
                selector = f"`--agent-name {agent_name}`"
            raise CleanupResolutionError(
                "Local cleanup target resolution found no cleanup-capable shared-registry record "
                "for "
                f"{selector} and no matching stopped session under the effective runtime root. "
                "Use `--manifest-path` or `--session-root` for stopped sessions outside that root."
            )
        return _load_cleanup_target_from_registry_record(
            record=record,
            authority="agent_id" if agent_id is not None else "agent_name",
            authority_value=record.agent_id if agent_id is not None else record.agent_name,
        )

    session_name = _try_current_tmux_session_name()
    if session_name is None:
        raise CleanupResolutionError(
            "Exactly one of `--agent-id`, `--agent-name`, `--manifest-path`, or "
            "`--session-root` is required unless the command runs inside the target tmux session."
        )
    manifest_error: str | None = None
    try:
        resolution = _resolve_current_session_manifest(session_name=session_name)
    except click.ClickException as exc:
        manifest_error = str(exc)
    else:
        return _load_cleanup_target_from_manifest_path(
            manifest_path=resolution.manifest_path,
            authority="current_session",
            authority_value=session_name,
            registry_record=getattr(resolution, "registry_record", None),
        )

    try:
        current_agent_id = _read_current_session_agent_id(session_name=session_name)
    except click.ClickException as exc:
        raise CleanupResolutionError(str(exc)) from exc
    if current_agent_id is not None:
        record = _resolve_local_cleanup_registry_record(
            agent_id=current_agent_id,
            agent_name=None,
        )
        if record is not None and record.terminal.session_name == session_name:
            return _load_cleanup_target_from_registry_record(
                record=record,
                authority="current_session",
                authority_value=session_name,
            )
    if manifest_error is not None:
        raise CleanupResolutionError(manifest_error)
    raise CleanupResolutionError(
        "Current-session cleanup target resolution could not recover live session metadata."
    )


def remove_managed_agent_session(
    *,
    agent_id: str | None,
    agent_name: str | None,
    manifest_path: Path | None = None,
    session_root: Path | None = None,
    dry_run: bool = False,
    force: bool = False,
    purge: bool = False,
    expected_record: ManagedAgentRegistryRecordV3 | None = None,
) -> dict[str, object]:
    """Remove one managed-agent session envelope and retire or purge its registry record."""

    if (
        not dry_run
        and agent_id
        and not agent_name
        and manifest_path is None
        and session_root is None
        and finish_committed_removal(agent_id, purge=purge)
    ):
        return build_cleanup_payload(
            dry_run=False,
            scope={"kind": "managed_agent_remove", "agent_id": agent_id, "purge": purge},
            resolution={"authority": "agent_id", "value": agent_id},
            planned_actions=[],
            applied_actions=[],
            blocked_actions=[],
            preserved_actions=[],
            extra_summary={
                "registry_lifecycle_action": "purge" if purge else "retire",
                "already_committed": True,
            },
        )
    target = resolve_managed_session_cleanup_target(
        agent_id=agent_id,
        agent_name=agent_name,
        manifest_path=manifest_path,
        session_root=session_root,
    )
    selected_id = (
        target.registry_record.agent_id
        if target.registry_record
        else (target.payload.agent_id if target.payload else None)
    )
    with (
        managed_lifecycle_lock(selected_id, removal=True)
        if selected_id and not dry_run
        else nullcontext()
    ):
        return _remove_selected_session(
            target, dry_run=dry_run, force=force, purge=purge, expected_record=expected_record
        )


def _remove_selected_session(
    target: ResolvedManagedSessionCleanupTarget,
    *,
    dry_run: bool,
    force: bool,
    purge: bool,
    expected_record: ManagedAgentRegistryRecordV3 | None,
) -> dict[str, object]:
    """Recheck the selected owner and remove its session under the lifecycle lock."""

    session_details = _cleanup_target_details(target)

    planned_actions: list[CleanupAction] = []
    applied_actions: list[CleanupAction] = []
    blocked_actions: list[CleanupAction] = []
    preserved_actions: list[CleanupAction] = []
    session_action_path = _cleanup_target_session_action_path(target)
    runtime_root = _runtime_root_for_session_path(session_action_path)

    session_action = CleanupAction(
        artifact_kind="session_root",
        path=session_action_path,
        proposed_action="remove",
        reason="managed session no longer appears live on the local host",
        details=session_details,
    )

    registry_record = target.registry_record
    if expected_record is not None:
        require_same_recovery_record(expected_record, registry_record)
    session_root_present = session_action_path.exists() or session_action_path.is_symlink()
    session_cleanup_complete = False

    force_active_allowed = False
    forced_stop = False
    live: bool | None = None
    inspection_error: str | None = None
    force_stop_error: str | None = None
    lifecycle_state = registry_record.lifecycle.state if registry_record is not None else None
    active_record = lifecycle_state == "active"
    session_name: str | None = None
    profile = target.payload.launch_plan.hermes_profile if target.payload is not None else None
    try:
        if session_root_present and registry_record and not dry_run:
            require_unreserved_session(registry_record.agent_id)
        binding = _cleanup_target_tmux_binding(target)
        socket_path: str | None = None
        if binding is not None:
            session_name = binding.session_name
            socket_path = binding.socket_path

        if active_record and force:
            assert registry_record is not None
            if binding is not None and session_name is not None and socket_path is not None:
                probe = _probe_recorded_terminal(registry_record, target.payload)
                live = probe.session_exists
                session_details["terminal_health"] = probe.state
                if probe.state == "degraded_missing_primary":
                    require_owned_degraded_tmux_session(registry_record, binding, probe)
            else:
                live = True
            _require_current_cleanup_authority(target)
            force_active_allowed = True
            stop_action = CleanupAction(
                artifact_kind="managed_agent_process",
                path=session_action_path,
                proposed_action="stop",
                reason="stop the selected active generation under --force",
                details=session_details,
            )
            if dry_run:
                planned_actions.append(stop_action)
            else:
                from .managed_agents import select_local_managed_agent_record, stop_managed_agent

                try:
                    selected = select_local_managed_agent_record(
                        registry_record, agent_ref=registry_record.agent_id
                    )
                    if binding is not None and probe.state in {
                        "stale_missing_session",
                        "degraded_missing_primary",
                    }:
                        selected = replace(
                            selected,
                            mode="local_stale" if not probe.session_exists else "local_degraded",
                            terminal_observation=probe,
                        )
                    stop_result = stop_managed_agent(selected)
                except click.ClickException as exc:
                    force_stop_error = exc.message
                else:
                    if not stop_result.success:
                        force_stop_error = stop_result.detail
                    else:
                        applied_actions.append(stop_action)
                        stopped = load_managed_agent_record_by_agent_id(registry_record.agent_id)
                        if (
                            stopped is None
                            or stopped.lifecycle.state != "stopped"
                            or stopped.generation_id != registry_record.generation_id
                            or stopped.runtime != registry_record.runtime
                            or stopped.identity != registry_record.identity
                            or stopped.execution_binding != registry_record.execution_binding
                            or stopped.terminal.socket_path != registry_record.terminal.socket_path
                            or stopped.terminal.session_name
                            != registry_record.terminal.session_name
                        ):
                            raise SessionManifestError("Stopped generation changed before removal")
                        target = _load_cleanup_target_from_registry_record(
                            record=stopped, authority="agent_id", authority_value=stopped.agent_id
                        )
                        _cleanup_target_tmux_binding(target)
                        registry_record = stopped
                        forced_stop = True
                        live = False
                        active_record = False
        else:
            if profile is not None:
                try:
                    require_hermes_profile_quiescent(profile)
                except (OSError, ValueError, RuntimeError) as exc:
                    raise SessionManifestError(
                        "The recorded Hermes profile has unverified native release."
                    ) from exc
            live = _tmux_session_presence(
                session_name, socket_path, allow_missing_server=not active_record
            )
            if live is False:
                _require_current_cleanup_authority(target)

        if profile is not None and forced_stop and not dry_run and force_stop_error is None:
            try:
                require_hermes_profile_quiescent(profile)
            except (OSError, ValueError, RuntimeError) as exc:
                raise SessionManifestError(
                    "The recorded Hermes profile has unverified native release."
                ) from exc
    except RetiredJoinedSessionError:
        raise
    except (SessionManifestError, ValueError, OSError) as exc:
        inspection_error = str(exc)
        live = None
    except TmuxCommandError as exc:
        if registry_record is not None:
            inspection_error = str(terminal_inspection_unavailable(registry_record, exc))
        live = None

    if force_stop_error is not None:
        blocked_actions.append(
            CleanupAction(
                artifact_kind="managed_agent_process",
                path=session_action_path,
                proposed_action="stop",
                reason=f"failed to stop active managed agent under --force: {force_stop_error}",
                details=session_details,
            )
        )
    elif live is None:
        blocked_actions.append(
            CleanupAction(
                artifact_kind="session_root",
                path=session_action_path,
                proposed_action="remove",
                reason=(
                    "Managed session liveness could not be verified on the recorded tmux socket. "
                    "Verify the session from the recorded execution owner and retry. "
                    f"{inspection_error or ''}"
                ),
                details={
                    **session_details,
                    **({"inspection_error": inspection_error} if inspection_error else {}),
                },
            )
        )
    elif not force_active_allowed and active_record:
        blocked_actions.append(
            CleanupAction(
                artifact_kind="session_root",
                path=session_action_path,
                proposed_action="remove",
                reason=(
                    "shared-registry record still claims active lifecycle state; "
                    "stop the agent first or pass --force"
                ),
                details=session_details,
            )
        )
    elif live and not force_active_allowed:
        blocked_actions.append(
            CleanupAction(
                artifact_kind="session_root",
                path=session_action_path,
                proposed_action="remove",
                reason="managed session is still live on the local host",
                details={"tmux_session_name": session_name},
            )
        )
    else:
        lock = (
            _session_manifest_lock(target.manifest_path, require_manifest=True, blocking=False)
            if registry_record
            and session_root_present
            and target.payload is not None
            and not dry_run
            else nullcontext()
        )
        try:
            guard = (
                guard_owner_operation(target.manifest_path, registry_record.generation_id)
                if registry_record
                and session_root_present
                and not dry_run
                and owner_operation_guard_exists(target.manifest_path)
                and target.payload is not None
                and target.payload.gateway_mode == "managed"
                else nullcontext()
            )
            with guard, lock:
                if registry_record and not dry_run:
                    _require_current_cleanup_authority(target)
                    if session_root_present and target.payload is None:
                        raise SessionManifestError("Cannot verify the registered session manifest")
                    if session_root_present:
                        settle_saved_execution(registry_record, target.payload)
                    prepare_managed_removal(registry_record, session_action_path, purge=purge)
                if session_root_present:
                    _apply_cleanup_action(
                        action=session_action,
                        dry_run=dry_run,
                        planned_actions=planned_actions,
                        applied_actions=applied_actions,
                        blocked_actions=blocked_actions,
                        allowed_roots=(runtime_root,),
                    )
                    session_cleanup_complete = session_action in (
                        planned_actions if dry_run else applied_actions
                    )
                    if registry_record and not dry_run and not session_cleanup_complete:
                        _require_current_cleanup_authority(target)
                        cancel_intact_removal(registry_record, session_action_path, purge=purge)
                else:
                    session_cleanup_complete = True
        except (SessionManifestError, OwnerAdmissionError, OSError, ValueError) as exc:
            blocked_actions.append(
                CleanupAction(
                    artifact_kind="session_root",
                    path=session_action_path,
                    proposed_action="remove",
                    reason=f"Removal for {session_details.get('agent_id')} blocked before registry commit: {exc}. Verify the selected session before retrying.",
                    details=session_details,
                )
            )

    if session_cleanup_complete and profile is not None and target.payload is not None:
        brain_manifest_path = Path(target.payload.brain_manifest_path).resolve()
        if (
            brain_manifest_path.exists()
            and brain_manifest_path
            == runtime_root / "manifests" / f"{profile.project_home_link.name}.yaml"
        ):
            hermes_planned, hermes_applied, hermes_blocked, hermes_preserved = (
                _cleanup_hermes_build(
                    profile=profile,
                    manifest_path=brain_manifest_path,
                    runtime_root=runtime_root,
                    envelopes=discover_runtime_session_envelopes(runtime_root),
                    older_than_seconds=0,
                    now=datetime.now(UTC),
                    dry_run=dry_run,
                    ignoring_session=(session_action_path if dry_run else None),
                )
            )
            planned_actions.extend(hermes_planned)
            applied_actions.extend(hermes_applied)
            blocked_actions.extend(hermes_blocked)
            preserved_actions.extend(hermes_preserved)

    if session_cleanup_complete and registry_record is not None:
        _apply_cleanup_registry_lifecycle_action(
            record=registry_record,
            purge_registry=purge,
            dry_run=dry_run,
            planned_actions=planned_actions,
            applied_actions=applied_actions,
            blocked_actions=blocked_actions,
            allow_active_retire=(active_record and force),
            stop_reason_override=("removed" if forced_stop else None),
        )

    return build_cleanup_payload(
        dry_run=dry_run,
        scope={
            "kind": "managed_agent_remove",
            "manifest_path": str(target.manifest_path),
            "session_root": str(target.session_root),
            "force": force,
            "purge": purge,
        },
        resolution=target.resolution,
        planned_actions=planned_actions,
        applied_actions=applied_actions,
        blocked_actions=blocked_actions,
        preserved_actions=preserved_actions,
        extra_summary={
            "live_session": live,
            "registry_lifecycle_action": _planned_cleanup_registry_action_name(
                registry_record=registry_record,
                purge_registry=purge,
                allow_active_retire=(active_record and force),
            ),
        },
    )


def cleanup_managed_session_logs(
    *,
    agent_id: str | None,
    agent_name: str | None,
    manifest_path: Path | None,
    session_root: Path | None,
    dry_run: bool,
    expected_record: ManagedAgentRegistryRecordV3 | None = None,
) -> dict[str, object]:
    """Clean log-style artifacts for one resolved managed-session envelope."""

    target = resolve_managed_session_cleanup_target(
        agent_id=agent_id,
        agent_name=agent_name,
        manifest_path=manifest_path,
        session_root=session_root,
    )
    if expected_record is not None:
        require_same_recovery_record(expected_record, target.registry_record)
    live = _cleanup_target_is_live(target)
    planned_actions, applied_actions, blocked_actions, preserved_actions = _cleanup_session_logs(
        session_root=target.session_root,
        live=live,
        dry_run=dry_run,
        older_than_seconds=None,
        session_details=_cleanup_target_details(target),
    )

    return build_cleanup_payload(
        dry_run=dry_run,
        scope={
            "kind": "managed_session_logs_cleanup",
            "manifest_path": str(target.manifest_path),
            "session_root": str(target.session_root),
        },
        resolution=target.resolution,
        planned_actions=planned_actions,
        applied_actions=applied_actions,
        blocked_actions=blocked_actions,
        preserved_actions=preserved_actions,
        extra_summary={"live_session": live},
    )


def cleanup_managed_session_mailbox(
    *,
    agent_id: str | None,
    agent_name: str | None,
    manifest_path: Path | None,
    session_root: Path | None,
    dry_run: bool,
    expected_record: ManagedAgentRegistryRecordV3 | None = None,
) -> dict[str, object]:
    """Clean session-local mailbox secret material for one managed session."""

    target = resolve_managed_session_cleanup_target(
        agent_id=agent_id,
        agent_name=agent_name,
        manifest_path=manifest_path,
        session_root=session_root,
    )
    if expected_record is not None:
        require_same_recovery_record(expected_record, target.registry_record)
    live = _cleanup_target_is_live(target)
    session_details = _cleanup_target_details(target)
    mailbox_secret_dir = target.session_root / "mailbox-secrets"

    planned_actions: list[CleanupAction] = []
    applied_actions: list[CleanupAction] = []
    blocked_actions: list[CleanupAction] = []
    preserved_actions: list[CleanupAction] = []
    runtime_root = _runtime_root_for_session_path(_cleanup_target_session_action_path(target))

    mailbox = (
        target.payload.launch_plan.mailboxes.online.binding if target.payload is not None else None
    )
    if target.payload is not None and (
        mailbox is None or getattr(mailbox, "transport", None) != "stalwart"
    ):
        preserved_actions.append(
            CleanupAction(
                artifact_kind="session_mailbox_secrets",
                path=mailbox_secret_dir,
                proposed_action="preserve",
                reason="resolved session does not use session-local Stalwart secret material",
                details=session_details,
            )
        )
    elif live:
        blocked_actions.append(
            CleanupAction(
                artifact_kind="session_mailbox_secrets",
                path=mailbox_secret_dir,
                proposed_action="remove",
                reason="managed session is still live on the local host",
                details=session_details,
            )
        )
    elif mailbox_secret_dir.exists():
        _apply_cleanup_action(
            action=CleanupAction(
                artifact_kind="session_mailbox_secrets",
                path=mailbox_secret_dir,
                proposed_action="remove",
                reason="session-local mailbox secret material belongs to a stopped session",
                details=session_details,
            ),
            dry_run=dry_run,
            planned_actions=planned_actions,
            applied_actions=applied_actions,
            blocked_actions=blocked_actions,
            allowed_roots=(runtime_root,),
        )
    else:
        preserved_actions.append(
            CleanupAction(
                artifact_kind="session_mailbox_secrets",
                path=mailbox_secret_dir,
                proposed_action="preserve",
                reason="session-local mailbox secret directory is absent",
                details=session_details,
            )
        )

    return build_cleanup_payload(
        dry_run=dry_run,
        scope={
            "kind": "managed_session_mailbox_cleanup",
            "manifest_path": str(target.manifest_path),
            "session_root": str(target.session_root),
        },
        resolution=target.resolution,
        planned_actions=planned_actions,
        applied_actions=applied_actions,
        blocked_actions=blocked_actions,
        preserved_actions=preserved_actions,
        extra_summary={"live_session": live},
    )


def cleanup_runtime_sessions(
    *,
    runtime_root: Path | None,
    older_than_seconds: int,
    dry_run: bool,
    now: datetime | None = None,
) -> dict[str, object]:
    """Clean stopped or malformed runtime session envelopes under one runtime root."""

    resolved_runtime_root = _resolve_effective_runtime_root(runtime_root)
    current_time = _coerce_now(now)
    envelopes = discover_runtime_session_envelopes(resolved_runtime_root)

    planned_actions: list[CleanupAction] = []
    applied_actions: list[CleanupAction] = []
    blocked_actions: list[CleanupAction] = []
    preserved_actions: list[CleanupAction] = []

    for envelope in envelopes:
        removable, reason = _session_envelope_removable(
            envelope=envelope,
            older_than_seconds=older_than_seconds,
            now=current_time,
        )
        session_details = _session_envelope_details(envelope)
        session_action = CleanupAction(
            artifact_kind="session_root",
            path=envelope.session_root,
            proposed_action="remove",
            reason=reason,
            details=session_details,
        )
        if removable:
            _apply_cleanup_action(
                action=session_action,
                dry_run=dry_run,
                planned_actions=planned_actions,
                applied_actions=applied_actions,
                blocked_actions=blocked_actions,
                allowed_roots=(resolved_runtime_root,),
            )
            continue

        artifact_kind = "session_root" if not envelope.live else "live_session_root"
        preserved_actions.append(
            CleanupAction(
                artifact_kind=artifact_kind,
                path=envelope.session_root,
                proposed_action="preserve",
                reason=reason,
                details=session_details,
            )
        )

    return build_cleanup_payload(
        dry_run=dry_run,
        scope={
            "kind": "runtime_sessions_cleanup",
            "runtime_root": str(resolved_runtime_root),
            "older_than_seconds": older_than_seconds,
        },
        resolution=_runtime_root_resolution_payload(runtime_root),
        planned_actions=planned_actions,
        applied_actions=applied_actions,
        blocked_actions=blocked_actions,
        preserved_actions=preserved_actions,
    )


def cleanup_runtime_builds(
    *,
    runtime_root: Path | None,
    older_than_seconds: int,
    dry_run: bool,
    now: datetime | None = None,
) -> dict[str, object]:
    """Clean unreferenced or broken build manifest-home pairs."""

    resolved_runtime_root = _resolve_effective_runtime_root(runtime_root)
    current_time = _coerce_now(now)
    envelopes = discover_runtime_session_envelopes(resolved_runtime_root)
    preserved_brain_manifests, retired_build_paths = _preserved_session_build_paths(
        envelopes=envelopes,
        older_than_seconds=older_than_seconds,
        now=current_time,
    )
    manifests_dir = (resolved_runtime_root / "manifests").resolve()
    homes_dir = (resolved_runtime_root / "homes").resolve()

    planned_actions: list[CleanupAction] = []
    applied_actions: list[CleanupAction] = []
    blocked_actions: list[CleanupAction] = []
    preserved_actions: list[CleanupAction] = []

    seen_home_paths: set[Path] = set()
    named_links: set[Path] = set()
    for manifest_path in sorted(_iter_files(manifests_dir)):
        load_error = None
        try:
            manifest_payload = load_brain_manifest(manifest_path)
        except (LaunchPlanError, SessionManifestError) as exc:
            manifest_payload = None
            load_error = exc
        runtime_section = manifest_payload.get("runtime") if manifest_payload is not None else None
        if isinstance(runtime_section, dict) and "hermes_profile" in runtime_section:
            try:
                profile = HermesProfileBinding.model_validate(runtime_section["hermes_profile"])
                if (
                    manifest_path.resolve() != manifest_path
                    or runtime_section.get("home_path") != str(profile.profile_home)
                    or runtime_section.get("runtime_root") != str(resolved_runtime_root)
                    or runtime_section.get("home_id") != profile.project_home_link.name
                    or manifest_path.stem != profile.project_home_link.name
                ):
                    raise ValueError("The build manifest differs from the recorded Hermes home.")
            except (OSError, ValueError, RuntimeError):
                named_links.add(homes_dir / manifest_path.stem)
                blocked_actions.append(
                    CleanupAction(
                        artifact_kind="runtime_build_manifest",
                        path=manifest_path,
                        proposed_action="remove",
                        reason="The Hermes profile binding in the build manifest is unverified.",
                    )
                )
                continue
            named_links.add(profile.project_home_link)
            named_planned, named_applied, named_blocked, named_preserved = _cleanup_hermes_build(
                profile=profile,
                manifest_path=manifest_path,
                runtime_root=resolved_runtime_root,
                envelopes=envelopes,
                older_than_seconds=older_than_seconds,
                now=current_time,
                dry_run=dry_run,
            )
            planned_actions.extend(named_planned)
            applied_actions.extend(named_applied)
            blocked_actions.extend(named_blocked)
            preserved_actions.extend(named_preserved)
            continue

        matching_home = (homes_dir / manifest_path.stem).resolve()
        if matching_home.exists():
            seen_home_paths.add(matching_home)

        if not _all_paths_older_than(
            [manifest_path, matching_home if matching_home.exists() else None],
            older_than_seconds=older_than_seconds,
            now=current_time,
        ):
            preserved_actions.append(
                CleanupAction(
                    artifact_kind="runtime_build_manifest",
                    path=manifest_path,
                    proposed_action="preserve",
                    reason="build artifact is newer than `--older-than-seconds`",
                )
            )
            if matching_home.exists():
                preserved_actions.append(
                    CleanupAction(
                        artifact_kind="runtime_home",
                        path=matching_home,
                        proposed_action="preserve",
                        reason="build artifact is newer than `--older-than-seconds`",
                    )
                )
            continue

        if load_error is not None:
            _plan_or_apply_build_paths(
                candidates=[
                    CleanupAction(
                        artifact_kind="runtime_build_manifest",
                        path=manifest_path,
                        proposed_action="remove",
                        reason=f"build manifest is invalid: {load_error}",
                    ),
                    *(
                        [
                            CleanupAction(
                                artifact_kind="runtime_home",
                                path=matching_home,
                                proposed_action="remove",
                                reason="home has only an invalid same-id build manifest",
                            )
                        ]
                        if matching_home.exists()
                        else []
                    ),
                ],
                dry_run=dry_run,
                planned_actions=planned_actions,
                applied_actions=applied_actions,
                blocked_actions=blocked_actions,
                preserved_actions=preserved_actions,
                retired_paths=retired_build_paths,
                allowed_roots=(resolved_runtime_root,),
            )
            continue

        home_path_value = (
            runtime_section.get("home_path") if isinstance(runtime_section, dict) else None
        )
        if not isinstance(home_path_value, str) or not home_path_value.strip():
            _plan_or_apply_build_paths(
                candidates=[
                    CleanupAction(
                        artifact_kind="runtime_build_manifest",
                        path=manifest_path,
                        proposed_action="remove",
                        reason="build manifest is missing `runtime.home_path`",
                    )
                ],
                dry_run=dry_run,
                planned_actions=planned_actions,
                applied_actions=applied_actions,
                blocked_actions=blocked_actions,
                preserved_actions=preserved_actions,
                retired_paths=retired_build_paths,
                allowed_roots=(resolved_runtime_root,),
            )
            continue

        resolved_home_path = Path(home_path_value).resolve()
        if resolved_home_path.exists():
            seen_home_paths.add(resolved_home_path)

        if manifest_path.resolve() in preserved_brain_manifests:
            preserved_actions.append(
                CleanupAction(
                    artifact_kind="runtime_build_manifest",
                    path=manifest_path,
                    proposed_action="preserve",
                    reason="build manifest is still referenced by a preserved session manifest",
                )
            )
            if resolved_home_path.exists():
                preserved_actions.append(
                    CleanupAction(
                        artifact_kind="runtime_home",
                        path=resolved_home_path,
                        proposed_action="preserve",
                        reason="runtime home is still referenced by a preserved session manifest",
                    )
                )
            continue

        candidates = [
            CleanupAction(
                artifact_kind="runtime_build_manifest",
                path=manifest_path,
                proposed_action="remove",
                reason="build manifest is no longer referenced by any preserved session manifest",
            )
        ]
        if resolved_home_path.exists():
            candidates.append(
                CleanupAction(
                    artifact_kind="runtime_home",
                    path=resolved_home_path,
                    proposed_action="remove",
                    reason="runtime home belongs to an unreferenced build manifest",
                )
            )
        _plan_or_apply_build_paths(
            candidates=candidates,
            dry_run=dry_run,
            planned_actions=planned_actions,
            applied_actions=applied_actions,
            blocked_actions=blocked_actions,
            preserved_actions=preserved_actions,
            retired_paths=retired_build_paths,
            allowed_roots=(resolved_runtime_root,),
        )

    for home_path in sorted(_iter_directories(homes_dir)):
        if home_path in named_links:
            continue
        resolved_home_path = home_path.resolve()
        if resolved_home_path in seen_home_paths:
            continue
        if not _path_is_old_enough(
            resolved_home_path,
            older_than_seconds=older_than_seconds,
            now=current_time,
        ):
            preserved_actions.append(
                CleanupAction(
                    artifact_kind="runtime_home",
                    path=resolved_home_path,
                    proposed_action="preserve",
                    reason="runtime home is newer than `--older-than-seconds`",
                )
            )
            continue
        _plan_or_apply_build_paths(
            candidates=[
                CleanupAction(
                    artifact_kind="runtime_home",
                    path=resolved_home_path,
                    proposed_action="remove",
                    reason="runtime home has no matching build manifest",
                )
            ],
            dry_run=dry_run,
            planned_actions=planned_actions,
            applied_actions=applied_actions,
            blocked_actions=blocked_actions,
            preserved_actions=preserved_actions,
            retired_paths=retired_build_paths,
            allowed_roots=(resolved_runtime_root,),
        )

    return build_cleanup_payload(
        dry_run=dry_run,
        scope={
            "kind": "runtime_builds_cleanup",
            "runtime_root": str(resolved_runtime_root),
            "older_than_seconds": older_than_seconds,
        },
        resolution=_runtime_root_resolution_payload(runtime_root),
        planned_actions=planned_actions,
        applied_actions=applied_actions,
        blocked_actions=blocked_actions,
        preserved_actions=preserved_actions,
    )


def hermes_profile_has_runtime_reference(
    profile: HermesProfileBinding,
    manifest_path: Path,
    envelopes: Sequence[RuntimeSessionEnvelope],
    *,
    ignoring_session: Path | None = None,
) -> bool:
    """Preserve named-profile homes while any saved runtime can still address them."""

    for envelope in envelopes:
        payload = envelope.payload
        if payload is None or envelope.session_root == ignoring_session:
            continue
        if Path(payload.brain_manifest_path).resolve() == manifest_path:
            return True
        current = payload.launch_plan.hermes_profile
        if current is not None and (
            current.profile_home == profile.profile_home
            or current.project_home_link == profile.project_home_link
        ):
            return True
    return False


def rollback_acquired_hermes_build(
    *, profile: HermesProfileBinding, manifest_path: Path, runtime_root: Path
) -> None:
    """Release only this failed launch's fresh build after runtime rollback settles."""

    if manifest_path != runtime_root / "manifests" / f"{profile.project_home_link.name}.yaml":
        raise CleanupResolutionError("The acquired Hermes build is outside the selected runtime.")
    _, _, blocked, preserved = _cleanup_hermes_build(
        profile=profile,
        manifest_path=manifest_path,
        runtime_root=runtime_root,
        envelopes=discover_runtime_session_envelopes(runtime_root),
        older_than_seconds=0,
        now=datetime.now(UTC),
        dry_run=False,
    )
    if blocked or preserved:
        raise CleanupResolutionError((blocked or preserved)[0].reason)


def _cleanup_hermes_build(
    *,
    profile: HermesProfileBinding,
    manifest_path: Path,
    runtime_root: Path,
    envelopes: Sequence[RuntimeSessionEnvelope],
    older_than_seconds: int,
    now: datetime,
    dry_run: bool,
    ignoring_session: Path | None = None,
) -> tuple[list[CleanupAction], list[CleanupAction], list[CleanupAction], list[CleanupAction]]:
    """Keep build evidence until native identity and the separate link are both settled."""

    planned: list[CleanupAction] = []
    applied: list[CleanupAction] = []
    blocked: list[CleanupAction] = []
    preserved: list[CleanupAction] = []
    targets = (
        ("runtime_hermes_profile", profile.profile_home),
        ("runtime_home_link", profile.project_home_link),
        ("runtime_build_manifest", manifest_path),
    )

    def preserve(reason: str) -> None:
        """Keep all three artifacts while a retained reference or age prevents cleanup."""

        preserved.extend(CleanupAction(kind, path, "preserve", reason) for kind, path in targets)

    if hermes_profile_has_runtime_reference(
        profile, manifest_path, envelopes, ignoring_session=ignoring_session
    ):
        preserve("Hermes build is still referenced by a retained runtime session.")
    elif older_than_seconds > 0 and any(
        (now - datetime.fromtimestamp(path.lstat().st_mtime, tz=UTC)).total_seconds()
        < older_than_seconds
        for _, path in targets
        if os.path.lexists(path)
    ):
        preserve("Hermes build artifact is newer than `--older-than-seconds`.")
    elif dry_run:
        _apply_hermes_build_cleanup(
            profile, targets, dry_run=True, actions=planned, blocked=blocked
        )
    else:
        try:
            with hermes_profile_lifecycle_lock(profile.prepared_root):
                manifest = load_brain_manifest(manifest_path)
                runtime = manifest.get("runtime", {})
                if (
                    manifest_path.resolve() != manifest_path
                    or HermesProfileBinding.model_validate(runtime.get("hermes_profile")) != profile
                ):
                    raise ValueError("The saved Hermes build changed during cleanup.")
                if hermes_profile_has_runtime_reference(
                    profile,
                    manifest_path,
                    discover_runtime_session_envelopes(runtime_root),
                    ignoring_session=ignoring_session,
                ):
                    preserve("Hermes build acquired a runtime reference during cleanup.")
                else:
                    _apply_hermes_build_cleanup(
                        profile, targets, dry_run=False, actions=applied, blocked=blocked
                    )
        except (OSError, ValueError, RuntimeError) as exc:
            blocked.append(
                CleanupAction("runtime_build_manifest", manifest_path, "remove", str(exc))
            )
    return planned, applied, blocked, preserved


def _apply_hermes_build_cleanup(
    profile: HermesProfileBinding,
    targets: tuple[tuple[str, Path], tuple[str, Path], tuple[str, Path]],
    *,
    dry_run: bool,
    actions: list[CleanupAction],
    blocked: list[CleanupAction],
) -> None:
    """Check both targets and retain the build record across incomplete cleanup."""

    (profile_kind, profile_home), (link_kind, link_path), (manifest_kind, manifest_path) = targets
    profile_action = None
    link_present = None
    try:
        profile_action = (
            preview_hermes_profile_cleanup(profile)
            if dry_run
            else settle_hermes_profile_cleanup(profile)
        )
    except (OSError, ValueError, RuntimeError) as exc:
        blocked.append(CleanupAction(profile_kind, profile_home, "delete_native_profile", str(exc)))
    else:
        actions.append(
            CleanupAction(
                profile_kind, profile_home, profile_action, "Settle the recorded native profile."
            )
        )

    try:
        link_present = preview_hermes_project_link(profile)
        if not dry_run and profile_action is not None and link_present:
            unlink_hermes_project_home(profile)
    except (OSError, ValueError, RuntimeError) as exc:
        blocked.append(CleanupAction(link_kind, link_path, "unlink", str(exc)))
        link_present = None
    else:
        if profile_action is None:
            blocked.append(
                CleanupAction(
                    link_kind, link_path, "unlink", "Wait for native profile cleanup to settle."
                )
            )
        else:
            actions.append(
                CleanupAction(
                    link_kind,
                    link_path,
                    "unlink" if link_present else "absent",
                    "Settle the recorded project home link.",
                )
            )

    if profile_action is not None and link_present is not None:
        if not dry_run:
            manifest_path.unlink(missing_ok=True)
        actions.append(
            CleanupAction(
                manifest_kind, manifest_path, "remove", "Both Hermes build artifacts are settled."
            )
        )


def cleanup_runtime_logs(
    *,
    runtime_root: Path | None,
    older_than_seconds: int,
    dry_run: bool,
) -> dict[str, object]:
    """Clean log-style runtime artifacts while preserving durable gateway state."""

    resolved_runtime_root = _resolve_effective_runtime_root(runtime_root)
    envelopes = discover_runtime_session_envelopes(resolved_runtime_root)

    planned_actions: list[CleanupAction] = []
    applied_actions: list[CleanupAction] = []
    blocked_actions: list[CleanupAction] = []
    preserved_actions: list[CleanupAction] = []

    for envelope in envelopes:
        if envelope.retirement is not None:
            preserved_actions.append(
                CleanupAction(
                    artifact_kind="session_root",
                    path=envelope.session_root,
                    proposed_action="preserve",
                    reason=str(envelope.retirement),
                    details=_session_envelope_details(envelope),
                )
            )
            continue
        session_planned, session_applied, session_blocked, session_preserved = (
            _cleanup_session_logs(
                session_root=envelope.session_root,
                live=envelope.live,
                dry_run=dry_run,
                older_than_seconds=older_than_seconds,
                session_details=_session_envelope_details(envelope),
            )
        )
        planned_actions.extend(session_planned)
        applied_actions.extend(session_applied)
        blocked_actions.extend(session_blocked)
        preserved_actions.extend(session_preserved)

    return build_cleanup_payload(
        dry_run=dry_run,
        scope={
            "kind": "runtime_logs_cleanup",
            "runtime_root": str(resolved_runtime_root),
            "older_than_seconds": older_than_seconds,
        },
        resolution=_runtime_root_resolution_payload(runtime_root),
        planned_actions=planned_actions,
        applied_actions=applied_actions,
        blocked_actions=blocked_actions,
        preserved_actions=preserved_actions,
    )


def cleanup_runtime_mailbox_credentials(
    *,
    runtime_root: Path | None,
    older_than_seconds: int,
    dry_run: bool,
    now: datetime | None = None,
) -> dict[str, object]:
    """Clean unreferenced runtime-owned Stalwart credential files."""

    resolved_runtime_root = _resolve_effective_runtime_root(runtime_root)
    current_time = _coerce_now(now)
    referenced_credential_refs = _preserved_session_credential_refs(
        runtime_root=resolved_runtime_root,
        older_than_seconds=older_than_seconds,
        now=current_time,
    )
    credentials_root = (resolved_runtime_root / "mailbox-credentials" / "stalwart").resolve()

    planned_actions: list[CleanupAction] = []
    applied_actions: list[CleanupAction] = []
    blocked_actions: list[CleanupAction] = []
    preserved_actions: list[CleanupAction] = []

    for candidate in sorted(_iter_files(credentials_root)):
        credential_ref = candidate.stem
        if credential_ref in referenced_credential_refs:
            preserved_actions.append(
                CleanupAction(
                    artifact_kind="runtime_mailbox_credential",
                    path=candidate,
                    proposed_action="preserve",
                    reason="credential_ref is still referenced by a preserved session manifest",
                    details={"credential_ref": credential_ref},
                )
            )
            continue
        if not _path_is_old_enough(
            candidate,
            older_than_seconds=older_than_seconds,
            now=current_time,
        ):
            preserved_actions.append(
                CleanupAction(
                    artifact_kind="runtime_mailbox_credential",
                    path=candidate,
                    proposed_action="preserve",
                    reason="credential file is newer than `--older-than-seconds`",
                    details={"credential_ref": credential_ref},
                )
            )
            continue
        _apply_cleanup_action(
            action=CleanupAction(
                artifact_kind="runtime_mailbox_credential",
                path=candidate,
                proposed_action="remove",
                reason="credential_ref is no longer referenced by any preserved session manifest",
                details={"credential_ref": credential_ref},
            ),
            dry_run=dry_run,
            planned_actions=planned_actions,
            applied_actions=applied_actions,
            blocked_actions=blocked_actions,
            allowed_roots=(resolved_runtime_root,),
        )

    return build_cleanup_payload(
        dry_run=dry_run,
        scope={
            "kind": "runtime_mailbox_credentials_cleanup",
            "runtime_root": str(resolved_runtime_root),
            "older_than_seconds": older_than_seconds,
        },
        resolution=_runtime_root_resolution_payload(runtime_root),
        planned_actions=planned_actions,
        applied_actions=applied_actions,
        blocked_actions=blocked_actions,
        preserved_actions=preserved_actions,
    )


def discover_runtime_session_envelopes(runtime_root: Path) -> tuple[RuntimeSessionEnvelope, ...]:
    """Discover runtime-owned session envelopes under one runtime root."""

    sessions_root = (runtime_root / "sessions").resolve()
    if not sessions_root.exists():
        return ()

    envelopes: list[RuntimeSessionEnvelope] = []
    for backend_dir in sorted(_iter_directories(sessions_root)):
        for session_dir in sorted(_iter_directories(backend_dir)):
            manifest_path = (session_dir / "manifest.json").resolve()
            payload: SessionManifestPayloadV4 | None
            parse_error: str | None
            tmux_session_name: str | None
            live: bool
            retirement: RetiredJoinedSessionError | None = None
            if manifest_path.is_file():
                try:
                    handle = load_session_manifest(manifest_path)
                    parsed_payload = parse_session_manifest_payload(
                        handle.payload, source=str(handle.path)
                    )
                except RetiredJoinedSessionError as exc:
                    payload = None
                    parse_error = None
                    tmux_session_name = None
                    live = False
                    retirement = exc
                except SessionManifestError as exc:
                    payload = None
                    parse_error = str(exc)
                    tmux_session_name = None
                    live = False
                else:
                    payload = parsed_payload
                    parse_error = None
                    tmux_session_name = _payload_tmux_session_name(parsed_payload)
                    live = _payload_is_live(parsed_payload)
            else:
                payload = None
                parse_error = f"session manifest is missing: {manifest_path}"
                tmux_session_name = None
                live = False
            envelopes.append(
                RuntimeSessionEnvelope(
                    session_root=session_dir.resolve(),
                    manifest_path=manifest_path,
                    payload=payload,
                    parse_error=parse_error,
                    tmux_session_name=tmux_session_name,
                    live=live,
                    retirement=retirement,
                )
            )
    return tuple(envelopes)


def _load_cleanup_target_from_manifest_path(
    *,
    manifest_path: Path,
    authority: str,
    authority_value: str | None = None,
    registry_record: ManagedAgentRegistryRecordV3 | None = None,
) -> ResolvedManagedSessionCleanupTarget:
    """Load one manifest-backed cleanup target with partial-target fallback."""

    resolved_manifest_path = manifest_path.resolve()
    session_root = runtime_owned_session_root_from_manifest_path(resolved_manifest_path)
    if session_root is None:
        raise CleanupResolutionError(
            "Cleanup target must use the runtime-owned `<session-root>/manifest.json` layout, "
            f"got `{resolved_manifest_path}`."
        )
    matched_registry_record = registry_record or _find_registry_record_for_session_root(
        session_root.resolve()
    )
    try:
        handle = load_session_manifest(resolved_manifest_path)
        payload = parse_session_manifest_payload(handle.payload, source=str(handle.path))
    except RetiredJoinedSessionError:
        raise
    except SessionManifestError as exc:
        return ResolvedManagedSessionCleanupTarget(
            manifest_path=resolved_manifest_path,
            session_root=session_root.resolve(),
            payload=None,
            resolution={
                "authority": authority,
                "value": authority_value
                if authority_value is not None
                else str(resolved_manifest_path),
            },
            registry_record=matched_registry_record,
            parse_error=str(exc),
        )
    session_root = runtime_owned_session_root_from_manifest_path(handle.path)
    if session_root is None:
        raise CleanupResolutionError(
            "Cleanup target must use the runtime-owned `<session-root>/manifest.json` layout, "
            f"got `{handle.path}`."
        )
    return ResolvedManagedSessionCleanupTarget(
        manifest_path=handle.path.resolve(),
        session_root=session_root.resolve(),
        payload=payload,
        resolution={
            "authority": authority,
            "value": authority_value if authority_value is not None else str(handle.path.resolve()),
        },
        registry_record=matched_registry_record,
    )


def _load_cleanup_target_from_session_root(
    *,
    session_root: Path,
    authority: str,
    authority_value: str | None = None,
    registry_record: ManagedAgentRegistryRecordV3 | None = None,
    parse_error: str | None = None,
) -> ResolvedManagedSessionCleanupTarget:
    """Build one partial cleanup target from a runtime-owned session root."""

    resolved_session_root = session_root.resolve()
    manifest_path = (resolved_session_root / "manifest.json").resolve()
    matched_registry_record = registry_record or _find_registry_record_for_session_root(
        resolved_session_root
    )
    if parse_error is None:
        return _load_cleanup_target_from_manifest_path(
            manifest_path=manifest_path,
            authority=authority,
            authority_value=authority_value,
            registry_record=matched_registry_record,
        )
    try:
        load_session_manifest(manifest_path)
    except RetiredJoinedSessionError:
        raise
    except SessionManifestError:
        pass
    return ResolvedManagedSessionCleanupTarget(
        manifest_path=manifest_path,
        session_root=resolved_session_root,
        payload=None,
        resolution={
            "authority": authority,
            "value": authority_value if authority_value is not None else str(resolved_session_root),
        },
        registry_record=matched_registry_record,
        parse_error=parse_error,
    )


def _load_cleanup_target_from_registry_record(
    *,
    record: ManagedAgentRegistryRecordV3,
    authority: str,
    authority_value: str | None = None,
) -> ResolvedManagedSessionCleanupTarget:
    """Resolve one cleanup target from a fresh shared-registry record."""

    manifest_path = Path(record.runtime.manifest_path).resolve()
    manifest_target_error: str | None = None
    try:
        target = _load_cleanup_target_from_manifest_path(
            manifest_path=manifest_path,
            authority=authority,
            authority_value=authority_value,
            registry_record=record,
        )
    except CleanupResolutionError as exc:
        target = None
        manifest_target_error = str(exc)
    else:
        registry_session_root = _registry_record_session_root(record)
        if target is not None and target.payload is not None:
            if registry_session_root is not None and target.session_root != registry_session_root:
                raise CleanupResolutionError(
                    "The registry's manifest path differs from its recorded runtime session root."
                )
            return target
        if target is not None and (
            registry_session_root is None or registry_session_root == target.session_root
        ):
            return target
        manifest_target_error = target.parse_error if target is not None else manifest_target_error

    registry_session_root = _registry_record_session_root(record)
    if registry_session_root is None:
        detail = (
            manifest_target_error
            if manifest_target_error is not None
            else "shared-registry record did not include a usable runtime.session_root"
        )
        raise CleanupResolutionError(
            "Cleanup target resolution could not recover a runtime-owned session root from "
            f"shared-registry data: {detail}"
        )
    return _load_cleanup_target_from_session_root(
        session_root=registry_session_root,
        authority=authority,
        authority_value=authority_value,
        registry_record=record,
        parse_error=manifest_target_error,
    )


def _resolve_local_cleanup_registry_record(
    *,
    agent_id: str | None,
    agent_name: str | None,
) -> ManagedAgentRegistryRecordV3 | None:
    """Resolve one cleanup-capable lifecycle registry record."""

    if agent_id is not None:
        return resolve_cleanup_managed_agent_record_by_agent_id(agent_id)

    assert agent_name is not None
    matches = resolve_cleanup_managed_agent_records_by_name(agent_name)
    if len(matches) > 1:
        raise CleanupResolutionError(
            _format_ambiguous_cleanup_registry_matches(
                selector_name="--agent-name",
                selector_value=agent_name,
                matches=matches,
            )
        )
    if len(matches) == 1:
        return matches[0]
    return None


def _raise_if_external_cleanup_selector(
    *,
    agent_id: str | None,
    agent_name: str | None,
) -> None:
    """Reject local cleanup for external communication-only imports."""

    if agent_id is not None:
        try:
            record = load_external_managed_agent_record_by_agent_id(agent_id)
        except SessionManifestError:
            record = None
        if record is None:
            return
        raise CleanupResolutionError(
            "Local cleanup is unsupported for external communication-only managed agent "
            f"`{record.local_name}` ({record.external_agent_id}). Lifecycle is owned by "
            f"remote authority `{record.pair_api_base_url}` for remote agent "
            f"`{record.remote_agent_ref}`. Use `houmao-mgr agents external remove` only when "
            "you want to delete the local import."
        )

    assert agent_name is not None
    matches = resolve_external_managed_agent_records_by_name(agent_name)
    if not matches:
        return
    if len(matches) > 1:
        raise CleanupResolutionError(
            f"Local cleanup selector `--agent-name {agent_name}` matches multiple external "
            "communication-only imports. Use `houmao-mgr agents external remove --agent-id ...` "
            "to delete one local import."
        )
    record = matches[0]
    raise CleanupResolutionError(
        "Local cleanup is unsupported for external communication-only managed agent "
        f"`{record.local_name}` ({record.external_agent_id}). Lifecycle is owned by remote "
        f"authority `{record.pair_api_base_url}` for remote agent `{record.remote_agent_ref}`. "
        "Use `houmao-mgr agents external remove` only when you want to delete the local import."
    )


def _resolve_stopped_cleanup_target_from_runtime_root(
    *,
    agent_id: str | None,
    agent_name: str | None,
) -> ResolvedManagedSessionCleanupTarget | None:
    """Resolve one stopped cleanup target by scanning the effective runtime root."""

    assert agent_id is not None or agent_name is not None
    authority = "agent_id" if agent_id is not None else "agent_name"
    authority_value = agent_id if agent_id is not None else agent_name
    assert authority_value is not None
    runtime_root = _resolve_effective_runtime_root(None)
    matches = [
        envelope
        for envelope in discover_runtime_session_envelopes(runtime_root)
        if _stopped_envelope_matches_selector(
            envelope=envelope,
            agent_id=agent_id,
            agent_name=agent_name,
        )
    ]
    if not matches:
        return None
    if len(matches) > 1:
        candidates = ", ".join(_format_stopped_cleanup_candidate(match) for match in matches)
        raise CleanupResolutionError(
            "Stopped-session cleanup selector is ambiguous under the effective runtime root "
            f"`{runtime_root}` for `--{authority.replace('_', '-')} {authority_value}`. "
            f"Use `--manifest-path` or `--session-root` with one candidate: {candidates}"
        )
    match = matches[0]
    if match.retirement is not None:
        raise match.retirement
    return _load_cleanup_target_from_session_root(
        session_root=match.session_root,
        authority=authority,
        authority_value=authority_value,
        parse_error=None,
    )


def _stopped_envelope_matches_selector(
    *,
    envelope: RuntimeSessionEnvelope,
    agent_id: str | None,
    agent_name: str | None,
) -> bool:
    """Match stopped and retired envelopes to the requested cleanup selector."""

    if envelope.live:
        return False
    identity = envelope.retirement or envelope.payload
    if identity is None:
        return False
    if agent_id is not None:
        return identity.agent_id == agent_id
    assert agent_name is not None
    return identity.agent_name == agent_name


def _format_stopped_cleanup_candidate(envelope: RuntimeSessionEnvelope) -> str:
    """Return compact candidate metadata for an ambiguous stopped cleanup selector."""

    details = _session_envelope_details(envelope)
    ordered_keys = ("agent_id", "agent_name", "manifest_path", "session_root", "tmux_session_name")
    parts = [
        f"{key}={details[key]!r}"
        for key in ordered_keys
        if key in details and details[key] is not None
    ]
    return "{" + ", ".join(parts) + "}"


def _cleanup_session_logs(
    *,
    session_root: Path,
    live: bool,
    dry_run: bool,
    older_than_seconds: int | None,
    session_details: dict[str, object],
) -> tuple[list[CleanupAction], list[CleanupAction], list[CleanupAction], list[CleanupAction]]:
    """Return log cleanup action lists for one session root."""

    planned_actions: list[CleanupAction] = []
    applied_actions: list[CleanupAction] = []
    blocked_actions: list[CleanupAction] = []
    preserved_actions: list[CleanupAction] = []
    runtime_root = _runtime_root_for_session_path(session_root)

    paths = gateway_paths_from_session_root(session_root=session_root)
    durable_paths = (
        paths.gateway_manifest_path,
        paths.attach_path,
        paths.protocol_version_path,
        paths.desired_config_path,
        paths.state_path,
        paths.queue_path,
        paths.events_path,
    )
    for durable_path in durable_paths:
        if durable_path.exists():
            preserved_actions.append(
                CleanupAction(
                    artifact_kind="durable_gateway_state",
                    path=durable_path,
                    proposed_action="preserve",
                    reason="durable gateway state is intentionally outside log cleanup scope",
                    details=session_details,
                )
            )

    if live:
        for candidate in sorted(_iter_files(paths.logs_dir)):
            preserved_actions.append(
                CleanupAction(
                    artifact_kind="runtime_log_file",
                    path=candidate,
                    proposed_action="preserve",
                    reason="session is still live; log cleanup only targets stopped envelopes",
                    details=session_details,
                )
            )
        for candidate in (paths.current_instance_path, paths.pid_path):
            if candidate.exists():
                blocked_actions.append(
                    CleanupAction(
                        artifact_kind="runtime_run_artifact",
                        path=candidate,
                        proposed_action="remove",
                        reason="session is still live; ephemeral run markers remain in use",
                        details=session_details,
                    )
                )
        return planned_actions, applied_actions, blocked_actions, preserved_actions

    for candidate in sorted(_iter_files(paths.logs_dir)):
        if older_than_seconds is not None and not _path_is_old_enough(
            candidate,
            older_than_seconds=older_than_seconds,
            now=None,
        ):
            preserved_actions.append(
                CleanupAction(
                    artifact_kind="runtime_log_file",
                    path=candidate,
                    proposed_action="preserve",
                    reason="log artifact is newer than `--older-than-seconds`",
                    details=session_details,
                )
            )
            continue
        _apply_cleanup_action(
            action=CleanupAction(
                artifact_kind="runtime_log_file",
                path=candidate,
                proposed_action="remove",
                reason="gateway running and diagnostic log output is disposable cleanup-sensitive runtime state",
                details=session_details,
            ),
            dry_run=dry_run,
            planned_actions=planned_actions,
            applied_actions=applied_actions,
            blocked_actions=blocked_actions,
            allowed_roots=(runtime_root,),
        )

    for candidate in (paths.current_instance_path, paths.pid_path):
        if not candidate.exists():
            continue
        if older_than_seconds is not None and not _path_is_old_enough(
            candidate,
            older_than_seconds=older_than_seconds,
            now=None,
        ):
            preserved_actions.append(
                CleanupAction(
                    artifact_kind="runtime_run_artifact",
                    path=candidate,
                    proposed_action="preserve",
                    reason="run artifact is newer than `--older-than-seconds`",
                    details=session_details,
                )
            )
            continue
        _apply_cleanup_action(
            action=CleanupAction(
                artifact_kind="runtime_run_artifact",
                path=candidate,
                proposed_action="remove",
                reason="ephemeral gateway run marker belongs to a stopped session",
                details=session_details,
            ),
            dry_run=dry_run,
            planned_actions=planned_actions,
            applied_actions=applied_actions,
            blocked_actions=blocked_actions,
            allowed_roots=(runtime_root,),
        )

    return planned_actions, applied_actions, blocked_actions, preserved_actions


def _plan_or_apply_build_paths(
    *,
    candidates: Sequence[CleanupAction],
    dry_run: bool,
    planned_actions: list[CleanupAction],
    applied_actions: list[CleanupAction],
    blocked_actions: list[CleanupAction],
    preserved_actions: list[CleanupAction],
    retired_paths: set[Path],
    allowed_roots: tuple[Path, ...],
) -> None:
    """Apply build cleanup only to paths unreferenced by retired sessions."""

    for candidate in candidates:
        resolved_candidate = candidate.path.resolve()
        if any(path.is_relative_to(resolved_candidate) for path in retired_paths):
            preserved_actions.append(
                CleanupAction(
                    artifact_kind=candidate.artifact_kind,
                    path=candidate.path,
                    proposed_action="preserve",
                    reason="build artifact is still referenced by a retired session manifest",
                )
            )
            continue
        _apply_cleanup_action(
            action=candidate,
            dry_run=dry_run,
            planned_actions=planned_actions,
            applied_actions=applied_actions,
            blocked_actions=blocked_actions,
            allowed_roots=allowed_roots,
        )


def _apply_cleanup_action(
    *,
    action: CleanupAction,
    dry_run: bool,
    planned_actions: list[CleanupAction],
    applied_actions: list[CleanupAction],
    blocked_actions: list[CleanupAction],
    allowed_roots: tuple[Path, ...],
) -> None:
    """Plan or apply one cleanup action and record the outcome."""

    if not action.path.exists() and not action.path.is_symlink():
        return
    if not _cleanup_action_mutable(action, allowed_roots=allowed_roots):
        blocked_actions.append(
            CleanupAction(
                artifact_kind=action.artifact_kind,
                path=action.path,
                proposed_action=action.proposed_action,
                reason=(
                    f"{action.reason}; refusing to mutate path outside owned cleanup roots: "
                    f"{action.path}"
                ),
                details=action.details,
            )
        )
        return
    if dry_run:
        planned_actions.append(action)
        return
    try:
        remove_path(action.path, allowed_roots=allowed_roots)
    except (OSError, ValueError) as exc:
        blocked_actions.append(
            CleanupAction(
                artifact_kind=action.artifact_kind,
                path=action.path,
                proposed_action=action.proposed_action,
                reason=(
                    f"{action.reason}; removal failed: {exc}. Verify remaining artifacts before retrying."
                    if action.artifact_kind != "session_root"
                    else f"Session removal for {action.details.get('agent_id')} failed: {exc}. Registry unchanged. Verify remaining artifacts before retrying."
                ),
                details=action.details,
            )
        )
    else:
        applied_actions.append(action)


def _cleanup_action_mutable(action: CleanupAction, *, allowed_roots: tuple[Path, ...]) -> bool:
    """Return whether one planned cleanup action stays within owned cleanup roots."""

    try:
        require_owned_mutation_path(path=action.path, allowed_roots=allowed_roots)
    except ValueError:
        return False
    return True


def _cleanup_target_session_action_path(target: ResolvedManagedSessionCleanupTarget) -> Path:
    """Return the lexical path cleanup should mutate for the session-root artifact."""

    if target.resolution.get("authority") == "session_root":
        raw_value = target.resolution.get("value")
        if isinstance(raw_value, str) and raw_value.strip():
            return Path(raw_value)
    return target.session_root


def _runtime_root_for_session_path(session_root: Path) -> Path:
    """Return the owning runtime root for one runtime-owned session path."""

    if session_root.parent.parent.name == "sessions":
        return session_root.parent.parent.parent
    return session_root


def _cleanup_target_is_live(target: ResolvedManagedSessionCleanupTarget) -> bool:
    """Protect a cleanup target when liveness is observed or cannot be ruled out."""

    try:
        binding = _cleanup_target_tmux_binding(target)
    except (SessionManifestError, ValueError, OSError):
        return True
    return (
        binding is not None
        and _tmux_session_presence(binding.session_name, binding.socket_path) is not False
    )


def _cleanup_target_tmux_binding(
    target: ResolvedManagedSessionCleanupTarget,
) -> SessionManifestTmuxSectionV1 | None:
    """Return validated cleanup authority without inheriting a caller socket."""

    if target.registry_record is not None:
        return recorded_tmux_binding(target.registry_record, target.payload)
    payload = target.payload
    if payload is None or _payload_tmux_session_name(payload) is None:
        return None
    binding = payload.tmux
    require_owner_tmux_socket(
        payload.runtime.execution_binding, binding.socket_path if binding is not None else None
    )
    return binding


def _tmux_session_presence(
    session_name: str | None, socket_path: str | None, *, allow_missing_server: bool = True
) -> bool | None:
    """Report checked presence or an unavailable owner observation."""

    if session_name is None or not session_name.strip():
        return False
    if socket_path is None:
        return None
    try:
        with tmux_server_scope(socket_path):
            return tmux_session_exists(
                session_name=session_name, allow_missing_server=allow_missing_server
            )
    except TmuxCommandError:
        return None


def _cleanup_target_details(target: ResolvedManagedSessionCleanupTarget) -> dict[str, object]:
    """Return compact identity details for one resolved cleanup target."""

    details: dict[str, object] = {
        "session_root": str(target.session_root),
        "manifest_path": str(target.manifest_path),
    }
    if target.payload is not None:
        details.update(_session_identity_details(target.payload))
    elif target.registry_record is not None:
        details["agent_id"] = target.registry_record.agent_id
        details["agent_name"] = target.registry_record.agent_name
        details["lifecycle_state"] = target.registry_record.lifecycle.state
        details["tmux_session_name"] = target.registry_record.terminal.session_name
    if target.parse_error is not None:
        details["parse_error"] = target.parse_error
    return details


def _planned_cleanup_registry_action_name(
    *,
    registry_record: ManagedAgentRegistryRecordV3 | None,
    purge_registry: bool,
    allow_active_retire: bool = False,
) -> str | None:
    """Return the registry lifecycle action implied by agent removal."""

    if registry_record is None:
        return None
    if purge_registry:
        return "purge"
    if registry_record.lifecycle.state == "stopped" or (
        allow_active_retire and registry_record.lifecycle.state == "active"
    ):
        return "retire"
    return None


def _apply_cleanup_registry_lifecycle_action(
    *,
    record: ManagedAgentRegistryRecordV3,
    purge_registry: bool,
    dry_run: bool,
    planned_actions: list[CleanupAction],
    applied_actions: list[CleanupAction],
    blocked_actions: list[CleanupAction],
    allow_active_retire: bool = False,
    stop_reason_override: str | None = None,
) -> None:
    """Plan or apply the registry lifecycle mutation implied by agent removal."""

    lifecycle_action = _build_cleanup_registry_lifecycle_action(
        record=record,
        purge_registry=purge_registry,
        allow_active_retire=allow_active_retire,
    )
    if lifecycle_action is None:
        return
    if dry_run:
        planned_actions.append(lifecycle_action)
        return

    try:
        finalize_managed_removal(
            record,
            Path(record.runtime.manifest_path).parent,
            retired=None
            if purge_registry
            else _build_retired_registry_record_for_cleanup(
                record, stop_reason_override=stop_reason_override
            ),
        )
    except (SessionManifestError, OSError, ValueError) as exc:
        retry = f"houmao-mgr agents single --agent-id {record.agent_id} remove" + (
            " --purge" if purge_registry else ""
        )
        try:
            current = load_managed_agent_record_by_agent_id(record.agent_id)
        except (SessionManifestError, OSError):
            current = record
        committed = (
            current is None
            if purge_registry
            else (
                current is not None
                and current.generation_id == record.generation_id
                and current.lifecycle.state == "retired"
            )
        )
        outcome = "committed, receipt cleanup failed" if committed else "failed"
        blocked_actions.append(
            CleanupAction(
                artifact_kind=lifecycle_action.artifact_kind,
                path=lifecycle_action.path,
                proposed_action=lifecycle_action.proposed_action,
                reason=(
                    f"Session for `{record.agent_id}` removed. Registry {lifecycle_action.proposed_action} {outcome}: {exc}. "
                    f"Verify the record and retry `{retry}` for the same generation."
                ),
                details=lifecycle_action.details,
            )
        )
    else:
        applied_actions.append(lifecycle_action)


def _require_current_cleanup_authority(target: ResolvedManagedSessionCleanupTarget) -> None:
    """Recheck the selected record and manifest before removing owned artifacts."""

    record = target.registry_record
    if record is not None:
        require_same_recovery_record(record, load_managed_agent_record_by_agent_id(record.agent_id))

    try:
        handle = load_session_manifest(target.manifest_path)
        current = parse_session_manifest_payload(handle.payload, source=str(handle.path))
    except RetiredJoinedSessionError:
        raise
    except SessionManifestError:
        current = None
    require_same_recovery_manifest(target.payload, current)
    if (
        current is not None
        and target.payload is not None
        and (
            current.backend_state.get("web_identity")
            != target.payload.backend_state.get("web_identity")
            or current.native_surface != target.payload.native_surface
        )
    ):
        raise SessionManifestError("Native session identity changed before removal")


def _build_cleanup_registry_lifecycle_action(
    *,
    record: ManagedAgentRegistryRecordV3,
    purge_registry: bool,
    allow_active_retire: bool = False,
) -> CleanupAction | None:
    """Return the lifecycle registry action implied by agent removal."""

    action_name = _planned_cleanup_registry_action_name(
        registry_record=record,
        purge_registry=purge_registry,
        allow_active_retire=allow_active_retire,
    )
    if action_name is None:
        return None

    session_root = _registry_record_session_root(record)
    details = {
        "agent_id": record.agent_id,
        "agent_name": record.agent_name,
        "generation_id": record.generation_id,
        "lifecycle_state": record.lifecycle.state,
        "manifest_path": record.runtime.manifest_path,
        "session_root": str(session_root) if session_root is not None else None,
    }
    if action_name == "retire":
        return CleanupAction(
            artifact_kind="managed_agent_registry_record",
            path=record_path_for_agent_id(record.agent_id),
            proposed_action="retire",
            reason="agent removal deletes stopped runtime artifacts, so start must be disabled",
            details=details,
        )
    return CleanupAction(
        artifact_kind="managed_agent_registry_record",
        path=record_path_for_agent_id(record.agent_id),
        proposed_action="purge",
        reason="agent removal deletes runtime artifacts and operator requested full registry purge",
        details=details,
    )


def _build_retired_registry_record_for_cleanup(
    record: ManagedAgentRegistryRecordV3,
    *,
    stop_reason_override: str | None = None,
) -> ManagedAgentRegistryRecordV3:
    """Return one retired lifecycle record for post-removal publication."""

    retired_at = _coerce_now(None).isoformat(timespec="seconds")
    record_payload = record.model_dump(mode="json")
    lifecycle_payload = dict(record_payload["lifecycle"])
    lifecycle_payload.update(
        {
            "state": "retired",
            "relaunchable": False,
            "state_updated_at": retired_at,
            "stopped_at": record.lifecycle.stopped_at or retired_at,
            "stop_reason": stop_reason_override or record.lifecycle.stop_reason or "removed",
        }
    )
    terminal_payload = dict(record_payload["terminal"])
    terminal_payload["current_session_name"] = None
    terminal_payload["last_session_name"] = (
        record.terminal.last_session_name or record.terminal.session_name
    )
    record_payload["lifecycle"] = lifecycle_payload
    record_payload["terminal"] = terminal_payload
    record_payload["liveness"] = None
    record_payload["gateway"] = None
    record_payload["native_surface"] = None
    return ManagedAgentRegistryRecordV3.model_validate(record_payload)


def _registry_record_session_root(record: ManagedAgentRegistryRecordV3) -> Path | None:
    """Return the optional runtime-owned session root recorded in shared registry state."""

    session_root_value = record.runtime.session_root
    if session_root_value is not None and session_root_value.strip():
        path = Path(session_root_value)
        if path.is_absolute():
            return path.resolve()
    manifest_path = Path(record.runtime.manifest_path).resolve()
    derived_session_root = runtime_owned_session_root_from_manifest_path(manifest_path)
    if derived_session_root is None:
        return None
    return derived_session_root.resolve()


def _find_registry_record_for_session_root(
    session_root: Path,
) -> ManagedAgentRegistryRecordV3 | None:
    """Return one unique lifecycle-aware shared-registry record that matches the session root."""

    resolved_session_root = session_root.resolve()
    matches = [
        record
        for record in _list_registry_records(lifecycle_state="all")
        if _registry_record_session_root(record) == resolved_session_root
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def _format_ambiguous_cleanup_registry_matches(
    *,
    selector_name: str,
    selector_value: str,
    matches: Sequence[ManagedAgentRegistryRecordV3],
) -> str:
    """Format one explicit cleanup ambiguity error for lifecycle-aware records."""

    candidate_lines = "\n".join(
        (
            f"- agent_id={record.agent_id} "
            f"agent_name={record.agent_name} "
            f"lifecycle_state={record.lifecycle.state} "
            f"manifest_path={record.runtime.manifest_path} "
            f"session_root={_registry_record_session_root(record)}"
        )
        for record in matches
    )
    return (
        f"Local managed-session cleanup resolution is ambiguous for {selector_name} "
        f"`{selector_value}`.\nCandidates:\n{candidate_lines}\n"
        "Retry with `--agent-id <id>`, `--manifest-path`, or `--session-root`."
    )


def _coerce_now(now: datetime | None) -> datetime:
    """Return one timezone-aware UTC timestamp."""

    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None or now.utcoffset() is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _payload_tmux_session_name(payload: SessionManifestPayloadV4) -> str | None:
    """Return the resolved tmux session name from one manifest payload."""

    if payload.tmux is not None and payload.tmux.session_name:
        return payload.tmux.session_name
    return payload.tmux_session_name


def _payload_is_live(payload: SessionManifestPayloadV4) -> bool:
    """Protect a runtime envelope until the owner scope confirms absence."""

    if payload.launch_plan.hermes_profile is not None:
        try:
            require_hermes_profile_quiescent(payload.launch_plan.hermes_profile)
        except (OSError, ValueError, RuntimeError):
            return True
    session_name = _payload_tmux_session_name(payload)
    if session_name is None:
        return False
    try:
        socket_path = require_owner_tmux_socket(
            payload.runtime.execution_binding,
            payload.tmux.socket_path if payload.tmux is not None else None,
        )
    except (ValueError, OSError):
        return True
    return _tmux_session_presence(session_name, socket_path) is not False


def _path_is_old_enough(
    path: Path,
    *,
    older_than_seconds: int,
    now: datetime | None,
) -> bool:
    """Return whether one path is older than the requested threshold."""

    if older_than_seconds <= 0:
        return True
    current_time = _coerce_now(now)
    modified_at = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    return (current_time - modified_at).total_seconds() >= older_than_seconds


def _all_paths_older_than(
    paths: Sequence[Path | None],
    *,
    older_than_seconds: int,
    now: datetime,
) -> bool:
    """Return whether every existing path is old enough for cleanup."""

    return all(
        _path_is_old_enough(path, older_than_seconds=older_than_seconds, now=now)
        for path in paths
        if path is not None and path.exists()
    )


def _session_envelope_removable(
    *,
    envelope: RuntimeSessionEnvelope,
    older_than_seconds: int,
    now: datetime,
) -> tuple[bool, str]:
    """Classify whether one runtime session envelope is removable."""

    if envelope.retirement is not None:
        return False, str(envelope.retirement)
    if envelope.live:
        return False, "managed session is still live on the local host"
    if not _path_is_old_enough(
        envelope.session_root,
        older_than_seconds=older_than_seconds,
        now=now,
    ):
        return False, "session envelope is newer than `--older-than-seconds`"
    if envelope.parse_error is not None:
        return True, envelope.parse_error
    return True, "managed session no longer appears live on the local host"


def _preserved_session_build_paths(
    *,
    envelopes: Sequence[RuntimeSessionEnvelope],
    older_than_seconds: int,
    now: datetime,
) -> tuple[set[Path], set[Path]]:
    """Return preserved brain manifests and build paths referenced by retired sessions."""

    preserved: set[Path] = set()
    retired: set[Path] = set()
    for envelope in envelopes:
        if envelope.retirement is not None:
            for value in (envelope.retirement.brain_manifest_path, envelope.retirement.home_path):
                if value is not None and Path(value).is_absolute():
                    try:
                        retired.add(Path(value).resolve())
                    except (OSError, RuntimeError, ValueError):
                        continue
            continue
        removable, _ = _session_envelope_removable(
            envelope=envelope,
            older_than_seconds=older_than_seconds,
            now=now,
        )
        if removable or envelope.payload is None:
            continue
        preserved.add(Path(envelope.payload.brain_manifest_path).resolve())
    return preserved | retired, retired


def _preserved_session_credential_refs(
    *,
    runtime_root: Path,
    older_than_seconds: int,
    now: datetime,
) -> set[str]:
    """Return credential refs still referenced by preserved session envelopes."""

    refs: set[str] = set()
    for envelope in discover_runtime_session_envelopes(runtime_root):
        if envelope.retirement is not None:
            refs.update(envelope.retirement.mailbox_credential_refs)
            continue
        removable, _ = _session_envelope_removable(
            envelope=envelope,
            older_than_seconds=older_than_seconds,
            now=now,
        )
        if removable or envelope.payload is None:
            continue
        for channel in ("offline", "online"):
            mailbox = getattr(envelope.payload.launch_plan.mailboxes, channel).binding
            credential_ref = getattr(mailbox, "credential_ref", None)
            if isinstance(credential_ref, str) and credential_ref.strip():
                refs.add(credential_ref)
    return refs


def _session_identity_details(payload: SessionManifestPayloadV4) -> dict[str, object]:
    """Return compact identity details for one parsed session manifest."""

    details: dict[str, object] = {}
    if payload.agent_id is not None:
        details["agent_id"] = payload.agent_id
    if payload.agent_name is not None:
        details["agent_name"] = payload.agent_name
    session_name = _payload_tmux_session_name(payload)
    if session_name is not None:
        details["tmux_session_name"] = session_name
    return details


def _session_envelope_details(envelope: RuntimeSessionEnvelope) -> dict[str, object]:
    """Return compact details for one discovered runtime session envelope."""

    details: dict[str, object] = {
        "session_root": str(envelope.session_root),
        "manifest_path": str(envelope.manifest_path),
    }
    if envelope.tmux_session_name is not None:
        details["tmux_session_name"] = envelope.tmux_session_name
    if envelope.payload is not None:
        if envelope.payload.agent_id is not None:
            details["agent_id"] = envelope.payload.agent_id
        if envelope.payload.agent_name is not None:
            details["agent_name"] = envelope.payload.agent_name
    if envelope.parse_error is not None:
        details["parse_error"] = envelope.parse_error
    if envelope.retirement is not None:
        if envelope.retirement.agent_id is not None:
            details["agent_id"] = envelope.retirement.agent_id
        if envelope.retirement.agent_name is not None:
            details["agent_name"] = envelope.retirement.agent_name
        details["retirement"] = str(envelope.retirement)
    return details


def _iter_directories(root: Path) -> Iterable[Path]:
    """Yield direct child directories when the parent exists."""

    if not root.exists():
        return ()
    return (candidate for candidate in root.iterdir() if candidate.is_dir())


def _iter_files(root: Path) -> Iterable[Path]:
    """Yield every file or symlink under one root."""

    if not root.exists():
        return ()
    return (
        candidate for candidate in root.rglob("*") if candidate.is_file() or candidate.is_symlink()
    )


def _path_is_within(path: Path, parent: Path) -> bool:
    """Return whether one path is inside another resolved directory."""

    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True
