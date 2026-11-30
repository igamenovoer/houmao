"""Canonical managed commands backed by the gateway operation permission selectors."""

from __future__ import annotations

from functools import cache
from typing import Literal, cast

from houmao.gateway.file_edits.contracts import FILE_EDIT_PATH, FILE_REQUESTS
from houmao.gateway.operations import (
    CORE_OPERATIONS,
    MAIL_ACTIONS,
    COMMAND_INVOKE,
    SELECT_SESSION,
    OVERRIDE_MODEL,
    OPERATOR_PROMPT,
    ATTACHMENT_ACTION,
    RAW_INPUT,
    PROMPT,
)
from houmao.gateway.plugins.commands import (
    CommandInput,
    ManagedCommand,
    ReturnClass,
    validate_command_set,
)


def _route(
    name: str,
    command: str,
    method: str,
    path: str,
    help_text: str,
    *,
    effects: tuple[str, ...] = (),
    target: Literal["self", "selected", "public"] = "self",
    result: ReturnClass = "metadata",
    inputs: tuple[CommandInput, ...] = (),
) -> ManagedCommand:
    """Resolve the operation's registered method and path before advertising the command."""

    route = CORE_OPERATIONS[method, path]
    if route.permission is not None:
        effects = (route.permission.action, *effects)
    conditional = {
        "prompt": (
            COMMAND_INVOKE.action,
            SELECT_SESSION.action,
            OVERRIDE_MODEL.action,
            OPERATOR_PROMPT.action,
        ),
        "reminder-create": (
            PROMPT.action,
            RAW_INPUT.action,
            COMMAND_INVOKE.action,
            SELECT_SESSION.action,
        ),
        "reminder-update": (
            PROMPT.action,
            RAW_INPUT.action,
            COMMAND_INVOKE.action,
            SELECT_SESSION.action,
        ),
        "mail": (ATTACHMENT_ACTION,)
        if command in {"email send", "email reply", "email post"}
        else (),
    }
    return ManagedCommand(
        operation_id=name,
        command=tuple(command.split()),
        target=target,
        audience="integration"
        if target == "public"
        else "operator"
        if target == "selected"
        else "agent",
        path=path,
        method=cast(Literal["GET", "POST", "PUT", "DELETE"], method),
        effects=effects,
        permission_selector=route.selector,
        conditional_effects=conditional.get(route.selector or "", ()),
        help=help_text,
        parameters=inputs,
        return_class=result,
        recovery="Verify the selected agent and gateway with agents self state.",
    )


@cache
def core_definitions() -> tuple[ManagedCommand, ...]:
    """Expose core host inspection and gateway operations without selecting a runtime."""

    channel = CommandInput(
        name="channel",
        choices=("offline", "online"),
        location="path",
        required=True,
        help="Select the active mailbox channel.",
    )
    text = CommandInput(name="text", required=True, help="Submit the supplied text.")
    dispatch = CommandInput(
        name="dispatch", choices=("immediate", "queued"), help="Select the dispatch policy."
    )
    result: list[ManagedCommand] = [
        ManagedCommand(
            operation_id="agent.identity",
            command=("identity",),
            placement="host_control_plane",
            availability="host",
            help="Verify the local agent identity from its manifest.",
            recovery="Run inside the selected managed runtime.",
        ),
        _route(
            "agent.state",
            "state",
            "GET",
            "/v1/status",
            "Read verified runtime state. Saved evidence remains available after gateway loss.",
        ),
        _route(
            "agent.usage",
            "usage",
            "GET",
            "/v1/usage",
            "Inspect recorded model usage and provider evidence.",
        ),
        _route(
            "agent.capabilities",
            "capabilities",
            "GET",
            "/v1/capabilities",
            "List operations visible to this caller.",
        ),
        _route(
            "work.submit",
            "work submit",
            "POST",
            "/v1/work-requests",
            "Quote attributed work for a Houmao agent ID.",
            inputs=(text,),
            target="selected",
            result="status_only",
        ),
        _route(
            "control.prompt",
            "control prompt",
            "POST",
            "/v1/control/prompt",
            "Submit verbatim native input.",
            inputs=(text.model_copy(update={"wire_name": "prompt"}), dispatch),
            target="selected",
            result="status_only",
        ),
        _route(
            "control.interrupt",
            "control interrupt",
            "POST",
            "/v1/control/interrupt",
            "Interrupt the selected native execution.",
            inputs=(dispatch,),
            target="selected",
            result="status_only",
        ),
        _route(
            "gateway.send-keys",
            "gateway send-keys",
            "POST",
            "/v1/control/send-keys",
            "Send a raw key sequence to an eligible gateway-owned terminal.",
            inputs=(
                CommandInput(
                    name="sequence", required=True, help="Send the selected key sequence."
                ),
                CommandInput(
                    name="escape_special_keys", kind="boolean", help="Treat key tokens literally."
                ),
            ),
            result="status_only",
        ),
        _route(
            "public.notices",
            "public notices",
            "POST",
            "/v1/public/notices",
            "Submit an owner-enabled public integration notice.",
            target="public",
            result="status_only",
        ),
        _route(
            "email.status",
            "email status",
            "GET",
            "/v1/email/status",
            "Inspect mailbox channels, addresses and bindings.",
        ),
        _route(
            "memory.status",
            "memory status",
            "GET",
            "/v1/memory",
            "Inspect gateway-owned memory paths.",
        ),
    ]
    for action in MAIL_ACTIONS:
        listing = action == "list"
        inputs: tuple[CommandInput, ...] = (channel,)
        if listing:
            inputs += (
                CommandInput(
                    name="read_state",
                    location="query",
                    choices=("any", "read", "unread"),
                    help="Select messages by read state.",
                ),
            )
        result.append(
            _route(
                "email." + action,
                "email " + action,
                "GET" if listing else "POST",
                "/v1/email/{channel}/" + ("messages" if listing else action),
                f"Run the {action} operation on the selected email channel.",
                inputs=inputs,
                result="metadata"
                if listing
                else "body"
                if action in {"read", "peek"}
                else "status_only",
            )
        )
    for action, method, path in (
        ("show", "GET", "/v1/memory/memo"),
        ("set", "PUT", "/v1/memory/memo"),
        ("append", "POST", "/v1/memory/memo/append"),
    ):
        result.append(
            _route(
                "memory.memo." + action,
                "memory memo " + action,
                method,
                path,
                f"{action.capitalize()} the gateway memory memo.",
                result="body" if action == "show" else "status_only",
            )
        )
    for action in ("tree", "resolve", "read", "write", "append", "delete"):
        result.append(
            _route(
                "memory.pages." + action,
                "memory " + action,
                "POST",
                "/v1/memory/pages/" + action,
                f"{action.capitalize()} selected memory pages.",
                result="body" if action == "read" else "metadata",
            )
        )
    for action, method, path in (
        ("list", "GET", "/v1/reminders"),
        ("create", "POST", "/v1/reminders"),
        ("get", "GET", "/v1/reminders/{reminder_id}"),
        ("set", "PUT", "/v1/reminders/{reminder_id}"),
        ("remove", "DELETE", "/v1/reminders/{reminder_id}"),
    ):
        result.append(
            _route(
                "reminders." + action,
                "gateway reminders " + action,
                method,
                path,
                f"{action.capitalize()} gateway reminders.",
            )
        )
    for action, method in (("status", "GET"), ("enable", "PUT"), ("disable", "DELETE")):
        result.append(
            _route(
                "mail-notifier." + action,
                "gateway mail-notifier " + action,
                method,
                "/v1/mail-notifier/{channel}",
                f"Inspect or change the {action} operation on the mailbox notifier.",
                inputs=(channel,),
            )
        )
    for name, (_model, file_action) in FILE_REQUESTS.items():
        command = name.removeprefix("draft/").replace("/", " ")
        if name in {"draft/list", "draft/read", "draft/diff"}:
            # The same CLI leaf selects its qualified draft when --draft is supplied.
            continue
        result.append(
            _route(
                "files." + name.replace("/", "."),
                "files " + command,
                "POST",
                f"{FILE_EDIT_PATH}/{name}",
                f"Use the selected agent's file {command} operation.",
                effects=(file_action or "files.read",),
            )
        )
    validate_command_set(result)
    return tuple(result)


@cache
def core_commands() -> tuple[ManagedCommand, ...]:
    """Read each installed core parser leaf's inputs without selecting a target or provider."""

    from houmao.srv_ctrl.commands.agents.core import agents_self_group, agents_single_group
    from houmao.srv_ctrl.commands.agents.plugin_commands import bind_parser_inputs

    return tuple(
        bind_parser_inputs(op, agents_self_group if op.target == "self" else agents_single_group)
        if op.target != "public"
        else op
        for op in core_definitions()
    )


@cache
def bare_commands() -> tuple[ManagedCommand, ...]:
    """Advertise only the operations the one-off local client can actually perform."""

    available = {
        "agent.identity",
        "agent.state",
        "control.prompt",
        "control.interrupt",
        "work.submit",
        *("email." + action for action in ("status", *MAIL_ACTIONS)),
    }
    results = []
    for command in core_commands():
        if command.operation_id not in available:
            continue
        host = command.operation_id in {"agent.identity", "agent.state"}
        results.append(
            command.model_copy(
                update={
                    "operation_id": "bare." + command.operation_id,
                    "placement": "host_control_plane" if host else "barebone_one_off",
                    "availability": "host" if host else "bare",
                    "path": None,
                    "method": None,
                    "effects": (),
                    "conditional_effects": (),
                    "permission_selector": None,
                    "parameters": tuple(
                        p.model_copy(update={"choices": ("immediate",)})
                        if p.name == "dispatch"
                        else p
                        for p in command.parameters
                    ),
                }
            )
        )
    return tuple(results)
