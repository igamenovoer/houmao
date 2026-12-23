"""Explicit profile commands for the authenticated Houmao CCCC gateway."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import sqlite3
import os
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from typing import Any, NoReturn
from uuid import uuid4

import httpx
from pydantic import JsonValue

from houmao_cccc.client import ProviderError
from houmao_cccc.direct import invoke_profile, load_profile


class _ArgumentParser(argparse.ArgumentParser):
    """Keep arbitrary argument values out of usage diagnostics."""

    def error(self, message: str) -> NoReturn:
        """Emit safe syntax guidance."""
        self.exit(
            2,
            json.dumps(
                {
                    "error_code": "invalid_usage",
                    "guidance": "Run houmao-cccc --help. Select --profile NAME for messaging, or a local key or credential command.",
                }
            )
            + "\n",
        )


def _parser() -> argparse.ArgumentParser:
    """Expose profile commands without opening credentials during help."""
    parser = _ArgumentParser(
        prog="houmao-cccc",
        description="Explicit chat and Mail through houmao-cccc-gateway. No agent gateway is required. Profiles provide no automatic notifications.",
        epilog="Example: houmao-cccc --profile researcher chat send --to reviewer --text 'Ready for review'",
    )
    parser.add_argument("--version", action="version", version=version("houmao-cccc"))
    parser.add_argument("--profile", help="Enrolled private profile name")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument(
        "--json", action="store_true", help="Print JSON, including full body only for get-body"
    )
    groups = parser.add_subparsers(dest="command", required=True)
    from houmao_cccc.client_keys import add_key_commands

    add_key_commands(groups)
    for name in ("binding", "capabilities", "discovery"):
        groups.add_parser(name)
    for group in ("chat", "mail"):
        actions = groups.add_parser(group).add_subparsers(dest="action", required=True)
        if group == "chat":
            for name in (
                "members",
                "inbox",
                "history",
                "preview",
                "get-body",
                "send",
                "reply",
                "mark-read",
                "progress",
                "reconcile",
            ):
                item = actions.add_parser(name)
                if name in {"preview", "get-body", "reply", "mark-read", "progress"}:
                    item.add_argument("handle")
                if name == "reconcile":
                    item.add_argument("operation_id")
                if name == "progress":
                    item.add_argument("--recipient")
                    item.add_argument("--cursor")
                if name in {"inbox", "history"}:
                    item.add_argument("--limit", type=int, default=10)
                    item.add_argument("--max-bytes", type=int, default=262144)
                    item.add_argument("--cursor")
                if name in {"send", "reply"}:
                    _mutation(item)
                    if name == "send":
                        item.add_argument("--to", action="append", required=True)
                        item.add_argument("--request-reply", action="store_true")
        else:
            for name in (
                "status",
                "peek",
                "cursor",
                "history",
                "send",
                "reply",
                "consume",
                "receipt",
            ):
                item = actions.add_parser(name)
                if name in {"send", "reply"}:
                    _mutation(item)
                    if name == "send":
                        item.add_argument("--to", action="append", required=True)
                    else:
                        item.add_argument("--event-ref", required=True)
                if name in {"peek", "consume", "history"}:
                    item.add_argument("--limit", type=int, default=50)
                    item.add_argument("--max-bytes", type=int, default=262144)
                if name == "consume":
                    item.add_argument("--operation-id")
                    item.add_argument("--expected-cursor")
                if name == "receipt":
                    item.add_argument("operation_id")
    return parser


def _mutation(parser: argparse.ArgumentParser) -> None:
    """Declare a mutation with an optional explicit recovery identity."""
    parser.add_argument("--operation-id")
    content = parser.add_mutually_exclusive_group(required=True)
    content.add_argument("--text")
    content.add_argument("--text-file")


def _request(args: argparse.Namespace) -> tuple[str, dict[str, JsonValue]]:
    """Build the declared command while keeping the sender server-owned."""
    if args.command in {"binding", "capabilities", "discovery"}:
        return args.command, {}
    route = args.command + "." + args.action
    if args.action == "members":
        return "members", {}
    body: dict[str, JsonValue] = {}
    for key in ("handle", "limit", "max_bytes", "cursor", "recipient"):
        value = getattr(args, key, None)
        if value is not None:
            body[key] = value
    if args.action in {"send", "reply", "consume", "reconcile", "receipt"}:
        operation = getattr(args, "operation_id", None) or uuid4().hex
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", operation) is None:
            raise ValueError("Invalid operation")
        body["operation_id"] = operation
    if args.action in {"send", "reply"}:
        source = args.text_file
        body["text"] = (
            sys.stdin.buffer.read().decode("utf-8")
            if source == "-"
            else Path(source).read_bytes().decode("utf-8")
            if source
            else args.text
        )
        if args.action == "send":
            body["to"] = args.to
            if args.command == "chat":
                body["mode"] = "request_reply" if args.request_reply else "send"
        elif args.command == "mail":
            body["event_ref"] = args.event_ref
    if route == "mail.consume":
        route = "mail.read"
        if args.expected_cursor is not None:
            body["expected_cursor"] = args.expected_cursor
    if route == "mail.receipt":
        route += "/" + str(body.pop("operation_id"))
    return route, body


def _reserve_operation(source: Path, route: str, body: dict[str, JsonValue]) -> None:
    """Durably record an input digest before any mutation reaches the service."""
    operation_id = body.get("operation_id")
    if route not in {
        "chat.send",
        "chat.reply",
        "mail.send",
        "mail.reply",
        "mail.read",
    } or not isinstance(operation_id, str):
        return
    directory = source.parent / ".operations"
    directory.mkdir(mode=0o700, exist_ok=True)
    if (
        directory.is_symlink()
        or directory.stat().st_uid != os.geteuid()
        or directory.stat().st_mode & 0o077
    ):
        raise ValueError("Unsafe operation store")
    target = directory / (source.stem + ".sqlite3")
    if target.is_symlink():
        raise ValueError("Unsafe operation store")
    fd = os.open(target, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    if target.stat().st_uid != os.geteuid() or target.stat().st_mode & 0o077:
        raise ValueError("Unsafe operation store")
    digest = sha256(
        json.dumps([route, body], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with sqlite3.connect(target) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS operations(id TEXT PRIMARY KEY, digest TEXT NOT NULL)"
        )
        row = db.execute("SELECT digest FROM operations WHERE id=?", (operation_id,)).fetchone()
        if row is not None and row[0] != digest:
            raise ProviderError("operation_conflict", 409)
        db.execute("INSERT OR IGNORE INTO operations VALUES (?,?)", (operation_id, digest))


def run(
    argv: list[str] | None = None, *, provider_transport: httpx.AsyncBaseTransport | None = None
) -> int:
    """Execute one explicit profile operation and report safe recovery facts."""
    parser = _parser()
    args = parser.parse_args(argv)
    body: dict[str, JsonValue] = {}
    try:
        if args.command in {"key", "credential"}:
            from houmao_cccc.client_keys import local_command

            print(json.dumps(local_command(args)))
            return 0
        if not args.profile or not 0 < args.timeout <= 60:
            parser.error("Select an explicit profile")
        route, body = _request(args)
        config, credential, source = load_profile(args.profile, args.timeout)
        _reserve_operation(source, route, body)
        result = asyncio.run(
            invoke_profile(config, credential, route, body, transport=provider_transport)
        )
        if route == "chat.get-body" and not args.json:
            content = result.get("body")
            if not isinstance(content, str):
                raise ProviderError("invalid_provider_response")
            sys.stdout.buffer.write(content.encode("utf-8"))
        else:
            print(json.dumps(result, ensure_ascii=True, allow_nan=False))
        return 0
    except ProviderError as exc:
        detail: dict[str, Any] = dict(exc.to_detail())
        if "operation_id" in body:
            detail["operation_id"] = body["operation_id"]
            detail["guidance"] = "Reconcile with the original profile and operation ID."
        print(json.dumps(detail), file=sys.stderr)
        return 1
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError):
        print(
            json.dumps({"error_code": "invalid_profile_or_input", "dispatch_outcome": "not_sent"}),
            file=sys.stderr,
        )
        return 1


def main() -> None:
    """Run the installed standalone client."""
    raise SystemExit(run())
