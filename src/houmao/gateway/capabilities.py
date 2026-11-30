"""Bounded caller-filtered views of the selected listener's installed commands."""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterable
from hashlib import sha256
import hmac
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from houmao.gateway._access_storage import GatewayAccessError
from houmao.gateway.access_models import GatewayTarget
from houmao.gateway.authorization_models import AuthorizationDecision, Permission
from houmao.gateway.plugins.commands import ManagedCommand, Placement, ReturnClass
from houmao.gateway.plugins.models import PluginStatus

Readiness = Literal["ready", "busy", "unsupported", "disconnected", "unknown"]


class Capability(BaseModel):
    """Public metadata for one operation visible to this request's caller."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    operation_id: str
    command: str
    method: str | None
    path: str | None
    placement: Placement
    return_class: ReturnClass
    readiness: Readiness
    reason: str | None = None
    instance: str | None = None
    binding_id: str | None = None


class CapabilityPage(BaseModel):
    """One policy-bound page from the selected gateway incarnation."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    gateway_mode: Literal["managed"] = "managed"
    target: GatewayTarget
    operations: list[Capability] = Field(max_length=100)
    next_cursor: str | None = None


def plugin_readiness(status: PluginStatus) -> tuple[Readiness, str | None]:
    """Classify only facts the host has already observed."""

    if status.lifecycle in {"failed", "disabled_by_listener_policy"}:
        return "unsupported", status.error_code or "plugin_unavailable"
    if status.connection == "connected":
        return ("ready", None)
    if status.connection in {"degraded", "disconnected", "reconnecting"}:
        return "disconnected", status.connection
    return "unknown", status.connection


def command_capability(
    command: ManagedCommand,
    *,
    instance: PluginStatus | None = None,
    readiness: Readiness = "ready",
    reason: str | None = None,
) -> Capability:
    """Construct a safe invocation from declared command segments and verified instance."""

    path = command.path
    example = command.example
    if instance is not None:
        example = command.scoped_example(instance.instance_id)
        path = f"/v1/plugins/{instance.instance_id}{path}"
        readiness, reason = plugin_readiness(instance)
    return Capability(
        operation_id=command.operation_id,
        command=example,
        method=command.method,
        path=path,
        placement=command.placement,
        return_class=command.return_class,
        readiness=readiness,
        reason=reason,
        instance=instance.instance_id if instance else None,
        binding_id=instance.binding_id if instance else None,
    )


def visible_to(
    grant: AuthorizationDecision,
    permissions: Iterable[Permission],
    authorize: Callable[..., AuthorizationDecision],
) -> bool:
    """Ask the same policy used by the handler whether every required effect is visible."""

    try:
        authorize(grant.actor, tuple(permissions))
        return True
    except GatewayAccessError as error:
        if error.status_code in {401, 403}:
            return False
        raise


def capability_page(
    rows: list[Capability],
    *,
    grant: AuthorizationDecision,
    secret: bytes,
    limit: int,
    cursor: str | None,
    filters: tuple[str | None, str | None] = (None, None),
) -> CapabilityPage:
    """Bind continuation to the listener, caller, visible inventory, and original page size."""

    rows.sort(key=lambda r: (r.operation_id, r.instance or ""))
    scope = sha256(grant.model_dump_json().encode())
    for row in rows:
        scope.update(row.model_dump_json().encode())
    scope.update(json.dumps([limit, *filters]).encode())

    def token(offset: int) -> str:
        """Authenticate one exclusive page position without exposing any identifiers."""

        position = offset.to_bytes(4, "big")
        return (
            base64.urlsafe_b64encode(
                position + hmac.digest(secret, scope.digest() + position, "sha256")
            )
            .decode()
            .rstrip("=")
        )

    offset = 0
    if cursor is not None:
        try:
            position = base64.b64decode(cursor, altchars=b"-_", validate=True)
            offset = int.from_bytes(position[:4], "big")
            if (
                len(position) != 36
                or not (0 < offset < len(rows))
                or not hmac.compare_digest(cursor, token(offset))
            ):
                raise ValueError
        except (UnicodeError, ValueError):
            raise GatewayAccessError(409, "capabilities_cursor_changed") from None
    chosen: list[Capability] = []
    size = 0
    for row in rows[offset : offset + limit]:
        encoded = len(json.dumps(row.model_dump(mode="json")).encode())
        if size + encoded > 60_000:
            break
        chosen.append(row)
        size += encoded
    end = offset + len(chosen)
    return CapabilityPage(
        target=grant.target, operations=chosen, next_cursor=token(end) if end < len(rows) else None
    )
