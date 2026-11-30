"""Agent-facing CCCC commands through the verified gateway or a selected Actor."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from typing import Any, NoReturn, cast
from urllib.parse import quote, unquote, urlencode, urlsplit

import httpx
from houmao.gateway.access import validate_gateway_base_url
from houmao.gateway.client import (
    GatewayClient,
    GatewayHttpError,
    load_gateway_client_binding,
    managed_self_agent_id,
    managed_self_gateway_client,
)
from houmao.gateway.plugins.recovery import recovery_fields, safe_recovery_detail
from pydantic import JsonValue, ValidationError

from houmao_cccc.client import _SAFE_CODES, MAX_BATCH_BYTES, MAX_BATCH_MESSAGES, ProviderError
from houmao_cccc.configuration import (
    MAIL_MAX_BYTES,
    MAIL_MAX_LIMIT,
    CcccConfiguration,
    normalize_endpoint,
    valid_group_assertion,
)
from houmao_cccc.direct import invoke_direct, load_direct_profile
from houmao_cccc.direct_handles import DirectHandles
from houmao_cccc.models import INSTANCE_PATTERN, JSON_OBJECT, MESSAGE_HANDLE, QUEUE_TOKEN_MAX_LENGTH

_PLUGIN_ROUTE = re.compile(rf"^/v1/plugins/{INSTANCE_PATTERN}(?:/|$)")
_OPTION_NAME = re.compile(r"--?[A-Za-z][A-Za-z0-9-]{0,63}")
_INBOX_MAX_BYTES = 1048576
_GATEWAY_URL_GUIDANCE = (
    "Use the gateway base URL, such as http://127.0.0.1:43000, with --gateway-url. "
    "Select the plugin with --instance."
)
_HISTORY_GUIDANCE = "Select the exact message in authorized CCCC chat history."
_GATEWAY_GROUP_GUIDANCE = "Select the intended Group with --gateway-url and --instance."
_DIRECT_GROUP_GUIDANCE = "Select a --direct-profile for the intended Group."
_INBOX_GUIDE = """\
  houmao-cccc chat inbox
  houmao-cccc chat details --handle "$HANDLE"
  houmao-cccc chat ack --handle "$HANDLE"
  houmao-cccc chat reply --handle "$HANDLE" --operation-id "$REPLY_ID" --text 'Reviewed.'

  Select a handle from the inbox, or event.handle from your send result.
  Mark one inbox message as read using its handle. Reading or replying leaves it unread.
  Use a fresh reply ID for each new reply and reuse it to retry that reply.
"""
_COMMON_COMMANDS = (
    """\
Gateway commands (verified managed self):
  houmao-cccc binding
  houmao-cccc members --group "$GROUP_ID"
  houmao-cccc chat send --to "$ACTOR_ID" --operation-id "$SEND_ID" --text 'Please review this.'
  houmao-cccc chat history --limit 20
  houmao-cccc chat deliveries --handle "$HANDLE"
  houmao-cccc chat deliveries --handle "$HANDLE" --recipient "$PEER"
  houmao-cccc chat mark-processed --handle "$HANDLE"
"""
    + _INBOX_GUIDE
    + """

  The instance selects the Group. Chat history shows the visible conversation.
  Chat inbox shows the addressed unread messages. Send resolves its connection
  token from members unless you supply an explicit --connection-token.
  For explicit gateway selection, place --gateway-url, --instance and any
  required --signer-binding before the command.

Direct commands (explicit Actor profile):
  houmao-cccc --direct-profile "$PROFILE" members --group "$GROUP_ID"
  houmao-cccc --direct-profile "$PROFILE" chat pull
  houmao-cccc --direct-profile "$PROFILE" chat ack --handle "$HANDLE"
  houmao-cccc --direct-profile "$PROFILE" chat reply --handle "$HANDLE" --operation-id "$REPLY_ID" --text 'Reviewed.'
  houmao-cccc --direct-profile "$PROFILE" chat deliveries --event-id "$EVENT_ID"

  Use the item handle from direct chat pull to acknowledge it or reply. For deliveries use the
  native event ID from chat history or a send result. Unmanaged direct
  callers must also set --agent-id before the command.
"""
)


class _CliInputError(ValueError):
    """Carry a fixed diagnostic for a failure before any service request."""

    def __init__(self, error_code: str, message: str) -> None:
        """Store a safe diagnostic for CLI output."""

        super().__init__(message)
        self.m_error_code: str = error_code


class _ArgumentParser(argparse.ArgumentParser):
    """Avoid argparse diagnostics that interpolate arbitrary input values."""

    def __init__(self, **kwargs: Any) -> None:
        """Keep option identity separate from argparse's diagnostic text."""

        super().__init__(exit_on_error=False, **kwargs)

    def error(self, message: str) -> NoReturn:
        """Report invalid syntax with a fixed help pointer."""

        self._exit_usage("invalid_usage")

    def _exit_usage(
        self, code: str, option: str | None = None, *, guidance: str | None = None
    ) -> NoReturn:
        """Emit only a fixed message and a safe option identifier."""

        detail = recovery_fields(code, False)
        detail["guidance"] = guidance or f"Run {self.prog} --help."
        if option is not None and _OPTION_NAME.fullmatch(option):
            detail["option"] = option
        self.exit(2, json.dumps(detail) + "\n")

    def parse_cli_args(self, args: Sequence[str] | None) -> argparse.Namespace:
        """Name an unsupported option while keeping the rest of argv private."""

        try:
            parsed, remaining = self.parse_known_args(args)
        except argparse.ArgumentError as exc:
            self._exit_usage("invalid_usage", exc.argument_name)
        if remaining:
            option = remaining[0].partition("=")[0]
            if not _OPTION_NAME.fullmatch(option):
                self._exit_usage("invalid_usage")
            command = self.prog
            action = getattr(parsed, "action", None)
            if hasattr(parsed, "command"):
                command += " " + parsed.command
            if action:
                command += " " + action
            guidance = f"Run {command} --help."
            if (parsed.command, action) == ("chat", "history"):
                guidance += f" Use {self.prog} chat inbox for addressed unread messages."
            self._exit_usage("unsupported_option", option, guidance=guidance)
        return parsed


class _InstalledVersion(argparse.Action):
    """Report the distribution version without loading connection inputs."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        """Read package metadata only when the version option is used."""

        print(f"{parser.prog} {version('houmao-cccc')}")
        parser.exit()


class _SingleTarget(argparse.Action):
    """Require one occurrence of a message selector."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        """Reject a repeated selector before a request can be built."""

        if getattr(namespace, self.dest) is not None:
            raise argparse.ArgumentError(self, "Provide one receipt target")
        setattr(namespace, self.dest, values)


def _text_arguments(parser: argparse.ArgumentParser) -> None:
    """Declare an explicit text or file input without interpreting shell content."""

    text = parser.add_mutually_exclusive_group(required=True)
    text.add_argument("--text")
    text.add_argument("--text-file", help="UTF-8 content file, or - for stdin")


def _mutation_arguments(parser: argparse.ArgumentParser, *, binding: bool = False) -> None:
    """Require caller-owned operation identity and optionally accept a gateway binding."""

    if binding:
        parser.add_argument("--binding-id", help="Current CCCC binding in gateway mode")
    parser.add_argument("--operation-id", required=True)


def _target_arguments(parser: argparse.ArgumentParser) -> None:
    """Select a gateway-signed reference or a native direct event ID."""

    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--event-ref")
    target.add_argument("--event-id")


def _mail_arguments(commands: argparse._SubParsersAction[_ArgumentParser]) -> None:
    """Declare explicit deferred operations and caller-selected consumption bounds."""

    mail = commands.add_parser("mail").add_subparsers(dest="action", required=True)
    for action in ("status", "cursor"):
        mail.add_parser(action)
    for action in ("send", "reply"):
        item = mail.add_parser(action)
        _mutation_arguments(item, binding=True)
        _text_arguments(item)
        if action == "send":
            item.add_argument("--to", action="append", required=True)
        else:
            _target_arguments(item)
    for action in ("peek", "read"):
        item = mail.add_parser(action)
        item.add_argument(
            "--limit", type=int, help="Message cap; uses the gateway's negotiated default"
        )
        item.add_argument(
            "--max-bytes", type=int, help="Response budget; uses the gateway's negotiated default"
        )
        if action == "read":
            _mutation_arguments(item, binding=True)
            item.add_argument("--expected-cursor", required=True)
    reads = mail.add_parser("reads")
    reads.add_argument("--operation-id", required=True)
    reads.add_argument("--read-ref")


def _parser() -> _ArgumentParser:
    """Build the common command inventory and explicit connection selectors."""

    parser = _ArgumentParser(
        prog="houmao-cccc",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_COMMON_COMMANDS,
    )
    parser.add_argument(
        "--version", action=_InstalledVersion, nargs=0, help="Show installed version"
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--gateway-url",
        help="Gateway base URL, including any configured HTTPS proxy prefix. "
        "Omit to use verified managed self. Select the plugin with --instance.",
    )
    selection.add_argument("--direct-profile", type=Path, help="Private CCCC Actor profile JSON")
    parser.add_argument("--signer-binding", type=Path, help="Private gateway signer binding JSON")
    parser.add_argument("--agent-id", help="Expected profile owner for an unmanaged direct caller")
    parser.add_argument("--instance", help="Gateway plugin instance, default cccc")
    parser.add_argument("--timeout", type=float, default=30.0)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("binding", "capabilities", "discovery"):
        commands.add_parser(name)
    members = commands.add_parser(
        "members",
        description="List members of the Group selected by the gateway or direct profile.",
    )
    members.add_argument(
        "--group",
        action="append",
        metavar="GROUP_ID",
        help="Check that the selected Group matches.",
    )
    connection = commands.add_parser("connection").add_subparsers(dest="action", required=True)
    for name in ("connect", "disconnect", "reconnect", "refresh-credentials"):
        item = connection.add_parser(name)
        item.add_argument("--binding-id", required=True)
    chat = commands.add_parser("chat").add_subparsers(dest="action", required=True)
    send = chat.add_parser(
        "send",
        description="Send chat to the selected recipients with a caller-owned operation ID.",
    )
    _mutation_arguments(send)
    _text_arguments(send)
    send.add_argument(
        "--connection-token",
        help="Explicit gateway token. By default the CLI obtains it from members.",
    )
    send.add_argument("--to", action="append", required=True)
    send.add_argument("--mode", choices=("send", "request_reply"), default="send")
    reply = chat.add_parser(
        "reply",
        description="Reply using a handle from the gateway inbox or direct pull. "
        "Reuse the same operation ID when retrying the same reply.",
    )
    _mutation_arguments(reply)
    _text_arguments(reply)
    reply.add_argument("--handle", action=_SingleTarget, required=True, help="Short message handle")
    retry = chat.add_parser("retry")
    retry.add_argument("--binding-id", help="Current CCCC binding in gateway mode")
    _target_arguments(retry)
    retry.add_argument("--to", action="append", required=True)
    retry.add_argument("--allow-uncertain-retry", action="store_true")
    history = chat.add_parser(
        "history",
        description="Inspect the visible conversation. Use chat inbox for addressed unread messages.",
    )
    history.add_argument("--limit", type=int, default=50)
    history.add_argument("--cursor")
    history_target = history.add_mutually_exclusive_group()
    history_target.add_argument("--event-ref")
    history_target.add_argument("--event-id")
    inbox = chat.add_parser(
        "inbox",
        description="List addressed unread chat headers on the selected managed gateway.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_INBOX_GUIDE,
    )
    inbox.add_argument("--limit", type=int, help="Maximum number of headers to return")
    inbox.add_argument("--max-bytes", type=int, help="Response byte budget")
    inbox.add_argument("--cursor", help="Continuation from the preceding inbox page")
    details = chat.add_parser(
        "details", description="Read a bounded body page for one Actor-visible chat message."
    )
    details.add_argument("--handle", required=True)
    details.add_argument("--max-bytes", type=int, help="Response byte budget")
    details.add_argument("--cursor", help="Continuation from the preceding body page")
    trace = chat.add_parser(
        "trace", description="Inspect restricted signed evidence for one managed message."
    )
    trace.add_argument("--handle", required=True)
    trace.add_argument("--cursor", help="Continuation from the preceding trace page")
    deliveries = chat.add_parser(
        "deliveries",
        description="List delivery attempts for one event, newest first by creation. "
        "The response sets has_more when older attempts were omitted.",
    )
    delivery_target = deliveries.add_mutually_exclusive_group(required=True)
    delivery_target.add_argument(
        "--handle", action=_SingleTarget, help="Gateway mode: short message handle"
    )
    delivery_target.add_argument(
        "--event-ref", action=_SingleTarget, help="Gateway mode: scoped event reference"
    )
    delivery_target.add_argument(
        "--event-id", action=_SingleTarget, help="Direct mode: native event ID"
    )
    deliveries.add_argument(
        "--limit", type=int, default=50, help="Return up to this many newest attempts (1 to 100)."
    )
    deliveries.add_argument("--recipient", help="Gateway mode: inspect this addressed Actor")
    deliveries.add_argument("--cursor", help="Gateway mode: continue the recipient page")
    processed = chat.add_parser(
        "mark-processed", help="Privately report handling a message through the managed gateway"
    )
    processed.add_argument("--handle", action=_SingleTarget, required=True)
    pull = chat.add_parser(
        "pull", help="Pull a bounded list of independently selectable chat items"
    )
    pull.add_argument("--limit", type=int)
    pull.add_argument("--max-bytes", type=int)
    ack = chat.add_parser(
        "ack",
        description="Mark one addressed message as read using its inbox or direct pull handle.",
    )
    ack.add_argument("--handle", action=_SingleTarget, required=True, help="Short message handle")
    _mail_arguments(commands)
    return parser


def _gateway_binding(arguments: argparse.Namespace) -> str:
    """Require a current binding for gateway operations with explicit scope checks."""

    binding = cast(str | None, arguments.binding_id)
    if not binding:
        raise ValueError("Gateway mode requires the current --binding-id")
    return binding


def _text(arguments: argparse.Namespace) -> str:
    """Read caller text exactly once from the selected source."""

    source = cast(str | None, arguments.text_file)
    if source == "-":
        return sys.stdin.read()
    if source is not None:
        return Path(source).read_text("utf-8")
    return cast(str, arguments.text)


def _event_target(arguments: argparse.Namespace, direct: bool) -> dict[str, JsonValue]:
    """Use the exact target form supported by the selected connection."""

    if direct and not arguments.event_id:
        raise ValueError("Direct mode requires a native --event-id for this operation")
    if not direct and not arguments.event_ref:
        raise ValueError("Gateway mode requires a scoped --event-ref for this operation")
    if direct:
        return {"event_id": arguments.event_id}
    return {"event_ref": arguments.event_ref}


def _delivery_target(arguments: argparse.Namespace, direct: bool) -> dict[str, JsonValue]:
    """Resolve the one receipt selector applicable to the chosen connection."""

    if direct:
        if arguments.event_id:
            return {"event_id": arguments.event_id}
        raise _CliInputError(
            "direct_delivery_requires_event_id",
            "Use --event-id with a native event ID in direct mode.",
        )
    if arguments.handle:
        return {"handle": arguments.handle}
    if arguments.event_ref:
        return {"event_ref": arguments.event_ref}
    raise _CliInputError(
        "gateway_delivery_requires_event_ref_or_handle",
        "Use --handle or --event-ref in gateway mode. "
        "Use chat history --event-id to refresh a handle for a known event ID.",
    )


def _mail_request(
    arguments: argparse.Namespace, *, direct: bool
) -> tuple[str, str, dict[str, JsonValue]]:
    """Build one explicit deferred request without generating an operation identity."""

    action = cast(str, arguments.action)
    if action in {"status", "cursor"}:
        return "GET", "/mail/" + action, {}
    if action in {"send", "reply", "read", "reads"}:
        operation_id = cast(str, arguments.operation_id)
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", operation_id) or operation_id in {".", ".."}:
            raise ValueError("Invalid Mail operation identity")
    if action == "reads":
        params: dict[str, JsonValue] = {}
        if arguments.read_ref:
            if direct:
                raise ValueError("Direct Mail receipts select only --operation-id")
            params["read_ref"] = arguments.read_ref
        return "GET", "/mail/reads/" + quote(operation_id, safe=""), params
    body: dict[str, JsonValue] = {}
    if action in {"peek", "read"}:
        if arguments.limit is not None and not 1 <= arguments.limit <= MAIL_MAX_LIMIT:
            raise ValueError("Mail message limit must be between 1 and 200")
        if arguments.max_bytes is not None and not 1024 <= arguments.max_bytes <= MAIL_MAX_BYTES:
            raise ValueError("Mail byte limit must be between 1024 and 1048576")
        if arguments.limit is not None:
            body["limit"] = arguments.limit
        if arguments.max_bytes is not None:
            body["max_bytes"] = arguments.max_bytes
        if action == "peek":
            return "GET", "/mail/peek", body
    if direct:
        if arguments.binding_id is not None:
            raise ValueError("Direct Mail uses the selected Actor profile")
    else:
        body["expected_binding_id"] = _gateway_binding(arguments)
    body["operation_id"] = arguments.operation_id
    if action == "read":
        body["expected_cursor"] = arguments.expected_cursor
    else:
        body["text"] = _text(arguments)
        if action == "send":
            body["to"] = arguments.to
        else:
            body.update(_event_target(arguments, direct))
    return "POST", "/mail/" + action, body


def _inbox_request(
    action: str, arguments: argparse.Namespace, *, direct: bool
) -> tuple[str, str, dict[str, JsonValue]]:
    """Build a scoped inbox request or an explicit direct acknowledgment."""

    if action == "ack":
        return "POST", "/chat/ack", {"handle": arguments.handle}
    if direct:
        raise _CliInputError(
            "gateway_inbox_requires_gateway",
            "Use the selected gateway for chat inbox and details. "
            "A direct Actor profile supports chat pull and history.",
        )
    params: dict[str, JsonValue] = {}
    if action == "inbox" and arguments.limit is not None:
        if not 1 <= arguments.limit <= 100:
            raise _CliInputError("invalid_inbox_limit", "Use --limit from 1 to 100.")
        params["limit"] = arguments.limit
    if arguments.max_bytes is not None:
        if not 1 <= arguments.max_bytes <= _INBOX_MAX_BYTES:
            raise _CliInputError(
                "invalid_byte_budget", f"Use --max-bytes from 1 to {_INBOX_MAX_BYTES}."
            )
        params["max_bytes"] = arguments.max_bytes
    if arguments.cursor is not None:
        if not 1 <= len(arguments.cursor) <= QUEUE_TOKEN_MAX_LENGTH:
            raise _CliInputError("invalid_cursor", "Use the exact cursor from the previous page.")
        params["cursor"] = arguments.cursor
    route = "/chat/inbox" if action == "inbox" else "/messages/" + quote(arguments.handle, safe="")
    return "GET", route, params


def _request(
    arguments: argparse.Namespace, *, direct: bool = False
) -> tuple[str, str, dict[str, JsonValue]]:
    """Translate a CLI action into the selected connection's operation and fields."""

    command = cast(str, arguments.command)
    if command in {"binding", "capabilities", "discovery"}:
        return "GET", "/" + command, {}
    if command == "members":
        groups = cast(list[str] | None, arguments.group)
        if groups is None:
            return "GET", "/members", {}
        if len(groups) != 1 or not valid_group_assertion(groups[0]):
            raise _CliInputError(
                "invalid_group_assertion", "Use --group once with an exact Group ID from binding."
            )
        return "GET", "/members", {"expected_group_id": groups[0]}
    if command == "mail":
        return _mail_request(arguments, direct=direct)
    action = cast(str, arguments.action)
    if command == "connection":
        if direct:
            raise ValueError("Connection management requires the gateway")
        return "POST", "/connection/" + action, {"expected_binding_id": arguments.binding_id}
    if action == "pull":
        if not direct:
            raise ValueError("On-demand pull requires an explicit --direct-profile")
        selected: dict[str, JsonValue] = {}
        if arguments.limit is not None:
            if not 1 <= arguments.limit <= MAX_BATCH_MESSAGES:
                raise ValueError("Invalid pull message limit")
            selected["limit"] = arguments.limit
        if arguments.max_bytes is not None:
            if not 1 <= arguments.max_bytes <= MAX_BATCH_BYTES:
                raise ValueError("Invalid pull byte limit")
            selected["max_bytes"] = arguments.max_bytes
        return "POST", "/chat/pull", selected
    if action in {"inbox", "details", "ack"}:
        return _inbox_request(action, arguments, direct=direct)
    if action == "trace":
        if direct:
            raise _CliInputError("managed_gateway_required", "Select the owning gateway.")
        trace_params: dict[str, JsonValue] = {}
        if arguments.cursor is not None:
            if not 1 <= len(arguments.cursor) <= 8192:
                raise _CliInputError(
                    "invalid_cursor", "Use the exact cursor from the previous page."
                )
            trace_params["cursor"] = arguments.cursor
        return "GET", "/messages/" + quote(arguments.handle, safe="") + "/trace", trace_params
    if action == "deliveries":
        params = _delivery_target(arguments, direct)
        if not 1 <= arguments.limit <= 100:
            raise _CliInputError(
                "invalid_delivery_limit", "Use --limit with an integer from 1 to 100."
            )
        params["limit"] = arguments.limit
        if arguments.recipient is not None or arguments.cursor is not None:
            if direct:
                raise _CliInputError(
                    "invalid_delivery_target", "Recipient progress uses the gateway."
                )
            if arguments.recipient is not None:
                params["recipient"] = arguments.recipient
            if arguments.cursor is not None:
                params["cursor"] = arguments.cursor
        return "GET", "/chat/deliveries", params
    if action == "mark-processed":
        if direct:
            raise _CliInputError("gateway_inbox_requires_gateway", "Use the managed gateway.")
        return "POST", "/chat/processed", {"handle": arguments.handle}
    if action == "history":
        params = {
            key: value
            for key, value in (
                ("event_ref", arguments.event_ref),
                ("event_id", arguments.event_id),
            )
            if value is not None
        }
        if not params:
            if not 1 <= arguments.limit <= 100:
                raise ValueError("History limit must be between 1 and 100")
            params["limit"] = arguments.limit
        if getattr(arguments, "cursor", None):
            if arguments.event_ref or arguments.event_id:
                raise ValueError("Exact history selection cannot include a cursor")
            params["before_event_id" if direct else "cursor"] = arguments.cursor
        return "GET", "/chat/" + action, params
    body: dict[str, JsonValue]
    if action == "retry":
        body = _event_target(arguments, direct)
        if direct:
            if arguments.binding_id is not None:
                raise ValueError("Direct retry uses the selected Actor profile")
        else:
            body["expected_binding_id"] = _gateway_binding(arguments)
        body.update(
            actor_ids=arguments.to,
            allow_uncertain_retry=arguments.allow_uncertain_retry,
        )
    else:
        body = {"operation_id": arguments.operation_id, "text": _text(arguments)}
        if action == "send":
            if direct and arguments.connection_token is not None:
                raise ValueError("Direct send uses the selected Actor profile")
            if arguments.connection_token is not None:
                if not 1 <= len(arguments.connection_token) <= 64:
                    raise _CliInputError(
                        "invalid_connection_token", "Use the exact connection token from members."
                    )
                body["connection_token"] = arguments.connection_token
            body.update(to=arguments.to, mode=arguments.mode)
        else:
            body["handle"] = arguments.handle
    return "POST", "/chat/" + action, body


def _failure_detail(
    raw: dict[str, JsonValue],
    status: int,
    operation_id: JsonValue = None,
    *,
    direct: bool = False,
    chat: bool = False,
    mutation: bool = False,
) -> dict[str, JsonValue]:
    """Preserve allowlisted uncertainty metadata without echoing error bodies."""

    detail = raw.get("detail", raw.get("error", raw))
    result: dict[str, JsonValue] = {"error_code": "gateway_request_failed", "status": status}
    if isinstance(detail, dict):
        code = detail.get("error_code", detail.get("code"))
        known = _SAFE_CODES | {
            "binding_conflict",
            "connection_conflict",
            "stale_connection_token",
            "message_handle_stale",
            "reference_scope_error",
            "invalid_delivery_target",
            "invalid_group_assertion",
            "group_conflict",
            "unsupported_query",
            "plugin_unavailable",
            "connection_retired",
            "provider_unavailable",
            "provider_error",
            "dispatch_timeout",
            "invalid_provider_response",
            "incompatible_history_parameters",
            "receiver_incompatible",
            "receiver_unavailable",
            "chat_inbox_unsupported",
            "cursor_stale",
            "invalid_cursor",
            "inbox_cursor_conflict",
            "inbox_cursor_expired",
            "inbox_reference_conflict",
            "inbox_receipt_expired",
            "receipt_not_found",
            "receiver_lease_lost",
            "invalid_receipt",
            "receipt_expired",
            "receipt_scope_error",
            "event_not_found",
            "content_limit",
        }
        if isinstance(code, str) and code in known:
            result["error_code"] = code
            if code in {"message_handle_stale", "reference_scope_error"}:
                result["guidance"] = _HISTORY_GUIDANCE
            elif code == "group_conflict":
                result["guidance"] = _DIRECT_GROUP_GUIDANCE if direct else _GATEWAY_GROUP_GUIDANCE
            elif code == "invalid_group_assertion":
                result["guidance"] = "Use --group once with an exact Group ID from binding."
            elif code == "invalid_delivery_target":
                result["guidance"] = "Use exactly one --handle or --event-ref in gateway mode."
            elif code in {
                "cursor_stale",
                "invalid_cursor",
                "inbox_cursor_conflict",
                "inbox_cursor_expired",
            }:
                result["guidance"] = "Start a fresh listing or open the message again."
            elif (
                code in {"receipt_expired", "inbox_receipt_expired", "receipt_not_found"}
                and not direct
            ):
                result["guidance"] = "Open the same inbox message again for a fresh receipt."
            elif code == "content_limit":
                minimum = detail.get("minimum_bytes")
                if (
                    isinstance(minimum, int)
                    and not isinstance(minimum, bool)
                    and 1 <= minimum <= _INBOX_MAX_BYTES
                ):
                    result["minimum_bytes"] = minimum
        if isinstance(detail.get("retryable"), bool):
            result["retryable"] = detail["retryable"]
        outcome = detail.get("dispatch_outcome")
        if isinstance(outcome, str) and outcome in {"not_sent", "unknown"}:
            result["dispatch_outcome"] = outcome
        read_ref = detail.get("read_ref")
        if (
            isinstance(read_ref, str)
            and len(read_ref) <= 16384
            and re.fullmatch(r"cccc1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", read_ref)
        ):
            result["read_ref"] = read_ref
    if isinstance(operation_id, str):
        result["operation_id"] = operation_id
    if chat:
        selected = safe_recovery_detail(detail)
        if selected is not None:
            # Preserve the same sanitized recovery classification as the gateway.
            result.update(selected)
        elif isinstance(code := result.get("error_code"), str):
            outcome = result.get("dispatch_outcome")
            if outcome is None:
                outcome = "unknown" if mutation and (status >= 500 or status == 408) else "not_sent"
            result.update(
                recovery_fields(
                    code,
                    result.get("retryable") is True,
                    outcome if isinstance(outcome, str) else "not_sent",
                )
            )
    return result


def run(
    argv: list[str] | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    provider_transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    """Run one selected operation, printing JSON and a stable exit status."""

    arguments = _parser().parse_cli_args(argv)
    body: dict[str, JsonValue] = {}
    method = "GET"
    request_started = False
    try:
        if not 0 < arguments.timeout <= 300:
            raise ValueError("Invalid request timeout")
        if arguments.direct_profile is not None:
            if arguments.signer_binding is not None or arguments.instance is not None:
                raise ValueError("Direct mode uses only its selected Actor profile")
            _, route, body = _request(arguments, direct=True)
            configuration, token, handles = _direct_profile(arguments)
            result = asyncio.run(
                invoke_direct(
                    configuration,
                    token,
                    route,
                    body,
                    handles=handles,
                    transport=provider_transport,
                )
            )
            if route == "/chat/pull":
                sys.stdout.buffer.write(
                    json.dumps(
                        result, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                    ).encode("utf-8")
                    + b"\n"
                )
            else:
                print(json.dumps(result, ensure_ascii=True, allow_nan=False))
            return 0
        if arguments.agent_id is not None:
            raise ValueError("--agent-id selects a direct profile owner")
        method, route, body = _request(arguments)
        namespace = "/v1/plugins/" + _plugin_instance(arguments)
        client = _bound_client(arguments) if transport is None else None

        def request(
            verb: str, relative_path: str, payload: dict[str, JsonValue]
        ) -> tuple[int, dict[str, JsonValue]]:
            """Use the selected gateway authority for discovery and the operation."""

            path = namespace + relative_path
            if transport is not None:
                return _injected_request(transport, arguments, verb, path, payload)
            assert client is not None
            return _shared_request(client, verb, path, payload)

        supplied_token = body.get("connection_token")
        if route == "/chat/send" and supplied_token is None:
            try:
                status, members = request("GET", "/members", {})
            except ValueError:
                discovered_token = None
            else:
                if not 200 <= status < 300:
                    failure = _failure_detail(members, status, body.get("operation_id"), chat=True)
                    failure["dispatch_outcome"] = "not_sent"
                    print(json.dumps(failure))
                    return 1
                discovered_token = members.get("connection_token")
            if not isinstance(discovered_token, str) or not 1 <= len(discovered_token) <= 64:
                print(
                    json.dumps(
                        {
                            "error_code": "invalid_members_response",
                            "dispatch_outcome": "not_sent",
                            "operation_id": body["operation_id"],
                        }
                    ),
                    file=sys.stderr,
                )
                return 1
            body["connection_token"] = discovered_token
        request_started = True
        status, raw = request(method, route, body)
        if not 200 <= status < 300:
            failure = _failure_detail(
                raw,
                status,
                body.get("operation_id", getattr(arguments, "operation_id", None)),
                chat=arguments.command == "chat",
                mutation=method == "POST",
            )
            if method == "POST":
                if isinstance(body.get("expected_binding_id"), str):
                    failure["expected_binding_id"] = body["expected_binding_id"]
                if (status >= 500 or status == 408) and "dispatch_outcome" not in failure:
                    failure["dispatch_outcome"] = "unknown"
            if arguments.command == "mail" and arguments.action == "read":
                failure["expected_binding_id"] = body["expected_binding_id"]
                if failure.get("dispatch_outcome") == "unknown":
                    failure["outcome"] = "unknown"
            if arguments.command == "mail" and arguments.action == "reads":
                failure["outcome"] = "unknown"
            print(json.dumps(failure))
            return 1
        result = JSON_OBJECT.validate_python(raw, strict=True)
        if arguments.command == "chat" and arguments.action in {"inbox", "details"}:
            sys.stdout.buffer.write(
                json.dumps(
                    result, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                ).encode("utf-8")
                + b"\n"
            )
        else:
            print(json.dumps(result, ensure_ascii=True, allow_nan=False))
        return 0
    except _CliInputError as exc:
        detail = (
            recovery_fields(exc.m_error_code, False)
            if arguments.command == "chat"
            else {"error_code": exc.m_error_code}
        )
        print(json.dumps({**detail, "message": str(exc)}), file=sys.stderr)
        return 1
    except ProviderError as exc:
        failure = _failure_detail(
            exc.to_detail(),
            exc.status_code,
            body.get("operation_id", getattr(arguments, "operation_id", None)),
            direct=arguments.direct_profile is not None,
            chat=arguments.command == "chat",
        )
        failure["error_code"] = exc.code
        if arguments.command == "mail" and (
            arguments.action == "reads" or (arguments.action == "read" and exc.outcome == "unknown")
        ):
            failure["outcome"] = "unknown"
        print(json.dumps(failure), file=sys.stderr)
        return 1
    except (httpx.HTTPError, GatewayHttpError):
        connection_failure: dict[str, JsonValue] = {
            "error_code": "gateway_unavailable",
            "retryable": True,
            "dispatch_outcome": "unknown" if request_started and method == "POST" else "not_sent",
        }
        if arguments.command == "chat":
            outcome = "unknown" if request_started and method == "POST" else "not_sent"
            connection_failure.update(recovery_fields("gateway_unavailable", True, outcome))
        operation_id = body.get("operation_id", getattr(arguments, "operation_id", None))
        if isinstance(operation_id, str):
            connection_failure["operation_id"] = operation_id
        if method == "POST" and isinstance(body.get("expected_binding_id"), str):
            connection_failure["expected_binding_id"] = body["expected_binding_id"]
        if arguments.command == "mail" and arguments.action == "read" and body:
            connection_failure["expected_binding_id"] = body["expected_binding_id"]
            connection_failure["outcome"] = "unknown"
        if arguments.command == "mail" and arguments.action == "reads":
            connection_failure["outcome"] = "unknown"
        print(json.dumps(connection_failure), file=sys.stderr)
        return 1
    except (ValueError, OSError, ValidationError):
        invalid: dict[str, JsonValue] = {"error_code": "cccc_cli_failed"}
        if request_started and method == "POST":
            invalid.update(
                error_code="gateway_response_invalid", retryable=False, dispatch_outcome="unknown"
            )
            if isinstance(body.get("operation_id"), str):
                invalid["operation_id"] = body["operation_id"]
            if isinstance(body.get("expected_binding_id"), str):
                invalid["expected_binding_id"] = body["expected_binding_id"]
            if arguments.command == "mail" and arguments.action == "read":
                invalid["expected_binding_id"] = body["expected_binding_id"]
                invalid["outcome"] = "unknown"
        if request_started and arguments.command == "mail" and arguments.action == "reads":
            invalid.update(operation_id=arguments.operation_id, outcome="unknown")
        if arguments.command == "chat":
            outcome = "unknown" if request_started and method == "POST" else "not_sent"
            invalid.update(recovery_fields(str(invalid["error_code"]), False, outcome))
        print(json.dumps(invalid), file=sys.stderr)
        return 1


def _plugin_instance(arguments: argparse.Namespace) -> str:
    """Route scoped targets to their issuing instance on the selected gateway."""

    explicit = cast(str | None, arguments.instance)
    if explicit is not None and not re.fullmatch(INSTANCE_PATTERN, explicit):
        raise ValueError("Invalid plugin instance")
    handle = cast(str | None, getattr(arguments, "handle", None))
    if handle is None:
        return explicit or "cccc"
    match = MESSAGE_HANDLE.fullmatch(handle)
    if match is None:
        raise _CliInputError("invalid_message_handle", "Use the exact message handle.")
    selected = match.group("instance")
    if explicit is not None and explicit != selected:
        raise _CliInputError(
            "handle_instance_mismatch", "Use the message handle with its own CCCC plugin instance."
        )
    return selected


def _direct_profile(arguments: argparse.Namespace) -> tuple[CcccConfiguration, str, DirectHandles]:
    """Select a local owner and validate the explicitly named profile before CCCC access."""

    owner = cast(str | None, arguments.agent_id)
    if os.environ.get("HOUMAO_MANIFEST_PATH"):
        try:
            verified = managed_self_agent_id()
        except ValueError:
            raise _CliInputError(
                "managed_self_authority_unavailable", "Verify the current managed generation."
            ) from None
        if owner is not None and owner != verified:
            raise _CliInputError(
                "direct_owner_mismatch", "Select the current managed agent's private CCCC profile."
            )
        owner = verified
    if not owner:
        raise _CliInputError(
            "direct_owner_required", "Supply the selected profile's owner with --agent-id."
        )
    try:
        source = Path.cwd() / arguments.direct_profile
        configuration, token = load_direct_profile(
            source, agent_id=owner, timeout_seconds=arguments.timeout
        )
        return configuration, token, DirectHandles(source, owner)
    except ValueError:
        raise _CliInputError(
            "invalid_direct_profile", "Select a valid owner-bound private CCCC profile."
        ) from None


def _bound_client(arguments: argparse.Namespace) -> GatewayClient:
    """Select an explicit signer, managed self, or the current open admin path."""

    selector = cast(str | None, arguments.gateway_url)
    base_url = None
    if selector is not None:
        try:
            base_url = validate_gateway_base_url(selector)
        except ValueError:
            raise _CliInputError("invalid_gateway_url", _GATEWAY_URL_GUIDANCE) from None
    binding = (
        load_gateway_client_binding(Path.cwd() / arguments.signer_binding)
        if arguments.signer_binding is not None
        else None
    )
    if base_url is None and binding is not None:
        base_url = binding.base_url
    if base_url is not None:
        _reject_plugin_route(base_url, binding.base_url if binding else None)
    if base_url is None or (
        binding is None
        and arguments.command != "connection"
        and os.environ.get("HOUMAO_MANIFEST_PATH")
    ):
        try:
            return managed_self_gateway_client(base_url=base_url, timeout_seconds=arguments.timeout)
        except ValueError:
            raise _CliInputError(
                "managed_self_authority_unavailable",
                "Verify the current managed generation and its owning gateway base URL. "
                "For direct CCCC use, select an Actor profile with --direct-profile.",
            ) from None
    return GatewayClient(base_url=base_url, timeout_seconds=arguments.timeout, binding=binding)


def _reject_plugin_route(base_url: str, signer_base_url: str | None) -> None:
    """Recognize a pasted plugin route while honoring an exact signer binding."""

    if base_url == signer_base_url:
        return
    endpoint = urlsplit(base_url)
    local_path = endpoint.path if endpoint.scheme == "http" else ""
    signer_suffix = base_url.removeprefix(signer_base_url) if signer_base_url else ""
    if any(_PLUGIN_ROUTE.match(unquote(path)) for path in (local_path, signer_suffix)):
        raise _CliInputError("invalid_gateway_url", _GATEWAY_URL_GUIDANCE)


def _shared_request(
    client: GatewayClient, method: str, path: str, body: dict[str, JsonValue]
) -> tuple[int, dict[str, JsonValue]]:
    """Send exact bound plugin input and retain typed provider outcomes."""

    if method == "GET" and body:
        path += "?" + urlencode(cast(dict[str, str], body))
    try:
        result = client.request_plugin_json(method, path, body=body if method != "GET" else None)
    except GatewayHttpError as exc:
        if exc.status_code is None:
            raise
        if 300 <= exc.status_code < 400:
            raise ValueError("Gateway redirect refused.") from None
        try:
            detail = json.loads(exc.detail)
        except ValueError:
            detail = {}
        return exc.status_code, {"detail": detail}
    return 200, JSON_OBJECT.validate_python(result, strict=True)


def _injected_request(
    transport: httpx.BaseTransport,
    arguments: argparse.Namespace,
    method: str,
    path: str,
    body: dict[str, JsonValue],
) -> tuple[int, dict[str, JsonValue]]:
    """Use an explicitly injected transport for isolated CLI contract tests."""

    endpoint = normalize_endpoint(arguments.gateway_url, loopback_only=True)
    with httpx.Client(
        timeout=arguments.timeout, trust_env=False, follow_redirects=False, transport=transport
    ) as client:
        with client.stream(
            method,
            endpoint + path,
            params=cast(dict[str, str], body) if method == "GET" else None,
            json=body if method != "GET" else None,
        ) as response:
            result_bytes = bytearray()
            for chunk in response.iter_bytes():
                if len(result_bytes) + len(chunk) > 1048576:
                    raise ValueError("Gateway response exceeds the supported limit")
                result_bytes.extend(chunk)
            if response.is_redirect:
                raise ValueError("Gateway redirect refused")
            try:
                raw = JSON_OBJECT.validate_python(json.loads(result_bytes), strict=True)
            except (ValueError, ValidationError):
                if response.is_success:
                    raise
                raw = {}
            return response.status_code, raw


def main() -> None:
    """Execute the installed CLI entry point."""

    raise SystemExit(run())
