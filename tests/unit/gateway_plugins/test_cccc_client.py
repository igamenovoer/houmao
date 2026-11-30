"""Verify the optional CCCC transport, immutable binding, and reference boundaries."""

from __future__ import annotations

import asyncio
import importlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import httpx
import pytest


@pytest.fixture
def modules(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Load optional source explicitly for hermetic unit checks only."""

    source = Path(__file__).resolve().parents[3] / "packages/houmao-cccc/src"
    monkeypatch.syspath_prepend(str(source))
    return SimpleNamespace(
        configuration=importlib.import_module("houmao_cccc.configuration"),
        client=importlib.import_module("houmao_cccc.client"),
        references=importlib.import_module("houmao_cccc.references"),
        cli=importlib.import_module("houmao_cccc.cli"),
    )


def _configuration(modules: SimpleNamespace, **overrides: Any) -> Any:
    """Return an explicit local Actor fixture without ambient inputs."""

    return modules.configuration.CcccConfiguration(
        **{
            "endpoint": "http://127.0.0.1:8848",
            "group_id": "group-1",
            "actor_id": "actor-1",
            "actor_generation": "generation-1",
            **overrides,
        }
    )


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://remote.example",
        "http://user:secret@127.0.0.1",
        "http://127.0.0.1?token=secret",
        "http://127.0.0.1#secret",
        "http://127.0.0.1/../admin",
        "ftp://127.0.0.1",
        "http://127.0.0.1/%2fadmin",
        "http://127.0.0.1:wrong",
        "http://127.0.0.1\\@remote",
    ],
)
def test_endpoint_rejects_secrets_traversal_and_insecure_remote(
    modules: SimpleNamespace, endpoint: str
) -> None:
    """Keep selected credentials off URLs and remote plaintext connections."""

    with pytest.raises(ValueError):
        _configuration(modules, endpoint=endpoint)


def test_configuration_is_strict_stable_and_owner_checked(modules: SimpleNamespace) -> None:
    """Normalize equivalent bindings and reject unselected identity inputs."""

    configuration = _configuration(modules, endpoint="http://LOCALHOST:8848/")
    assert configuration.endpoint == "http://localhost:8848"
    same = _configuration(modules, endpoint="http://localhost:8848")
    assert modules.configuration.binding_identity(
        configuration
    ) == modules.configuration.binding_identity(same)
    with pytest.raises(ValueError):
        _configuration(modules, history_limit=101)
    with pytest.raises(ValueError):
        _configuration(modules, request_timeout_seconds=float("nan"))
    document = {
        "agent_id": "owner",
        "endpoint": configuration.endpoint,
        "group_id": "group-1",
        "actor_id": "actor-1",
        "actor_generation": "generation-1",
        "token": "synthetic-grant",
    }
    assert (
        modules.configuration.validate_credentials(configuration, "owner", document)
        == "synthetic-grant"
    )
    for field in ("agent_id", "endpoint", "group_id", "actor_id", "actor_generation"):
        with pytest.raises(ValueError, match="owner binding"):
            modules.configuration.validate_credentials(
                configuration, "owner", {**document, field: "other"}
            )


def test_provider_single_request_uses_fixed_rpc_and_selected_token(
    modules: SimpleNamespace,
) -> None:
    """Observe the wire rather than mirroring internal HTTP construction."""

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Return a synthetic successful service result."""

        requests.append(request)
        return httpx.Response(200, json={"ok": True, "result": {"stored": True}})

    async def exercise() -> None:
        """Execute a real asynchronous client against the wire oracle."""

        client = modules.client.ProviderClient.from_config(
            _configuration(modules), "synthetic-grant", transport=httpx.MockTransport(handler)
        )
        result = await client.request(
            "chat.send",
            {"operation_id": "operation-1", "text": "hello", "to": ["actor-2"], "mode": "send"},
        )
        assert result == {"stored": True}
        await client.aclose()

    asyncio.run(exercise())
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == "http://127.0.0.1:8848/api/v1/external-receiver/v2/rpc"
    assert request.headers["Authorization"] == "Bearer synthetic-grant"
    assert json.loads(request.content)["operation"] == "chat.send"


def test_mutation_transport_loss_is_uncertain_and_never_retried(modules: SimpleNamespace) -> None:
    """An accepted-but-disconnected sender does not silently send another request."""

    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        """Simulate connection loss after provider-side side effects were possible."""

        nonlocal requests
        requests += 1
        raise httpx.ReadError("synthetic private provider diagnostic", request=request)

    async def exercise() -> None:
        """Inspect safe error metadata after a single failed mutation."""

        client = modules.client.ProviderClient.from_config(
            _configuration(modules), "synthetic-grant", transport=httpx.MockTransport(handler)
        )
        with pytest.raises(modules.client.ProviderError) as raised:
            await client.request("chat.send", {"text": "synthetic"})
        assert raised.value.outcome == "unknown"
        assert "private" not in str(raised.value)
        await client.aclose()

    asyncio.run(exercise())
    assert requests == 1


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (
            httpx.Response(302, headers={"location": "https://other.example"}),
            "provider_redirect_refused",
        ),
        (httpx.Response(404, text="private stock HTML"), "receiver_incompatible"),
        (
            httpx.Response(
                404, json={"ok": False, "error": {"code": "event_not_found", "message": "private"}}
            ),
            "event_not_found",
        ),
        (httpx.Response(200, content=b"x" * 1025), "provider_response_limit"),
        (httpx.Response(200, json={"ok": True, "result": []}), "invalid_provider_response"),
        (
            httpx.Response(200, content=b'{"ok":true,"result":{"x":NaN}}'),
            "invalid_provider_response",
        ),
        (
            httpx.Response(
                503,
                json={
                    "ok": False,
                    "error": {"code": "private-secret", "message": "private", "retryable": True},
                },
            ),
            "provider_error",
        ),
    ],
)
def test_provider_bounds_redirects_and_sanitizes_wire_errors(
    modules: SimpleNamespace, response: httpx.Response, code: str
) -> None:
    """Reject unsafe or oversized responses before projecting private content."""

    async def exercise() -> None:
        """Exercise the exact response boundary with a small configured budget."""

        client = modules.client.ProviderClient.from_config(
            _configuration(modules, max_response_bytes=1024),
            "synthetic-grant",
            transport=httpx.MockTransport(lambda _request: response),
        )
        with pytest.raises(modules.client.ProviderError) as raised:
            await client.request("binding", {})
        assert raised.value.code == code
        if code == "event_not_found":
            assert raised.value.status_code == 404
        assert "private" not in json.dumps(raised.value.to_detail())
        await client.aclose()

    asyncio.run(exercise())


def test_provider_disallows_identity_overrides_before_network(modules: SimpleNamespace) -> None:
    """An ordinary caller cannot turn the narrow transport into an admin client."""

    async def exercise() -> None:
        """Verify unsupported authority fails without any network client."""

        client = modules.client.ProviderClient.from_config(_configuration(modules), "synthetic")
        for operation, arguments in [("admin.takeover", {}), ("chat.send", {"by": "user"})]:
            with pytest.raises(modules.client.ProviderError):
                await client.request(operation, arguments)
        await client.aclose()

    asyncio.run(exercise())


def _context(tmp_path: Path, owner: str = "owner", binding: str = "binding") -> SimpleNamespace:
    """Represent a private SDK-selected state scope for reference tests."""

    return SimpleNamespace(
        owner=SimpleNamespace(agent_id=owner, runtime_session_id="runtime"),
        instance_id="team",
        binding_id=binding,
        state=SimpleNamespace(path=lambda name: tmp_path / name),
    )


def test_references_survive_restart_and_reject_wrong_scope(
    modules: SimpleNamespace, tmp_path: Path
) -> None:
    """Authenticate handle scope even when copied into the same signing-key directory."""

    references = modules.references
    first = references.ReferenceCodec.from_context(_context(tmp_path))
    handle = first.encode("event", {"event_id": "native-event-1"})
    restarted = references.ReferenceCodec.from_context(_context(tmp_path))
    assert restarted.decode(handle, "event") == {"event_id": "native-event-1"}
    assert (tmp_path / "reference-key").stat().st_mode & 0o077 == 0
    for context, target in [
        (_context(tmp_path, owner="other"), "event"),
        (_context(tmp_path, binding="replacement"), "event"),
        (_context(tmp_path), "cursor"),
    ]:
        with pytest.raises(references.ReferenceError):
            references.ReferenceCodec.from_context(context).decode(handle, target)
    for invalid in [handle + "x", "wrong." + handle, "cccc1.!!.!!"]:
        with pytest.raises(references.ReferenceError):
            first.decode(invalid, "event")
    assert [p.name for p in tmp_path.iterdir()] == ["reference-key"]


def test_reference_key_rejects_symlinks_and_unsafe_permissions(
    modules: SimpleNamespace, tmp_path: Path
) -> None:
    """Do not follow a signing-key replacement outside the private state scope."""

    target = tmp_path / "outside"
    target.write_bytes(b"x" * 32)
    os.chmod(target, 0o600)
    key = tmp_path / "reference-key"
    key.symlink_to(target)
    with pytest.raises(modules.references.ReferenceError):
        modules.references.ReferenceCodec.from_context(_context(tmp_path))
    key.unlink()
    key.write_bytes(b"x" * 32)
    os.chmod(key, 0o644)
    with pytest.raises(modules.references.ReferenceError):
        modules.references.ReferenceCodec.from_context(_context(tmp_path))


@pytest.mark.parametrize(
    ("args", "replacement"),
    [
        (["--gateway-url", "https://dummy.invalid", "members"], "chat members"),
        (
            [
                "--instance",
                "team",
                "chat",
                "send",
                "--mode",
                "notify",
                "--text",
                "private-test-input",
            ],
            "chat send",
        ),
        (["chat", "details", "--handle", "private-test-input"], "chat get-body"),
        (["chat", "ack", "--handle", "private-test-input"], "chat mark-read"),
        (["chat", "deliveries", "--handle", "private-test-input"], "chat progress"),
        (["chat", "reply", "--text", "private-test-input"], "chat reply"),
        (["chat", "pull"], "chat inbox"),
        (["mail", "read", "--expected-cursor", "private-test-input"], "cccc-mail consume"),
        (["mail", "reads", "--operation-id", "private-test-input"], "cccc-mail receipt"),
    ],
)
def test_retired_managed_grammar_never_dispatches(
    modules: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    replacement: str,
) -> None:
    """Fail before selecting credentials or invoking any managed or direct transport."""
    denied = Mock(side_effect=AssertionError("retired command dispatched"))
    monkeypatch.setattr(modules.cli, "_direct_profile", denied)
    code = modules.cli.run(args, provider_transport=httpx.MockTransport(denied))
    output = capsys.readouterr()
    assert code != 0 and not output.out and "private-test-input" not in output.err
    failure = json.loads(output.err)["error"]
    assert failure["dispatch_outcome"] == "not_sent" and replacement in failure["help_command"]
    denied.assert_not_called()


def test_cli_help_and_version_are_local(
    modules: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify help commands parse and the version uses installed metadata only."""

    select = Mock(side_effect=AssertionError("offline help selected a profile"))
    monkeypatch.setattr(modules.cli, "_direct_profile", select)
    metadata = Mock(return_value="1.2.3")
    monkeypatch.setattr(modules.cli, "version", metadata)
    with pytest.raises(SystemExit) as help_exit:
        modules.cli.run(["--help"])
    assert help_exit.value.code == 0
    help_text = capsys.readouterr().out
    assert (
        "--direct-profile" in help_text
        and "--gateway-url" not in help_text
        and "houmao-mgr agents self chat" in help_text
    )
    with pytest.raises(SystemExit) as direct_help:
        modules.cli.run(["--direct-profile", "missing", "chat", "--help"])
    assert direct_help.value.code == 0 and "pull" in capsys.readouterr().out
    metadata.assert_not_called()

    with pytest.raises(SystemExit) as version_exit:
        modules.cli.run(["--version"])
    assert version_exit.value.code == 0
    assert capsys.readouterr().out == "houmao-cccc 1.2.3\n"
    metadata.assert_called_once_with("houmao-cccc")
    select.assert_not_called()


@pytest.mark.parametrize(
    ("operation", "outcome"),
    [
        ("mail.send", "unknown"),
        ("mail.reply", "unknown"),
        ("mail.read", "unknown"),
        ("mail.peek", "not_sent"),
        ("mail.cursor", "not_sent"),
        ("mail.read-receipts", "not_sent"),
    ],
)
@pytest.mark.parametrize("error_type", [httpx.ReadError, httpx.DecodingError])
def test_mail_transport_classifies_consumption_without_automatic_retry(
    modules: SimpleNamespace,
    operation: str,
    outcome: str,
    error_type: type[httpx.RequestError],
) -> None:
    """Response loss never repeats a read or turns inspection into consumption."""

    requests: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Lose the one selected request after its possible provider acceptance."""

        requests.append(json.loads(request.content))
        raise error_type("private-provider-value", request=request)

    async def exercise() -> None:
        """Observe the actual asynchronous transport and its safe outcome metadata."""

        client = modules.client.ProviderClient.from_config(
            _configuration(modules), "synthetic-grant", transport=httpx.MockTransport(handler)
        )
        with pytest.raises(modules.client.ProviderError) as raised:
            await client.request(operation, {"operation_id": "caller-operation"})
        assert raised.value.outcome == outcome
        assert "private" not in str(raised.value)
        await client.aclose()

    asyncio.run(exercise())
    assert requests == [{"operation": operation, "arguments": {"operation_id": "caller-operation"}}]


def test_mail_transport_accepts_explicitly_configured_larger_bound(
    modules: SimpleNamespace,
) -> None:
    """A configured Mail budget can exceed chat without weakening its bound."""

    def handler(_request: httpx.Request) -> httpx.Response:
        """Return a complete synthetic response above the default chat limit."""

        return httpx.Response(200, json={"ok": True, "result": {"content": "a" * 270000}})

    async def exercise() -> None:
        """Use the same selected transport with independently enforced operation limits."""

        client = modules.client.ProviderClient.from_config(
            _configuration(modules, mail_max_bytes=524288),
            "synthetic-grant",
            transport=httpx.MockTransport(handler),
        )
        assert len((await client.request("mail.peek"))["content"]) == 270000
        with pytest.raises(modules.client.ProviderError, match="CCCC operation failed"):
            await client.request("chat.history")
        await client.aclose()

    asyncio.run(exercise())


@pytest.mark.parametrize(
    ("status", "envelope", "code", "outcome"),
    [
        (
            200,
            {"ok": False, "error": {"code": "cursor_conflict"}},
            "invalid_provider_response",
            "unknown",
        ),
        (503, {"error": {"code": "cursor_conflict"}}, "invalid_provider_response", "unknown"),
        (
            503,
            {"ok": True, "error": {"code": "cursor_conflict"}},
            "invalid_provider_response",
            "unknown",
        ),
        (409, {"ok": False, "error": {"code": "cursor_conflict"}}, "cursor_conflict", "not_sent"),
        (
            408,
            {"ok": False, "error": {"code": "daemon_unavailable"}},
            "daemon_unavailable",
            "unknown",
        ),
    ],
)
def test_mail_read_error_requires_authoritative_failure_envelope(
    modules: SimpleNamespace,
    status: int,
    envelope: dict[str, Any],
    code: str,
    outcome: str,
) -> None:
    """Malformed protocol errors cannot establish that a possibly committed read failed."""

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Return the selected protocol envelope after possible consumption."""

        requests.append(request)
        return httpx.Response(status, json=envelope)

    async def exercise() -> None:
        """Classify the single response without automatically repeating consumption."""

        client = modules.client.ProviderClient.from_config(
            _configuration(modules), "synthetic-grant", transport=httpx.MockTransport(handler)
        )
        with pytest.raises(modules.client.ProviderError) as raised:
            await client.request("mail.read", {"operation_id": "original-read"})
        assert raised.value.code == code
        assert raised.value.outcome == outcome
        await client.aclose()

    asyncio.run(exercise())
    assert len(requests) == 1


class _OfferStream(httpx.AsyncByteStream):
    """Supply intentionally fragmented NDJSON across mock transport chunks."""

    async def __aiter__(self) -> Any:
        """Return a heartbeat, a split offer, and a sanitized terminal failure."""

        yield b'{"kind":"heartbeat"}\n{"kind":"of'
        yield b'fer","offer":{"sequence":8}}\n'
        yield b'{"kind":"error","error":{"code":"receiver_lease_lost","message":"private"}}\n'


def test_offer_stream_uses_exact_actor_endpoint_and_bounds_fragments(
    modules: SimpleNamespace,
) -> None:
    """Use one bounded NDJSON stream and forward only allowlisted terminal errors."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/api/v1/external-receiver/v2/stream"
        assert request.headers["Authorization"] == "Bearer synthetic-grant"
        assert dict(request.url.params) == {
            "lease_id": "lease-1",
            "lease_generation": "3",
            "kind": "chat",
            "limit": "1",
            "max_bytes": "1024",
            "after_sequence": "7",
        }
        return httpx.Response(
            200, headers={"Content-Type": "application/x-ndjson"}, stream=_OfferStream()
        )

    async def exercise() -> None:
        client = modules.client.ProviderClient.from_config(
            _configuration(modules), "synthetic-grant", transport=httpx.MockTransport(handler)
        )
        frames = client.offer_stream(
            "lease-1", 3, kind="chat", limit=1, max_bytes=1024, after_sequence=7
        )
        assert await anext(frames) == {"sequence": 8}
        with pytest.raises(modules.client.ProviderError) as failure:
            await anext(frames)
        assert failure.value.code == "receiver_lease_lost"
        assert "private" not in str(failure.value)
        await client.aclose()

    asyncio.run(exercise())


@pytest.mark.parametrize(
    ("payload", "limit", "error_code"),
    [
        (b"x" * 6000, 1, "provider_response_limit"),
        (b'{"kind":"offer","offer":{}}\n' * 2, 1, "provider_response_limit"),
        (b'{"kind":"offer","offer":{}}', 2, "invalid_provider_response"),
    ],
)
def test_offer_stream_enforces_wire_and_credit_limits(
    modules: SimpleNamespace, payload: bytes, limit: int, error_code: str
) -> None:
    """Reject too many offers, oversized frames, and unfinished framing."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"Content-Type": "application/x-ndjson"}, content=payload
        )

    async def exercise() -> None:
        client = modules.client.ProviderClient.from_config(
            _configuration(modules), "synthetic-grant", transport=httpx.MockTransport(handler)
        )
        with pytest.raises(modules.client.ProviderError) as failure:
            [
                offer
                async for offer in client.offer_stream(
                    "lease", 1, kind="chat", limit=limit, max_bytes=1024
                )
            ]
        assert failure.value.code == error_code
        await client.aclose()

    asyncio.run(exercise())


@pytest.fixture
def direct_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Select synthetic owner-bound credentials outside the repository."""

    monkeypatch.delenv("HOUMAO_MANIFEST_PATH", raising=False)
    path = tmp_path / "selected.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "agent_id": "owner",
                "endpoint": "https://cccc.example/prefix",
                "group_id": "group-1",
                "actor_id": "actor-1",
                "actor_generation": "generation-1",
                "token": "synthetic-grant",
            }
        )
    )
    path.chmod(0o600)
    return ["--direct-profile", str(path), "--agent-id", "owner"]


_PROVIDER_BINDING = {
    "protocol_version": 2,
    "group_id": "group-1",
    "actor_id": "actor-1",
    "actor_generation": "generation-1",
}


def test_cli_direct_members_and_native_delivery_target(
    modules: SimpleNamespace, direct_profile: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Keep Group verification local and pass only the native ID to delivery lookup."""

    calls: list[tuple[str, dict[str, Any]]] = []
    replies = {
        "binding": _PROVIDER_BINDING,
        "capabilities": {"protocol_version": 2, "operations": ["members", "chat.deliveries"]},
        "members": {"members": [{"id": "actor-1"}]},
        "chat.deliveries": {"deliveries": [], "has_more": False},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        raw = json.loads(request.content)
        operation = raw["operation"]
        calls.append((operation, raw["arguments"]))
        return httpx.Response(200, json={"ok": True, "result": replies[operation]})

    transport = httpx.MockTransport(handler)
    for optional in ([], ["--group", "group-1"]):
        assert (
            modules.cli.run([*direct_profile, "members", *optional], provider_transport=transport)
            == 0
        )
        assert json.loads(capsys.readouterr().out) == replies["members"]
        assert calls[-1] == ("members", {})

    calls.clear()
    assert (
        modules.cli.run(
            [*direct_profile, "members", "--group", "private-group"], provider_transport=transport
        )
        == 1
    )
    output = capsys.readouterr().err
    error = json.loads(output)
    assert "private-group" not in output
    assert error["error_code"] == "group_conflict" and "--direct-profile" in error["guidance"]
    assert [operation for operation, _ in calls] == ["binding"]

    assert (
        modules.cli.run(
            [*direct_profile, "chat", "deliveries", "--event-id", "native-event", "--limit", "2"],
            provider_transport=transport,
        )
        == 0
    )
    assert calls[-1] == ("chat.deliveries", {"event_id": "native-event", "limit": 2})
    result = json.loads(capsys.readouterr().out)
    assert result.pop("coverage") == {
        "receipts": "receiver",
        "native_status": "unavailable",
        "vendor_progress": "unavailable",
    }
    assert result == replies["chat.deliveries"]


@pytest.mark.parametrize("tail", ["empty", "lost_response", "retired_batch"])
def test_direct_pull_keeps_order_and_singleton_handles_across_invocations(
    modules: SimpleNamespace,
    direct_profile: list[str],
    capsys: pytest.CaptureFixture[str],
    tail: str,
) -> None:
    """Claim individually, then acknowledge the middle message and retry its linked reply."""

    calls: list[tuple[str, dict[str, Any]]] = []
    lease = {"lease_id": "lease-1", "lease_generation": 7}
    offers = [
        {
            **_PROVIDER_BINDING,
            "lease_generation": 7,
            "sequence": sequence,
            "event_id": f"event-{sequence}",
            "attempt_id": f"attempt-{sequence}",
            "sender": sender,
            "timestamp": timestamp,
            "message_mode": "request_reply",
            "text": f"text-{sequence}",
            "event_ref": f"ref-{sequence}",
        }
        for sequence, sender, timestamp in [
            (8, "alice", "t2"),
            (9, "bob", "t1"),
            (10, "cara", "t3"),
        ]
    ]
    replies = {
        "binding": _PROVIDER_BINDING,
        "capabilities": {
            "protocol_version": 2,
            "operations": [
                "lease.acquire",
                "lease.next",
                "lease.release",
                "chat.ack",
                "chat.reply",
            ],
            "features": {"chat_direct_pull": True},
            "limits": {"max_batch_messages": 4, "max_batch_bytes": 8192},
        },
        "lease.acquire": {**lease, "expires_in_seconds": 45},
        "lease.release": {"released": True},
        "chat.ack": {"receipt": "receipt-9", "acknowledged": True, "attempt_ids": ["attempt-9"]},
        "chat.reply": {"stored": True},
    }
    next_offers = iter(offers)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/prefix/api/v1/external-receiver/v2/rpc"
        assert request.headers["Authorization"] == "Bearer synthetic-grant"
        envelope = json.loads(request.content)
        operation = envelope["operation"]
        calls.append((operation, envelope["arguments"]))
        if operation == "lease.next":
            offer = next(next_offers, None)
            if offer is None and tail == "lost_response":
                raise httpx.ReadError("Private transport error", request=request)
            if offer is None and tail == "retired_batch":
                return httpx.Response(
                    200,
                    json={"ok": True, "result": {"offers": offers[:2], "receipt": "historic"}},
                )
            result = (
                {"offers": [offer], "receipt": f"receipt-{offer['sequence']}"}
                if offer
                else {"offers": [], "receipt": None}
            )
        else:
            result = replies[operation]
        return httpx.Response(200, json={"ok": True, "result": result})

    transport = httpx.MockTransport(handler)
    pull = [*direct_profile, "chat", "pull", "--max-bytes", "4096"]
    assert modules.cli.run(pull, provider_transport=transport) == 0
    public = capsys.readouterr().out
    result = json.loads(public)
    assert result["selection"] == ("no_offer" if tail == "empty" else "interrupted")
    assert len(public.encode().rstrip(b"\n")) <= 4096
    assert [message["event_id"] for message in result["messages"]] == [
        "event-8",
        "event-9",
        "event-10",
    ]
    assert [message["timestamp"] for message in result["messages"]] == ["t2", "t1", "t3"]
    assert len({message["handle"] for message in result["messages"]}) == 3
    assert "receipt" not in public and "ref-9" not in public
    assert calls[2] == ("lease.acquire", {"receiver": "direct", "transport": "pull"})
    assert [op for op, _ in calls[3:-1]] == ["lease.next"] * 4
    assert all(arguments["limit"] == 1 for _, arguments in calls[3:-1])
    budgets = [arguments["max_bytes"] for _, arguments in calls[3:-1]]
    assert budgets == sorted(budgets, reverse=True) and len(set(budgets)) == 4
    assert calls[-1] == ("lease.release", lease)
    handle = result["messages"][1]["handle"]
    assert (
        modules.cli.run(
            [*direct_profile, "chat", "ack", "--handle", handle],
            provider_transport=transport,
        )
        == 0
    )
    assert calls[-1] == ("chat.ack", {"receipt": "receipt-9"})
    assert json.loads(capsys.readouterr().out) == {"event_id": "event-9", "acknowledged": True}
    assert (
        modules.cli.run(
            [
                *direct_profile,
                "chat",
                "reply",
                "--handle",
                handle,
                "--operation-id",
                "reply-9",
                "--text",
                "done",
            ],
            provider_transport=transport,
        )
        == 0
    )
    assert calls[-1] == (
        "chat.reply",
        {"event_ref": "ref-9", "operation_id": "reply-9", "text": "done"},
    )
    capsys.readouterr()

    profile = Path(direct_profile[1])
    state = profile.with_name(f".{profile.name}.chat-handles")
    assert state.stat().st_mode & 0o777 == 0o700
    record = state / handle
    assert record.stat().st_mode & 0o777 == 0o600
    original = record.read_bytes()
    retired = {**json.loads(original), "attempt_ids": ["attempt-8", "attempt-9"]}
    record.write_text(json.dumps(retired))
    first = len(calls)
    ack_again = [*direct_profile, "chat", "ack", "--handle", handle]
    assert modules.cli.run(ack_again, provider_transport=transport) == 1
    assert json.loads(capsys.readouterr().err)["error_code"] == "message_handle_stale"
    assert [op for op, _ in calls[first:]] == ["binding", "capabilities"]
    record.write_bytes(original)
    os.utime(record, (1, 1))
    assert modules.cli.run(ack_again, provider_transport=transport) == 1
    assert json.loads(capsys.readouterr().err)["error_code"] == "message_handle_stale"
    assert calls[-1][0] == "capabilities"


def test_direct_profile_rejects_local_and_provider_actor_mismatch(
    modules: SimpleNamespace, direct_profile: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Treat file ownership and provider Actor generation as separate checks."""

    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content)["operation"])
        return httpx.Response(
            200, json={"ok": True, "result": {**_PROVIDER_BINDING, "actor_generation": "different"}}
        )

    transport = httpx.MockTransport(handler)
    assert (
        modules.cli.run(
            [*direct_profile[:-1], "wrong-owner", "discovery"], provider_transport=transport
        )
        == 1
    )
    failed = capsys.readouterr().err
    assert json.loads(failed)["error_code"] == "invalid_direct_profile"
    assert direct_profile[1] not in failed and requests == []
    assert modules.cli.run([*direct_profile, "discovery"], provider_transport=transport) == 1
    assert json.loads(capsys.readouterr().err)["error_code"] == "actor_generation_mismatch"
    assert requests == ["binding"]


def test_direct_pull_reports_competing_lease_without_takeover(
    modules: SimpleNamespace, direct_profile: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Leave gateway intake in control after the provider denies a direct claim."""

    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        operation = json.loads(request.content)["operation"]
        requests.append(operation)
        if operation == "lease.acquire":
            return httpx.Response(
                409, json={"ok": False, "error": {"code": "receiver_lease_conflict"}}
            )
        result = (
            _PROVIDER_BINDING
            if operation == "binding"
            else {
                "protocol_version": 2,
                "operations": ["lease.acquire", "lease.next", "lease.release", "chat.ack"],
                "features": {"chat_direct_pull": True},
                "limits": {"max_batch_messages": 64, "max_batch_bytes": 262144},
            }
        )
        return httpx.Response(200, json={"ok": True, "result": result})

    assert (
        modules.cli.run(
            [*direct_profile, "chat", "pull"], provider_transport=httpx.MockTransport(handler)
        )
        == 1
    )
    assert json.loads(capsys.readouterr().err)["error_code"] == "receiver_lease_conflict"
    assert requests == ["binding", "capabilities", "lease.acquire"]


def test_direct_mail_read_keeps_native_cursor_and_receipt_for_reconciliation(
    modules: SimpleNamespace, direct_profile: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Exercise the shared qualified Mail read and later authoritative receipt lookup."""

    module = importlib.import_module("houmao_cccc.mail")
    calls: list[tuple[str, dict[str, Any]]] = []
    receipt = {
        "operation_id": "read-1",
        "actor_generation": "generation-1",
        "before_cursor": "",
        "after_cursor": "mail-1",
        "event_ids": ["mail-1"],
        "outcome": "consumed",
        "read_event_id": "read-event",
    }
    responses = {
        "binding": _PROVIDER_BINDING,
        "capabilities": {
            "protocol_version": 2,
            "mail": True,
            "operations": sorted(module.MAIL_OPERATIONS),
            "features": {item: True for item in module.MAIL_FEATURES},
            "limits": {"max_mail_messages": 200, "max_mail_response_bytes": 1048576},
        },
        "mail.read": {
            "cursor": {"event_id": "mail-1"},
            "has_more": False,
            "consumed": True,
            "outcome": "consumed",
            "messages": [
                {
                    "id": "mail-1",
                    "kind": "chat.message",
                    "data": {"message_mode": "mail", "text": "hello"},
                }
            ],
            "receipt": receipt,
        },
        "mail.read-receipts": {"found": True, "receipt": receipt},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        envelope = json.loads(request.content)
        operation = envelope["operation"]
        calls.append((operation, envelope["arguments"]))
        return httpx.Response(200, json={"ok": True, "result": responses[operation]})

    transport = httpx.MockTransport(handler)
    assert (
        modules.cli.run(
            [*direct_profile, "mail", "read", "--operation-id", "read-1", "--expected-cursor", ""],
            provider_transport=transport,
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["receipt"] == receipt
    assert calls[-1] == (
        "mail.read",
        {"expected_cursor": "", "operation_id": "read-1", "limit": 50, "max_bytes": 262144},
    )
    assert (
        modules.cli.run(
            [*direct_profile, "mail", "reads", "--operation-id", "read-1"],
            provider_transport=transport,
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["receipt"] == receipt
    assert calls[-1] == ("mail.read-receipts", {"operation_id": "read-1"})
