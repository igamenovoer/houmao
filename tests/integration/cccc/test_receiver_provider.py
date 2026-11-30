"""Qualify the actual patched CCCC HTTP authority with isolated Actor registrations.

Select a dedicated compatible loopback instance using HOUMAO_CCCC_TEST_URL.
These checks deliberately fail setup when that explicit prerequisite is absent.
"""

from __future__ import annotations

from collections.abc import Iterator
import json
import os
import uuid
from typing import Any

import httpx
import pytest


class _Grant(dict[str, Any]):
    """Keep private bearer values out of pytest argument representations."""

    def __repr__(self) -> str:
        """Return a fixed diagnostic even when an assertion includes this mapping."""

        return "<private CCCC Actor grant>"


def _result(response: httpx.Response) -> dict[str, Any]:
    """Extract a provider result without dumping secret-bearing responses on failure."""

    if response.status_code != 200:
        raise AssertionError(f"Provider request failed with HTTP {response.status_code}")
    envelope = response.json()
    if not envelope.get("ok"):
        raise AssertionError("Provider request returned an unsuccessful envelope")
    return dict(envelope["result"])


@pytest.fixture
def actors() -> Iterator[tuple[httpx.Client, str, list[dict[str, Any]]]]:
    """Provision only the test's Group and grants through explicit local administration."""

    endpoint = os.environ.get("HOUMAO_CCCC_TEST_URL")
    assert endpoint, "Actual CCCC qualification requires HOUMAO_CCCC_TEST_URL"
    assert endpoint.startswith("http://127.0.0.1:"), "Select an isolated local CCCC instance"
    with httpx.Client(
        base_url=endpoint,
        headers={"Origin": endpoint, "Referer": endpoint + "/"},
        trust_env=False,
        follow_redirects=False,
        timeout=20,
    ) as client:
        group = _result(
            client.post("/api/v1/groups", json={"title": "receiver-" + uuid.uuid4().hex})
        )
        group_id = group["group_id"]
        grants = []
        try:
            for actor_id in ("sender", "receiver"):
                _result(
                    client.post(
                        f"/api/v1/groups/{group_id}/actors",
                        json={
                            "actor_id": actor_id,
                            "runtime": "custom",
                            "command": ["/bin/true"],
                        },
                    )
                )
                grants.append(
                    _Grant(
                        _result(
                            client.post(
                                "/api/v1/external-receiver/v2/grants",
                                json={
                                    "group_id": group_id,
                                    "actor_id": actor_id,
                                },
                            )
                        )
                    )
                )
            yield client, group_id, grants
        finally:
            response = client.delete(f"/api/v1/groups/{group_id}")
            assert response.status_code == 200, "Owned test Group cleanup failed"


def _rpc(
    client: httpx.Client,
    grant: dict[str, Any],
    operation: str,
    arguments: dict[str, Any] | None = None,
) -> httpx.Response:
    """Use only a normal Actor grant on the fixed-identity protocol surface."""

    return client.post(
        "/api/v1/external-receiver/v2/rpc",
        headers={"Authorization": "Bearer " + grant["token"]},
        json={"operation": operation, "arguments": arguments or {}},
    )


_BINDING_TAG = "b" * 64


def _gateway_args(transport: str = "pull") -> dict[str, Any]:
    """Select the negotiated notice-only gateway contract."""

    return {
        "transport": transport,
        "receiver": "gateway",
        "chat_contract": "inbox_notices_v1",
        "binding_tag": _BINDING_TAG,
    }


def _status(
    client: httpx.Client, receiver: dict[str, Any], lease: dict[str, Any]
) -> dict[str, Any]:
    """Read the current count and notice coverage under the selected lease."""

    return _result(
        _rpc(client, receiver, "chat.inbox.status", {**lease, "binding_tag": _BINDING_TAG})
    )


def test_grants_cannot_impersonate_or_administer(actors: tuple[Any, ...]) -> None:
    """Exercise actual HTTP authentication including the local operator fallback boundary."""

    client, group_id, grants = actors
    sender = grants[0]
    bound = _result(_rpc(client, sender, "binding"))
    assert bound["actor_id"] == "sender" and bound["protocol_version"] == 2
    assert _rpc(client, sender, "binding", {"actor_id": "receiver"}).status_code == 422
    response = client.post(
        "/api/v1/external-receiver/v2/takeover",
        headers={"Authorization": "Bearer " + sender["token"]},
        json={"group_id": group_id, "actor_id": "receiver"},
    )
    assert response.status_code == 403
    assert _rpc(client, sender, "unsupported.operation").status_code in {403, 422}


def test_current_lease_and_explicit_operator_takeover(actors: tuple[Any, ...]) -> None:
    """A second ordinary receiver cannot silently steal valid intake authority."""

    client, group_id, grants = actors
    receiver = grants[1]
    lease = _result(_rpc(client, receiver, "lease.acquire", _gateway_args("push")))
    assert (
        _rpc(
            client, receiver, "lease.acquire", {"transport": "pull", "receiver": "direct"}
        ).status_code
        == 409
    )
    assert _rpc(client, receiver, "lease.acquire", {"force": True}).status_code in {403, 422}
    _result(
        client.post(
            "/api/v1/external-receiver/v2/takeover",
            json={
                "group_id": group_id,
                "actor_id": "receiver",
            },
        )
    )
    replacement = _result(_rpc(client, receiver, "lease.acquire", _gateway_args()))
    assert replacement["lease_generation"] > lease["lease_generation"]
    old = {k: lease[k] for k in ("lease_id", "lease_generation")}
    assert _rpc(client, receiver, "lease.renew", old).status_code in {403, 409}


def test_notice_receipt_retry_and_no_reconnect_replay(actors: tuple[Any, ...]) -> None:
    """Notice outcomes survive reattachment while the same inbox entry remains unread."""

    client, _group, (sender, receiver) = actors
    capabilities = _result(_rpc(client, receiver, "capabilities"))
    assert capabilities["features"]["chat_inbox_notices_v1"] is True
    assert "chat.gateway-read.claim" not in capabilities["operations"]
    old_gateway = _rpc(client, receiver, "lease.acquire", {"receiver": "gateway"})
    assert old_gateway.status_code == 422
    assert old_gateway.json()["error"]["code"] == "receiver_incompatible"
    lease = _result(_rpc(client, receiver, "lease.acquire", _gateway_args()))
    lease_args = {k: lease[k] for k in ("lease_id", "lease_generation")}
    send = {"operation_id": uuid.uuid4().hex, "to": ["receiver"], "text": "synthetic"}
    stored = _result(_rpc(client, sender, "chat.send", send))
    event_id = stored["event"]["id"]
    assert stored["deliveries"][0]["inbox_state"] == "available_unread"
    dispatch = _start(client, receiver, lease_args)
    _result(_rpc(client, receiver, "chat.notice.settle", {**dispatch, "outcome": "refused"}))
    _result(_rpc(client, receiver, "lease.release", lease_args))
    lease = _result(_rpc(client, receiver, "lease.acquire", _gateway_args()))
    lease_args = {k: lease[k] for k in ("lease_id", "lease_generation")}
    current = _status(client, receiver, lease_args)
    assert current["watermark"] == current["covered_watermark"]
    assert current["unread_count"] == 1 and current["retry_pending"] is False
    duplicate = _result(_rpc(client, sender, "chat.send", send))
    assert duplicate["event"]["id"] == event_id
    assert _status(client, receiver, lease_args) == current
    assert _rpc(client, sender, "chat.send", {**send, "text": "different"}).status_code == 409
    _result(_rpc(client, sender, "lease.acquire", _gateway_args()))
    retry = {"event_id": event_id, "actor_ids": ["receiver"], "binding_tag": _BINDING_TAG}
    assert _rpc(client, receiver, "chat.retry", retry).status_code == 403
    _result(_rpc(client, sender, "chat.retry", retry))
    assert _status(client, receiver, lease_args)["retry_pending"] is True
    next_dispatch = _start(client, receiver, lease_args)
    _result(_rpc(client, receiver, "chat.notice.settle", {**next_dispatch, "outcome": "accepted"}))
    assert next_dispatch["dispatch_id"] != dispatch["dispatch_id"]
    receipts = _result(_rpc(client, sender, "chat.deliveries", {"event_id": event_id}))
    assert receipts["event_id"] == event_id and receipts["has_more"] is False
    attempts = [row for row in receipts["deliveries"] if row.get("record_kind") == "notice"]
    assert [row["notice"]["outcome"] for row in attempts] == ["accepted", "refused"]
    assert [row["state"] for row in attempts] == ["accepted", "refused"]
    assert [row["retryable"] for row in attempts] == [False, True]
    assert [row["inbox_state"] for row in attempts] == ["available_unread", "available_unread"]
    assert all("unread_count" not in row["notice"] for row in attempts)
    latest = _result(_rpc(client, sender, "chat.deliveries", {"event_id": event_id, "limit": 1}))
    assert latest["deliveries"] == receipts["deliveries"][:1]
    assert latest["has_more"] is True


def test_recipient_scope_and_history_limits(actors: tuple[Any, ...]) -> None:
    """Metadata reads and mutations enforce their declared Actor/count scope."""

    client, _group, grants = actors
    sender = grants[0]
    for i in range(3):
        _result(
            _rpc(
                client,
                sender,
                "chat.send",
                {
                    "operation_id": uuid.uuid4().hex,
                    "to": ["receiver"],
                    "text": f"synthetic-{i}",
                    "mode": "send",
                },
            )
        )
    page = _result(_rpc(client, sender, "chat.history", {"limit": 1}))
    assert len(page["messages"]) == 1 and page["has_more"]
    assert _rpc(client, sender, "chat.history", {"limit": 101}).status_code == 422
    assert (
        _rpc(
            client,
            sender,
            "chat.send",
            {
                "operation_id": uuid.uuid4().hex,
                "to": ["recipient@example.test"],
                "text": "invalid",
                "mode": "send",
            },
        ).status_code
        == 422
    )


def _start(client: httpx.Client, receiver: dict[str, Any], lease: dict[str, Any]) -> dict[str, Any]:
    """Register one provider notice over the current arrival watermark."""

    args = {**lease, "binding_tag": _BINDING_TAG, "dispatch_id": uuid.uuid4().hex}
    status = _status(client, receiver, lease)
    result = _result(
        _rpc(client, receiver, "chat.notice.start", {**args, "watermark": status["watermark"]})
    )
    assert result["outcome"] == "started"
    return args


def _send_chat(
    client: httpx.Client,
    sender: dict[str, Any],
    text: str,
) -> dict[str, Any]:
    """Store one ordinary chat addressed to the selected receiver."""

    return _result(
        _rpc(
            client,
            sender,
            "chat.send",
            {
                "operation_id": uuid.uuid4().hex,
                "to": ["receiver"],
                "text": text,
            },
        )
    )


def test_inbox_snapshot_retains_order_and_respects_bounds(actors: tuple[Any, ...]) -> None:
    """Pages remain bounded and exclude new arrivals beyond the initial boundary."""

    client, _group, (sender, receiver) = actors
    one = _send_chat(client, sender, "first")
    two = _send_chat(client, sender, "second")
    three = _send_chat(client, sender, "past the count bound")
    assert (
        one["deliveries"][0]["inbox_state"]
        == two["deliveries"][0]["inbox_state"]
        == "available_unread"
    )
    _result(_rpc(client, receiver, "lease.acquire", _gateway_args()))
    params = {"binding_tag": _BINDING_TAG, "limit": 2, "max_bytes": 4096}
    response = _rpc(client, receiver, "chat.inbox.list", params)
    first = _result(response)
    assert len(response.content) <= 4096
    assert first["unread_count"] == 3
    assert [item["event_id"] for item in first["messages"]] == [
        one["event"]["id"],
        two["event"]["id"],
    ]
    assert [item["timestamp"] for item in first["messages"]] == [
        one["event"]["ts"],
        two["event"]["ts"],
    ]
    assert all("text" not in item for item in first["messages"])
    new = _send_chat(client, sender, "after snapshot")
    page = _result(_rpc(client, receiver, "chat.inbox.list", {**params, "cursor": first["cursor"]}))
    assert [item["event_id"] for item in page["messages"]] == [three["event"]["id"]]
    assert page["unread_count"] == 4 and page["has_more"] is False
    fresh = _result(_rpc(client, receiver, "chat.inbox.list", {"binding_tag": _BINDING_TAG}))
    assert fresh["messages"][-1]["event_id"] == new["event"]["id"]


def _push_frames(
    client: httpx.Client,
    receiver: dict[str, Any],
    lease: dict[str, Any],
    *,
    limit: int,
    max_bytes: int = 4096,
    after_sequence: int = 0,
) -> list[dict[str, Any]]:
    """Read a finite offer stream with explicit flow credit and resume cursor."""

    with client.stream(
        "GET",
        "/api/v1/external-receiver/v2/stream",
        headers={"Authorization": "Bearer " + receiver["token"]},
        params={
            **lease,
            "limit": limit,
            "max_bytes": max_bytes,
            "kind": "chat_notice",
            "after_sequence": after_sequence,
        },
    ) as response:
        assert (
            response.status_code == 200
            and response.headers["content-type"] == "application/x-ndjson"
        )
        return [json.loads(line) for line in response.iter_lines()]


def test_push_stream_credit_reports_only_current_notice_metadata(actors: tuple[Any, ...]) -> None:
    """Resume a bounded push stream with an observation revision and inspect state separately."""

    client, _group, (sender, receiver) = actors
    granted = _result(_rpc(client, receiver, "lease.acquire", _gateway_args("push")))
    lease = {key: granted[key] for key in ("lease_id", "lease_generation")}
    _send_chat(client, sender, "first")
    two = _send_chat(client, sender, "second")
    assert _rpc(client, receiver, "lease.next", lease).status_code == 409
    assert _push_frames(client, receiver, lease, limit=1, max_bytes=20) == []
    [frame] = _push_frames(client, receiver, lease, limit=1)
    [duplicate] = _push_frames(client, receiver, lease, limit=1)
    assert frame == duplicate and frame["kind"] == "offer"
    first = frame["offer"]
    assert first["unread_count"] == 2 and "text" not in first and "event_id" not in first
    _send_chat(client, sender, "third")
    [frame] = _push_frames(client, receiver, lease, limit=1, after_sequence=first["sequence"])
    second = frame["offer"]
    assert second["unread_count"] == 3 and second["sequence"] > first["sequence"]
    statuses = _result(_rpc(client, sender, "chat.deliveries", {"event_id": two["event"]["id"]}))
    assert statuses["deliveries"][0]["inbox_state"] == "available_unread"
    assert "notice" not in statuses["deliveries"][0]


@pytest.mark.parametrize("transport", ["pull", "push"])
def test_oversized_body_can_be_paged_and_does_not_block_later_message(
    actors: tuple[Any, ...], transport: str
) -> None:
    """A large old message remains unread while a later item is read and acknowledged."""

    client, _group, (sender, receiver) = actors
    text = 'Unicode 🌿 and a "quote" and \\ line\n' * 300
    oversized = _send_chat(client, sender, text)
    following = _send_chat(client, sender, "fitting tail")
    lease = _result(_rpc(client, receiver, "lease.acquire", _gateway_args(transport)))
    lease = {key: lease[key] for key in ("lease_id", "lease_generation")}
    assert _status(client, receiver, lease)["unread_count"] == 2
    late_args = {"binding_tag": _BINDING_TAG, "event_id": following["event"]["id"]}
    details = _result(_rpc(client, receiver, "chat.inbox.details", late_args))
    assert details["text"] == "fitting tail" and details["complete"]
    receipt = {"binding_tag": _BINDING_TAG, "receipt": details["receipt"]}
    assert _result(_rpc(client, receiver, "chat.inbox.ack", receipt))["acknowledged"]
    event_id = oversized["event"]["id"]
    args = {"binding_tag": _BINDING_TAG, "event_id": event_id, "max_bytes": 1024}
    tiny = _rpc(client, receiver, "chat.inbox.details", {**args, "max_bytes": 32})
    assert tiny.status_code == 422 and tiny.json()["error"]["minimum_bytes"] > 32
    pages = []
    while True:
        response = _rpc(client, receiver, "chat.inbox.details", args)
        page = _result(response)
        assert len(response.content) <= 1024
        pages.append(page["text"])
        if page["complete"]:
            assert page["receipt"]
            break
        assert page["receipt"] is None and page["cursor"]
        args["cursor"] = page["cursor"]
    assert "".join(pages) == oversized["event"]["data"]["text"]
    assert _status(client, receiver, lease)["unread_count"] == 1


def test_direct_receipt_survives_lease_release_and_references_are_scoped(
    actors: tuple[Any, ...],
) -> None:
    """A direct read can settle independently of later gateway intake and reply."""

    client, _group, (sender, receiver) = actors
    original = _send_chat(client, sender, "direct pull target")
    granted = _result(
        _rpc(client, receiver, "lease.acquire", {"transport": "pull", "receiver": "direct"})
    )
    lease = {key: granted[key] for key in ("lease_id", "lease_generation")}
    batch = _result(_rpc(client, receiver, "lease.next", lease))
    [offer] = batch["offers"]
    assert offer["event_id"] == original["event"]["id"]
    receipt = {"receipt": batch["receipt"]}
    _result(_rpc(client, receiver, "lease.release", lease))
    replacement = _result(_rpc(client, receiver, "lease.acquire", _gateway_args()))
    replacement_lease = {key: replacement[key] for key in ("lease_id", "lease_generation")}
    assert _status(client, receiver, replacement_lease)["unread_count"] == 1
    assert _rpc(client, sender, "chat.ack", receipt).status_code == 404
    ack = _result(_rpc(client, receiver, "chat.ack", receipt))
    assert ack["acknowledged"] and ack["attempt_ids"] == [offer["attempt_id"]]
    assert _result(_rpc(client, receiver, "chat.ack", receipt)) == ack
    assert _status(client, receiver, replacement_lease)["unread_count"] == 0
    event_ref = {"event_ref": offer["event_ref"]}
    observed = _result(_rpc(client, receiver, "chat.history", event_ref))
    assert observed["messages"][0]["id"] == original["event"]["id"]
    assert _rpc(client, sender, "chat.history", event_ref).status_code == 404
    reply = _result(
        _rpc(
            client,
            receiver,
            "chat.reply",
            {
                **event_ref,
                "operation_id": uuid.uuid4().hex,
                "text": "direct reply",
            },
        )
    )
    assert reply["event"]["data"]["reply_to"] == original["event"]["id"]
    statuses = _result(
        _rpc(client, sender, "chat.deliveries", {"event_id": original["event"]["id"]})
    )
    assert statuses["deliveries"][0]["state"] == "direct_read"
