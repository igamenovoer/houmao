"""Discover manager help and output options before running command callbacks."""

from __future__ import annotations

from copy import copy
from dataclasses import dataclass
import json
from typing import Any

import click

from houmao.srv_ctrl.commands.output import PrintStyle, resolve_print_style


class SelectorUsageError(click.UsageError):
    """Report a selector problem using only known option labels and safe guidance."""

    def __init__(self, message: str, *option_names: str) -> None:
        super().__init__(message, ctx=click.get_current_context(silent=True))
        self.m_option_names: tuple[str, ...] = option_names


@dataclass(frozen=True)
class ManagerInvocation:
    """The known command path and output settings from the invocation's grammar."""

    contexts: tuple[click.Context, ...]
    style: PrintStyle
    explicit_help: bool
    unknown_command: bool


def add_nested_output_options(root: click.Group) -> None:
    """Let Click parse the root's print options at nested command positions."""

    options: list[click.Option] = []
    for param in root.params:
        if isinstance(param, click.Option) and param.name == "print_style":
            option = copy(param)
            option.hidden = True
            option.expose_value = False
            options.append(option)

    def add_to_children(group: click.Group) -> None:
        """Extend each existing command without changing its callback parameters."""

        for command in group.commands.values():
            if not any(param.name == "print_style" for param in command.params):
                command.params.extend(options)
            if isinstance(command, click.Group):
                add_to_children(command)

    add_to_children(root)


def _probe_options(
    context: click.Context, args: list[str]
) -> tuple[dict[str, Any], list[str], list[click.Parameter], bool]:
    """Parse tokens quietly, leaving validation and parameter callbacks to Click."""

    parser = context.command.make_parser(context)
    process_option = parser._process_opts
    malformed = False

    def process_for_discovery(arg: str, state: Any) -> None:
        """Keep probing after an option error so a trailing style still applies."""

        nonlocal malformed
        try:
            process_option(arg, state)
        except click.UsageError:
            malformed = True

    # Use the same option arity and token consumption as execution, including
    # custom options. Only this probe ignores option errors and continues.
    parser._process_opts = process_for_discovery  # type: ignore[method-assign]
    values, rest, order = parser.parse_args(list(args))
    return values, rest, order, malformed


def discover_invocation(root: click.Group, args: list[str]) -> ManagerInvocation:
    """Find the deepest recognized command and explicit help without runtime access."""

    command: click.Command = root
    name = "houmao-mgr"
    context: click.Context | None = None
    contexts: list[click.Context] = []
    style: str | None = None
    explicit_help = False
    unknown_command = False
    malformed_options = False
    while True:
        context = command.context_class(
            command,
            info_name=name,
            parent=context,
            **{**command.context_settings, "resilient_parsing": True},
        )
        contexts.append(context)
        values, remaining, order, malformed = _probe_options(context, args)
        malformed_options |= malformed
        if isinstance(values.get("print_style"), str):
            style = values["print_style"]
        eager = next(
            (param for param in order if isinstance(param, click.Option) and param.is_eager), None
        )
        if eager is not None:
            explicit_help = eager is command.get_help_option(context) and not malformed_options
            break
        if not isinstance(command, click.Group) or not remaining:
            break
        name, *child_args = remaining
        if context.token_normalize_func is not None:
            name = context.token_normalize_func(name)
        child = command.get_command(context, name)
        if child is None:
            unknown_command = not name.startswith("-")
            if unknown_command:
                # There is no child parser to observe a trailing print flag.
                context.allow_interspersed_args = True
                trailing_values, _, _, _ = _probe_options(context, args)
                if isinstance(trailing_values.get("print_style"), str):
                    style = trailing_values["print_style"]
            break
        command = child
        args = child_args

    return ManagerInvocation(
        tuple(contexts), resolve_print_style(style), explicit_help, unknown_command
    )


def show_discovered_help(invocation: ManagerInvocation) -> None:
    """Print the selected Click help with options declared on its parent groups."""

    context = invocation.contexts[-1]
    click.echo(context.get_help(), color=context.color)
    for parent in invocation.contexts[1:-1]:
        records = [
            record
            for option in parent.command.params
            if isinstance(option, click.Option)
            and (record := option.get_help_record(parent)) is not None
        ]
        if records:
            formatter = parent.make_formatter()
            with formatter.section(f"Options for {parent.command_path}"):
                formatter.write_dl(records)
            click.echo(f"\n{formatter.getvalue().rstrip()}", color=context.color)


def show_usage_error(error: click.UsageError, invocation: ManagerInvocation) -> None:
    """Render safe, operation-specific corrections in the requested print style."""

    command_path = [ctx.info_name for ctx in invocation.contexts if ctx.info_name is not None]
    options = {
        flag
        for ctx in invocation.contexts
        for param in ctx.command.get_params(ctx)
        if isinstance(param, click.Option)
        for flag in (*param.opts, *param.secondary_opts)
    }
    parameters: list[str] = []
    reason = "invalid_usage"
    message = "Check the command's required arguments and options."
    if isinstance(error, SelectorUsageError):
        reason = "invalid_selector"
        message = error.message
        parameters = [name for name in error.m_option_names if name in options]
    elif isinstance(error, click.NoSuchOption):
        reason = "unknown_option"
        message = "Use a supported option for this command."
    elif isinstance(error, click.BadOptionUsage):
        reason = "invalid_option"
        message = "Check this option's value requirements in the help."
        if error.option_name in options:
            parameters = [error.option_name]
    elif isinstance(error, click.BadParameter):
        if isinstance(error, click.MissingParameter):
            reason = "missing_parameter"
            message = "Supply the required argument or option."
        else:
            reason = "invalid_parameter"
            message = "Supply a valid value for the argument or option."
        if isinstance(error.param, click.Option):
            parameters = [flag for flag in error.param.opts if flag in options]
        elif isinstance(error.param, click.Argument):
            parameters = [error.param.human_readable_name]
    elif invocation.unknown_command:
        reason = "unknown_command"
        message = "Choose a subcommand listed in the help."

    if len(command_path) >= 4 and command_path[1:3] == ["agents", "self"]:
        from houmao.gateway.plugins.commands import command_error
        from houmao.srv_ctrl.commands.agents.plugin_commands import InstalledCommand

        command = invocation.contexts[-1].command
        if command_path[3:] == ["chat"] and isinstance(command, click.Group):
            command = command.commands.get("members", command)
        op = command.m_operation if isinstance(command, InstalledCommand) else None
        if op is not None and isinstance(error, click.NoSuchOption):
            known = {"--mode", "--group", "--connection-token", "--token", "--instance"}
            parameter = error.option_name if error.option_name in known else None
            diagnostic = command_error(op, "unsupported_option", parameter=parameter)
            diagnostic.update(
                reason=reason,
                command_path=command_path,
                parameters=[parameter] if parameter else [],
            )
            if invocation.style == "json":
                click.echo(json.dumps({"error": diagnostic}), err=True)
            else:
                click.echo(f"{diagnostic['message']} See {diagnostic['help_command']}.", err=True)
            return
    if (
        isinstance(error, click.NoSuchOption)
        and error.option_name == "--unread-only"
        and command_path[-2:] == ["email", "list"]
    ):
        message = "Use --read-state unread."
        parameters = ["--unread-only"]
        if invocation.style != "json":
            click.echo(message, err=True)
            return
    if invocation.style != "json":
        error.show()
        return

    payload = {
        "code": "usage_error",
        "reason": reason,
        "message": message,
        "command_path": command_path,
        "parameters": parameters,
        "help_command": " ".join((*command_path, "--help")),
    }
    click.echo(json.dumps({"error": payload}), err=True)
