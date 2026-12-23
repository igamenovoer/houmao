"""Local managed-session cleanup and removal commands for `houmao-mgr agents`."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import click

from houmao.agents.realm_controller.errors import SessionManifestError

from ..cleanup_support import emit_cleanup_payload
from ..common import managed_agent_selector_options
from ..runtime_cleanup import (
    CleanupResolutionError,
    cleanup_managed_session_logs,
    cleanup_managed_session_mailbox,
    remove_managed_agent_session,
)


def _cleanup_target_options(function: Callable[..., Any]) -> Callable[..., Any]:
    """Attach the shared managed-session cleanup target options."""

    function = click.option(
        "--session-root",
        type=click.Path(path_type=Path, file_okay=False, dir_okay=True),
        default=None,
        help="Explicit runtime-owned session root for a stopped managed session; symlink escapes outside Houmao-owned runtime roots are rejected.",
    )(function)
    function = click.option(
        "--manifest-path",
        type=click.Path(path_type=Path, file_okay=True, dir_okay=False),
        default=None,
        help="Explicit runtime-owned session manifest path for a stopped managed session; cleanup never deletes outside Houmao-owned runtime roots.",
    )(function)
    return managed_agent_selector_options(function)


@click.group(name="cleanup")
def cleanup_group() -> None:
    """Local managed-session maintenance cleanup (`logs` and `mailbox`)."""


def _retired_cleanup_session() -> None:
    """Reject retired `cleanup session` before resolving any target."""

    raise click.ClickException(
        "Retired command. Use `houmao-mgr agents single --agent-id <id> remove "
        "[--dry-run] [--force] [--purge]`."
    )


cleanup_group.add_command(
    click.Command(
        "session",
        callback=_retired_cleanup_session,
        hidden=True,
        context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
    )
)


@click.command(name="remove")
@click.option(
    "--dry-run",
    is_flag=True,
    help="Preview removal actions without deleting artifacts or updating the registry.",
)
@click.option(
    "--force",
    is_flag=True,
    help="Stop a healthy, degraded, or stale active managed agent before removing its session.",
)
@click.option(
    "--purge",
    is_flag=True,
    help="Delete the registry record completely instead of retiring it.",
)
@managed_agent_selector_options
def remove_agent_command(
    dry_run: bool,
    force: bool,
    purge: bool,
    agent_id: str | None,
    agent_name: str | None,
) -> None:
    """Remove a managed agent's session envelope while preserving managed memory."""

    if _route_executor_remove(
        agent_id=agent_id,
        agent_name=agent_name,
        dry_run=dry_run,
        force=force,
        purge=purge,
    ):
        return

    try:
        payload = remove_managed_agent_session(
            agent_id=agent_id,
            agent_name=agent_name,
            dry_run=dry_run,
            force=force,
            purge=purge,
        )
    except (CleanupResolutionError, SessionManifestError) as exc:
        raise click.ClickException(str(exc)) from exc

    blocked = payload.get("blocked_actions")
    if not dry_run and isinstance(blocked, list) and blocked:
        first = blocked[0]
        reason = (
            str(first.get("reason"))
            if isinstance(first, dict) and first.get("reason")
            else "Managed agent removal was blocked."
        )
        raise click.ClickException(reason)

    emit_cleanup_payload(payload)


@cleanup_group.command(name="logs")
@click.option(
    "--dry-run",
    is_flag=True,
    help="Preview removable log-style artifacts without deleting them.",
)
@_cleanup_target_options
def cleanup_logs_command(
    dry_run: bool,
    agent_id: str | None,
    agent_name: str | None,
    manifest_path: Path | None,
    session_root: Path | None,
) -> None:
    """Clean session-local runtime log artifacts for one managed session."""

    if _route_executor_cleanup("logs", agent_id, agent_name, manifest_path, session_root, dry_run):
        return

    _run_and_emit_cleanup(
        lambda: cleanup_managed_session_logs(
            agent_id=agent_id,
            agent_name=agent_name,
            manifest_path=manifest_path,
            session_root=session_root,
            dry_run=dry_run,
        )
    )


@cleanup_group.command(name="mailbox")
@click.option(
    "--dry-run",
    is_flag=True,
    help="Preview removable session-local mailbox secrets without deleting them.",
)
@_cleanup_target_options
def cleanup_mailbox_command(
    dry_run: bool,
    agent_id: str | None,
    agent_name: str | None,
    manifest_path: Path | None,
    session_root: Path | None,
) -> None:
    """Clean session-local mailbox secret material for one managed session."""

    if _route_executor_cleanup(
        "mailbox", agent_id, agent_name, manifest_path, session_root, dry_run
    ):
        return

    _run_and_emit_cleanup(
        lambda: cleanup_managed_session_mailbox(
            agent_id=agent_id,
            agent_name=agent_name,
            manifest_path=manifest_path,
            session_root=session_root,
            dry_run=dry_run,
        )
    )


def _run_and_emit_cleanup(build_payload: Callable[[], dict[str, object]]) -> None:
    """Run one cleanup producer and emit the resulting JSON payload."""

    try:
        emit_cleanup_payload(build_payload())
    except (CleanupResolutionError, SessionManifestError) as exc:
        raise click.ClickException(str(exc)) from exc


def _route_executor_remove(
    *,
    agent_id: str | None,
    agent_name: str | None,
    dry_run: bool,
    force: bool,
    purge: bool,
) -> bool:
    """Delegate selected-agent removal to its bound execution owner."""

    from houmao.execution.locators import forget_executor_locator
    from houmao.execution.router import execute_bound_operation, require_execution_result
    from houmao.srv_ctrl.commands.managed_agents import _resolve_executor_target_for_selector
    from houmao.srv_ctrl.commands.output import emit

    if agent_id is None and agent_name is None:
        return False
    target = _resolve_executor_target_for_selector(agent_id=agent_id, agent_name=agent_name)
    if target is None:
        return False
    assert target.executor_locator is not None
    response = execute_bound_operation(
        target.executor_locator,
        "remove",
        {
            "dry_run": dry_run,
            "force": force,
            "purge": purge,
        },
    )
    result = require_execution_result(response)
    blocked = result.get("blocked_actions")
    if purge and not dry_run and not blocked:
        forget_executor_locator(target.executor_locator.agent_id)
    emit({**result, "execution_context": target.executor_locator.binding.model_dump(mode="json")})
    return True


def _route_executor_cleanup(
    kind: str,
    agent_id: str | None,
    agent_name: str | None,
    manifest_path: Path | None,
    session_root: Path | None,
    dry_run: bool,
) -> bool:
    """Delegate selected-agent maintenance cleanup before interpreting any owner-local paths."""

    from houmao.execution.router import execute_bound_operation, require_execution_result
    from houmao.srv_ctrl.commands.managed_agents import _resolve_executor_target_for_selector
    from houmao.srv_ctrl.commands.output import emit

    if agent_id is None and agent_name is None:
        return False
    target = _resolve_executor_target_for_selector(agent_id=agent_id, agent_name=agent_name)
    if target is None:
        return False
    if manifest_path is not None or session_root is not None:
        raise click.ClickException(
            "Executor cleanup uses its saved agent authority; omit path overrides."
        )
    assert target.executor_locator is not None
    response = execute_bound_operation(
        target.executor_locator,
        "cleanup",
        {
            "kind": kind,
            "dry_run": dry_run,
        },
    )
    result = require_execution_result(response)
    emit({**result, "execution_context": target.executor_locator.binding.model_dump(mode="json")})
    return True
