from __future__ import annotations

import json
import logging
import threading
import warnings

import pytest
from reactivex.testing import TestScheduler

from houmao.shared_tui_tracking import (
    DetectorProfileRegistry,
    TrackerConfig,
    TuiTrackerSession,
    UnsupportedToolVersionError,
)
from houmao.shared_tui_tracking.registry import CODEX_TUI_DEPRECATION_WARNING


_CLAUDE_ACTIVE_SURFACE = (
    "❯ explain the repository carefully\n\n"
    "✢ Unfurling…\n\n"
    "────────────────────────────────────────────────────────────────────────────────\n"
    "❯\n"
    "────────────────────────────────────────────────────────────────────────────────\n"
    "  ⏵⏵ bypass permissions on (shift+tab to cycle) · esc to interrupt\n"
)

_CLAUDE_SUCCESS_SURFACE = (
    "● READY\n\n"
    "✻ Worked for 3s\n\n"
    "────────────────────────────────────────────────────────────────────────────────\n"
    "❯\n"
    "────────────────────────────────────────────────────────────────────────────────\n"
    "  ⏵⏵ bypass permissions on (shift+tab to cycle)\n"
)

_CODEX_TMUX_READY_SURFACE = (
    "Worked for 1s • 2:09 PM\n"
    "\x1b[1m›\x1b[0m \x1b[2mAsk Codex to do anything\x1b[0m\n"
    "  GPT-6.1-Sol medium · /tmp/workdir\n"
    "  ? for shortcuts\n"
)


def test_tracker_session_settles_success_with_virtual_time() -> None:
    scheduler = TestScheduler()
    session = TuiTrackerSession.from_config(
        app_id="claude_code",
        observed_version="2.1.296 (Claude Code)",
        config=TrackerConfig(settle_seconds=1.0, stability_threshold_seconds=0.5),
        scheduler=scheduler,
    )

    session.on_snapshot(_CLAUDE_ACTIVE_SURFACE)
    session.drain_events()
    scheduler.advance_to(1.0)
    session.on_snapshot(_CLAUDE_SUCCESS_SURFACE)

    candidate = session.current_state()
    assert candidate.last_turn_result == "none"
    assert candidate.stable is False

    scheduler.advance_to(1.6)
    stable_candidate = session.current_state()
    assert stable_candidate.stable is True

    scheduler.advance_to(2.1)
    settled_events = session.drain_events()
    settled = session.current_state()

    assert settled.last_turn_result == "success"
    assert any(item.note == "success_settled" for item in settled_events)


def test_detector_profile_registry_resolves_floor_gated_claude_family(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Resolve maintained Claude profile silently with non-deprecated metadata."""

    registry = DetectorProfileRegistry.default()
    caplog.set_level(logging.WARNING, logger="houmao.shared_tui_tracking.registry")

    with warnings.catch_warnings(record=True) as caught_warnings:
        warnings.simplefilter("always")
        floor_family = registry.resolve(
            app_id="claude_code",
            observed_version="2.1.296 (Claude Code)",
        )
        above_floor_family = registry.resolve(app_id="claude_code", observed_version="2.1.300")
        far_future_family = registry.resolve(app_id="claude_code", observed_version="3.0.0")

    assert floor_family.detector_version == "2.1.x"
    assert floor_family.minimum_supported_version == (2, 1, 296)
    assert floor_family.maximum_supported_version is None
    assert floor_family.qualified_through_version == "2.1.296"
    assert floor_family.deprecated is False
    assert floor_family.deprecation_warning is None
    assert above_floor_family.detector_version == "2.1.x"
    assert above_floor_family.qualified_through_version == "2.1.296"
    assert above_floor_family.deprecated is False
    assert above_floor_family.deprecation_warning is None
    assert far_future_family.detector_version == "2.1.x"
    assert far_future_family.deprecated is False
    assert not caught_warnings
    assert not caplog.records


def test_detector_profile_registry_raises_for_claude_below_the_floor() -> None:
    registry = DetectorProfileRegistry.default()

    with pytest.raises(UnsupportedToolVersionError, match="below the supported floor") as caught:
        registry.resolve(app_id="claude_code", observed_version="2.1.81")

    assert caught.value.app_id == "claude_code"
    assert caught.value.observed_version == "2.1.81"
    assert caught.value.minimum_supported_version == (2, 1, 296)
    assert "upgrade claude" in str(caught.value)


def test_detector_profile_registry_raises_for_unparseable_claude_version() -> None:
    registry = DetectorProfileRegistry.default()

    with pytest.raises(UnsupportedToolVersionError, match="could not be determined"):
        registry.resolve(app_id="claude_code", observed_version=None)
    with pytest.raises(UnsupportedToolVersionError, match="could not be parsed"):
        registry.resolve(app_id="claude_code", observed_version="not-a-version")


def test_detector_profile_registry_resolves_floor_gated_codex_family(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Resolve deprecated Codex 0.162.x profile with metadata and warnings across versions."""

    registry = DetectorProfileRegistry.default()
    registration = registry.maintained_registration(app_id="codex_tui")
    assert registration is not None
    assert registration.minimum_supported_version == (0, 162, 1)
    assert registration.qualified_through_version == "0.162.1"
    assert registration.deprecated is True
    assert registration.deprecation_warning == CODEX_TUI_DEPRECATION_WARNING
    assert "codex_app_server_tui" in registration.deprecation_warning
    assert "0.162.1" in registration.deprecation_warning
    assert "HOUMAO_CODEX_LEGACY_TUI_TRACKING" in registration.deprecation_warning

    caplog.set_level(logging.WARNING, logger="houmao.shared_tui_tracking.registry")
    observed_versions = ("0.162.1 (Codex)", "0.163.0", "0.173.0", "1.0.0")
    for observed_version in observed_versions:
        caplog.clear()
        with pytest.warns(DeprecationWarning, match="codex_app_server_tui") as caught:
            resolved = registry.resolve(app_id="codex_tui", observed_version=observed_version)

        assert len(caught) == 1
        assert str(caught[0].message) == CODEX_TUI_DEPRECATION_WARNING
        assert resolved.detector_version == "0.162.x"
        assert resolved.minimum_supported_version == (0, 162, 1)
        assert resolved.maximum_supported_version is None
        assert resolved.qualified_through_version == "0.162.1"
        assert resolved.deprecated is True
        assert resolved.deprecation_warning == CODEX_TUI_DEPRECATION_WARNING

        assert len(caplog.records) == 1
        message = caplog.records[0].getMessage()
        assert message.startswith("shared_tui_tracking.registry ")
        payload = json.loads(message.removeprefix("shared_tui_tracking.registry "))
        assert payload == {
            "app_id": "codex_tui",
            "deprecated": True,
            "deprecation_warning": CODEX_TUI_DEPRECATION_WARNING,
            "detector_name": "codex_tui",
            "detector_version": "0.162.x",
            "event": "deprecated_profile_resolved",
            "observed_version": observed_version,
            "qualified_through_version": "0.162.1",
        }


def test_detector_profile_registry_emits_codex_deprecation_warning_on_override(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Emit deprecation warnings even when selecting codex_tui via explicit override."""

    registry = DetectorProfileRegistry.default()
    caplog.set_level(logging.WARNING, logger="houmao.shared_tui_tracking.registry")

    with pytest.warns(DeprecationWarning, match="codex_app_server_tui"):
        resolved = registry.resolve(
            app_id="codex_tui",
            observed_version="0.173.0",
            detector_version_override="0.162.x",
        )

    assert resolved.detector_version == "0.162.x"
    assert resolved.qualified_through_version == "0.162.1"
    assert resolved.deprecated is True
    assert resolved.deprecation_warning == CODEX_TUI_DEPRECATION_WARNING
    assert len(caplog.records) == 1


def test_detector_profile_registry_raises_for_codex_below_the_floor(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Reject below-floor Codex versions without emitting a deprecation warning."""

    registry = DetectorProfileRegistry.default()
    caplog.set_level(logging.WARNING, logger="houmao.shared_tui_tracking.registry")

    with warnings.catch_warnings(record=True) as caught_warnings:
        warnings.simplefilter("always")
        with pytest.raises(
            UnsupportedToolVersionError, match="below the supported floor"
        ) as caught:
            registry.resolve(app_id="codex_tui", observed_version="0.144.0")

    assert caught.value.app_id == "codex_tui"
    assert caught.value.observed_version == "0.144.0"
    assert caught.value.minimum_supported_version == (0, 162, 1)
    assert "upgrade codex" in str(caught.value)
    assert not caught_warnings
    assert not caplog.records


def test_detector_profile_registry_raises_for_unparseable_codex_version(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Reject missing or unparseable Codex versions without emitting a deprecation warning."""

    registry = DetectorProfileRegistry.default()
    caplog.set_level(logging.WARNING, logger="houmao.shared_tui_tracking.registry")

    with warnings.catch_warnings(record=True) as caught_warnings:
        warnings.simplefilter("always")
        with pytest.raises(UnsupportedToolVersionError, match="could not be determined"):
            registry.resolve(app_id="codex_tui", observed_version=None)
        with pytest.raises(UnsupportedToolVersionError, match="could not be parsed"):
            registry.resolve(app_id="codex_tui", observed_version="not-a-version")

    assert not caught_warnings
    assert not caplog.records


def test_detector_profile_registry_resolves_floor_gated_kimi_family(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Resolve maintained Kimi profile silently with non-deprecated metadata."""

    registry = DetectorProfileRegistry.default()
    caplog.set_level(logging.WARNING, logger="houmao.shared_tui_tracking.registry")

    with warnings.catch_warnings(record=True) as caught_warnings:
        warnings.simplefilter("always")
        floor_family = registry.resolve(app_id="kimi_code", observed_version="2.1.1")
        above_floor_family = registry.resolve(app_id="kimi_code", observed_version="2.3.0")
        far_future_family = registry.resolve(app_id="kimi_code", observed_version="8.1.0")

    assert floor_family.detector_version == "2.1.x"
    assert floor_family.minimum_supported_version == (2, 1, 1)
    assert floor_family.maximum_supported_version is None
    assert floor_family.qualified_through_version == "2.1.1"
    assert floor_family.deprecated is False
    assert floor_family.deprecation_warning is None
    assert above_floor_family.detector_version == "2.1.x"
    assert above_floor_family.qualified_through_version == "2.1.1"
    assert above_floor_family.deprecated is False
    assert above_floor_family.deprecation_warning is None
    assert far_future_family.detector_version == "2.1.x"
    assert far_future_family.deprecated is False
    assert not caught_warnings
    assert not caplog.records


def test_detector_profile_registry_raises_for_kimi_below_the_floor() -> None:
    registry = DetectorProfileRegistry.default()

    with pytest.raises(UnsupportedToolVersionError, match="below the supported floor") as caught:
        registry.resolve(app_id="kimi_code", observed_version="0.34.0")

    assert caught.value.app_id == "kimi_code"
    assert caught.value.observed_version == "0.34.0"
    assert caught.value.minimum_supported_version == (2, 1, 1)
    assert "upgrade kimi-code" in str(caught.value)


def test_detector_profile_registry_raises_for_unparseable_kimi_version() -> None:
    registry = DetectorProfileRegistry.default()

    with pytest.raises(UnsupportedToolVersionError, match="could not be determined"):
        registry.resolve(app_id="kimi_code", observed_version=None)
    with pytest.raises(UnsupportedToolVersionError, match="could not be parsed"):
        registry.resolve(app_id="kimi_code", observed_version="not-a-version")


def test_detector_profile_registry_rejects_unknown_experimental_override() -> None:
    registry = DetectorProfileRegistry.default()

    with pytest.raises(ValueError, match="is not registered"):
        registry.resolve(
            app_id="kimi_code",
            observed_version="2.1.1",
            detector_version_override="0.34.x-experimental",
        )


@pytest.mark.parametrize("observed_version", ["0.162.1 (Codex)", "0.173.0"])
def test_tracker_session_accepts_direct_tmux_raw_text_fixture(
    observed_version: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Keep Codex tracker sessions functional while emitting deprecation warnings."""

    caplog.set_level(logging.WARNING, logger="houmao.shared_tui_tracking.registry")
    with pytest.warns(DeprecationWarning, match="codex_app_server_tui"):
        session = TuiTrackerSession.from_config(
            app_id="codex_tui",
            observed_version=observed_version,
            config=TrackerConfig(settle_seconds=1.0),
            scheduler=TestScheduler(),
        )

    session.on_snapshot(_CODEX_TMUX_READY_SURFACE)
    state = session.current_state()

    assert state.surface_accepting_input == "yes"
    assert state.surface_ready_posture == "yes"
    assert state.turn_phase == "ready"
    assert len(caplog.records) == 1
    assert '"event": "deprecated_profile_resolved"' in caplog.records[0].getMessage()


def test_tracker_session_is_safe_for_concurrent_reads_and_writes() -> None:
    session = TuiTrackerSession.from_config(
        app_id="claude_code",
        observed_version="2.1.296 (Claude Code)",
        config=TrackerConfig(settle_seconds=1.0),
        scheduler=TestScheduler(),
    )
    errors: list[BaseException] = []

    def _writer() -> None:
        try:
            for index in range(50):
                session.on_snapshot(
                    _CLAUDE_ACTIVE_SURFACE if index % 2 == 0 else _CLAUDE_SUCCESS_SURFACE
                )
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def _reader() -> None:
        try:
            for _ in range(50):
                session.current_state()
                session.drain_events()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    writer = threading.Thread(target=_writer)
    reader = threading.Thread(target=_reader)
    writer.start()
    reader.start()
    writer.join(timeout=5.0)
    reader.join(timeout=5.0)

    assert not errors
