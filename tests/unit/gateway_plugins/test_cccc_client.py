"""Verify the optional CCCC transport, immutable binding, and reference boundaries."""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import os
from pathlib import Path
import shlex
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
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


def test_gateway_cli_keeps_explicit_connection_token_and_operation_identity(
    modules: SimpleNamespace,
) -> None:
    """Translate body-side actions without reading CCCC auth or selecting a backend."""

    args = modules.cli._parser().parse_args(
        [
            "--gateway-url",
            "http://127.0.0.1:9000",
            "--instance",
            "team",
            "chat",
            "send",
            "--connection-token",
            "connection",
            "--operation-id",
            "operation-1",
            "--to",
            "other",
            "--text",
            "hello",
        ]
    )
    method, path, body = modules.cli._request(args)
    assert method == "POST" and path == "/chat/send"
    assert body == {
        "connection_token": "connection",
        "operation_id": "operation-1",
        "to": ["other"],
        "text": "hello",
        "mode": "send",
    }
    with pytest.raises(ValueError):
        modules.configuration.normalize_endpoint("https://remote.example", loopback_only=True)


def test_cli_retry_round_trip_matches_actual_plugin_schema(
    modules: SimpleNamespace, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Pass CLI JSON through the real ASGI router before observing provider arguments."""

    plugin_module = importlib.import_module("houmao_cccc.plugin")
    context = _context(tmp_path)
    plugin = plugin_module.CcccPlugin.from_config(context, _configuration(modules))
    plugin.m_codec = modules.references.ReferenceCodec.from_context(context)
    event_ref = plugin.m_codec.encode("event", {"event_id": "event-1"})
    call = AsyncMock(return_value={"deliveries": []})
    plugin._call = call
    app = FastAPI()
    app.include_router(plugin.router, prefix="/v1/plugins/team")
    with TestClient(app) as gateway:

        def handler(request: httpx.Request) -> httpx.Response:
            """Forward the CLI's actual HTTP request into the actual plugin router."""

            result = gateway.request(
                request.method,
                request.url.path,
                content=request.content,
                headers={"content-type": request.headers["content-type"]},
            )
            assert result.status_code == 200, result.text
            return httpx.Response(result.status_code, content=result.content)

        result = modules.cli.run(
            [
                "--gateway-url",
                "http://127.0.0.1:9000",
                "--instance",
                "team",
                "chat",
                "retry",
                "--binding-id",
                "binding",
                "--event-ref",
                event_ref,
                "--to",
                "actor-2",
                "--allow-uncertain-retry",
            ],
            transport=httpx.MockTransport(handler),
        )
    assert result == 0, capsys.readouterr()
    call.assert_awaited_once_with(
        "chat.retry",
        {
            "event_id": "event-1",
            "binding_tag": hashlib.sha256(b"binding").hexdigest(),
            "actor_ids": ["actor-2"],
            "allow_uncertain_retry": True,
        },
        mutation=True,
    )


def test_delivery_lookup_preserves_provider_order(
    modules: SimpleNamespace,
    tmp_path: Path,
) -> None:
    """Return newest-first provider receipts and the provider's count indicator."""

    plugin_module = importlib.import_module("houmao_cccc.plugin")
    context = _context(tmp_path)
    plugin = plugin_module.CcccPlugin.from_config(context, _configuration(modules))
    plugin.m_codec = modules.references.ReferenceCodec.from_context(context)
    event_ref = plugin.m_codec.encode("event", {"event_id": "event-1"})
    deliveries = [
        {"attempt_id": "z", "state": "accepted"},
        {"attempt_id": "a", "state": "refused"},
    ]
    plugin._call = AsyncMock(
        side_effect=[
            {"deliveries": deliveries, "has_more": True},
            {
                "messages": [
                    {
                        "by": plugin._config().actor_id,
                        "data": {
                            "client_id": f"external:{plugin._config().actor_generation}:chat.send:op"
                        },
                    }
                ]
            },
        ]
    )
    app = FastAPI()
    app.include_router(plugin.router, prefix="/v1/plugins/team")
    with TestClient(app) as gateway:
        response = gateway.get(
            "/v1/plugins/team/chat/deliveries", params={"event_ref": event_ref, "limit": 2}
        )

    assert [entry.args for entry in plugin._call.await_args_list] == [
        ("chat.deliveries", {"event_id": "event-1", "limit": 2}),
        ("chat.history", {"event_id": "event-1"}),
    ]
    assert response.status_code == 200
    assert response.json()["deliveries"] == deliveries
    assert response.json()["has_more"] is True


@pytest.mark.parametrize(
    ("option", "target", "instance", "parameter"),
    [
        ("--handle", "msg_team.receipt", "team", "handle"),
        ("--event-ref", "scoped-reference", "cccc", "event_ref"),
    ],
)
def test_cli_gateway_delivery_targets(
    modules: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    option: str,
    target: str,
    instance: str,
    parameter: str,
) -> None:
    """Use the verified gateway and the exact receipt selector."""

    client = Mock()
    client.request_plugin_json.return_value = {"deliveries": [], "has_more": False}
    select = Mock(return_value=client)
    monkeypatch.setattr(modules.cli, "managed_self_gateway_client", select)
    args = ["chat", "deliveries", option, target, "--limit", "3"]

    assert modules.cli.run(args) == 0
    client.request_plugin_json.assert_called_once_with(
        "GET", f"/v1/plugins/{instance}/chat/deliveries?{parameter}={target}&limit=3", body=None
    )
    assert json.loads(capsys.readouterr().out) == {"deliveries": [], "has_more": False}
    if option == "--handle":
        select.reset_mock()
        assert modules.cli.run(["--instance", "other", *args]) == 1
        assert json.loads(capsys.readouterr().err)["error_code"] == "handle_instance_mismatch"
        select.assert_not_called()


@pytest.mark.parametrize(
    ("direct", "option", "code", "guidance"),
    [
        (False, "--event-id", "gateway_delivery_requires_event_ref_or_handle", "--handle"),
        (True, "--handle", "direct_delivery_requires_event_id", "--event-id"),
        (True, "--event-ref", "direct_delivery_requires_event_id", "--event-id"),
    ],
)
def test_cli_rejects_wrong_mode_delivery_target_before_connection(
    modules: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    direct: bool,
    option: str,
    code: str,
    guidance: str,
) -> None:
    """Diagnose an inapplicable selector without loading any identity or profile."""

    select = Mock(side_effect=AssertionError("usage failures must not select a connection"))
    monkeypatch.setattr(modules.cli, "_bound_client", select)
    monkeypatch.setattr(modules.cli, "_direct_profile", select)
    mode = ["--direct-profile", "/private/profile.json"] if direct else []
    assert modules.cli.run([*mode, "chat", "deliveries", option, "private-target"]) == 1
    output = capsys.readouterr().err
    detail = json.loads(output)
    assert detail["error_code"] == code
    assert guidance in detail["message"]
    assert "private" not in output
    select.assert_not_called()


@pytest.mark.parametrize(
    ("option", "target", "code", "status"),
    [
        ("--handle", "msg_team.stale", "message_handle_stale", 409),
        ("--event-ref", "mistyped-ref", "reference_scope_error", 422),
    ],
)
def test_cli_delivery_scope_errors_guide_to_authorized_history(
    modules: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    option: str,
    target: str,
    code: str,
    status: int,
) -> None:
    """Use fixed recovery text and discard arbitrary gateway error contents."""

    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            status, json={"detail": {"error_code": code, "guidance": "private-guidance"}}
        )
    )
    args = ["--gateway-url", "http://127.0.0.1:9000", "chat", "deliveries", option, target]
    assert modules.cli.run(args, transport=transport) == 1
    output = capsys.readouterr().out
    failure = json.loads(output)
    assert failure["error_code"] == code and failure["status"] == status
    assert failure["dispatch_outcome"] == "not_sent" and failure["retryable"] is False
    assert failure["recovery"]["action"] == "refresh_handle"
    assert target not in output and "private-guidance" not in output


def test_cli_help_and_version_are_local(
    modules: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify help commands parse and the version uses installed metadata only."""

    select = Mock(side_effect=AssertionError("discovery must not read connection configuration"))
    monkeypatch.setattr(modules.cli, "_bound_client", select)
    monkeypatch.setattr(modules.cli, "_direct_profile", select)
    metadata = Mock(return_value="1.2.3")
    monkeypatch.setattr(modules.cli, "version", metadata)

    with pytest.raises(SystemExit) as help_exit:
        modules.cli.run(["--help"])
    assert help_exit.value.code == 0
    help_text = capsys.readouterr().out
    gateway, direct = help_text.split("Direct commands", maxsplit=1)
    assert "Gateway commands" in gateway and "--signer-binding" in gateway
    assert "The instance selects the Group" in gateway and "event.handle" in gateway
    assert "chat deliveries --handle \"$HANDLE\" --recipient \"$PEER\"" in gateway
    assert "chat mark-processed --handle" in gateway
    assert "chat reply --handle" in direct and "chat deliveries --event-id" in direct
    for line in help_text.splitlines():
        if line.startswith("  houmao-cccc "):
            arguments = modules.cli._parser().parse_args(shlex.split(line)[1:])
            modules.cli._request(arguments, direct=arguments.direct_profile is not None)

    for command, expected in [
        (["chat", "deliveries"], ["Gateway mode", "--handle", "--event-ref", "Direct mode"]),
        (["members"], ["--group", "selected Group"]),
        (["chat", "inbox"], ["chat inbox", "chat details", "chat reply", "chat ack"]),
    ]:
        with pytest.raises(SystemExit) as command_help:
            modules.cli.run([*command, "--help"])
        assert command_help.value.code == 0
        command_help_text = capsys.readouterr().out
        assert all(item in command_help_text for item in expected)
    metadata.assert_not_called()

    with pytest.raises(SystemExit) as version_exit:
        modules.cli.run(["--version"])
    assert version_exit.value.code == 0
    assert capsys.readouterr().out == "houmao-cccc 1.2.3\n"
    metadata.assert_called_once_with("houmao-cccc")
    select.assert_not_called()


@pytest.mark.parametrize(
    ("arguments", "code", "option"),
    [
        (["members", "--unknown", "private-value"], "unsupported_option", "--unknown"),
        (["members", "--unknown=private-value"], "unsupported_option", "--unknown"),
        (["chat", "history", "--limit", "private-value"], "invalid_usage", "--limit"),
        (["chat", "history", "--group", "private-value"], "unsupported_option", "--group"),
        (
            ["chat", "history", "--connection-token=private-value"],
            "unsupported_option",
            "--connection-token",
        ),
        (
            ["chat", "deliveries", "--handle", "a", "--handle", "private-value"],
            "invalid_usage",
            "--handle",
        ),
        (
            ["chat", "deliveries", "--handle", "a", "--event-id", "private-value"],
            "invalid_usage",
            "--event-id",
        ),
    ],
)
def test_cli_parser_errors_are_safe(
    modules: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    code: str,
    option: str | None,
) -> None:
    """Retain the syntax exit code while withholding raw argv and parser errors."""

    with pytest.raises(SystemExit) as result:
        modules.cli.run(arguments)
    assert result.value.code == 2
    output = capsys.readouterr().err
    assert "private-value" not in output
    detail = json.loads(output)
    assert detail["error_code"] == code
    assert detail.get("option") == option
    assert "--help" in detail["guidance"]
    if arguments[:2] == ["chat", "history"] and code == "unsupported_option":
        assert "houmao-cccc chat history --help" in detail["guidance"]
        assert "houmao-cccc chat inbox" in detail["guidance"]


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:9000/v1/plugins/team",
        "http://127.0.0.1:9000/v1/plugins/team/chat/reply",
        "http://127.0.0.1:invalid",
        "http://user:redacted-value@127.0.0.1:9000",
    ],
)
def test_cli_rejects_bad_gateway_url_before_selecting_managed_self(
    modules: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    url: str,
) -> None:
    """Diagnose a malformed base or pasted route before authority or network work."""

    monkeypatch.setenv("HOUMAO_MANIFEST_PATH", "/private/manifest.json")
    select_self = Mock()
    open_request = Mock()
    monkeypatch.setattr(modules.cli, "managed_self_gateway_client", select_self)
    monkeypatch.setattr(modules.cli.GatewayClient, "_open_request", open_request)

    assert modules.cli.run(["--gateway-url", url, "binding"]) == 1
    captured = capsys.readouterr()
    error = json.loads(captured.err)
    assert error["error_code"] == "invalid_gateway_url"
    assert "--gateway-url" in error["message"] and "--instance" in error["message"]
    assert url not in captured.err
    assert "redacted-value" not in captured.err
    assert captured.out == ""
    select_self.assert_not_called()
    open_request.assert_not_called()


def test_cli_reports_unavailable_managed_self_without_a_request(
    modules: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Keep unavailable current-generation authority distinct from bad URL input."""

    monkeypatch.setenv("HOUMAO_MANIFEST_PATH", "/private/manifest.json")
    resolve = Mock(side_effect=ValueError("private-manifest-diagnostic"))
    open_request = Mock()
    monkeypatch.setattr("houmao.agents.instance_state.resolve_verified_self", resolve)
    monkeypatch.setattr(modules.cli.GatewayClient, "_open_request", open_request)

    assert modules.cli.run(["--gateway-url", "http://127.0.0.1:9000", "binding"]) == 1
    captured = capsys.readouterr()
    error = json.loads(captured.err)
    assert error["error_code"] == "managed_self_authority_unavailable"
    assert "owning gateway base URL" in error["message"]
    assert "private" not in captured.err
    assert captured.out == ""
    resolve.assert_called_once_with()
    open_request.assert_not_called()


@pytest.mark.parametrize(
    "base_url",
    ["https://gateway.example/agents/alex", "https://127.0.0.1/v1/plugins/proxy-prefix"],
)
def test_cli_uses_exact_signer_bound_https_base(
    modules: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    base_url: str,
) -> None:
    """Preserve a configured proxy prefix and reject a plugin route appended to it."""

    signer_binding = tmp_path / "signer.json"
    signer_binding.write_text(
        json.dumps(
            {
                "base_url": base_url,
                "owner": {"agent_id": "agent", "context_id": "context"},
                "purpose": "caller",
                "private_key_path": str(tmp_path / "key"),
            }
        )
    )
    signer_binding.chmod(0o600)
    monkeypatch.setenv("HOUMAO_MANIFEST_PATH", "/private/manifest.json")
    proof = Mock(return_value={})
    open_request = Mock(return_value=b"{}")
    monkeypatch.setattr(modules.cli.GatewayClient, "caller_proof_headers", proof)
    monkeypatch.setattr(modules.cli.GatewayClient, "_open_request", open_request)
    args = ["--signer-binding", str(signer_binding), "--instance", "team", "binding"]

    assert modules.cli.run(["--gateway-url", base_url, *args]) == 0
    proof.assert_called_once_with("GET", "/v1/plugins/team/binding", b"")
    assert open_request.call_args.kwargs["request_obj"].full_url == (
        base_url + "/v1/plugins/team/binding"
    )
    assert json.loads(capsys.readouterr().out) == {}
    open_request.reset_mock()
    proof.reset_mock()

    assert modules.cli.run(["--gateway-url", base_url + "/v1/plugins/team", *args]) == 1
    assert json.loads(capsys.readouterr().err)["error_code"] == "invalid_gateway_url"
    proof.assert_not_called()
    open_request.assert_not_called()


def test_cli_trace_uses_shared_proof_for_the_exact_selected_message(
    modules: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Bind the explicit trace route and continuation to the selected caller proof."""

    base_url = "https://gateway.example/agent"
    signer_binding = tmp_path / "signer.json"
    signer_binding.write_text(
        json.dumps(
            {
                "base_url": base_url,
                "owner": {"agent_id": "agent", "context_id": "context"},
                "purpose": "caller",
                "private_key_path": str(tmp_path / "key"),
            }
        )
    )
    signer_binding.chmod(0o600)
    proof = Mock(return_value={})
    open_request = Mock(return_value=b'{"records":[]}')
    monkeypatch.setattr(modules.cli.GatewayClient, "caller_proof_headers", proof)
    monkeypatch.setattr(modules.cli.GatewayClient, "_open_request", open_request)
    handle = "msg_team.AAAAAAAAAAAAAAAA"
    assert (
        modules.cli.run(
            [
                "--signer-binding",
                str(signer_binding),
                "chat",
                "trace",
                "--handle",
                handle,
                "--cursor",
                "next-page",
            ]
        )
        == 0
    )
    target = f"/v1/plugins/team/messages/{handle}/trace?cursor=next-page"
    proof.assert_called_once_with("GET", target, b"")
    assert open_request.call_args.kwargs["request_obj"].full_url == base_url + target
    assert json.loads(capsys.readouterr().out) == {"records": []}


def test_cli_uses_unsigned_loopback_https_proxy_prefix(
    modules: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Allow an HTTPS proxy prefix that resembles an advertised local HTTP plugin route."""

    monkeypatch.delenv("HOUMAO_MANIFEST_PATH", raising=False)
    open_request = Mock(return_value=b"{}")
    monkeypatch.setattr(modules.cli.GatewayClient, "_open_request", open_request)
    base_url = "https://127.0.0.1/v1/plugins/gateway-prefix"

    assert modules.cli.run(["--gateway-url", base_url, "--instance", "team", "binding"]) == 0
    assert open_request.call_args.kwargs["request_obj"].full_url == (
        base_url + "/v1/plugins/team/binding"
    )
    assert json.loads(capsys.readouterr().out) == {}


@pytest.mark.parametrize("instance", ["cccc", "team"])
def test_managed_cli_notice_commands_use_scoped_gateway(
    modules: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    instance: str,
) -> None:
    """Use the commands printed in a notice, then acknowledge the selected body."""

    client = Mock()
    selected = Mock(return_value=client)
    direct = AsyncMock(side_effect=AssertionError("inbox access must not start direct intake"))
    monkeypatch.setattr(modules.cli, "managed_self_gateway_client", selected)
    monkeypatch.setattr(modules.cli, "invoke_direct", direct)
    handle = f"msg_{instance}.example"
    inbox_flags = ["--instance", instance] if instance != "cccc" else []
    reply = [
        "chat",
        "reply",
        "--handle",
        handle,
        "--operation-id",
        "reply-1",
        "--text",
        "Received.",
    ]
    reply_body = {"operation_id": "reply-1", "text": "Received.", "handle": handle}
    cases = [
        (
            [*inbox_flags, "chat", "inbox"],
            "GET",
            "/chat/inbox",
            None,
            {"unread_count": 1, "messages": [{"handle": handle}], "has_more": False},
        ),
        (
            ["chat", "details", "--handle", handle],
            "GET",
            f"/messages/{handle}",
            None,
            {"text": "Read this.", "complete": True},
        ),
        (
            ["chat", "ack", "--handle", handle],
            "POST",
            "/chat/ack",
            {"handle": handle},
            {"event_id": "event-1", "acknowledged": True},
        ),
        (
            reply,
            "POST",
            "/chat/reply",
            reply_body,
            {"event": {"event_id": "reply-event", "reply_to": "event-1"}},
        ),
        (
            reply,
            "POST",
            "/chat/reply",
            reply_body,
            {"event": {"event_id": "reply-event", "reply_to": "event-1"}, "duplicate": True},
        ),
    ]
    for flags, method, path, body, response in cases:
        client.request_plugin_json.reset_mock(return_value=True)
        client.request_plugin_json.return_value = response
        assert modules.cli.run(flags) == 0
        client.request_plugin_json.assert_called_once_with(
            method, f"/v1/plugins/{instance}" + path, body=body
        )
        assert json.loads(capsys.readouterr().out) == response
    assert selected.call_count == len(cases)
    direct.assert_not_awaited()


def test_cli_applies_bounded_paging_to_selected_instance(
    modules: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    """Forward gateway pagination exactly and preserve the returned continuation."""

    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Record the exact URL for each read."""

        requests.append((request.method, request.url.path, dict(request.url.params)))
        return httpx.Response(200, json={"cursor": "next", "complete": False})

    transport = httpx.MockTransport(handler)
    base = ["--gateway-url", "http://127.0.0.1:9000"]
    assert (
        modules.cli.run(
            [
                *base,
                "--instance",
                "team",
                "chat",
                "inbox",
                "--limit",
                "2",
                "--max-bytes",
                "1024",
                "--cursor",
                "list-cursor",
            ],
            transport=transport,
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["cursor"] == "next"
    assert (
        modules.cli.run(
            [
                *base,
                "chat",
                "details",
                "--handle",
                "msg_team.example",
                "--max-bytes",
                "2048",
                "--cursor",
                "body-cursor",
            ],
            transport=transport,
        )
        == 0
    )
    assert requests == [
        (
            "GET",
            "/v1/plugins/team/chat/inbox",
            {"limit": "2", "max_bytes": "1024", "cursor": "list-cursor"},
        ),
        (
            "GET",
            "/v1/plugins/team/messages/msg_team.example",
            {"max_bytes": "2048", "cursor": "body-cursor"},
        ),
    ]


@pytest.mark.parametrize("minimum,expected", [(256, 256), (True, None), (2**30, None)])
def test_cli_reports_only_bounded_inbox_size_hint(
    modules: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    minimum: int | bool,
    expected: int | None,
) -> None:
    """Keep an actionable minimum without exposing uncontrolled error detail."""

    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            422,
            json={
                "detail": {
                    "error_code": "content_limit",
                    "minimum_bytes": minimum,
                    "text": "untrusted message content",
                }
            },
        )
    )
    assert (
        modules.cli.run(
            ["--gateway-url", "http://127.0.0.1:9000", "chat", "inbox", "--max-bytes", "40"],
            transport=transport,
        )
        == 1
    )
    result = json.loads(capsys.readouterr().out)
    assert result["error_code"] == "content_limit"
    assert result.get("minimum_bytes") == expected
    assert "text" not in result


@pytest.mark.parametrize("flags", [["inbox"], ["details", "--handle", "msg_team.example"]])
def test_cli_gateway_inbox_actions_require_gateway_before_direct_profile(
    modules: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
) -> None:
    """A managed inbox command cannot access a direct Actor profile."""

    load = Mock(side_effect=AssertionError("unexpected profile access"))
    monkeypatch.setattr(modules.cli, "_direct_profile", load)
    assert modules.cli.run(["--direct-profile", "/private/profile", "chat", *flags]) == 1
    error = capsys.readouterr().err
    assert json.loads(error)["error_code"] == "gateway_inbox_requires_gateway"
    assert "private" not in error
    load.assert_not_called()


@pytest.mark.parametrize("action", ["peek", "pop", "pop-result"])
def test_cli_retires_managed_queue_commands(
    modules: SimpleNamespace, capsys: pytest.CaptureFixture[str], action: str
) -> None:
    """The removed managed commands fail locally."""

    with pytest.raises(SystemExit) as failure:
        modules.cli.run(["chat", action])
    assert failure.value.code == 2
    assert json.loads(capsys.readouterr().err)["error_code"] == "invalid_usage"


@pytest.mark.parametrize(
    ("flags", "error_code"),
    [
        (["chat", "inbox", "--limit", "0"], "invalid_inbox_limit"),
        (["chat", "inbox", "--max-bytes", "1048577"], "invalid_byte_budget"),
        (["chat", "details", "--handle", "msg_team.example", "--cursor", ""], "invalid_cursor"),
        (["chat", "ack", "--handle", "private-legacy-receipt"], "invalid_message_handle"),
        (
            ["--instance", "team", "chat", "ack", "--handle", "msg_cccc.private"],
            "handle_instance_mismatch",
        ),
    ],
)
def test_cli_rejects_invalid_inbox_arguments_before_transport(
    modules: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
    error_code: str,
) -> None:
    """Keep bounds, instance scope, and malformed handles local."""

    load = Mock(side_effect=AssertionError("unexpected gateway resolution"))
    monkeypatch.setattr(modules.cli, "_bound_client", load)
    assert modules.cli.run(flags) == 1
    error = capsys.readouterr().err
    assert json.loads(error)["error_code"] == error_code and "private" not in error
    load.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [
        ["ack", "--receipt", "private-retired-receipt"],
        ["ack", "--handle", "msg_team.aaa", "--handle", "msg_team.bbb"],
        ["reply", "--event-ref", "private-retired-ref", "--operation-id", "one", "--text", "x"],
    ],
)
def test_cli_rejects_retired_chat_selectors(
    modules: SimpleNamespace, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    """Reject retired and repeated options without exposing their input values."""

    with pytest.raises(SystemExit) as failure:
        modules.cli.run(["chat", *args])
    assert failure.value.code == 2
    error = capsys.readouterr().err
    assert "private" not in error and "msg_team" not in error


def test_cli_ack_loss_preserves_explicit_handle_retry(
    modules: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    """A lost acknowledgment response sends no automatic retry and hides the handle."""

    calls = []

    def lose_response(request: httpx.Request) -> httpx.Response:
        """Simulate the selected gateway receiving one acknowledgement."""

        calls.append(request.url.path)
        raise httpx.ReadError("private-error", request=request)

    result = modules.cli.run(
        [
            "--gateway-url",
            "http://127.0.0.1:9000",
            "chat",
            "ack",
            "--handle",
            "msg_team.private-handle",
        ],
        transport=httpx.MockTransport(lose_response),
    )
    assert result == 1 and calls == ["/v1/plugins/team/chat/ack"]
    error = capsys.readouterr().err
    assert json.loads(error)["error_code"] == "gateway_unavailable"
    assert json.loads(error)["dispatch_outcome"] == "unknown"
    assert "private" not in error


def test_managed_cli_gets_send_token_through_one_selected_client(
    modules: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Discover the token and submit once using the exact same client and instance."""

    client = Mock()
    client.request_plugin_json.side_effect = [{"connection_token": "discovered"}, {"stored": True}]
    resolve = Mock(return_value=client)
    monkeypatch.setattr(modules.cli, "managed_self_gateway_client", resolve)
    assert (
        modules.cli.run(
            [
                "--instance",
                "team",
                "chat",
                "send",
                "--operation-id",
                "send-1",
                "--to",
                "actor-2",
                "--text",
                "Please review.",
            ],
        )
        == 0
    )
    resolve.assert_called_once()
    assert [c.args for c in client.request_plugin_json.call_args_list] == [
        ("GET", "/v1/plugins/team/members"),
        ("POST", "/v1/plugins/team/chat/send"),
    ]
    assert client.request_plugin_json.call_args.kwargs["body"] == {
        "connection_token": "discovered",
        "operation_id": "send-1",
        "to": ["actor-2"],
        "text": "Please review.",
        "mode": "send",
    }
    assert json.loads(capsys.readouterr().out) == {"stored": True}


@pytest.mark.parametrize(
    ("fault", "posts", "code", "outcome"),
    [
        ("forbidden", 0, "gateway_request_failed", "not_sent"),
        ("discovery_lost", 0, "gateway_unavailable", "not_sent"),
        ("malformed_token", 0, "invalid_members_response", "not_sent"),
        ("stale_token", 1, "stale_connection_token", "not_sent"),
        ("lost_mutation", 1, "gateway_unavailable", "unknown"),
    ],
)
def test_gateway_send_preserves_failed_discovery_and_mutation_boundaries(
    modules: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    fault: str,
    posts: int,
    code: str,
    outcome: str | None,
) -> None:
    """Keep the caller's operation ID and never expose a discovered token or resend."""

    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Fail at the requested point in the lookup and send workflow."""

        calls.append(request.method)
        if request.method == "GET":
            assert request.url.path == "/v1/plugins/team/members"
            if fault == "discovery_lost":
                raise httpx.ReadError("private-error", request=request)
            if fault == "forbidden":
                return httpx.Response(403, json={})
            if fault == "malformed_token":
                return httpx.Response(200, json={"connection_token": None})
            return httpx.Response(200, json={"connection_token": "private-token"})
        assert request.url.path == "/v1/plugins/team/chat/send"
        assert json.loads(request.content)["connection_token"] == "private-token"
        if fault == "lost_mutation":
            raise httpx.ReadError("private-error", request=request)
        return httpx.Response(409, json={"detail": {"error_code": "stale_connection_token"}})

    assert (
        modules.cli.run(
            [
                "--gateway-url",
                "http://127.0.0.1:9000",
                "--instance",
                "team",
                "chat",
                "send",
                "--operation-id",
                "send-1",
                "--to",
                "actor-2",
                "--text",
                "Please review.",
            ],
            transport=httpx.MockTransport(handler),
        )
        == 1
    )
    captured = capsys.readouterr()
    output = captured.out or captured.err
    error = json.loads(output)
    assert calls == ["GET", *(["POST"] if posts else [])]
    assert error["error_code"] == code and error["operation_id"] == "send-1"
    assert error.get("dispatch_outcome") == outcome
    assert "private" not in output


def test_cli_retains_safe_uncertainty_and_caller_operation_id(
    modules: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    """Expose reconciliation data while excluding raw provider diagnostic content."""

    def handler(_request: httpx.Request) -> httpx.Response:
        """Return the gateway's normal structured uncertain response."""

        return httpx.Response(
            503,
            json={
                "detail": {
                    "error_code": "provider_unavailable",
                    "retryable": True,
                    "dispatch_outcome": "unknown",
                    "message": "private-diagnostic-value",
                    "token": "private-secret-value",
                }
            },
        )

    result = modules.cli.run(
        [
            "--gateway-url",
            "http://127.0.0.1:9000",
            "chat",
            "send",
            "--connection-token",
            "connection",
            "--operation-id",
            "operation-1",
            "--to",
            "actor-2",
            "--text",
            "hello",
        ],
        transport=httpx.MockTransport(handler),
    )
    output = capsys.readouterr().out
    assert result == 1
    failure = json.loads(output)
    assert failure["error_code"] == "provider_unavailable" and failure["status"] == 503
    assert failure["retryable"] is False and failure["dispatch_outcome"] == "unknown"
    assert failure["operation_id"] == "operation-1" and "connection_token" not in failure
    assert failure["recovery"]["action"] == "reconcile"
    assert "private" not in output


def test_cli_connection_loss_is_uncertain_without_new_operation(
    modules: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed outgoing mutation keeps its caller correlation identity visible."""

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        """Fail a single actual HTTP request after possible upstream acceptance."""

        nonlocal calls
        calls += 1
        raise httpx.ReadError("private-provider-error", request=request)

    result = modules.cli.run(
        [
            "--gateway-url",
            "http://127.0.0.1:9000",
            "chat",
            "send",
            "--connection-token",
            "connection",
            "--operation-id",
            "operation-1",
            "--to",
            "actor-2",
            "--text",
            "hello",
        ],
        transport=httpx.MockTransport(handler),
    )
    error = json.loads(capsys.readouterr().err)
    assert result == 1 and calls == 1
    assert error["dispatch_outcome"] == "unknown"
    assert error["operation_id"] == "operation-1"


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
    ("arguments", "method", "path", "body"),
    [
        (["cursor"], "GET", "/mail/cursor", {}),
        (["status"], "GET", "/mail/status", {}),
        (
            ["peek", "--limit", "200", "--max-bytes", "1048576"],
            "GET",
            "/mail/peek",
            {"limit": "200", "max_bytes": "1048576"},
        ),
        (
            [
                "send",
                "--binding-id",
                "binding",
                "--operation-id",
                "send-1",
                "--to",
                "receiver",
                "--text",
                "deferred",
            ],
            "POST",
            "/mail/send",
            {
                "expected_binding_id": "binding",
                "operation_id": "send-1",
                "to": ["receiver"],
                "text": "deferred",
            },
        ),
        (
            [
                "reply",
                "--binding-id",
                "binding",
                "--operation-id",
                "reply-1",
                "--event-ref",
                "event-ref",
                "--text",
                "deferred reply",
            ],
            "POST",
            "/mail/reply",
            {
                "expected_binding_id": "binding",
                "operation_id": "reply-1",
                "event_ref": "event-ref",
                "text": "deferred reply",
            },
        ),
        (
            [
                "read",
                "--binding-id",
                "binding",
                "--operation-id",
                "read-1",
                "--expected-cursor",
                "cursor-ref",
            ],
            "POST",
            "/mail/read",
            {
                "expected_binding_id": "binding",
                "operation_id": "read-1",
                "expected_cursor": "cursor-ref",
            },
        ),
        (
            ["reads", "--operation-id", "read-1", "--read-ref", "scoped-ref"],
            "GET",
            "/mail/reads/read-1",
            {"read_ref": "scoped-ref"},
        ),
    ],
)
def test_cli_mail_wire_is_explicit_and_credential_free(
    modules: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    method: str,
    path: str,
    body: dict[str, Any],
) -> None:
    """Match the public Mail routes without hidden modes, reads, or operation IDs."""

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Observe one actual CLI request without a provider connection."""

        requests.append(request)
        return httpx.Response(200, json={"outcome": "empty"})

    assert (
        modules.cli.run(
            ["--gateway-url", "http://127.0.0.1:9000", "mail", *arguments],
            transport=httpx.MockTransport(handler),
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == {"outcome": "empty"}
    assert len(requests) == 1
    request = requests[0]
    assert request.method == method
    assert request.url.path == "/v1/plugins/cccc" + path
    assert (dict(request.url.params) if method == "GET" else json.loads(request.content)) == body
    assert "authorization" not in request.headers


def test_cli_mail_read_loss_preserves_reconciliation_identity(
    modules: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A possibly consumed batch remains unknown under the caller's original identity."""

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Drop the only consuming request's reply."""

        requests.append(request)
        raise httpx.ReadError("private-upstream-diagnostic", request=request)

    assert (
        modules.cli.run(
            [
                "--gateway-url",
                "http://127.0.0.1:9000",
                "mail",
                "read",
                "--binding-id",
                "binding",
                "--operation-id",
                "caller-read-1",
                "--expected-cursor",
                "scoped-cursor",
            ],
            transport=httpx.MockTransport(handler),
        )
        == 1
    )
    result = json.loads(capsys.readouterr().err)
    assert len(requests) == 1
    assert result["outcome"] == "unknown"
    assert result["operation_id"] == "caller-read-1"
    assert result["expected_binding_id"] == "binding"
    assert "private" not in json.dumps(result)


def test_unavailable_read_receipt_keeps_original_consumption_unknown(
    modules: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Failure to inspect a receipt never establishes that its earlier read failed."""

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Make non-consuming receipt inspection unavailable."""

        requests.append(request)
        raise httpx.ConnectError("private-detail", request=request)

    assert (
        modules.cli.run(
            [
                "--gateway-url",
                "http://127.0.0.1:9000",
                "mail",
                "reads",
                "--operation-id",
                "original-read",
            ],
            transport=httpx.MockTransport(handler),
        )
        == 1
    )
    result = json.loads(capsys.readouterr().err)
    assert result["outcome"] == "unknown"
    assert result["operation_id"] == "original-read"
    assert len(requests) == 1 and requests[0].method == "GET"


@pytest.mark.parametrize("response", [b'{"incomplete":', b"[]", b"x" * 1048577])
def test_invalid_consuming_read_reply_preserves_original_reconciliation_identity(
    modules: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    response: bytes,
) -> None:
    """A malformed or oversized successful reply cannot erase a possibly committed read."""

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Return an invalid response after the gateway may have consumed the batch."""

        requests.append(request)
        return httpx.Response(200, content=response)

    assert (
        modules.cli.run(
            [
                "--gateway-url",
                "http://127.0.0.1:9000",
                "mail",
                "read",
                "--binding-id",
                "binding",
                "--operation-id",
                "original-read",
                "--expected-cursor",
                "scoped-cursor",
            ],
            transport=httpx.MockTransport(handler),
        )
        == 1
    )
    result = json.loads(capsys.readouterr().err)
    assert result["error_code"] == "gateway_response_invalid"
    assert result["outcome"] == result["dispatch_outcome"] == "unknown"
    assert result["operation_id"] == "original-read"
    assert result["expected_binding_id"] == "binding"
    assert len(requests) == 1


@pytest.mark.parametrize("status", [408, 500, 502, 503])
def test_unstructured_consuming_read_http_failure_remains_unknown(
    modules: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    status: int,
) -> None:
    """A server/proxy error without authoritative outcome cannot imply no consumption."""

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Return a non-JSON error after possible committed consumption."""

        requests.append(request)
        return httpx.Response(status, content=b"private non-JSON upstream diagnostic")

    assert (
        modules.cli.run(
            [
                "--gateway-url",
                "http://127.0.0.1:9000",
                "mail",
                "read",
                "--binding-id",
                "binding",
                "--operation-id",
                "original-read",
                "--expected-cursor",
                "scoped-cursor",
            ],
            transport=httpx.MockTransport(handler),
        )
        == 1
    )
    result = json.loads(capsys.readouterr().out)
    assert result["outcome"] == result["dispatch_outcome"] == "unknown"
    assert result["operation_id"] == "original-read"
    assert result["expected_binding_id"] == "binding"
    assert "private" not in json.dumps(result)
    assert len(requests) == 1


@pytest.mark.parametrize(
    "bounds",
    [["--limit", "201"], ["--limit", "0"], ["--max-bytes", "1048577"], ["--max-bytes", "1023"]],
)
def test_cli_rejects_unqualified_mail_bounds_before_http(
    modules: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    bounds: list[str],
) -> None:
    """Oversized Mail requests fail before issuing any service operation."""

    def handler(_request: httpx.Request) -> httpx.Response:
        """Reject accidental HTTP activity from invalid CLI limits."""

        raise AssertionError("Unqualified Mail budget reached HTTP")

    assert (
        modules.cli.run(
            ["--gateway-url", "http://127.0.0.1:9000", "mail", "peek", *bounds],
            transport=httpx.MockTransport(handler),
        )
        == 1
    )
    assert json.loads(capsys.readouterr().err) == {"error_code": "cccc_cli_failed"}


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


def test_managed_reply_routes_by_short_handle_and_keeps_gateway_error(
    modules: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Resolve the nondefault instance and retain the stale handle diagnostic."""

    client = Mock()
    client.request_plugin_json.side_effect = modules.cli.GatewayHttpError(
        method="POST",
        url="/v1/plugins/team/chat/reply",
        status_code=409,
        detail=json.dumps({"error_code": "message_handle_stale"}),
    )
    select = Mock(return_value=client)
    direct = AsyncMock(side_effect=AssertionError("a gateway result cannot switch backend"))
    monkeypatch.setattr(modules.cli, "managed_self_gateway_client", select)
    monkeypatch.setattr(modules.cli, "invoke_direct", direct)
    args = [
        "chat",
        "reply",
        "--handle",
        "msg_team.example",
        "--operation-id",
        "reply-1",
        "--text",
        "ok",
    ]

    assert modules.cli.run(args) == 1
    select.assert_called_once_with(base_url=None, timeout_seconds=30.0)
    client.request_plugin_json.assert_called_once_with(
        "POST",
        "/v1/plugins/team/chat/reply",
        body={"handle": "msg_team.example", "operation_id": "reply-1", "text": "ok"},
    )
    result = json.loads(capsys.readouterr().out)
    assert result["error_code"] == "message_handle_stale"
    assert result["operation_id"] == "reply-1"
    assert "history" in result["guidance"]
    direct.assert_not_awaited()
    select.reset_mock()

    assert modules.cli.run(["--instance", "other", *args]) == 1
    assert json.loads(capsys.readouterr().err)["error_code"] == "handle_instance_mismatch"
    select.assert_not_called()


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


def test_cli_gateway_members_asserts_selected_group(
    modules: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    """Send only the optional assertion and keep mismatch diagnostics fixed."""

    requests: list[httpx.Request] = []
    members = {"members": [{"id": "actor-1"}], "connection_token": "connection"}

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.params.get("expected_group_id") == "private-group":
            return httpx.Response(409, json={"detail": {"error_code": "group_conflict"}})
        return httpx.Response(200, json=members)

    transport = httpx.MockTransport(handler)
    args = ["--gateway-url", "http://127.0.0.1:9000", "--instance", "team", "members"]
    for optional in ([], ["--group", "group-1"]):
        assert modules.cli.run([*args, *optional], transport=transport) == 0
        assert json.loads(capsys.readouterr().out) == members
    assert dict(requests[0].url.params) == {}
    assert dict(requests[1].url.params) == {"expected_group_id": "group-1"}
    assert all(request.url.path == "/v1/plugins/team/members" for request in requests)

    assert modules.cli.run([*args, "--group", "private-group"], transport=transport) == 1
    output = capsys.readouterr().out
    assert "private-group" not in output
    assert json.loads(output) == {
        "error_code": "group_conflict",
        "status": 409,
        "guidance": "Select the intended Group with --gateway-url and --instance.",
    }


@pytest.mark.parametrize(
    "assertion",
    [
        ["--group", ""],
        ["--group", "private-group\n"],
        ["--group", "x" * 257],
        ["--group", "private-group", "--group", "group-1"],
    ],
)
def test_cli_rejects_malformed_group_before_connection(
    modules: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    assertion: list[str],
) -> None:
    """Reject malformed or repeated assertions for each connection mode."""

    selected = Mock(side_effect=AssertionError("invalid Group must not select a connection"))
    monkeypatch.setattr(modules.cli, "_bound_client", selected)
    monkeypatch.setattr(modules.cli, "_direct_profile", selected)
    for mode in ([], ["--direct-profile", "/private/profile.json"]):
        assert modules.cli.run([*mode, "members", *assertion]) == 1
        output = capsys.readouterr().err
        assert "private" not in output
        assert json.loads(output)["error_code"] == "invalid_group_assertion"
    selected.assert_not_called()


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
