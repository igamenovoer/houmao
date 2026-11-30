"""Explicit native CCCC Actor commands and migration help for managed agents."""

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
from urllib.parse import quote

import httpx
from houmao.gateway.client import managed_self_agent_id
from houmao.gateway.plugins.recovery import recovery_fields, safe_recovery_detail
from pydantic import JsonValue, ValidationError

from houmao_cccc.client import _SAFE_CODES, MAX_BATCH_BYTES, MAX_BATCH_MESSAGES, ProviderError
from houmao_cccc.configuration import (
    MAIL_MAX_BYTES,
    MAIL_MAX_LIMIT,
    CcccConfiguration,
    valid_group_assertion,
)
from houmao_cccc.direct import invoke_direct, load_direct_profile
from houmao_cccc.direct_handles import DirectHandles

_OPTION_NAME = re.compile(r"--?[A-Za-z][A-Za-z0-9-]{0,63}")
_HISTORY_GUIDANCE = "Select the exact message in authorized CCCC chat history."
_DIRECT_GROUP_GUIDANCE = "Select a --direct-profile for the intended Group."
_COMMON_COMMANDS = """Use --direct-profile PATH to select a native Actor, with --agent-id ID outside a managed runtime.
For managed chat use houmao-mgr agents self chat --help.
For deferred correspondence use houmao-mgr agents self cccc-mail --help.
"""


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
                guidance += (
                    " Use chat pull under the same direct profile for addressed unread messages."
                )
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


def _mutation_arguments(parser: argparse.ArgumentParser) -> None:
    """Require caller-owned operation identity and optionally accept a gateway binding."""

    parser.add_argument("--operation-id", required=True)


def _target_arguments(parser: argparse.ArgumentParser) -> None:
    """Select a gateway-signed reference or a native direct event ID."""

    parser.add_argument("--event-id", required=True, help="Native event ID from direct history.")


def _mail_arguments(commands: argparse._SubParsersAction[_ArgumentParser]) -> None:
    """Declare explicit deferred operations and caller-selected consumption bounds."""

    mail = commands.add_parser("mail").add_subparsers(dest="action", required=True)
    for action in ("status", "cursor"):
        mail.add_parser(action)
    for action in ("send", "reply"):
        item = mail.add_parser(action)
        _mutation_arguments(item)
        _text_arguments(item)
        if action == "send":
            item.add_argument("--to", action="append", required=True)
        else:
            _target_arguments(item)
    for action in ("peek", "read"):
        item = mail.add_parser(action)
        item.add_argument(
            "--limit", type=int, help="Message cap; uses the receiver's negotiated default"
        )
        item.add_argument(
            "--max-bytes", type=int, help="Response budget; uses the receiver's negotiated default"
        )
        if action == "read":
            _mutation_arguments(item)
            item.add_argument("--expected-cursor", required=True)
    reads = mail.add_parser("reads")
    reads.add_argument("--operation-id", required=True)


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
    parser.add_argument(
        "--direct-profile",
        required=True,
        type=Path,
        help="Owner-private native CCCC Actor profile.",
    )
    parser.add_argument("--agent-id", help="Expected profile owner outside a managed runtime.")
    parser.add_argument("--timeout", type=float, default=30.0)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("binding", "capabilities", "discovery"):
        commands.add_parser(name)
    members = commands.add_parser(
        "members",
        description="List members of the Group selected by the direct profile.",
    )
    members.add_argument(
        "--group",
        action="append",
        metavar="GROUP_ID",
        help="Check that the selected Group matches.",
    )
    chat = commands.add_parser("chat").add_subparsers(dest="action", required=True)
    send = chat.add_parser(
        "send",
        description="Send chat to the selected recipients with a caller-owned operation ID.",
    )
    _mutation_arguments(send)
    _text_arguments(send)
    send.add_argument("--to", action="append", required=True)
    send.add_argument("--mode", choices=("send", "request_reply"), default="send")
    reply = chat.add_parser(
        "reply",
        description="Reply using a handle from the direct pull. "
        "Reuse the same operation ID when retrying the same reply.",
    )
    _mutation_arguments(reply)
    _text_arguments(reply)
    reply.add_argument("--handle", action=_SingleTarget, required=True, help="Short message handle")
    retry = chat.add_parser("retry")
    _target_arguments(retry)
    retry.add_argument("--to", action="append", required=True)
    retry.add_argument("--allow-uncertain-retry", action="store_true")
    history = chat.add_parser(
        "history",
        description="Inspect the visible conversation. Use chat pull for addressed unread messages.",
    )
    history.add_argument("--limit", type=int, default=50)
    history.add_argument("--cursor")
    history_target = history.add_mutually_exclusive_group()
    history_target.add_argument("--event-id")
    deliveries = chat.add_parser(
        "deliveries",
        description="List delivery attempts for one event, newest first by creation. "
        "The response sets has_more when older attempts were omitted.",
    )
    deliveries.add_argument(
        "--event-id",
        action=_SingleTarget,
        required=True,
        help="Native event ID from direct history.",
    )
    deliveries.add_argument(
        "--limit", type=int, default=50, help="Return up to this many newest attempts (1 to 100)."
    )
    pull = chat.add_parser(
        "pull", help="Pull a bounded list of independently selectable chat items"
    )
    pull.add_argument("--limit", type=int)
    pull.add_argument("--max-bytes", type=int)
    ack = chat.add_parser(
        "ack",
        description="Acknowledge one addressed native message using its direct pull handle.",
    )
    ack.add_argument("--handle", action=_SingleTarget, required=True, help="Short message handle")
    _mail_arguments(commands)
    return parser


def _text(arguments: argparse.Namespace) -> str:
    """Read caller text exactly once from the selected source."""

    source = cast(str | None, arguments.text_file)
    if source == "-":
        return sys.stdin.read()
    if source is not None:
        return Path(source).read_text("utf-8")
    return cast(str, arguments.text)


def _mail_request(arguments: argparse.Namespace) -> tuple[str, str, dict[str, JsonValue]]:
    """Build one explicit deferred request without generating an operation identity."""

    action = cast(str, arguments.action)
    if action in {"status", "cursor"}:
        return "GET", "/mail/" + action, {}
    if action in {"send", "reply", "read", "reads"}:
        operation_id = cast(str, arguments.operation_id)
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", operation_id) or operation_id in {".", ".."}:
            raise ValueError("Invalid Mail operation identity")
    if action == "reads":
        return "GET", "/mail/reads/" + quote(operation_id, safe=""), {}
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
    body["operation_id"] = arguments.operation_id
    if action == "read":
        body["expected_cursor"] = arguments.expected_cursor
    else:
        body["text"] = _text(arguments)
        if action == "send":
            body["to"] = arguments.to
        else:
            body["event_id"] = arguments.event_id
    return "POST", "/mail/" + action, body


def _request(arguments: argparse.Namespace) -> tuple[str, str, dict[str, JsonValue]]:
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
        return _mail_request(arguments)
    action = cast(str, arguments.action)
    if action == "pull":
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
    if action == "ack":
        return "POST", "/chat/ack", {"handle": arguments.handle}
    if action in {"history", "deliveries"}:
        if not 1 <= arguments.limit <= 100:
            raise ValueError("History limit must be between 1 and 100")
        params: dict[str, JsonValue] = {"limit": arguments.limit}
        if arguments.event_id:
            params["event_id"] = arguments.event_id
        cursor = getattr(arguments, "cursor", None)
        if cursor:
            if arguments.event_id:
                raise ValueError("Exact history selection cannot include a cursor")
            params["before_event_id"] = cursor
        return "GET", "/chat/" + action, params
    if action == "retry":
        return (
            "POST",
            "/chat/retry",
            {
                "event_id": arguments.event_id,
                "actor_ids": arguments.to,
                "allow_uncertain_retry": arguments.allow_uncertain_retry,
            },
        )
    body: dict[str, JsonValue] = {"operation_id": arguments.operation_id, "text": _text(arguments)}
    if action == "send":
        body.update(to=arguments.to, mode=arguments.mode)
    else:
        body["handle"] = arguments.handle
    return "POST", "/chat/" + action, body


def _failure_detail(
    raw: dict[str, JsonValue],
    status: int,
    operation_id: JsonValue = None,
    *,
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
                result["guidance"] = _DIRECT_GROUP_GUIDANCE
            elif code == "invalid_group_assertion":
                result["guidance"] = "Use --group once with an exact Group ID from binding."
            elif code == "invalid_delivery_target":
                result["guidance"] = "Select the exact native --event-id in direct history."
            elif code in {
                "cursor_stale",
                "invalid_cursor",
                "inbox_cursor_conflict",
                "inbox_cursor_expired",
            }:
                result["guidance"] = "Start a fresh listing or open the message again."
            elif code == "content_limit":
                minimum = detail.get("minimum_bytes")
                if (
                    isinstance(minimum, int)
                    and not isinstance(minimum, bool)
                    and 1 <= minimum <= MAIL_MAX_BYTES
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
    provider_transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    """Run one selected operation, printing JSON and a stable exit status."""

    raw = list(sys.argv[1:] if argv is None else argv)
    direct = any(arg == "--direct-profile" or arg.startswith("--direct-profile=") for arg in raw)
    if not direct and raw not in (["--help"], ["-h"], ["--version"]):
        group = "cccc-mail" if "mail" in raw else "chat"
        leaf = next(
            (
                item
                for item in (
                    "members",
                    "inbox",
                    "details",
                    "ack",
                    "deliveries",
                    "send",
                    "reply",
                    "pull",
                    "history",
                    "read",
                    "reads",
                    "cursor",
                    "peek",
                    "mark-processed",
                )
                if item in raw
            ),
            None,
        )
        replacement = {
            "details": "get-body",
            "ack": "mark-read",
            "deliveries": "progress",
            "pull": "inbox",
            "read": "consume",
            "reads": "receipt",
        }.get(leaf or "", leaf or "--help")
        print(
            json.dumps(
                {
                    "error": {
                        "code": "managed_command_moved",
                        "dispatch_outcome": "not_sent",
                        "help_command": f"houmao-mgr agents self {group} {replacement}"
                        + ("" if replacement == "--help" else " --help"),
                    }
                }
            ),
            file=sys.stderr,
        )
        return 2
    arguments = _parser().parse_cli_args(raw)
    body: dict[str, JsonValue] = {}
    method = "GET"
    try:
        if not 0 < arguments.timeout <= 300:
            raise ValueError("Invalid request timeout")
        method, route, body = _request(arguments)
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
            mutation=method == "POST",
            chat=arguments.command == "chat",
        )
        failure["error_code"] = exc.code
        if arguments.command == "mail" and (
            arguments.action == "reads" or (arguments.action == "read" and exc.outcome == "unknown")
        ):
            failure["outcome"] = "unknown"
        print(json.dumps(failure), file=sys.stderr)
        return 1
    except (ValueError, OSError, ValidationError):
        print(json.dumps({"error_code": "cccc_cli_failed"}), file=sys.stderr)
        return 1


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


def main() -> None:
    """Execute the installed CLI entry point."""

    raise SystemExit(run())
