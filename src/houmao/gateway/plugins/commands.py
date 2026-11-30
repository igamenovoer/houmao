"""Static managed command descriptions shared by manager help and gateway admission."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib.metadata import entry_points
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

COMMAND_ENTRY_POINT = "houmao.managed_commands"
COMMAND_SCHEMA_VERSION: Literal[1] = 1
Placement = Literal["host_control_plane", "gateway_runtime", "barebone_one_off"]
ReturnClass = Literal["metadata", "preview", "body", "status_only"]


class CommandInput(BaseModel):
    """Name the CLI parameter, its typed wire field, and the legal choices."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    wire_name: str | None = None
    kind: Literal["text", "integer", "boolean"] = "text"
    location: Literal["path", "query", "body", "local"] = "body"
    positional: bool = False
    required: bool = False
    repeated: bool = False
    choices: tuple[str, ...] = ()
    group_option: bool = False
    help: str
    instance_pattern: str | None = None

    @property
    def flag(self) -> str:
        """Return the public option or positional parameter."""

        return self.name.upper() if self.positional else "--" + self.name.replace("_", "-")


class ManagedCommand(BaseModel):
    """Describe one managed intent independently of service activation or caller authority."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    operation_id: str = Field(pattern=r"^[a-z][a-z0-9._-]*$", max_length=128)
    command: tuple[str, ...] = Field(min_length=1)
    audience: Literal["agent", "operator", "integration"] = "agent"
    target: Literal["self", "selected", "public"] = "self"
    placement: Placement = "gateway_runtime"
    lookup_operation: bool = False
    text_body: bool = False
    managed_operation_id: bool = False
    binding_precondition: bool = False
    cursor_precondition: bool = False
    method: Literal["GET", "POST", "PUT", "DELETE", "PATCH"] | None = None
    path: str | None = None
    effects: tuple[str, ...] = ()
    parameters: tuple[CommandInput, ...] = ()
    permission_selector: str | None = None
    conditional_effects: tuple[str, ...] = ()
    return_class: ReturnClass = "metadata"
    result_model: type[BaseModel] | None = Field(default=None, exclude=True)
    availability: Literal["host", "gateway", "provider", "bare"] = "gateway"
    help: str = Field(min_length=1)
    recovery: str = Field(min_length=1)
    corrections: dict[str, str] = Field(default_factory=dict)
    uncertain_command: str | None = None
    uncertain_action: Literal["inspect", "reconcile"] = "inspect"

    @model_validator(mode="after")
    def validate_declaration(self) -> ManagedCommand:
        """Require routable public names, one authority and an unambiguous parameter list."""

        if any(not re.fullmatch(r"[a-z][a-z0-9-]*", part) for part in self.command):
            raise ValueError("Invalid command path")
        if self.placement == "gateway_runtime":
            if (
                not self.path
                or not self.path.startswith("/")
                or not self.method
                or not self.effects
            ):
                raise ValueError("A gateway command needs its method, route and effects")
        elif self.method or self.path:
            raise ValueError("Host and bare operations use local authority")
        if len({p.name for p in self.parameters}) != len(self.parameters):
            raise ValueError("Duplicate command parameter")
        if len(self.example.encode()) > 4096 or len((self.path or "").encode()) > 2048:
            raise ValueError("Managed command exceeds the discovery row limit")
        return self

    def project_result(self, value: JsonValue) -> JsonValue:
        """Validate and allowlist the installed operation's result before rendering it."""

        if self.result_model is None:
            return value
        return self.result_model.model_validate(value, strict=True).model_dump(
            mode="json", exclude_unset=True
        )

    @property
    def example(self) -> str:
        """Build a minimal invocation from the declared scope and required inputs."""

        if self.target == "public":
            return f"{self.method} {self.path}"
        prefix = (
            "houmao-mgr agents self"
            if self.target == "self"
            else "houmao-mgr agents single --agent-id ID"
        )
        parts = [prefix, self.command[0]]
        for group_option in (True, False):
            if not group_option:
                parts.extend(self.command[1:])
            for param in self.parameters:
                if param.required and param.group_option == group_option:
                    value = (
                        param.choices[0]
                        if param.choices
                        else "60"
                        if param.kind == "integer"
                        else param.name.upper()
                    )
                    if param.positional:
                        parts.append(value)
                    else:
                        parts.append(param.flag)
                        if param.kind != "boolean":
                            parts.append(value)
        return " ".join(parts)

    def scoped_example(self, instance: str | None = None) -> str:
        """Place instance selection on its declared group and preserve the handle scope."""

        group = self.command[0]
        if instance is None or self.lookup_operation:
            return self.example
        return self.example.replace(
            f"agents self {group}", f"agents self {group} --instance {instance}", 1
        )


class CommandContribution(BaseModel):
    """An independently installed wheel's versioned, resource-free command inventory."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1] = COMMAND_SCHEMA_VERSION
    implementation: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")
    operations: tuple[ManagedCommand, ...]


class CommandConflict(ValueError):
    """Reject an invalid contribution without removing unrelated commands."""


def validate_command_set(operations: Iterable[ManagedCommand]) -> None:
    """Reject duplicate commands, intents or overlapping routes in one namespace."""

    from houmao.agents.realm_controller.gateway_plugin_routes import paths_overlap

    seen_ids: set[str] = set()
    commands: set[tuple[str, tuple[str, ...]]] = set()
    routes: list[tuple[str, str]] = []
    for operation in operations:
        key = operation.target, operation.command
        if (
            any(
                scope == key[0] and (path == key[1][: len(path)] or key[1] == path[: len(key[1])])
                for scope, path in commands
            )
            or operation.operation_id in seen_ids
        ):
            raise CommandConflict("Duplicate managed operation ID or command path")
        seen_ids.add(operation.operation_id)
        commands.add(key)
        if operation.method and operation.path:
            if any(
                method == operation.method and paths_overlap(path, operation.path)
                for method, path in routes
            ):
                raise CommandConflict("Conflicting managed operation route")
            routes.append((operation.method, operation.path))


@dataclass
class InstalledCommands:
    """Installed descriptions and isolated package failures available without a selected agent."""

    contributions: dict[str, CommandContribution] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)


def installed_commands(core: tuple[ManagedCommand, ...] = ()) -> InstalledCommands:
    """Read static package entries, rejecting both sides of a conflict."""

    result = InstalledCommands()
    pending: dict[str, CommandContribution] = {}
    for entry in entry_points(group=COMMAND_ENTRY_POINT):
        name = entry.name
        if name in pending or name in result.errors:
            result.errors[name] = "duplicate_contribution"
            pending.pop(name, None)
            continue
        try:
            contribution = CommandContribution.model_validate(entry.load())
            if contribution.implementation != name:
                raise CommandConflict("Contribution name mismatch")
            validate_command_set(contribution.operations)
            for op in contribution.operations:
                inputs = {
                    p.wire_name or p.name
                    for p in op.parameters
                    if p.location == "path" and p.required
                }
                if inputs != set(re.findall(r"\{(\w+)\}", op.path or "")):
                    raise CommandConflict("Unmapped route parameter")
                if len(op.effects) != len(set(op.effects)) or any(
                    not re.fullmatch(r"plugin\.[A-Za-z0-9_.-]+", action) for action in op.effects
                ):
                    raise CommandConflict("Invalid managed effect")
                for p in op.parameters:
                    if (
                        p.instance_pattern
                        and "instance" not in re.compile(p.instance_pattern).groupindex
                    ):
                        raise CommandConflict("Missing instance capture")

            if any(
                op.target != "self"
                or op.placement != "gateway_runtime"
                or any(not effect.startswith(f"plugin.{name}.") for effect in op.effects)
                for op in contribution.operations
            ):
                raise CommandConflict("Optional commands require their own gateway namespace")
            pending[name] = contribution
        except Exception:
            result.errors[name] = "incompatible_command_contribution"
    # Host-only self groups also belong to the core parser.
    reserved = {op.command[0] for op in core if op.target == "self"} | {
        "access",
        "capabilities",
        "cleanup",
        "control",
        "email",
        "files",
        "gateway",
        "home",
        "identity",
        "instance-state",
        "interrupt",
        "inspect",
        "memory",
        "native-refresh",
        "prompt",
        "refresh",
        "relaunch",
        "state",
        "stop",
        "turn",
        "usage",
        "work",
        "workspace",
        "mail",
        "mailbox",
    }
    core_ids = {op.operation_id for op in core}
    for name, contribution in pending.items():
        paths = {op.command for op in contribution.operations}
        ids = {op.operation_id for op in contribution.operations}
        if (
            {p[0] for p in paths} & reserved
            or ids & core_ids
            or any(
                other != name
                and any(
                    any(
                        path[: len(op.command)] == op.command or op.command[: len(path)] == path
                        for path in paths
                    )
                    or op.operation_id in ids
                    for op in value.operations
                )
                for other, value in pending.items()
            )
        ):
            result.errors[name] = "command_conflict"
        else:
            result.contributions[name] = contribution
    return result


def command_error(
    operation: ManagedCommand,
    code: str,
    *,
    parameter: str | None = None,
    operation_id: str | None = None,
    unknown: bool = False,
    instance: str | None = None,
) -> dict[str, object]:
    """Render only declared identifiers, legal values and content-free recovery guidance."""

    recovery = "inspect"
    message = operation.recovery
    if operation.corrections.get(parameter or code):
        message = operation.corrections[parameter or code]
    elif parameter == "--instance" or code == "instance_selector_required":
        message = "Select the instance on the command group before its subcommand."
    elif code == "binding_conflict":
        message = "Inspect capabilities under the original registration."
    elif code in {"gateway_dead", "gateway_required"}:
        message = (
            "Inspect saved state, usage or turn logs, or relaunch the agent."
            if code == "gateway_dead"
            else "A bare agent has no gateway or queue. Launch without --no-gateway to use this operation."
        )
    if unknown:
        recovery = "reconcile"
        message = "Check the outcome with the original operation ID."
        if (
            operation.uncertain_command
            and operation_id
            and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", operation_id)
        ):
            qualifier = (
                f" --instance {instance}"
                if instance and re.fullmatch(r"[a-z][a-z0-9-]{0,62}", instance)
                else ""
            )
            recovery = operation.uncertain_action
            message = operation.uncertain_command.replace("{selector}", qualifier).replace(
                "{operation_id}", operation_id
            )
    scope = (
        "houmao-mgr agents self"
        if operation.target == "self"
        else "houmao-mgr agents single --agent-id ID"
    )
    result: dict[str, object] = {
        "code": code,
        "operation": operation.operation_id,
        "dispatch_outcome": "unknown" if unknown else "not_sent",
        "message": message,
        "recovery": {"action": recovery, "command": message},
        "help_command": scope + " " + " ".join(operation.command) + " --help",
    }
    if (
        code
        in {
            "invalid_args",
            "invalid_parameter",
            "unsupported_option",
            "concrete_recipients_required",
        }
        and not unknown
    ):
        result["recovery"] = {"action": "correct_input", "command": message}
    if parameter:
        result["parameter"] = parameter
    if operation_id and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", operation_id):
        result["operation_id"] = operation_id
    return result
