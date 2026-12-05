from __future__ import annotations

import logging

import pytest

from houmao.shared_tui_tracking.models import (
    RecordedInputEvent,
    RecordedObservation,
    RuntimeObservation,
)
from houmao.shared_tui_tracking.reducer import replay_timeline


def _observation(
    *,
    sample_id: str,
    elapsed_seconds: float,
    output_text: str,
    runtime: RuntimeObservation | None = None,
) -> RecordedObservation:
    return RecordedObservation(
        sample_id=sample_id,
        elapsed_seconds=elapsed_seconds,
        ts_utc=f"2026-03-20T00:00:{int(elapsed_seconds):02d}+00:00",
        output_text=output_text,
        runtime=runtime,
    )


def _input_event(*, event_id: str, elapsed_seconds: float) -> RecordedInputEvent:
    return RecordedInputEvent(
        event_id=event_id,
        elapsed_seconds=elapsed_seconds,
        ts_utc=f"2026-03-20T00:00:{int(elapsed_seconds):02d}+00:00",
        source="managed_send_keys",
    )


def _active_surface() -> str:
    return (
        "❯ explain the repository carefully\n\n"
        "✢ Unfurling…\n\n"
        "────────────────────────────────────────────────────────────────────────────────\n"
        "❯\n"
        "────────────────────────────────────────────────────────────────────────────────\n"
        "  ⏵⏵ bypass permissions on (shift+tab to cycle) · esc to interrupt\n"
    )


def _success_surface() -> str:
    return (
        "● READY\n\n"
        "✻ Worked for 3s\n\n"
        "────────────────────────────────────────────────────────────────────────────────\n"
        "❯\n"
        "────────────────────────────────────────────────────────────────────────────────\n"
        "  ⏵⏵ bypass permissions on (shift+tab to cycle)\n"
    )


def test_shared_replay_delays_success_until_settle() -> None:
    observations = [
        _observation(sample_id="s000001", elapsed_seconds=0.0, output_text=_active_surface()),
        _observation(sample_id="s000002", elapsed_seconds=1.0, output_text=_success_surface()),
        _observation(sample_id="s000003", elapsed_seconds=2.2, output_text=_success_surface()),
    ]

    timeline, events = replay_timeline(
        observations=observations,
        tool="claude",
        observed_version="2.1.296 (Claude Code)",
        settle_seconds=1.0,
    )

    assert timeline[1].last_turn_result == "none"
    assert timeline[2].last_turn_result == "success"
    assert timeline[2].last_turn_source == "surface_inference"
    assert any(item.note == "success_settled" for item in events)


def test_shared_replay_preserves_explicit_input_authority() -> None:
    observations = [
        _observation(sample_id="s000001", elapsed_seconds=0.4, output_text=_active_surface()),
        _observation(sample_id="s000002", elapsed_seconds=1.2, output_text=_success_surface()),
        _observation(sample_id="s000003", elapsed_seconds=2.4, output_text=_success_surface()),
    ]
    input_events = [_input_event(event_id="i000001", elapsed_seconds=0.1)]

    timeline, _events = replay_timeline(
        observations=observations,
        input_events=input_events,
        tool="claude",
        observed_version="2.1.296 (Claude Code)",
        settle_seconds=1.0,
    )

    assert timeline[-1].last_turn_result == "success"
    assert timeline[-1].last_turn_source == "explicit_input"


def test_shared_replay_uses_surface_inference_without_input_events() -> None:
    observations = [
        _observation(sample_id="s000001", elapsed_seconds=0.4, output_text=_active_surface()),
        _observation(sample_id="s000002", elapsed_seconds=1.2, output_text=_success_surface()),
        _observation(sample_id="s000003", elapsed_seconds=2.4, output_text=_success_surface()),
    ]

    timeline, _events = replay_timeline(
        observations=observations,
        tool="claude",
        observed_version="2.1.296 (Claude Code)",
        settle_seconds=1.0,
    )

    assert timeline[-1].last_turn_result == "success"
    assert timeline[-1].last_turn_source == "surface_inference"


def test_shared_replay_maps_runtime_loss_to_tui_down() -> None:
    observations = [
        _observation(
            sample_id="s000001",
            elapsed_seconds=0.0,
            output_text=_active_surface(),
            runtime=RuntimeObservation(
                ts_utc="2026-03-20T00:00:00+00:00",
                elapsed_seconds=0.0,
                session_exists=True,
                pane_exists=True,
                pane_dead=True,
                pane_pid=1234,
                pane_pid_alive=False,
                supported_process_pid=4321,
                supported_process_alive=False,
            ),
        )
    ]

    timeline, _events = replay_timeline(
        observations=observations,
        tool="claude",
        observed_version="2.1.296 (Claude Code)",
        settle_seconds=1.0,
    )

    assert timeline[0].diagnostics_availability == "tui_down"
    assert timeline[0].turn_phase == "unknown"
    assert timeline[0].last_turn_result == "none"


def test_codex_replay_restart_waits_for_fresh_provider_surface(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A new live process cannot inherit the exited generation's ready prompt."""

    caplog.set_level(logging.WARNING, logger="houmao.shared_tui_tracking.registry")
    up = RuntimeObservation(
        ts_utc="2026-03-20T00:00:00+00:00",
        elapsed_seconds=0.0,
        session_exists=True,
        pane_exists=True,
        pane_dead=False,
        pane_pid=1234,
        pane_pid_alive=True,
        supported_process_pid=4321,
        supported_process_alive=True,
    )
    down = RuntimeObservation(
        ts_utc="2026-03-20T00:00:01+00:00",
        elapsed_seconds=1.0,
        session_exists=True,
        pane_exists=True,
        pane_dead=False,
        pane_pid=1234,
        pane_pid_alive=True,
        supported_process_pid=None,
        supported_process_alive=False,
    )
    old_ready = (
        "OpenAI Codex (v0.162.1)\n"
        "\x1b[1m›\x1b[0m \x1b[2mAsk Codex to do anything\x1b[0m\n\n"
        "  GPT-6.1-Sol medium · /tmp/demo/workdir"
    )
    stale_launch = f"{old_ready}\nbash-5.2$ /tmp/codex-launch.sh"
    fresh_ready = (
        f"{stale_launch}\nOpenAI Codex (v0.162.1)\n"
        "\x1b[1m›\x1b[0m \x1b[2mAsk Codex to do anything\x1b[0m\n\n"
        "  GPT-6.1-Sol medium · /tmp/demo/workdir"
    )
    observations = [
        _observation(sample_id="s000001", elapsed_seconds=0.0, output_text=old_ready, runtime=up),
        _observation(sample_id="s000002", elapsed_seconds=1.0, output_text=old_ready, runtime=down),
        _observation(
            sample_id="s000003", elapsed_seconds=2.0, output_text=stale_launch, runtime=up
        ),
        _observation(sample_id="s000004", elapsed_seconds=3.0, output_text=fresh_ready, runtime=up),
    ]

    with pytest.warns(DeprecationWarning, match="codex_app_server_tui"):
        timeline, _events = replay_timeline(
            observations=observations,
            tool="codex",
            observed_version="0.162.1",
            settle_seconds=1.0,
        )

    assert timeline[0].surface_ready_posture == "yes"
    assert timeline[1].diagnostics_availability == "tui_down"
    assert timeline[2].surface_ready_posture == "no"
    assert timeline[2].turn_phase == "unknown"
    assert "provider_surface_not_fresh" in timeline[2].notes
    assert timeline[3].surface_ready_posture == "yes"
    assert timeline[3].turn_phase == "ready"
    assert len(caplog.records) == 1
    assert '"event": "deprecated_profile_resolved"' in caplog.records[0].getMessage()


def test_shared_replay_debug_logs_snapshot_processing_without_raw_prompt_text(caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="houmao.shared_tui_tracking")
    observations = [
        _observation(sample_id="s000001", elapsed_seconds=0.0, output_text=_active_surface())
    ]

    replay_timeline(
        observations=observations,
        tool="claude",
        observed_version="2.1.296 (Claude Code)",
        settle_seconds=1.0,
    )

    messages = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("houmao.shared_tui_tracking")
    )

    assert '"event": "snapshot_processed"' in messages
    assert '"prompt_text_length":' in messages
    assert "explain the repository carefully" not in messages


def test_shared_replay_debug_logs_runtime_availability_reason(caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="houmao.shared_tui_tracking")
    observations = [
        _observation(
            sample_id="s000001",
            elapsed_seconds=0.0,
            output_text=_active_surface(),
            runtime=RuntimeObservation(
                ts_utc="2026-03-20T00:00:00+00:00",
                elapsed_seconds=0.0,
                session_exists=True,
                pane_exists=True,
                pane_dead=True,
                pane_pid=1234,
                pane_pid_alive=False,
                supported_process_pid=4321,
                supported_process_alive=False,
            ),
        )
    ]

    replay_timeline(
        observations=observations,
        tool="claude",
        observed_version="2.1.296 (Claude Code)",
        settle_seconds=1.0,
    )

    messages = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("houmao.shared_tui_tracking")
    )

    assert '"event": "observation_processed"' in messages
    assert '"availability_reason": "pane_marked_dead"' in messages
