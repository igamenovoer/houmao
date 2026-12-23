"""Validated arguments and read-only classification for owner v1 operations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
from typing import Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from houmao.agents.realm_controller.gateway_models import (
    GatewayChatSessionSelectorV1,
    GatewayPromptAdmissionPolicy,
    GatewayTuiTrackingTimingOverridesV1,
)
from houmao.agents.realm_controller.managed_control import validate_optional_service_timeout
from houmao.agents.realm_controller.models import RelaunchChatSessionSelection
from houmao.execution.models import ExecutionOperation, ExecutionRequestV1
from houmao.execution.tmux_selection import TmuxServerSelector
from houmao.gateway.deployment import validate_gateway_access_config_path
from houmao.project.launch_request import (
    ProjectCreateRequest,
    ProjectLaunchRequest,
    ProjectRebuildRequest,
)


class OwnerAdmissionError(ValueError):
    """Reject an operation before mutation using a safe public diagnostic.

    A failure after mutation begins must retain uncertainty.
    """

    def __init__(self, code: str, message: str) -> None:
        """Keep the stable refusal code separate from the message."""

        super().__init__(message)
        self.m_code: str = code

    @property
    def code(self) -> str:
        """Return the machine-readable refusal code."""

        return self.m_code


class LaunchArguments(ProjectLaunchRequest):
    """Fresh launch options and a project directory interpreted by the owner."""

    project_dir: str | None = None


class CreateArguments(ProjectCreateRequest):
    """Non-starting create options and a project directory interpreted by the owner."""

    project_dir: str | None = None


class RebuildArguments(ProjectRebuildRequest):
    """Stopped-home rebuild options and a project directory interpreted by the owner."""

    project_dir: str | None = None


ProjectBirthArguments = LaunchArguments | CreateArguments | RebuildArguments
_ProjectBirthModel = TypeVar(
    "_ProjectBirthModel", LaunchArguments, CreateArguments, RebuildArguments
)


class NoArguments(BaseModel):
    """Accept no operation-specific parameters."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class InterruptArguments(NoArguments):
    """Select the immediate or queued control path and reminder-pausing policy."""

    dispatch: Literal["immediate", "queued"] = "immediate"
    pause_reminders: bool = True


class PromptArguments(NoArguments):
    """Provider prompt and optional model or turn timeout overrides."""

    dispatch: Literal["immediate", "queued"] = "immediate"
    prompt: str = Field(min_length=1)
    admission_policy: GatewayPromptAdmissionPolicy | None = None
    chat_session: GatewayChatSessionSelectorV1 | None = None
    model: str | None = None
    reasoning_level: int | None = Field(default=None, ge=0)
    turn_timeout_seconds: float | None = None
    inactivity_timeout_seconds: float | None = None

    @field_validator("turn_timeout_seconds", "inactivity_timeout_seconds", mode="before")
    @classmethod
    def _validate_service_timeouts(cls, value: object) -> float | None:
        """Validate optional positive finite turn budgets."""

        return validate_optional_service_timeout(value, field_name="turn timeout")


class RefreshArguments(NoArguments):
    """Bound the owner-side refresh by the v1 operation deadline."""

    timeout_seconds: float = Field(gt=0, le=120)


class StartArguments(NoArguments):
    """Choose an optional provider chat session for `start`."""

    chat_session: RelaunchChatSessionSelection | None = None


class RestartArguments(NoArguments):
    """Choose a provider chat session and optional full generation reset for `restart`."""

    chat_session: RelaunchChatSessionSelection | None = None
    full: bool = False


class RemoveArguments(NoArguments):
    """Control `remove` preview, active teardown, and registry purge."""

    dry_run: bool = False
    force: bool = False
    purge: bool = False


class GatewayAttachArguments(NoArguments):
    """Gateway startup posture and an optional owner-side access policy."""

    background: bool = False
    tui_tracking_timing_overrides: GatewayTuiTrackingTimingOverridesV1 | None = None
    access_config_path: str | None = None

    @field_validator("access_config_path", mode="before")
    @classmethod
    def _valid_access_path(cls, value: object) -> str:
        """Check the path shape without opening it."""

        return validate_gateway_access_config_path(value)


class CleanupArguments(NoArguments):
    """Select a maintenance cleanup operation (`logs` or `mailbox`) and dry-run posture."""

    kind: Literal["logs", "mailbox"]
    dry_run: bool = False


@dataclass(frozen=True)
class OwnerOperation:
    """A request whose finite arguments have been validated before owner setup."""

    request: ExecutionRequestV1
    arguments: NoArguments | ProjectBirthArguments
    read_only: bool


@dataclass(frozen=True)
class _ControlOperation:
    """Pair a control argument schema with its default effect classification."""

    arguments: type[NoArguments] = NoArguments
    read_only: bool = False


_OBSERVE = _ControlOperation(read_only=True)
_CONTROL_OPERATIONS: dict[ExecutionOperation, _ControlOperation] = {
    "describe": _OBSERVE,
    "state": _OBSERVE,
    "inspect": _OBSERVE,
    "capture": _OBSERVE,
    "resume": _OBSERVE,
    "home": _OBSERVE,
    "status": _OBSERVE,
    "refresh_check": _OBSERVE,
    "gateway_status": _OBSERVE,
    "interrupt": _ControlOperation(InterruptArguments),
    "start": _ControlOperation(StartArguments),
    "stop": _ControlOperation(),
    "restart": _ControlOperation(RestartArguments),
    "remove": _ControlOperation(RemoveArguments),
    "gateway_detach": _ControlOperation(),
    "prompt": _ControlOperation(PromptArguments),
    "refresh": _ControlOperation(RefreshArguments),
    "gateway_attach": _ControlOperation(GatewayAttachArguments),
    "cleanup": _ControlOperation(CleanupArguments),
}


def validate_owner_operation(request: ExecutionRequestV1) -> OwnerOperation:
    """Validate the v1 wire shape for a single owner operation."""

    if request.operation == "launch":
        return OwnerOperation(
            request, _project_birth_arguments(request, LaunchArguments), read_only=False
        )
    if request.operation == "create":
        return OwnerOperation(
            request, _project_birth_arguments(request, CreateArguments), read_only=False
        )
    if request.operation == "rebuild":
        if request.agent_id is None:
            raise OwnerAdmissionError("agent_required", "An exact managed-agent ID is required.")
        return OwnerOperation(request, _rebuild_arguments(request), read_only=False)
    definition = _CONTROL_OPERATIONS[request.operation]
    values = dict(request.arguments)
    if set(values) - set(definition.arguments.model_fields):
        raise OwnerAdmissionError("invalid_arguments", "Unsupported finite operation arguments.")
    if request.operation != "describe" and request.agent_id is None:
        raise OwnerAdmissionError("agent_required", "An exact managed-agent ID is required.")
    if request.operation == "refresh":
        values.setdefault("timeout_seconds", request.deadline_seconds)
    try:
        # JSON mode accepts nested chat-session selections in wire form.
        arguments = definition.arguments.model_validate_json(json.dumps(values))
    except ValidationError:
        raise OwnerAdmissionError(
            "invalid_arguments", "Invalid finite operation arguments."
        ) from None
    read_only = definition.read_only or (
        isinstance(arguments, (CleanupArguments, RemoveArguments)) and arguments.dry_run
    )
    return OwnerOperation(request, arguments, read_only)


def _rebuild_arguments(request: ExecutionRequestV1) -> RebuildArguments:
    """Validate rebuild options and require argument identity to match request.agent_id."""

    assert request.agent_id is not None
    values = dict(request.arguments)
    provided_agent_id = values.get("agent_id")
    if provided_agent_id is None:
        values["agent_id"] = request.agent_id
    elif provided_agent_id != request.agent_id:
        raise OwnerAdmissionError(
            "identity_mismatch",
            "Rebuild argument agent_id differs from the requested agent identity.",
        )
    return _project_birth_arguments_from_values(values, RebuildArguments)


def _project_birth_arguments(
    request: ExecutionRequestV1, model_cls: type[_ProjectBirthModel]
) -> _ProjectBirthModel:
    """Validate create or launch options without consulting the CLI parser."""

    return _project_birth_arguments_from_values(dict(request.arguments), model_cls)


def _project_birth_arguments_from_values(
    values: Mapping[str, object], model_cls: type[_ProjectBirthModel]
) -> _ProjectBirthModel:
    """Validate project create/launch/rebuild arguments against their typed Pydantic model."""

    if set(values) - set(model_cls.model_fields):
        raise OwnerAdmissionError("invalid_arguments", "Unsupported project launch parameter.")
    sources = [
        value for field in ("profile", "specialist") if (value := values.get(field)) is not None
    ]
    if len(sources) != 1 or not isinstance(sources[0], str) or not sources[0].strip():
        raise OwnerAdmissionError(
            "invalid_arguments", "Select exactly one nonempty project launch source."
        )
    if (
        "project_dir" in values
        and values["project_dir"] is not None
        and not isinstance(values["project_dir"], str)
    ):
        raise OwnerAdmissionError("invalid_arguments", "Invalid project launch path.")
    server, socket_path = values.get("tmux_server"), values.get("tmux_socket_path")
    if server is not None or socket_path is not None:
        try:
            TmuxServerSelector.model_validate({"server": server, "socket_path": socket_path})
        except ValueError:
            raise OwnerAdmissionError(
                "invalid_tmux_server",
                "Invalid tmux selector. Use an absolute --tmux-socket-path with --tmux-server socket.",
            ) from None
    try:
        arguments = model_cls.model_validate(values)
    except ValidationError:
        raise OwnerAdmissionError("invalid_arguments", "Invalid project launch value.") from None
    try:
        arguments.validate_combinations()
    except ValueError as exc:
        raise OwnerAdmissionError("invalid_arguments", str(exc)) from None
    return arguments
