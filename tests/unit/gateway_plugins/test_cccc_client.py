"""Verify the optional CCCC transport, immutable binding, and reference boundaries."""

from __future__ import annotations

import asyncio
import importlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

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


@pytest.fixture(autouse=True)
def signing_transport(monkeypatch: pytest.MonkeyPatch, modules: SimpleNamespace) -> None:
    """Isolate response tests from separately covered proof exchange."""

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from houmao_cccc.service_auth import encode, public_key

    key = encode(Ed25519PrivateKey.generate().private_bytes_raw())
    original = modules.client.ProviderClient.from_config.__func__

    def factory(cls: Any, configuration: Any, token: str, **kwargs: Any) -> Any:
        """Use synthetic signing credentials for transport-only tests."""

        if token in {"synthetic-grant", "synthetic", "token"}:
            token = json.dumps(
                {
                    "enrollment_id": "e",
                    "private_key": key,
                    "server_public_key": public_key(key),
                    "agent_id": "owner",
                }
            )
        return original(cls, configuration, token, **kwargs)

    async def proof(self: Any, method: str, path: str, query: str, body: bytes) -> dict[str, str]:
        """Mark requests whose proof exchange has separate integration coverage."""

        return {"X-Houmao-CCCC-Proof": "synthetic-proof"}

    monkeypatch.setattr(modules.client.ProviderClient, "from_config", classmethod(factory))
    monkeypatch.setattr(modules.client.ProviderClient, "_proof", proof)


def _configuration(modules: SimpleNamespace, **overrides: Any) -> Any:
    """Return an explicit local Actor fixture without ambient inputs."""

    return modules.configuration.CcccConfiguration(
        **{
            "endpoint": "http://127.0.0.1:8848",
            "group_id": "group-1",
            "actor_id": "actor-1",
            "actor_generation": "generation-1",
            "group_generation": "gg",
            "service_id": "svc",
            "binding_id": "b",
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

    configuration = _configuration(modules, endpoint="http://127.0.0.1:8848/")
    assert configuration.endpoint == "http://127.0.0.1:8848"
    same = _configuration(modules, endpoint="http://127.0.0.1:8848")
    assert modules.configuration.binding_identity(
        configuration
    ) == modules.configuration.binding_identity(same)
    with pytest.raises(ValueError):
        _configuration(modules, history_limit=101)
    with pytest.raises(ValueError):
        _configuration(modules, request_timeout_seconds=float("nan"))
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from houmao_cccc.service_auth import encode, public_key

    key = encode(Ed25519PrivateKey.generate().private_bytes_raw())
    document = {
        "agent_id": "owner",
        "endpoint": configuration.endpoint,
        "group_id": "group-1",
        "actor_id": "actor-1",
        "actor_generation": "generation-1",
        "group_generation": "gg",
        "service_id": "svc",
        "binding_id": "b",
        "enrollment_id": "e",
        "private_key": key,
        "server_public_key": public_key(key),
    }
    assert (
        json.loads(modules.configuration.validate_credentials(configuration, "owner", document))
        == document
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
    assert str(request.url) == "http://127.0.0.1:8848/v1/cccc/rpc"
    assert request.headers["X-Houmao-CCCC-Proof"] == "synthetic-proof"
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
    assert requests == [
        {
            "operation": operation,
            "arguments": {"operation_id": "caller-operation"},
            "caller_id": None,
        }
    ]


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
        assert request.url.path == "/v1/cccc/stream"
        assert request.headers["X-Houmao-CCCC-Proof"] == "synthetic-proof"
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
