"""Allowed operations and bounded RPC inputs for the Houmao CCCC service."""

from __future__ import annotations

import re
from typing import Any

from houmao_cccc.client import ProviderError, RECEIVER_PROTOCOL_VERSION
from houmao_cccc.service_config import AuthenticatedClient

LEASE_SECONDS = 45
_LEASE = "lease_id lease_generation"
_PAGE = "limit max_bytes response_overhead_bytes per_event_overhead_bytes"
_FIELDS = {
    "binding": "",
    "capabilities": "",
    "members": "",
    "lease.acquire": "transport receiver chat_contract binding_tag",
    "lease.renew": _LEASE,
    "lease.release": _LEASE,
    "lease.notice.next": _LEASE,
    "lease.outcome": _LEASE + " attempt_id outcome retryable error_code",
    "chat.inbox.status": _LEASE + " binding_tag",
    "chat.notice.start": _LEASE + " dispatch_id binding_tag watermark",
    "chat.notice.settle": _LEASE + " dispatch_id binding_tag outcome retryable error_code",
    "chat.inbox.list": _PAGE + " binding_tag cursor",
    "chat.inbox.details": "event_id max_bytes response_overhead_bytes cursor binding_tag",
    "chat.inbox.ack": "event_id receipt binding_tag",
    "chat.history": _PAGE + " before_event_id event_id",
    "chat.send": "operation_id text to mode",
    "chat.reply": "operation_id text event_id mode",
    "chat.reconcile": "operation_id",
    "chat.retry": "event_id actor_ids allow_uncertain_retry binding_tag",
    "chat.deliveries": "event_id limit inspect",
    "chat.handle": "event_id handle",
    "mail.handle": "event_id handle",
    "progress.status": "event_id inspect recipient cursor limit",
    "progress.observations": _LEASE + " event_id stage evidence_id evidence_kind",
    "mail.send": "operation_id text to",
    "mail.reply": "operation_id text event_id",
    "mail.peek": _PAGE,
    "mail.cursor": "",
    "mail.history": _PAGE + " cursor before_event_id event_id",
    "mail.read": _PAGE + " operation_id expected_cursor",
    "mail.read-receipts": "operation_id",
    "mail.recover": "operation_id expected_cursor",
}
_LIMITS = {
    "max_event_bytes": 65536,
    "max_history_limit": 100,
    "max_response_bytes": 262144,
    "lease_seconds": LEASE_SECONDS,
    "max_batch_messages": 64,
    "max_batch_bytes": 262144,
    "max_handoff_seconds": 15,
    "max_inbox_messages": 100,
    "max_inbox_bytes": 262144,
    "default_inbox_messages": 10,
    "default_inbox_bytes": 8192,
    "max_mail_messages": 200,
    "default_mail_messages": 50,
    "max_mail_response_bytes": 1048576,
    "default_mail_response_bytes": 262144,
}


def invalid() -> ProviderError:
    """Return a content-free parameter error."""
    return ProviderError("invalid_args", 422)


def actions_for(client_type: str) -> frozenset[str]:
    """Return the exact action catalog supported for a client type."""
    if client_type not in {"managed", "standalone", "operator"}:
        raise ValueError("Invalid client type")
    actions = set(_FIELDS) | {"lease.stream", "progress.inspect"}
    managed = {
        op
        for op in actions
        if op.startswith(("lease.", "chat.notice.")) or op == "progress.observations"
    }
    if client_type != "managed":
        actions -= managed
    if client_type != "standalone":
        actions -= {"chat.handle", "mail.handle"}
    if client_type != "operator":
        actions.discard("mail.recover")
    return frozenset(actions)


def allowed(client: AuthenticatedClient, op: str) -> bool:
    """Restrict service privileges to the shared action catalog."""
    return op in client.actions and op in actions_for(client.client_type)


def validate(client: AuthenticatedClient, op: str, args: dict[str, Any]) -> None:
    """Reject unknown fields, unbounded selectors and caller-controlled authority."""
    if not allowed(client, op) or op not in _FIELDS:
        raise ProviderError("permission_denied", 403)
    if args.keys() - set(_FIELDS[op].split()):
        raise invalid()
    if args.get("inspect") and "progress.inspect" not in client.actions:
        raise ProviderError("permission_denied", 403)
    for name, value in args.items():
        if name in {"inspect", "retryable", "allow_uncertain_retry"}:
            if type(value) is not bool:
                raise invalid()
        elif name in {
            "limit",
            "max_bytes",
            "response_overhead_bytes",
            "per_event_overhead_bytes",
            "watermark",
            "lease_generation",
        }:
            low, high = 0, 2**63 - 1
            if name == "limit":
                low, high = 1, 200 if op in {"mail.read", "mail.peek"} else 100
            elif name.endswith("bytes"):
                low, high = (
                    1 if name == "max_bytes" else 0,
                    1048576 if op.startswith("mail.") else 262144,
                )
            if type(value) is not int or not low <= value <= high:
                raise invalid()
        elif name == "text":
            if (
                not isinstance(value, str)
                or not value.strip()
                or re.search(r"[\ud800-\udfff]", value) is not None
                or len(value.encode()) > (1048576 if op.startswith("mail.") else 65536)
            ):
                raise invalid()
        elif name in {"to", "actor_ids"}:
            if (
                not isinstance(value, list)
                or not 1 <= len(value) <= 100
                or any(
                    not isinstance(a, str)
                    or not re.fullmatch(
                        r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}|@(?:all|foreman|peers)", a
                    )
                    for a in value
                )
                or len(set(value)) != len(value)
            ):
                raise invalid()
        elif name == "error_code" and value is None:
            continue
        elif (
            not isinstance(value, str)
            or len(value) > 512
            or (name != "expected_cursor" and not value)
            or not re.fullmatch(r"[a-zA-Z0-9_:.~-]*", value)
        ):
            raise invalid()
    if (
        op in {"chat.send", "mail.send"}
        and len(args.get("to", [])) > 1
        and any(name.startswith("@") or name == "user" for name in args["to"])
    ):
        raise ProviderError("invalid_recipient", 422)
    if op in {"chat.send", "mail.send"} and not {"to", "text"} <= args.keys():
        raise invalid()
    if op in {"chat.reply", "mail.reply"} and not {"event_id", "text"} <= args.keys():
        raise invalid()
    if "mode" in args and args["mode"] not in {"send", "request_reply"}:
        raise invalid()
    if op in {"mail.read", "mail.recover"} and "expected_cursor" not in args:
        raise invalid()
    if op in {"chat.handle", "mail.handle"} and len(args) != 1:
        raise invalid()
    if (
        op.startswith(("chat.notice.", "lease."))
        and op != "lease.acquire"
        and not {"lease_id", "lease_generation"} <= args.keys()
    ):
        raise invalid()
    if op == "progress.observations":
        if not re.fullmatch(r"[0-9a-f]{32}(?:[0-9a-f]{32})?", args.get("evidence_id", "")):
            raise invalid()
        if args.get("evidence_kind") == "harness_observed":
            if not {"lease_id", "lease_generation"} <= args.keys():
                raise invalid()
        elif args.get("evidence_kind") != "agent_reported" or args.get("stage") != "processed":
            raise invalid()
    if "operation_id" in args and (
        len(args["operation_id"]) > 128 or args["operation_id"] in {".", ".."}
    ):
        raise invalid()
    if op in {
        "chat.send",
        "chat.reply",
        "mail.send",
        "mail.reply",
        "mail.read",
        "mail.read-receipts",
        "mail.recover",
        "chat.reconcile",
    } and not args.get("operation_id"):
        raise invalid()


def capabilities(client: AuthenticatedClient, stream: bool, mail: bool) -> dict[str, Any]:
    """Report the intersection of service, daemon and enrollment capabilities."""
    ops = {op for op in _FIELDS if allowed(client, op) and (mail or not op.startswith("mail."))}
    if stream and allowed(client, "lease.stream"):
        ops.add("lease.stream")
    return {
        "protocol_version": RECEIVER_PROTOCOL_VERSION,
        "operations": sorted(ops),
        "mail": mail,
        "features": {
            "chat_inbox_notices_v1": True,
            "mail_expected_cursor": mail,
            "mail_read_receipts": mail,
            "mail_read_crash_recovery": mail,
            "mail_precommit_response_budget": mail,
        },
        "limits": dict(_LIMITS),
    }
