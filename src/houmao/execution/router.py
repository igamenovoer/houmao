"""Operator-side routing that preserves admitted owner identity without local fallback."""

from __future__ import annotations

from pathlib import Path
from time import monotonic
from typing import Literal, cast

import click

from houmao.agents.realm_controller.native_surface import WebNativeSurfaceV1
from houmao.execution.locators import (
    ExecutorAgentLocatorV1,
    load_executor_locator,
    publish_executor_locator,
)
from houmao.execution.models import (
    ExecutionOperation,
    ExecutionRequestV1,
    ExecutionResponseV1,
    JsonObject,
    route_fingerprint,
)
from houmao.execution.profiles import load_execution_profile
from houmao.execution.transports import execute_request
from houmao.project.launch_request import (
    ProjectCreateRequest,
    ProjectLaunchRequest,
    ProjectRebuildRequest,
)


def execute_bound_operation(
    locator: ExecutorAgentLocatorV1,
    operation: ExecutionOperation,
    arguments: JsonObject | None = None,
) -> ExecutionResponseV1:
    """Describe and operate on the pinned owner; never retry a mutation or local substitute."""

    started = monotonic()
    profile = load_execution_profile(locator.profile_name)
    if route_fingerprint(profile) != locator.binding.route_fingerprint:
        raise click.ClickException(
            "Execution profile changed authority; refusing to retarget agent."
        )
    arguments = dict(arguments or {})
    budget = profile.timeout_seconds
    if operation == "refresh":
        supplied_timeout = arguments.get("timeout_seconds", budget)
        if (
            isinstance(supplied_timeout, bool)
            or not isinstance(supplied_timeout, (int, float))
            or not 0 < supplied_timeout <= 120
        ):
            raise click.ClickException("Invalid finite refresh deadline.")
        budget = min(budget, float(supplied_timeout))
    remaining = budget - (monotonic() - started)
    if remaining <= 0:
        raise click.ClickException("Execution deadline expired before owner discovery.")
    described = execute_request(
        profile,
        ExecutionRequestV1(
            operation="describe",
            expected_binding=locator.binding,
            agent_id=locator.agent_id,
            deadline_seconds=remaining,
        ),
    )
    if described.outcome != "completed":
        return described
    if described.binding != locator.binding:
        raise click.ClickException("Owner reported a different execution binding.")
    identity = described.result.get("identity")
    if not isinstance(identity, dict) or identity.get("agent_id") != locator.agent_id:
        raise click.ClickException("Owner reported a different managed-agent identity.")
    if (identity.get("tool"), identity.get("mode"), identity.get("backend")) != (
        locator.tool,
        locator.mode,
        locator.backend,
    ):
        raise click.ClickException(
            "Execution owner run mode differs from the locator. Reconcile the owner before retrying."
        )
    if operation == "describe":
        return described
    generation = described.result.get("generation_id")
    if not isinstance(generation, str):
        raise click.ClickException("Owner did not report an authoritative generation.")
    remaining = budget - (monotonic() - started)
    if remaining <= 0:
        raise click.ClickException("Execution deadline expired before mutation admission.")
    if operation == "refresh":
        arguments["timeout_seconds"] = remaining
    return execute_request(
        profile,
        ExecutionRequestV1(
            operation=operation,
            arguments=arguments,
            expected_binding=locator.binding,
            agent_id=locator.agent_id,
            generation_id=generation,
            deadline_seconds=remaining,
        ),
    )


def require_execution_result(response: ExecutionResponseV1) -> JsonObject:
    """Return confirmed results or surface safe owner failure/uncertainty information."""

    if response.outcome != "completed":
        if (
            response.error_code
            in {
                "invalid_run_mode",
                "unusable_mode_authority",
                "invalid_lifecycle_state",
                "remove_blocked",
            }
            and response.error_message
        ):
            raise click.ClickException(response.error_message)
        raise click.ClickException(
            f"Execution {response.outcome}: {response.error_code}; request={response.request_id}. "
            "Inspect the owning agent before deliberately retrying."
        )
    return response.result


def _submit_birth_with_executor(
    *,
    operation: Literal["create", "launch"],
    executor: str,
    request: ProjectLaunchRequest | ProjectCreateRequest,
    project_dir: Path | None = None,
) -> None:
    """Submit a `create` or `launch` operation to an execution owner and publish its locator."""

    from houmao.srv_ctrl.commands.output import emit

    profile = load_execution_profile(executor)
    arguments = cast(JsonObject, request.model_dump(mode="json"))
    arguments["project_dir"] = str(project_dir) if project_dir is not None else profile.project_root
    response = execute_request(
        profile,
        ExecutionRequestV1(
            operation=operation,
            arguments=arguments,
            deadline_seconds=profile.timeout_seconds,
        ),
    )
    result = require_execution_result(response)
    identity = result.get("agent_id")
    name = result.get("agent_name")
    if not isinstance(identity, str) or not isinstance(name, str) or response.binding is None:
        raise click.ClickException(
            f"Owner {operation} returned no admitted identity; inspect before retrying."
        )
    is_stopped = operation == "create" or result.get("lifecycle_state") == "stopped"
    try:
        locator = ExecutorAgentLocatorV1.model_validate(
            {
                "agent_id": identity,
                "agent_name": name,
                "tool": result.get("tool"),
                "mode": result.get("mode"),
                "backend": result.get("backend"),
                "profile_name": profile.name,
                "binding": response.binding,
            }
        )
        if locator.mode == "web" and result.get("native_surface") is not None:
            surface = WebNativeSurfaceV1.model_validate(result.get("native_surface"))
            result["native_surface"] = cast(JsonObject, surface.model_dump(mode="json"))
            result["browser_origin"] = surface.origin
            result["native_session_id"] = surface.native_session_id
            result["browser_handoff"] = "owner_context_required"
        elif locator.mode == "web" and not is_stopped:
            WebNativeSurfaceV1.model_validate(result.get("native_surface"))
        publish_executor_locator(locator)
    except (OSError, ValueError):
        emit(
            {
                "outcome": "partial_success",
                "agent_id": identity,
                "execution_context": response.binding.model_dump(mode="json"),
                "locator_published": False,
                "recovery": f"houmao-mgr admin executors reconcile --executor {executor} --agent-id {identity}",
            }
        )
        raise click.ClickException(
            f"Owner {operation} succeeded; operator locator publication failed. Do not {operation} again."
        ) from None
    # A remote terminal command requires the owner's tmux socket and OS context;
    # stopped `create` results omit attach_command and terminal_handoff altogether.
    if is_stopped:
        result.pop("attach_command", None)
        result.pop("terminal_handoff", None)
    elif locator.mode == "tui":
        result.pop("attach_command", None)
        result["terminal_handoff"] = "owner_context_required"
    emit({**result, "execution_context": response.binding.model_dump(mode="json")})


def create_with_executor(
    executor: str, request: ProjectCreateRequest, *, project_dir: Path | None = None
) -> None:
    """Delegate non-starting `project agents create` to a trusted execution owner."""

    _submit_birth_with_executor(
        operation="create",
        executor=executor,
        request=request,
        project_dir=project_dir,
    )


def launch_with_executor(
    executor: str, request: ProjectLaunchRequest, *, project_dir: Path | None = None
) -> None:
    """Enter a trusted target before any caller-side project or runtime preparation."""

    _submit_birth_with_executor(
        operation="launch",
        executor=executor,
        request=request,
        project_dir=project_dir,
    )


def rebuild_with_executor(
    executor: str | None, request: ProjectRebuildRequest, *, project_dir: Path | None = None
) -> None:
    """Delegate `project agents rebuild` to the bound execution owner without context migration."""

    from houmao.srv_ctrl.commands.output import emit

    existing_locator = load_executor_locator(request.agent_id)
    if existing_locator is not None:
        if executor is not None and executor != existing_locator.profile_name:
            raise click.ClickException(
                f"Managed agent `{request.agent_id}` is bound to execution profile "
                f"`{existing_locator.profile_name}`; refusing to rebuild under `{executor}`."
            )
        profile_name = existing_locator.profile_name
        profile = load_execution_profile(profile_name)
        arguments = cast(JsonObject, request.model_dump(mode="json"))
        arguments["project_dir"] = (
            str(project_dir) if project_dir is not None else profile.project_root
        )
        response = execute_bound_operation(existing_locator, "rebuild", arguments)
    else:
        if executor is None:
            raise click.ClickException(
                f"No execution locator was found for `{request.agent_id}`; pass `--executor`."
            )
        profile_name = executor
        profile = load_execution_profile(profile_name)
        started = monotonic()
        described = execute_request(
            profile,
            ExecutionRequestV1(
                operation="describe",
                agent_id=request.agent_id,
                deadline_seconds=profile.timeout_seconds,
            ),
        )
        described_result = require_execution_result(described)
        generation = described_result.get("generation_id")
        if described.binding is None or not isinstance(generation, str):
            raise click.ClickException("Owner did not return an authoritative binding/generation.")
        remaining = profile.timeout_seconds - (monotonic() - started)
        if remaining <= 0:
            raise click.ClickException("Execution deadline expired before rebuild admission.")
        arguments = cast(JsonObject, request.model_dump(mode="json"))
        arguments["project_dir"] = (
            str(project_dir) if project_dir is not None else profile.project_root
        )
        response = execute_request(
            profile,
            ExecutionRequestV1(
                operation="rebuild",
                arguments=arguments,
                expected_binding=described.binding,
                agent_id=request.agent_id,
                generation_id=generation,
                deadline_seconds=remaining,
            ),
        )

    result = require_execution_result(response)
    identity = result.get("agent_id")
    name = result.get("agent_name")
    if identity != request.agent_id or not isinstance(name, str) or response.binding is None:
        raise click.ClickException(
            "Owner rebuild returned no matching admitted identity; inspect before retrying."
        )
    try:
        locator = ExecutorAgentLocatorV1.model_validate(
            {
                "agent_id": identity,
                "agent_name": name,
                "tool": result.get("tool"),
                "mode": result.get("mode"),
                "backend": result.get("backend"),
                "profile_name": profile_name,
                "binding": response.binding,
            }
        )
        publish_executor_locator(locator)
    except (OSError, ValueError):
        emit(
            {
                "outcome": "partial_success",
                "agent_id": identity,
                "execution_context": response.binding.model_dump(mode="json"),
                "locator_published": False,
                "recovery": f"houmao-mgr admin executors reconcile --executor {profile_name} --agent-id {identity}",
            }
        )
        raise click.ClickException(
            "Owner rebuild succeeded; operator locator update failed."
        ) from None
    result.pop("attach_command", None)
    result.pop("terminal_handoff", None)
    emit({**result, "execution_context": response.binding.model_dump(mode="json")})


def reconcile_executor_agent(executor: str, agent_id: str) -> ExecutorAgentLocatorV1:
    """Recover an admitted owner identity without another launch or context migration."""

    profile = load_execution_profile(executor)
    response = execute_request(
        profile,
        ExecutionRequestV1(
            operation="describe",
            agent_id=agent_id,
            deadline_seconds=profile.timeout_seconds,
        ),
    )
    result = require_execution_result(response)
    identity = result.get("identity")
    if not isinstance(identity, dict) or response.binding is None:
        raise click.ClickException("Owner did not return an admitted managed identity.")
    name = identity.get("agent_name")
    observed_id = identity.get("agent_id") or identity.get("tracked_agent_id")
    if observed_id != agent_id or not isinstance(name, str):
        raise click.ClickException("Owner identity does not match reconciliation target.")
    return publish_executor_locator(
        ExecutorAgentLocatorV1.model_validate(
            {
                "agent_id": agent_id,
                "agent_name": name,
                "tool": identity.get("tool"),
                "mode": identity.get("mode"),
                "backend": identity.get("backend"),
                "profile_name": executor,
                "binding": response.binding,
            }
        )
    )
