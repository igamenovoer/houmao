"""Exercise deterministic boundaries for managed CCCC chat notices."""

from houmao_cccc.delivery import DeliverySettings
from houmao_cccc.notice import ChatNoticeStatus, NoticeWindow


def _snapshot(
    watermark: int, *, revision: int | None = None, unread: int = 1, covered: int = 0
) -> ChatNoticeStatus:
    """Create one authoritative receiver snapshot."""

    return ChatNoticeStatus(
        unread_count=unread,
        watermark=watermark,
        revision=watermark if revision is None else revision,
        covered_watermark=covered,
        retry_pending=False,
    )


def test_busy_burst_coalesces_without_moving_the_maximum_wait() -> None:
    """The same arrival or a count change preserves the quiet and maximum deadlines."""

    window = NoticeWindow(
        DeliverySettings(transport="push", push_policy="batch", quiet_interval=3, max_wait=7)
    )
    assert window.observe(_snapshot(1), now=10)
    assert window.deadline == 13
    assert not window.observe(_snapshot(1), now=11)
    assert window.observe(_snapshot(2, unread=2), now=12)
    assert window.deadline == 15
    assert window.observe(_snapshot(2, revision=3), now=13)
    assert window.deadline == 15
    assert window.observe(_snapshot(4, unread=3), now=14)
    assert window.deadline == 17
    assert window.observe(_snapshot(5, unread=4), now=18)
    assert window.deadline == 17
    assert window.observation is not None and window.observation.unread_count == 4


def test_drained_or_covered_inbox_withdraws_the_pending_notice() -> None:
    """A current count of zero or persisted coverage clears eligibility."""

    window = NoticeWindow(DeliverySettings(transport="push", push_policy="asap"))
    assert window.observe(_snapshot(1), now=10)
    assert window.deadline == 10
    assert window.observe(_snapshot(1, revision=2, unread=0), now=11)
    assert window.deadline is None
    assert window.observe(_snapshot(3), now=12)
    window.dispatched(3)
    assert window.deadline is None
    assert window.observe(_snapshot(3, revision=4, covered=3), now=13)
    assert window.deadline is None
    assert not window.observe(_snapshot(3), now=14)
    assert window.observe(_snapshot(5, covered=3, unread=2), now=15)
    assert window.deadline == 15


def test_newer_arrival_survives_a_started_notice_and_policy_edit() -> None:
    """A notice for an older watermark leaves the next window available."""

    window = NoticeWindow(
        DeliverySettings(transport="push", push_policy="batch", quiet_interval=4, max_wait=10)
    )
    window.observe(_snapshot(1), now=10)
    window.dispatched(1)
    window.observe(_snapshot(2), now=15)
    window.dispatched(1)
    assert window.deadline == 19
    window.reconfigure(DeliverySettings(transport="push", push_policy="asap"), now=16)
    assert window.deadline == 16
