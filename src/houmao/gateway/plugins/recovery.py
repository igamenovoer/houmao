"""Safe recovery actions shared across gateway and command interfaces."""

from __future__ import annotations

import re

from pydantic import JsonValue

_GUIDANCE = {
    "refresh_handle": "Select the original visible event in history and use its fresh handle.",
    "reconcile": "Check the original outcome or repeat the same idempotent operation.",
    "retry_same": "Retry the unchanged request under the same identity.",
    "stop": "Correct the request or check the selected authority.",
}
_TRANSIENT = frozenset(
    {
        "connection_retired",
        "daemon_unavailable",
        "dispatch_timeout",
        "gateway_unavailable",
        "plugin_unavailable",
        "progress_unavailable",
        "provider_unavailable",
        "receiver_unavailable",
        "service_unavailable",
    }
)
_STALE = frozenset({"message_handle_stale", "stale_reference", "reference_scope_error"})
_UNCERTAIN = frozenset({"uncertain_conflict", "uncertain_delivery", "ambiguous_commit"})


def recovery_fields(code: str, retryable: bool, outcome: str = "not_sent") -> dict[str, JsonValue]:
    """Choose the next safe action without forwarding provider-controlled wording."""

    if outcome == "unknown" or code in _UNCERTAIN:
        action = "reconcile"
    elif code in _STALE:
        action = "refresh_handle"
    elif retryable and code in _TRANSIENT:
        action = "retry_same"
    else:
        action = "stop"
    return {
        "error_code": code,
        "retryable": action == "retry_same",
        "dispatch_outcome": "unknown" if action == "reconcile" else "not_sent",
        "recovery": {"action": action, "guidance": _GUIDANCE[action]},
    }


def safe_recovery_detail(detail: object) -> dict[str, JsonValue] | None:
    """Recover a known action from bounded structured data through the same mapping."""

    if not isinstance(detail, dict):
        return None
    code = detail.get("error_code")
    recovery = detail.get("recovery")
    outcome = detail.get("dispatch_outcome")
    if (
        not isinstance(code, str)
        or re.fullmatch(r"[a-z][a-z0-9_]{0,95}", code) is None
        or not isinstance(recovery, dict)
        or recovery.get("action") not in tuple(_GUIDANCE)
        or outcome not in ("unknown", "not_sent")
    ):
        return None
    safe = recovery_fields(code, detail.get("retryable") is True, outcome)
    decision = safe["recovery"]
    if isinstance(decision, dict) and decision.get("action") == recovery.get("action"):
        return safe
    return None
