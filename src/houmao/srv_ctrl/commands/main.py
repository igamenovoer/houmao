"""Top-level click command tree for `houmao-mgr`."""

from __future__ import annotations

import sys

import click

from houmao.agents.realm_controller.errors import BrainLaunchRuntimeError
from houmao.version import get_version

from .ag_ui_authoring import ag_ui_authoring_group
from .admin import admin_group
from .agents import agents_group
from .internals import internals_group
from .invocation import (
    ManagerInvocation,
    add_nested_output_options,
    discover_invocation,
    show_discovered_help,
    show_json_usage_error,
)
from .mailbox import mailbox_group
from .manual import manual_group
from .output import OutputContext, output_options, resolve_print_style
from .project import project_group
from .system_skills import system_skills_group

_HOUMAO_DOCS_URL = "https://igamenovoer.github.io/houmao/"
_ROOT_HELP_EPILOG = (
    f"Read operating guides with houmao-mgr manual. More detailed docs: {_HOUMAO_DOCS_URL}"
)


@click.group(name="houmao-mgr", invoke_without_command=True, epilog=_ROOT_HELP_EPILOG)
@click.version_option(version=get_version())
@output_options
@click.pass_context
def cli(ctx: click.Context, print_style: str | None) -> None:
    """Houmao manager CLI for local projects and managed-agent workflows."""

    ctx.ensure_object(dict)
    if "output" not in ctx.obj:
        ctx.obj["output"] = OutputContext(style=resolve_print_style(print_style))
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


cli.add_command(admin_group)
cli.add_command(ag_ui_authoring_group)
cli.add_command(agents_group)
cli.add_command(internals_group)
cli.add_command(mailbox_group)
cli.add_command(manual_group)
cli.add_command(project_group)
cli.add_command(system_skills_group)
add_nested_output_options(cli)


def _render_uncaught_exception(exc: Exception) -> click.ClickException:
    """Convert one uncaught maintained-command exception into CLI error text."""

    exception_name = exc.__class__.__name__
    detail = str(exc).strip()
    if detail:
        message = (
            "Unexpected internal error while running `houmao-mgr`: "
            f"{detail} (exception: {exception_name})."
        )
    else:
        message = (
            f"Unexpected internal error while running `houmao-mgr` (exception: {exception_name})."
        )
    return click.ClickException(message)


def main(argv: list[str] | None = None) -> int:
    """Run the click CLI and return an exit code."""

    args = list(sys.argv[1:] if argv is None else argv)
    invocation: ManagerInvocation | None = None
    try:
        invocation = discover_invocation(cli, args)
        if invocation.explicit_help:
            show_discovered_help(invocation)
            return 0
        result = cli.main(
            args=args,
            prog_name="houmao-mgr",
            standalone_mode=False,
            obj={"output": OutputContext(style=invocation.style)},
        )
    except click.UsageError as exc:
        if invocation is not None and invocation.style == "json":
            show_json_usage_error(exc, invocation)
        else:
            exc.show()
        return exc.exit_code
    except click.ClickException as exc:
        exc.show()
        return exc.exit_code
    except BrainLaunchRuntimeError as exc:
        rendered = click.ClickException(str(exc))
        rendered.show()
        return rendered.exit_code
    except click.Abort:
        click.echo("Aborted!", err=True)
        return 1
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else 1
    except Exception as exc:
        rendered = _render_uncaught_exception(exc)
        rendered.show()
        return rendered.exit_code
    return result if isinstance(result, int) else 0
