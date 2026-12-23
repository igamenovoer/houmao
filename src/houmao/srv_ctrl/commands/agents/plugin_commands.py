"""Construct installed command help offline and invoke a single authorized gateway operation."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
import json
import os
import re
import shutil
import sqlite3
import stat
from typing import Any, Literal, cast
from urllib.parse import quote, urlencode
from uuid import uuid4

import click
from pydantic import JsonValue

from houmao.agents.realm_controller.errors import GatewayHttpError
from houmao.agents.realm_controller.gateway_client import GatewayClient
from houmao.agents.realm_controller.self_manifest import VerifiedSelfManifest, resolve_self_manifest
from houmao.gateway.agent_commands import core_definitions
from houmao.gateway.capabilities import Capability
from houmao.gateway.plugins.commands import (
    CommandInput,
    ManagedCommand,
    command_error,
    installed_commands,
)
from houmao.srv_ctrl.commands.managed_agents import _require_live_gateway_client_for_controller
from houmao.srv_ctrl.commands.output import emit


@contextmanager
def _journal(manifest: VerifiedSelfManifest) -> Iterator[sqlite3.Connection]:
    """Open the original generation's private, synchronous operation journal."""

    folder = manifest.path.parent / "managed-operations"
    folder.mkdir(mode=0o700, exist_ok=True)
    st = folder.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077:
        raise ValueError("operation_journal_unavailable")
    path = folder / "operations.sqlite3"
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        st = os.fstat(descriptor)
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.geteuid()
            or st.st_mode & 0o077
            or st.st_nlink != 1
        ):
            raise ValueError("operation_journal_unavailable")
    finally:
        os.close(descriptor)
    db = sqlite3.connect(path)
    try:
        with db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS operations (id TEXT PRIMARY KEY, owner TEXT, generation TEXT, command TEXT, fingerprint TEXT, instance TEXT, binding TEXT)"
            )
            yield db
    finally:
        db.close()


class InstanceSelectionError(ValueError):
    """Offer the caller only the instances returned by its authorized capability pages."""

    def __init__(self, candidates: list[Capability]) -> None:
        super().__init__("instance_selector_required")
        self.m_commands: list[str] = [row.command for row in candidates]


def _select(client: GatewayClient, operation: ManagedCommand, instance: str | None) -> Capability:
    """Find every eligible instance under the caller's exact authority before selecting one."""

    candidates: list[Capability] = []
    cursor = None
    seen: set[str] = set()
    while True:
        page = client.capabilities(
            limit=100, cursor=cursor, operation_id=operation.operation_id, instance=instance
        )
        candidates.extend(
            row
            for row in page.operations
            if row.operation_id == operation.operation_id
            and row.instance
            and (not instance or row.instance == instance)
        )
        cursor = page.next_cursor
        if cursor is None:
            break
        if cursor in seen:
            raise ValueError("capabilities_cursor_changed")
        seen.add(cursor)
    if len(candidates) > 1:
        raise InstanceSelectionError(candidates)
    if not candidates:
        raise ValueError("operation_unavailable")
    return candidates[0]


def bind_parser_inputs(operation: ManagedCommand, scope: click.Group) -> ManagedCommand:
    """Bind canonical core metadata to the Click parameters used by the installed leaf."""

    command: click.Command = scope
    for segment in operation.command:
        if not isinstance(command, click.Group):
            # Memory memo's selected verb is a required Click Choice argument.
            if any(
                isinstance(p, click.Argument)
                and isinstance(p.type, click.Choice)
                and segment in p.type.choices
                for p in command.params
            ):
                break
            raise ValueError(f"Missing command for {operation.operation_id}")
        command = command.commands[segment]
    declared = {p.name: p for p in operation.parameters}
    inputs: list[CommandInput] = []
    if operation.command[0] == "files" and operation.command[1] != "mounts":
        draft = operation.path is not None and (
            "/draft/" in operation.path or operation.command[1:] == ("lease", "renew")
        )
        inputs.append(
            CommandInput(
                name="draft" if draft else "mount",
                required=True,
                group_option=True,
                location="local",
                help="Select the qualified draft or file mount.",
            )
        )
    for param in command.params:
        if (
            not param.name
            or getattr(param, "hidden", False)
            or param.name
            in {"print_style", "operation", "agent_id", "agent_name", "pair_port", "port"}
        ):
            continue
        positional = isinstance(param, click.Argument)
        name = param.name if positional else param.opts[0].lstrip("-").replace("-", "_")
        known = declared.get(name)
        wire = (known.wire_name if known else None) or name
        location: Literal["path", "query", "body"] = (
            "path"
            if "{" + wire + "}" in (operation.path or "")
            else "query"
            if operation.method == "GET"
            else "body"
        )
        if known:
            inputs.append(known)
            continue
        choices = (
            tuple(str(v) for v in param.type.choices)
            if isinstance(param.type, click.Choice)
            else ()
        )
        inputs.append(
            CommandInput(
                name=name,
                positional=positional,
                required=bool(param.required),
                repeated=param.multiple,
                wire_name=wire,
                location=location,
                kind="integer"
                if isinstance(param.type, click.types.IntParamType)
                else "boolean"
                if isinstance(param.type, click.types.BoolParamType)
                else "text",
                choices=choices,
                help=getattr(param, "help", None) or name.replace("_", " "),
            )
        )
    return operation.model_copy(update={"parameters": tuple(inputs)})


def _parameter(spec: CommandInput) -> click.Parameter:
    """Use the same wire names, legal values, and option arity as the static description."""

    kind: click.ParamType[Any] = (
        click.Choice(spec.choices)
        if spec.choices
        else click.INT
        if spec.kind == "integer"
        else click.STRING
    )
    if spec.positional:
        return click.Argument([spec.name], type=kind, required=spec.required)
    return click.Option(
        [spec.flag],
        type=click.BOOL if spec.kind == "boolean" else kind,
        required=spec.required,
        multiple=spec.repeated,
        is_flag=spec.kind == "boolean",
        help=spec.help,
    )


def _execute(operation: ManagedCommand, parameters: dict[str, Any]) -> None:
    """Use a verified self and its original selection for exactly one dispatch."""

    ctx = click.get_current_context()
    assert ctx.parent is not None
    group = ctx.parent
    while group.parent is not None and group.info_name != operation.command[0]:
        group = group.parent
    instance = group.params.get("instance")
    examples: list[str] = []
    op_id: str | None = None
    started = False
    code = "operation_unavailable"
    try:
        manifest = resolve_self_manifest()
        generation = manifest.record.generation_id
        if manifest.payload.gateway_mode == "bare":
            raise ValueError("gateway_required")
        # Record the intent before any network probe, challenge, or provider request.
        if operation.managed_operation_id:
            op_id = uuid4().hex
            fingerprint = sha256(
                json.dumps(parameters, sort_keys=True, ensure_ascii=False).encode()
            ).hexdigest()
            with _journal(manifest) as db:
                db.execute(
                    "INSERT INTO operations VALUES (?, ?, ?, ?, ?, ?, NULL)",
                    (
                        op_id,
                        manifest.agent_id,
                        generation,
                        operation.operation_id,
                        fingerprint,
                        instance,
                    ),
                )
        binding = None
        if operation.lookup_operation:
            op_id = str(parameters["operation_id"])
            with _journal(manifest) as db:
                original = db.execute(
                    "SELECT instance, binding FROM operations WHERE id=? AND owner=? AND generation=?",
                    (op_id, manifest.agent_id, generation),
                ).fetchone()
            if original is None or not original[0] or not original[1]:
                emit(
                    operation.project_result(
                        {"operation_id": op_id, "status": "unknown", "coverage": "no_local_intent"}
                    )
                )
                return
            instance, binding = original
        route = operation.path
        assert route is not None and operation.method is not None
        query: dict[str, str] = {}
        body: dict[str, JsonValue] = {}
        for param in operation.parameters:
            value = parameters.get(param.name)
            if value is None or value == ():
                continue
            key = param.wire_name or param.name
            if param.instance_pattern:
                match = re.fullmatch(param.instance_pattern, value)
                if match is None:
                    raise ValueError("invalid_message_handle")
                if instance and match["instance"] != instance:
                    raise ValueError("handle_instance_mismatch")
                instance = match["instance"]
            if param.location == "path":
                route = route.replace("{" + key + "}", quote(str(value), safe=""))
            elif param.location == "query":
                query[key] = str(value)
            else:
                body[key] = list(value) if param.repeated else value
        client = _require_live_gateway_client_for_controller(manifest)
        selected = _select(client, operation, instance)
        if binding is not None and selected.binding_id != binding:
            raise ValueError("binding_conflict")
        if not selected.binding_id or selected.readiness == "unsupported":
            raise ValueError("operation_unavailable")
        if operation.managed_operation_id:
            with _journal(manifest) as db:
                db.execute(
                    "UPDATE operations SET instance=?, binding=? WHERE id=?",
                    (selected.instance, selected.binding_id, op_id),
                )
            body["operation_id"] = op_id
        base = "/v1/plugins/" + quote(cast(str, selected.instance), safe="")
        if operation.binding_precondition:
            body["expected_binding_id"] = selected.binding_id
        if operation.cursor_precondition:
            facts = client.request_plugin_json("GET", base + "/mail/cursor")
            if (
                not isinstance(facts, dict)
                or facts.get("binding_id") != selected.binding_id
                or not isinstance(facts.get("cursor_ref"), str)
            ):
                raise ValueError("binding_conflict")
            body["expected_cursor"] = facts["cursor_ref"]
        path = base + route + ("?" + urlencode(query) if query else "")
        if operation.text_body:
            handle = parameters["handle"]
            with client.plugin_text_body(path, handle=handle) as (stream, checksum):
                if ctx.obj["output"].style == "json":
                    emit(
                        {
                            "handle": handle,
                            "body_md5": checksum,
                            "body": stream.read().decode("utf-8"),
                        }
                    )
                else:
                    shutil.copyfileobj(stream, click.get_binary_stream("stdout"))
            return
        started = True
        result = client.request_plugin_json(operation.method, path, body=body or None)
        emit(operation.project_result(result))
        return
    except GatewayHttpError as exc:
        try:
            detail = json.loads(exc.detail)
        except ValueError:
            detail = None
        declared_outcome = None
        if isinstance(detail, dict):
            safe = detail.get("error", detail)
            if isinstance(safe, dict):
                provider_code = safe.get("code", safe.get("error_code"))
                if isinstance(provider_code, str) and provider_code in {
                    "operation_conflict",
                    "operation_forbidden",
                    "stale_connection_token",
                    "unknown_actor",
                    "actor_not_found",
                    "invalid_recipient",
                    "unsupported_recipient",
                    "concrete_recipients_required",
                    "message_handle_stale",
                    "invalid_message_handle",
                    "event_not_found",
                    "provider_unavailable",
                    "registration_changed",
                    "binding_conflict",
                    "invalid_args",
                    "permission_denied",
                    "history_event_unenumerable",
                    "cursor_stale",
                    "cursor_conflict",
                    "content_limit",
                    "receiver_unavailable",
                    "operation_pending",
                }:
                    code = str(provider_code)
                declared_outcome = safe.get("dispatch_outcome")
                if declared_outcome == "not_sent":
                    started = False
        if declared_outcome != "unknown" and exc.status_code in {401, 403, 404, 422}:
            started = False
    except InstanceSelectionError as exc:
        examples = exc.m_commands
        code = "instance_selector_required"
    except (ValueError, OSError, sqlite3.Error, click.ClickException) as exc:
        known = {
            "instance_selector_required",
            "operation_unavailable",
            "handle_instance_mismatch",
            "invalid_message_handle",
            "binding_conflict",
            "gateway_required",
            "operation_journal_unavailable",
        }
        public = str(exc).partition(":")[0]
        code = public if public in known | {"gateway_dead"} else "operation_unavailable"
    unknown = bool(started and operation.managed_operation_id)
    failure = command_error(
        operation,
        code,
        operation_id=op_id,
        unknown=unknown,
        instance=selected.instance if unknown else instance,
    )
    if examples:
        failure["choices"] = examples
        failure["message"] = "Choose the intended instance: " + " or ".join(examples)
    click.echo(
        json.dumps({"error": failure})
        if ctx.obj["output"].style == "json"
        else f"{code}. {failure['message']}",
        err=True,
    )
    ctx.exit(1)


class InstalledCommand(click.Command):
    """Keep the installed intent available to the parser's error renderer."""

    def __init__(self, operation: ManagedCommand, **kwargs: Any) -> None:
        super().__init__(operation.command[-1], **kwargs)
        self.m_operation: ManagedCommand = operation


def _leaf(operation: ManagedCommand) -> click.Command:
    """Construct a resource-free leaf for help and a single typed invocation."""

    def run(**values: Any) -> None:
        """Execute the registered managed operation."""
        _execute(operation, values)

    return InstalledCommand(
        operation,
        params=[_parameter(p) for p in operation.parameters],
        callback=run,
        help=operation.help,
        epilog=f"Returns {operation.return_class.replace('_', ' ')}. Example: {operation.example}",
    )


def install_managed_commands(scope: click.Group) -> None:
    """Publish optional nested help while leaving uninstalled services undiscovered."""

    inventory = installed_commands(core_definitions())
    scope.help = (
        "Inspect your verified runtime and its capabilities. Use chat for live team discussion "
        "with CCCC Actors, cccc-mail for deferred correspondence, email for mailbox addresses, "
        "and agents single work submit for a Houmao agent ID. Operators use control prompt for "
        "verbatim input. Integrations use owner-enabled public notices. For selected-agent "
        "start, stop, restart, or remove, use houmao-mgr agents single --agent-id <id> ..."
    )
    scope.epilog = (
        "Install houmao-cccc for managed chat and deferred CCCC Mail."
        if "cccc" not in inventory.contributions
        else None
    )
    instance_groups = {
        op.command[0]
        for entry in inventory.contributions.values()
        for op in entry.operations
        if not op.lookup_operation
    }
    for contribution in inventory.contributions.values():
        for operation in contribution.operations:
            parent = scope
            for segment in operation.command[:-1]:
                child = parent.commands.get(segment)
                if child is None:
                    params = (
                        []
                        if parent is not scope or segment not in instance_groups
                        else [
                            click.Option(
                                ["--instance"], help="Select one configured instance by name."
                            )
                        ]
                    )
                    child = click.Group(
                        segment,
                        params=params,
                        help={
                            "chat": "Discuss work with the other Actors in your CCCC Group. Start with members.",
                            "cccc-mail": "Exchange deferred correspondence. Consume advances the Mail cursor.",
                            "operations": "Look up the result of an earlier write.",
                        }.get(
                            segment,
                            contribution.implementation.upper() + " " + segment + " operations.",
                        ),
                    )
                    parent.add_command(child)
                assert isinstance(child, click.Group)
                parent = child
            parent.add_command(_leaf(operation))

    chat = scope.commands.get("chat")
    if isinstance(chat, click.Group):

        def retired_pull() -> None:
            """Give the managed inbox correction before resolving any identity."""

            ctx = click.get_current_context()
            correction = "houmao-mgr agents self chat inbox"
            fields = {
                "code": "retired_operation",
                "operation": "chat.pull",
                "dispatch_outcome": "not_sent",
                "help_command": correction + " --help",
                "message": "Use " + correction + ".",
            }
            click.echo(
                json.dumps({"error": fields})
                if ctx.obj["output"].style == "json"
                else fields["message"],
                err=True,
            )
            ctx.exit(2)

        chat.add_command(
            click.Command(
                "pull",
                help="Managed agents read unread previews with houmao-mgr agents self chat inbox.",
                hidden=True,
                callback=retired_pull,
                context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
            )
        )
