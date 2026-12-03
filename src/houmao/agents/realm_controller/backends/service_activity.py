"""Shared bounded mid-turn activity tracking and timeout validation for managed services."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
import threading
import time
from typing import Any, Literal

from houmao.agents.realm_controller.managed_control import (
    ServiceActivityPhase as ServiceActivityPhase,
    ServiceTurnActivityV1 as ServiceTurnActivityV1,
    validate_optional_service_timeout as validate_optional_service_timeout,
)
from houmao.agents.realm_controller.models import SessionEvent


ServiceTimeoutReason = Literal["turn_timeout", "inactivity_timeout"]

DEFAULT_ACTIVITY_FLUSH_INTERVAL_SECONDS = 1.0
DEFAULT_CANCEL_SETTLEMENT_TIMEOUT_SECONDS = 20.0
_MAX_TRACKED_TOOL_IDS = 128
_TERMINAL_TOOL_STATUSES = frozenset({"completed", "failed", "cancelled", "canceled", "error"})
_ACTIVE_TOOL_STATUSES = frozenset({"pending", "in_progress", "running"})


def _utc_now() -> str:
    """Return a high-precision UTC ISO timestamp for live service activity."""

    return datetime.now(UTC).isoformat(timespec="microseconds")


def resolve_service_turn_timeouts(
    *,
    default_turn_timeout_seconds: float | None,
    default_inactivity_timeout_seconds: float | None,
    request_turn_timeout_seconds: float | None,
    request_inactivity_timeout_seconds: float | None,
) -> tuple[float | None, float | None]:
    """Resolve effective per-turn budgets from launch defaults and prompt overrides."""

    turn_timeout = (
        request_turn_timeout_seconds
        if request_turn_timeout_seconds is not None
        else default_turn_timeout_seconds
    )
    inactivity_timeout = (
        request_inactivity_timeout_seconds
        if request_inactivity_timeout_seconds is not None
        else default_inactivity_timeout_seconds
    )
    return (
        validate_optional_service_timeout(turn_timeout, field_name="turn_timeout_seconds"),
        validate_optional_service_timeout(
            inactivity_timeout, field_name="inactivity_timeout_seconds"
        ),
    )


def service_timeout_event(
    *,
    reason: ServiceTimeoutReason,
    timeout_seconds: float,
    turn_index: int,
    extra_payload: dict[str, Any] | None = None,
) -> SessionEvent:
    """Build a structured diagnostic event recording a configured turn timeout."""

    label = "wall-clock turn timeout" if reason == "turn_timeout" else "inactivity timeout"
    payload: dict[str, Any] = {
        "timeout_reason": reason,
        "timeout_seconds": timeout_seconds,
    }
    if extra_payload:
        payload.update(extra_payload)
    return SessionEvent(
        kind="status",
        message=f"Configured {label} ({timeout_seconds:g}s) expired; cancelled native turn",
        turn_index=turn_index,
        payload=payload,
    )


class ServiceActivityTracker:
    """Track correlated, coalesced mid-turn activity for one persistent service provider.

    Notes
    -----
    All mutations require an explicitly bound ``(request_id, session_id)`` pair so
    pre-admission replay (such as ``session/load`` or ``session/resume``) and foreign
    notifications are ignored before touching any counter or timestamp.
    """

    def __init__(
        self,
        *,
        flush_interval_seconds: float = DEFAULT_ACTIVITY_FLUSH_INTERVAL_SECONDS,
        clock: Callable[[], float] | None = None,
        utc_now: Callable[[], str] | None = None,
        max_tracked_tools: int = _MAX_TRACKED_TOOL_IDS,
    ) -> None:
        """Initialize an unbound tracker with configurable flush cadence and clocks."""

        validated_interval = validate_optional_service_timeout(
            flush_interval_seconds, field_name="flush_interval_seconds"
        )
        assert validated_interval is not None
        if isinstance(max_tracked_tools, bool) or max_tracked_tools < 1:
            raise ValueError("max_tracked_tools must be >= 1")
        self.m_lock: threading.RLock = threading.RLock()
        self.m_flush_interval_seconds: float = validated_interval
        self.m_clock: Callable[[], float] = clock or time.monotonic
        self.m_utc_now: Callable[[], str] = utc_now or _utc_now
        self.m_max_tracked_tools: int = max_tracked_tools
        self.m_bound_request_id: str | None = None
        self.m_bound_session_id: str | None = None
        self.m_bound_turn_id: str | None = None
        self.m_on_flush: Callable[[ServiceTurnActivityV1], None] | None = None
        self.m_phase: ServiceActivityPhase = "starting"
        self.m_last_activity_at_utc: str | None = None
        self.m_activity_sequence: int = 0
        self.m_thought_chunks_seen: int = 0
        self.m_message_chunks_seen: int = 0
        self.m_active_tool_ids: dict[str, None] = {}
        self.m_pending_permissions: int = 0
        self.m_last_activity_monotonic: float = 0.0
        self.m_last_flush_monotonic: float = 0.0
        self.m_dirty: bool = False
        self.m_snapshot: ServiceTurnActivityV1 | None = None

    @property
    def snapshot(self) -> ServiceTurnActivityV1 | None:
        """Return the latest activity snapshot for the currently bound turn."""

        with self.m_lock:
            return self.m_snapshot

    @property
    def bound_request_id(self) -> str | None:
        """Return the active request identifier when bound."""

        with self.m_lock:
            return self.m_bound_request_id

    @property
    def bound_session_id(self) -> str | None:
        """Return the active native session identifier when bound."""

        with self.m_lock:
            return self.m_bound_session_id

    @property
    def active_tool_count(self) -> int:
        """Return the number of currently active in-progress tool calls."""

        with self.m_lock:
            return len(self.m_active_tool_ids)

    @property
    def phase(self) -> ServiceActivityPhase:
        """Return the current tracked execution phase."""

        with self.m_lock:
            return self.m_phase

    def bind(
        self,
        *,
        request_id: str,
        session_id: str,
        turn_id: str | None = None,
        on_flush: Callable[[ServiceTurnActivityV1], None] | None = None,
    ) -> ServiceTurnActivityV1:
        """Bind tracking to one admitted turn and emit the initial starting snapshot."""

        with self.m_lock:
            now = self.m_clock()
            self.m_bound_request_id = request_id
            self.m_bound_session_id = session_id
            self.m_bound_turn_id = turn_id
            self.m_on_flush = on_flush
            self.m_phase = "starting"
            self.m_last_activity_at_utc = self.m_utc_now()
            self.m_activity_sequence = 1
            self.m_thought_chunks_seen = 0
            self.m_message_chunks_seen = 0
            self.m_active_tool_ids.clear()
            self.m_pending_permissions = 0
            self.m_last_activity_monotonic = now
            self.m_last_flush_monotonic = now
            self.m_dirty = False
            snapshot = self._build_snapshot_locked()
            self.m_snapshot = snapshot
            callback = self.m_on_flush
        self._emit(callback, snapshot)
        return snapshot

    def set_turn_id(self, turn_id: str) -> None:
        """Bind a native turn identifier once the provider returns its turn handle."""

        with self.m_lock:
            if self.m_bound_request_id is not None:
                self.m_bound_turn_id = turn_id

    def unbind(self, *, request_id: str | None = None) -> ServiceTurnActivityV1 | None:
        """Detach tracking after turn settlement so trailing or replayed frames are ignored."""

        with self.m_lock:
            if self.m_bound_request_id is None:
                return None
            if request_id is not None and self.m_bound_request_id != request_id:
                return self.m_snapshot
            final = self.m_snapshot
            self.m_bound_request_id = None
            self.m_bound_session_id = None
            self.m_bound_turn_id = None
            self.m_on_flush = None
            self.m_active_tool_ids.clear()
            self.m_pending_permissions = 0
            self.m_dirty = False
            self.m_snapshot = None
            return final

    def inactivity_elapsed(self, now: float | None = None) -> float:
        """Return idle seconds since the last attributable frame when no tool or approval blocks."""

        with self.m_lock:
            if self.m_bound_request_id is None:
                return 0.0
            if (
                self.m_active_tool_ids
                or self.m_pending_permissions > 0
                or self.m_phase in {"awaiting_permission", "cancelling"}
            ):
                return 0.0
            current = self.m_clock() if now is None else now
            return max(0.0, current - self.m_last_activity_monotonic)

    def flush_if_dirty(self, *, force: bool = False) -> ServiceTurnActivityV1 | None:
        """Flush a coalesced snapshot when the throttle window has elapsed or forced."""

        callback: Callable[[ServiceTurnActivityV1], None] | None = None
        snapshot: ServiceTurnActivityV1 | None = None
        with self.m_lock:
            if self.m_bound_request_id is None or not self.m_dirty or self.m_snapshot is None:
                return None
            now = self.m_clock()
            if not force and (now - self.m_last_flush_monotonic) < self.m_flush_interval_seconds:
                return None
            self.m_last_flush_monotonic = now
            self.m_dirty = False
            snapshot = self.m_snapshot
            callback = self.m_on_flush
        self._emit(callback, snapshot)
        return snapshot

    def record_thought_chunk(
        self, *, session_id: str | None = None, turn_id: str | None = None
    ) -> ServiceTurnActivityV1 | None:
        """Record one correlated thinking delta and flush on transition or throttle interval."""

        callback: Callable[[ServiceTurnActivityV1], None] | None = None
        to_emit: ServiceTurnActivityV1 | None = None
        with self.m_lock:
            if not self._matches_locked(session_id=session_id, turn_id=turn_id):
                return None
            previous_phase = self.m_phase
            if (
                self.m_phase != "cancelling"
                and self.m_pending_permissions == 0
                and not self.m_active_tool_ids
            ):
                self.m_phase = "thinking"
            self.m_thought_chunks_seen += 1
            snapshot, callback, to_emit = self._advance_locked(
                immediate=self.m_phase != previous_phase
            )
        if to_emit is not None:
            self._emit(callback, to_emit)
        return snapshot

    def record_message_chunk(
        self, *, session_id: str | None = None, turn_id: str | None = None
    ) -> ServiceTurnActivityV1 | None:
        """Record one correlated assistant output delta and flush on transition or throttle."""

        callback: Callable[[ServiceTurnActivityV1], None] | None = None
        to_emit: ServiceTurnActivityV1 | None = None
        with self.m_lock:
            if not self._matches_locked(session_id=session_id, turn_id=turn_id):
                return None
            previous_phase = self.m_phase
            if (
                self.m_phase != "cancelling"
                and self.m_pending_permissions == 0
                and not self.m_active_tool_ids
            ):
                self.m_phase = "responding"
            self.m_message_chunks_seen += 1
            snapshot, callback, to_emit = self._advance_locked(
                immediate=self.m_phase != previous_phase
            )
        if to_emit is not None:
            self._emit(callback, to_emit)
        return snapshot

    def record_tool_started(
        self,
        tool_call_id: str | None = None,
        *,
        session_id: str | None = None,
        turn_id: str | None = None,
    ) -> ServiceTurnActivityV1 | None:
        """Record a correlated tool call entering active execution and flush immediately."""

        callback: Callable[[ServiceTurnActivityV1], None] | None = None
        to_emit: ServiceTurnActivityV1 | None = None
        with self.m_lock:
            if not self._matches_locked(session_id=session_id, turn_id=turn_id):
                return None
            normalized_id = (
                tool_call_id.strip()
                if isinstance(tool_call_id, str) and tool_call_id.strip()
                else f"tool-{self.m_activity_sequence + 1}"
            )
            if normalized_id not in self.m_active_tool_ids:
                while len(self.m_active_tool_ids) >= self.m_max_tracked_tools:
                    oldest = next(iter(self.m_active_tool_ids))
                    self.m_active_tool_ids.pop(oldest, None)
                self.m_active_tool_ids[normalized_id] = None
            if self.m_phase != "cancelling" and self.m_pending_permissions == 0:
                self.m_phase = "tool_running"
            snapshot, callback, to_emit = self._advance_locked(immediate=True)
        if to_emit is not None:
            self._emit(callback, to_emit)
        return snapshot

    def record_tool_finished(
        self,
        tool_call_id: str | None = None,
        *,
        session_id: str | None = None,
        turn_id: str | None = None,
    ) -> ServiceTurnActivityV1 | None:
        """Record a correlated tool call completing, resetting inactivity anchor on idle."""

        callback: Callable[[ServiceTurnActivityV1], None] | None = None
        to_emit: ServiceTurnActivityV1 | None = None
        with self.m_lock:
            if not self._matches_locked(session_id=session_id, turn_id=turn_id):
                return None
            if isinstance(tool_call_id, str) and tool_call_id.strip():
                self.m_active_tool_ids.pop(tool_call_id.strip(), None)
            elif self.m_active_tool_ids:
                oldest = next(iter(self.m_active_tool_ids))
                self.m_active_tool_ids.pop(oldest, None)
            if (
                not self.m_active_tool_ids
                and self.m_pending_permissions == 0
                and self.m_phase == "tool_running"
            ):
                self.m_phase = "thinking"
            snapshot, callback, to_emit = self._advance_locked(immediate=True)
        if to_emit is not None:
            self._emit(callback, to_emit)
        return snapshot

    def record_permission_started(
        self, *, session_id: str | None = None, turn_id: str | None = None
    ) -> ServiceTurnActivityV1 | None:
        """Record a pending native permission interaction and pause inactivity accounting."""

        callback: Callable[[ServiceTurnActivityV1], None] | None = None
        to_emit: ServiceTurnActivityV1 | None = None
        with self.m_lock:
            if not self._matches_locked(session_id=session_id, turn_id=turn_id):
                return None
            self.m_pending_permissions += 1
            if self.m_phase != "cancelling":
                self.m_phase = "awaiting_permission"
            snapshot, callback, to_emit = self._advance_locked(immediate=True)
        if to_emit is not None:
            self._emit(callback, to_emit)
        return snapshot

    def record_permission_finished(
        self, *, session_id: str | None = None, turn_id: str | None = None
    ) -> ServiceTurnActivityV1 | None:
        """Record completion of a permission interaction and reset the inactivity anchor."""

        callback: Callable[[ServiceTurnActivityV1], None] | None = None
        to_emit: ServiceTurnActivityV1 | None = None
        with self.m_lock:
            if not self._matches_locked(session_id=session_id, turn_id=turn_id):
                return None
            if self.m_pending_permissions > 0:
                self.m_pending_permissions -= 1
            if self.m_pending_permissions == 0 and self.m_phase == "awaiting_permission":
                self.m_phase = "tool_running" if self.m_active_tool_ids else "thinking"
            snapshot, callback, to_emit = self._advance_locked(immediate=True)
        if to_emit is not None:
            self._emit(callback, to_emit)
        return snapshot

    def record_cancelling(
        self, *, session_id: str | None = None, turn_id: str | None = None
    ) -> ServiceTurnActivityV1 | None:
        """Transition an active turn into cancelling and flush immediately."""

        callback: Callable[[ServiceTurnActivityV1], None] | None = None
        to_emit: ServiceTurnActivityV1 | None = None
        with self.m_lock:
            if not self._matches_locked(session_id=session_id, turn_id=turn_id):
                return None
            self.m_phase = "cancelling"
            snapshot, callback, to_emit = self._advance_locked(immediate=True)
        if to_emit is not None:
            self._emit(callback, to_emit)
        return snapshot

    def record_activity_pulse(
        self, *, session_id: str | None = None, turn_id: str | None = None
    ) -> ServiceTurnActivityV1 | None:
        """Record a generic attributable native frame without altering current phase."""

        callback: Callable[[ServiceTurnActivityV1], None] | None = None
        to_emit: ServiceTurnActivityV1 | None = None
        with self.m_lock:
            if not self._matches_locked(session_id=session_id, turn_id=turn_id):
                return None
            snapshot, callback, to_emit = self._advance_locked(immediate=False)
        if to_emit is not None:
            self._emit(callback, to_emit)
        return snapshot

    def record_acp_session_update(
        self, update: dict[str, Any], *, session_id: str | None = None
    ) -> ServiceTurnActivityV1 | None:
        """Project one ACP ``session/update`` payload into bounded live turn activity."""

        kind = update.get("sessionUpdate")
        if not isinstance(kind, str) or not kind:
            return None
        if kind == "agent_thought_chunk":
            return self.record_thought_chunk(session_id=session_id)
        if kind == "agent_message_chunk":
            return self.record_message_chunk(session_id=session_id)
        if kind in {"tool_call", "tool_call_update"}:
            raw_id = update.get("toolCallId") or update.get("id")
            tool_call_id = raw_id if isinstance(raw_id, str) and raw_id.strip() else None
            raw_status = update.get("status")
            status = raw_status.strip().lower() if isinstance(raw_status, str) else ""
            if status in _TERMINAL_TOOL_STATUSES:
                return self.record_tool_finished(tool_call_id, session_id=session_id)
            if kind == "tool_call" or status in _ACTIVE_TOOL_STATUSES:
                with self.m_lock:
                    already_active = (
                        tool_call_id is not None and tool_call_id in self.m_active_tool_ids
                    )
                if kind == "tool_call_update" and already_active:
                    return self.record_activity_pulse(session_id=session_id)
                return self.record_tool_started(tool_call_id, session_id=session_id)
            return self.record_activity_pulse(session_id=session_id)
        if kind in {"usage_update", "plan", "current_mode_update"}:
            return self.record_activity_pulse(session_id=session_id)
        return None

    def _matches_locked(self, *, session_id: str | None = None, turn_id: str | None = None) -> bool:
        """Verify that an incoming frame matches the currently bound turn and session."""

        if self.m_bound_request_id is None:
            return False
        if session_id is not None and session_id != self.m_bound_session_id:
            return False
        if (
            self.m_bound_turn_id is not None
            and turn_id is not None
            and turn_id != self.m_bound_turn_id
        ):
            return False
        return True

    def _advance_locked(
        self, *, immediate: bool
    ) -> tuple[
        ServiceTurnActivityV1,
        Callable[[ServiceTurnActivityV1], None] | None,
        ServiceTurnActivityV1 | None,
    ]:
        """Advance sequence and timestamps under lock and decide whether to flush now."""

        now = self.m_clock()
        self.m_last_activity_at_utc = self.m_utc_now()
        self.m_last_activity_monotonic = now
        self.m_activity_sequence += 1
        snapshot = self._build_snapshot_locked()
        self.m_snapshot = snapshot
        should_flush = (
            immediate or (now - self.m_last_flush_monotonic) >= self.m_flush_interval_seconds
        )
        if should_flush:
            self.m_last_flush_monotonic = now
            self.m_dirty = False
            return snapshot, self.m_on_flush, snapshot
        self.m_dirty = True
        return snapshot, None, None

    def _build_snapshot_locked(self) -> ServiceTurnActivityV1:
        """Create an immutable snapshot from the current locked state."""

        timestamp = self.m_last_activity_at_utc or self.m_utc_now()
        return ServiceTurnActivityV1(
            phase=self.m_phase,
            last_activity_at_utc=timestamp,
            activity_sequence=max(1, self.m_activity_sequence),
            active_tool_count=len(self.m_active_tool_ids),
            thought_chunks_seen=self.m_thought_chunks_seen,
            message_chunks_seen=self.m_message_chunks_seen,
        )

    @staticmethod
    def _emit(
        callback: Callable[[ServiceTurnActivityV1], None] | None,
        snapshot: ServiceTurnActivityV1 | None,
    ) -> None:
        """Invoke a flush listener outside the tracker lock."""

        if callback is not None and snapshot is not None:
            callback(snapshot)
