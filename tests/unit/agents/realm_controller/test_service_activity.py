"""Unit tests for shared service activity tracking and timeout validation."""

from __future__ import annotations

import math
import threading

import pytest

from houmao.agents.realm_controller.backends.service_activity import (
    ServiceActivityTracker,
    ServiceTurnActivityV1,
    resolve_service_turn_timeouts,
    service_timeout_event,
    validate_optional_service_timeout,
)


class _ManualClock:
    """Deterministic monotonic and UTC clock pair for unit tests."""

    def __init__(self, start: float = 100.0) -> None:
        """Initialize the manual clock at a chosen monotonic instant."""

        self.m_now: float = start
        self.m_tick: int = 0

    def monotonic(self) -> float:
        """Return the current synthetic monotonic timestamp."""

        return self.m_now

    def utc_now(self) -> str:
        """Return a distinct ISO UTC string per observation."""

        self.m_tick += 1
        return f"2026-12-03T00:00:{self.m_tick:02d}.000000+00:00"

    def advance(self, seconds: float) -> None:
        """Advance synthetic monotonic time forward."""

        self.m_now += seconds


@pytest.mark.parametrize(
    "raw_value",
    [0, 0.0, -1, -0.001, True, False, math.nan, math.inf, -math.inf, "30", []],
)
def test_validate_optional_service_timeout_rejects_invalid_values(raw_value: object) -> None:
    """Reject non-positive, boolean, non-finite, and non-numeric timeouts."""

    with pytest.raises(ValueError):
        validate_optional_service_timeout(raw_value, field_name="turn_timeout_seconds")


def test_validate_and_resolve_service_turn_timeouts() -> None:
    """Accept None and positive finite numbers and apply per-prompt override precedence."""

    assert validate_optional_service_timeout(None) is None
    assert validate_optional_service_timeout(600) == 600.0
    assert validate_optional_service_timeout(12.5) == 12.5

    assert resolve_service_turn_timeouts(
        default_turn_timeout_seconds=None,
        default_inactivity_timeout_seconds=None,
        request_turn_timeout_seconds=None,
        request_inactivity_timeout_seconds=None,
    ) == (None, None)

    assert resolve_service_turn_timeouts(
        default_turn_timeout_seconds=900.0,
        default_inactivity_timeout_seconds=120.0,
        request_turn_timeout_seconds=None,
        request_inactivity_timeout_seconds=45.0,
    ) == (900.0, 45.0)


def test_activity_tracker_ignores_unbound_replay_and_foreign_traffic() -> None:
    """Ignore pre-admission history replay and mismatched session or turn frames."""

    clock = _ManualClock()
    emitted: list[ServiceTurnActivityV1] = []
    tracker = ServiceActivityTracker(
        flush_interval_seconds=1.0, clock=clock.monotonic, utc_now=clock.utc_now
    )

    # Pre-admission session/load replay must be ignored completely.
    assert tracker.record_thought_chunk(session_id="sess-1") is None
    assert (
        tracker.record_acp_session_update(
            {"sessionUpdate": "agent_message_chunk"}, session_id="sess-1"
        )
        is None
    )
    assert tracker.snapshot is None
    assert emitted == []

    initial = tracker.bind(
        request_id="req-1", session_id="sess-1", turn_id="turn-1", on_flush=emitted.append
    )
    assert initial.phase == "starting"
    assert initial.activity_sequence == 1
    assert len(emitted) == 1

    # Foreign session and foreign turn updates are ignored.
    assert tracker.record_thought_chunk(session_id="sess-other") is None
    assert tracker.record_message_chunk(session_id="sess-1", turn_id="turn-other") is None
    assert tracker.snapshot == initial

    # After unbind, trailing frames do not mutate state or emit.
    final = tracker.unbind(request_id="req-1")
    assert final == initial
    assert tracker.record_thought_chunk(session_id="sess-1") is None
    assert len(emitted) == 1


def test_activity_tracker_coalesces_tokens_and_flushes_transitions_immediately() -> None:
    """Flush phase/tool transitions immediately while throttling dense token chunks."""

    clock = _ManualClock()
    emitted: list[ServiceTurnActivityV1] = []
    tracker = ServiceActivityTracker(
        flush_interval_seconds=1.0, clock=clock.monotonic, utc_now=clock.utc_now
    )
    tracker.bind(request_id="req-1", session_id="sess-1", on_flush=emitted.append)

    # First thought chunk changes phase starting -> thinking and flushes immediately.
    tracker.record_thought_chunk(session_id="sess-1")
    assert len(emitted) == 2
    assert emitted[-1].phase == "thinking"
    assert emitted[-1].thought_chunks_seen == 1

    # Dense chunks within 1.0s coalesce in memory without extra flushes.
    for _ in range(50):
        clock.advance(0.01)
        tracker.record_thought_chunk(session_id="sess-1")
    assert len(emitted) == 2
    assert tracker.snapshot is not None
    assert tracker.snapshot.thought_chunks_seen == 51

    # Advancing past the 1.0s interval flushes the coalesced counts.
    clock.advance(0.6)
    flushed = tracker.flush_if_dirty()
    assert flushed is not None
    assert len(emitted) == 3
    assert emitted[-1].thought_chunks_seen == 51

    # Tool start and finish flush immediately and update active_tool_count accurately.
    clock.advance(0.05)
    tracker.record_acp_session_update(
        {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "status": "in_progress"},
        session_id="sess-1",
    )
    assert len(emitted) == 4
    assert emitted[-1].phase == "tool_running"
    assert emitted[-1].active_tool_count == 1

    tracker.record_acp_session_update(
        {"sessionUpdate": "tool_call", "toolCallId": "tc-2", "status": "in_progress"},
        session_id="sess-1",
    )
    assert len(emitted) == 5
    assert emitted[-1].active_tool_count == 2

    tracker.record_acp_session_update(
        {"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "status": "completed"},
        session_id="sess-1",
    )
    assert len(emitted) == 6
    assert emitted[-1].phase == "tool_running"
    assert emitted[-1].active_tool_count == 1

    tracker.record_acp_session_update(
        {"sessionUpdate": "tool_call_update", "toolCallId": "tc-2", "status": "completed"},
        session_id="sess-1",
    )
    assert len(emitted) == 7
    assert emitted[-1].phase == "thinking"
    assert emitted[-1].active_tool_count == 0


def test_inactivity_elapsed_pauses_during_tools_permissions_and_cancelling() -> None:
    """Pause inactivity accounting during active tools/permissions and reset on completion."""

    clock = _ManualClock(start=10.0)
    tracker = ServiceActivityTracker(clock=clock.monotonic, utc_now=clock.utc_now)
    tracker.bind(request_id="req-1", session_id="sess-1")

    clock.advance(12.0)
    assert tracker.inactivity_elapsed() == pytest.approx(12.0)

    # Tool execution pauses inactivity elapsed completely.
    tracker.record_tool_started("tc-1", session_id="sess-1")
    clock.advance(600.0)
    assert tracker.inactivity_elapsed() == 0.0

    # Finishing the tool resets the monotonic anchor to now.
    tracker.record_tool_finished("tc-1", session_id="sess-1")
    assert tracker.inactivity_elapsed() == 0.0
    clock.advance(5.5)
    assert tracker.inactivity_elapsed() == pytest.approx(5.5)

    # Permission waits pause inactivity and reset anchor when answered.
    tracker.record_permission_started(session_id="sess-1")
    clock.advance(300.0)
    assert tracker.inactivity_elapsed() == 0.0
    tracker.record_permission_finished(session_id="sess-1")
    assert tracker.inactivity_elapsed() == 0.0
    clock.advance(3.0)
    assert tracker.inactivity_elapsed() == pytest.approx(3.0)

    # Cancelling pauses inactivity.
    tracker.record_cancelling(session_id="sess-1")
    clock.advance(30.0)
    assert tracker.inactivity_elapsed() == 0.0


def test_tracker_bounds_tracked_tool_ids_and_is_thread_safe() -> None:
    """Keep active tool tracking bounded and safe under concurrent updates."""

    tracker = ServiceActivityTracker(max_tracked_tools=4)
    tracker.bind(request_id="req-1", session_id="sess-1")
    for idx in range(10):
        tracker.record_tool_started(f"tool-{idx}", session_id="sess-1")
    assert tracker.active_tool_count == 4

    def _worker() -> None:
        for _ in range(100):
            tracker.record_thought_chunk(session_id="sess-1")

    threads = [threading.Thread(target=_worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert tracker.snapshot is not None
    assert tracker.snapshot.thought_chunks_seen == 400


def test_service_timeout_event_structure() -> None:
    """Emit structured timeout diagnostics with reason and duration."""

    event = service_timeout_event(
        reason="inactivity_timeout",
        timeout_seconds=90.0,
        turn_index=3,
        extra_payload={"session_id": "sess-1"},
    )
    assert event.kind == "status"
    assert event.turn_index == 3
    assert event.payload is not None
    assert event.payload["timeout_reason"] == "inactivity_timeout"
    assert event.payload["timeout_seconds"] == 90.0
    assert event.payload["session_id"] == "sess-1"
