"""Verify managed presentation correlation and scoped progress projections."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from houmao_cccc import presentation
from houmao_cccc.client import ProviderError
from houmao_cccc.notice import ChatNoticeStatus
from houmao_cccc.plugin import CcccPlugin
from houmao_cccc.presentation import MessageEvidence, SeenPage, _complete_event_paths
from houmao_cccc.progress import delivery_projection


def test_model_presentation_requires_all_matching_pages() -> None:
    """Final-page evidence alone and pages for another event establish no presentation."""

    first = SeenPage("p1", "message", "", "cursor", 6, 10, "step1")
    final = SeenPage("p2", "message", "cursor", "", 4, 10, "step2")
    foreign = SeenPage("p3", "foreign", "cursor", "", 4, 10, "step2")
    short = SeenPage("p4", "message", "cursor", "", 3, 10, "step2")
    assert _complete_event_paths([first, foreign, short]) == {}
    assert _complete_event_paths([final]) == {}
    assert _complete_event_paths([first, final]) == {"message": ["step1", "step2"]}


def test_evidence_worker_recovers_exact_queue_and_model_observations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a durable linked admission and complete model input become milestones."""

    completed = False
    reports: list[tuple[str, str, str, str]] = []

    async def observe(digests: frozenset[str]) -> dict[str, str]:
        """Return positive inference evidence only after the model has seen the output."""

        return dict.fromkeys(digests, "verified-inference") if completed else {}

    async def record(_plugin, _request, event, stage, source, correlation, **_):
        """Capture typed milestones that would leave the gateway."""

        reports.append((event, stage, source, correlation))

    monkeypatch.setattr(presentation, "record", record)
    path = tmp_path / "evidence.sqlite"

    async def exercise() -> None:
        initial = MessageEvidence(path, observe)
        initial.remember_queued({"event"}, "confirmed-admission")
        initial.remember(
            None,
            {
                "event_id": "event",
                "text": "fixture-body",
                "body_bytes": 12,
                "cursor": None,
                "complete": True,
            },
        )
        recovered = MessageEvidence(path, observe)
        await recovered._poll(object())
        assert reports == [("event", "queued", "harness_observed", "confirmed-admission")]

        nonlocal completed
        completed = True
        await recovered._poll(object())
        await recovered._poll(object())
        assert [(event, stage, source) for event, stage, source, _ in reports] == [
            ("event", "queued", "harness_observed"),
            ("event", "presented", "harness_observed"),
        ]
        assert b"fixture-body" not in path.read_bytes()

    asyncio.run(exercise())


@pytest.mark.parametrize("changed", [False, True])
def test_queued_notice_requires_stable_exact_headers(changed: bool) -> None:
    """A count or a raced scan provides no individual durable queue evidence."""

    snapshot = {
        "unread_count": 1,
        "watermark": 4,
        "revision": 7,
        "covered_watermark": 4,
        "retry_pending": False,
    }
    header = {
        "event_id": "original",
        "sender": "author",
        "timestamp": "2026-11-30T00:00:00Z",
        "mode": "send",
        "body_bytes": 12,
    }
    client = Mock()
    client.request = AsyncMock(
        side_effect=[
            snapshot,
            {"unread_count": 1, "messages": [header], "cursor": None, "has_more": False},
            {**snapshot, "revision": 8 if changed else 7},
        ]
    )
    plugin = CcccPlugin()
    plugin._binding_tag = lambda: "fixed-binding"
    plugin.m_message_evidence = Mock()

    asyncio.run(
        plugin._remember_queued_notice(
            client,
            {"binding_tag": "fixed-binding", "dispatch_id": "notice"},
            ChatNoticeStatus.model_validate(snapshot),
            "native-admission",
        )
    )
    if changed:
        plugin.m_message_evidence.remember_queued.assert_not_called()
    else:
        plugin.m_message_evidence.remember_queued.assert_called_once_with(
            {"original"}, "native-admission"
        )


def test_unavailable_service_progress_fails_explicitly() -> None:
    """An unavailable evidence source cannot be replaced with fabricated legacy attribution."""
    plugin = Mock()
    plugin._call = AsyncMock(side_effect=ProviderError("progress_unavailable", 503, True))
    with pytest.raises(ProviderError):
        asyncio.run(
            delivery_projection(
                plugin,
                "original",
                {"deliveries": [], "has_more": False},
                recipient=None,
                cursor=None,
                inspect=False,
            )
        )
