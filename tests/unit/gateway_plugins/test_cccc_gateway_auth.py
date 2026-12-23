"""Exercise service authentication independently of the native coordinator."""

from __future__ import annotations

import asyncio
import importlib
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SOURCE = Path(__file__).resolve().parents[3] / "packages/houmao-cccc/src"


class FakeCoordinator:
    """Record authorized calls without exposing native mutation paths."""

    def __init__(self, config: Any) -> None:
        self.m_calls: list[Any] = []
        self.m_revoked: list[str] = []

    async def start(self) -> None:
        """Start no subprocesses."""

    async def close(self) -> None:
        """Release no native resources."""

    async def revoke(self, enrollment_id: str) -> None:
        """Capture lease revocations."""

        self.m_revoked.append(enrollment_id)

    async def request(self, client: Any, operation: str, args: Any) -> dict[str, Any]:
        """Return only the enrolled registration."""

        self.m_calls.append((client, operation, args))
        return {
            "protocol_version": 2,
            "group_id": client.binding.group_id,
            "actor_id": client.binding.actor_id,
            "actor_generation": client.binding.actor_generation,
        }


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Create private service and independently pinned client credentials."""

    monkeypatch.syspath_prepend(str(SOURCE))
    auth = importlib.import_module("houmao_cccc.service_auth")
    server = importlib.import_module("houmao_cccc.server")
    conf = importlib.import_module("houmao_cccc.configuration")
    client = importlib.import_module("houmao_cccc.client")
    server_key = auth.encode(Ed25519PrivateKey.generate().private_bytes_raw())
    client_key = auth.encode(Ed25519PrivateKey.generate().private_bytes_raw())
    binding = {
        "binding_id": "b",
        "agent_id": "a",
        "group_id": "g",
        "group_generation": "gg",
        "actor_id": "actor",
        "actor_generation": "ag",
    }
    value = {
        "service_id": "service",
        "private_key": server_key,
        "cccc_home": str(tmp_path / "cccc"),
        "state_dir": str(tmp_path / "state"),
        "bindings": [binding],
        "enrollments": [
            {
                "enrollment_id": "e",
                "principal_id": "p",
                "client_type": "standalone",
                "binding_id": "b",
                "public_key": auth.public_key(client_key),
                "actions": ["binding", "chat.send", "lease.acquire"],
            }
        ],
    }
    path = tmp_path / "service.json"
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    configuration = conf.CcccConfiguration(
        endpoint="http://127.0.0.1:8850",
        service_id="service",
        binding_id="b",
        group_generation="gg",
        group_id="g",
        actor_id="actor",
        actor_generation="ag",
    )
    credential = {
        "agent_id": "a",
        "endpoint": configuration.endpoint,
        "group_id": "g",
        "group_generation": "gg",
        "actor_id": "actor",
        "actor_generation": "ag",
        "binding_id": "b",
        "service_id": "service",
        "enrollment_id": "e",
        "private_key": client_key,
        "server_public_key": auth.public_key(server_key),
    }
    app = server.create_app(path, FakeCoordinator)
    selected = client.ProviderClient.from_config(
        configuration,
        conf.validate_credentials(configuration, "a", credential),
        transport=httpx.ASGITransport(app=app),
    )
    return app, selected, path, value, auth


def test_signed_request_uses_server_binding(setup: Any) -> None:
    """The enrolled credential establishes the sender."""

    app, selected, *_ = setup

    async def run() -> None:
        result = await selected.verify_binding()
        assert result.actor_id == "actor"
        assert app.state.coordinator.m_calls[0][0].principal_id == "p"
        await selected.aclose()

    asyncio.run(run())


def test_permission_and_client_type_are_both_required(setup: Any) -> None:
    """A valid key cannot acquire managed notification authority."""

    app, selected, *_ = setup

    async def run() -> None:
        for operation in ("capabilities", "lease.acquire"):
            with pytest.raises(Exception) as error:
                await selected.request(operation)
            assert error.value.status_code == 403
        assert not app.state.coordinator.m_calls
        await selected.aclose()

    asyncio.run(run())


def test_revoke_key_blocks_existing_client(setup: Any) -> None:
    """Revocation becomes effective without restarting the service."""

    app, selected, path, value, _ = setup

    async def run() -> None:
        await selected.request("binding")
        value["enrollments"][0]["revoked"] = True
        path.write_text(json.dumps(value))
        with pytest.raises(Exception) as error:
            await selected.request("binding")
        assert error.value.status_code == 401
        assert app.state.coordinator.m_revoked == ["e"]
        assert len(app.state.coordinator.m_calls) == 1
        await selected.aclose()

    asyncio.run(run())


def test_proof_is_single_use_and_binds_body(setup: Any) -> None:
    """Replay and a changed payload fail before coordinator access."""

    app, selected, _, _, auth = setup

    async def run() -> None:
        raw = b'{"operation":"binding","arguments":{}}'
        proof = await selected._proof("POST", auth.API_PATH + "/rpc", "", raw)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8850"
        ) as http:
            first = await http.post(auth.API_PATH + "/rpc", content=raw, headers=proof)
            assert first.status_code == 200
            replay = await http.post(auth.API_PATH + "/rpc", content=raw, headers=proof)
            assert replay.status_code == 401
            altered = await selected._proof("POST", auth.API_PATH + "/rpc", "", raw)
            assert (
                await http.post(auth.API_PATH + "/rpc", content=raw + b" ", headers=altered)
            ).status_code == 401
        assert len(app.state.coordinator.m_calls) == 1
        await selected.aclose()

    asyncio.run(run())


def test_client_rejects_unpinned_server(setup: Any) -> None:
    """A reachable service cannot impersonate a pinned installation."""

    app, selected, _, _, auth = setup
    credential = json.loads(selected.m_token)
    credential["server_public_key"] = auth.public_key(
        auth.encode(Ed25519PrivateKey.generate().private_bytes_raw())
    )
    selected.m_token = json.dumps(credential)

    async def run() -> None:
        with pytest.raises(Exception) as error:
            await selected.request("binding")
        assert error.value.code == "service_identity_mismatch"
        assert not app.state.coordinator.m_calls
        await selected.aclose()

    asyncio.run(run())


def test_unsigned_and_empty_registry_never_authorize(setup: Any) -> None:
    """Loopback and an empty registry do not establish a client identity."""

    app, selected, path, value, auth = setup

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8850"
        ) as http:
            response = await http.post(
                auth.API_PATH + "/rpc",
                json={"operation": "chat.send", "arguments": {"text": "private"}},
            )
            assert response.status_code == 401
            value["enrollments"] = []
            path.write_text(json.dumps(value))
            with pytest.raises(Exception) as error:
                await selected.request("binding")
            assert error.value.status_code == 401
        assert not app.state.coordinator.m_calls
        await selected.aclose()

    asyncio.run(run())


def test_rotating_enrollment_retires_old_proofs(setup: Any) -> None:
    """A proof signed by a replaced key cannot authorize the existing binding."""

    app, selected, path, value, auth = setup

    async def run() -> None:
        raw = b'{"operation":"binding","arguments":{}}'
        proof = await selected._proof("POST", auth.API_PATH + "/rpc", "", raw)
        replacement = auth.encode(Ed25519PrivateKey.generate().private_bytes_raw())
        value["enrollments"][0]["public_key"] = auth.public_key(replacement)
        path.write_text(json.dumps(value))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8850"
        ) as http:
            assert (
                await http.post(auth.API_PATH + "/rpc", content=raw, headers=proof)
            ).status_code == 401
        credential = json.loads(selected.m_token)
        credential["private_key"] = replacement
        selected.m_token = json.dumps(credential)
        assert (await selected.request("binding"))["actor_id"] == "actor"
        assert app.state.coordinator.m_revoked == ["e"]
        await selected.aclose()

    asyncio.run(run())


def test_changed_binding_claim_fails_before_native_access(setup: Any) -> None:
    """Editing client selection cannot change the enrolled owner or registration."""

    app, selected, *_ = setup
    selected.m_configuration = selected.m_configuration.model_copy(update={"binding_id": "foreign"})

    async def run() -> None:
        with pytest.raises(Exception) as error:
            await selected.request("binding")
        assert error.value.status_code == 401
        assert not app.state.coordinator.m_calls
        await selected.aclose()

    asyncio.run(run())


def test_operator_recovery_requires_separate_client_type(setup: Any) -> None:
    """Granting a profile an action does not turn it into a recovery operator."""

    app, selected, path, value, _ = setup
    value["enrollments"][0]["actions"].append("mail.recover")
    path.write_text(json.dumps(value))

    async def run() -> None:
        with pytest.raises(Exception) as error:
            await selected.request(
                "mail.recover", {"operation_id": "prior", "expected_cursor": "cursor"}
            )
        assert error.value.status_code == 403
        assert not app.state.coordinator.m_calls
        value["enrollments"][0]["client_type"] = "operator"
        path.write_text(json.dumps(value))
        await selected.request(
            "mail.recover", {"operation_id": "prior", "expected_cursor": "cursor"}
        )
        assert app.state.coordinator.m_calls[0][0].client_type == "operator"
        await selected.aclose()

    asyncio.run(run())


def test_local_enrollment_writes_private_credential(setup: Any, tmp_path: Path) -> None:
    """Owner-local provisioning creates a distinct key without exposing it on stdout."""

    _, _, path, _, _ = setup
    from houmao_cccc.service_operator import enroll, revoke, rotate
    from houmao_cccc.service_config import ServiceConfig

    output = tmp_path / "enrolled.json"
    enroll(
        path, "new-client", "b", "p2", "standalone", ["binding"], "http://127.0.0.1:8850", output
    )
    assert output.stat().st_mode & 0o077 == 0
    credential = json.loads(output.read_text())
    assert credential["enrollment_id"] == "new-client"
    assert len(ServiceConfig.from_file(path).enrollments) == 2
    before = ServiceConfig.from_file(path).enrollments[-1]
    rotated = tmp_path / "replacement.json"
    rotate(path, "new-client", credential["endpoint"], rotated)
    after = ServiceConfig.from_file(path).enrollments[-1]
    assert before.public_key != after.public_key
    assert before.model_copy(update={"public_key": after.public_key}) == after
    assert json.loads(rotated.read_text())["private_key"] != credential["private_key"]
    revoke(path, "new-client")
    with pytest.raises(ValueError):
        rotate(path, "new-client", credential["endpoint"], tmp_path / "revoked.json")
    assert ServiceConfig.from_file(path).enrollments[-1].revoked


def test_operator_recovery_command_uses_original_operation(
    setup: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The operator command submits a single scoped recovery request."""

    app, selected, *_ = setup
    import houmao_cccc.server as server
    import houmao_cccc.direct as direct

    class OperatorClient:
        """Capture the explicit recovery request without a native daemon."""

        async def verify_binding(self) -> None:
            """Check scope before requesting recovery."""

        async def request(self, operation: str, arguments: Any) -> dict[str, Any]:
            """Require the exact original operation and observed boundary."""
            assert operation == "mail.recover"
            assert arguments == {"operation_id": "original-read", "expected_cursor": "current"}
            return {"released": True, "outcome": "unknown"}

        async def aclose(self) -> None:
            """Close the operator client."""

    monkeypatch.setattr(
        direct,
        "load_profile",
        lambda name, timeout: (selected.m_configuration, selected.m_token, Path("unused")),
    )
    monkeypatch.setattr(
        type(selected), "from_credentials", lambda *args: OperatorClient(), raising=False
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "houmao-cccc-gateway",
            "--recover",
            "original-read",
            "--profile",
            "recovery",
            "--expected-cursor",
            "current",
        ],
    )
    server.main()
    assert json.loads(capsys.readouterr().out) == {"released": True, "outcome": "unknown"}


@pytest.mark.parametrize("reason", ["expired", "query", "restart", "action-change"])
def test_proof_deadline_and_target_scope(
    setup: Any, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    """Reject stale generations of an otherwise correctly signed request."""
    app, selected, path, value, auth = setup
    server = importlib.import_module("houmao_cccc.server")

    async def run() -> None:
        """Retire the proof by changing exactly one signed or server-bound fact."""
        raw = b'{"operation":"binding","arguments":{}}'
        route = auth.API_PATH + "/rpc"
        proof = await selected._proof("POST", route, "", raw)
        target = app
        if reason == "expired":
            now = server.time.time()
            monkeypatch.setattr(server.time, "time", lambda: now + 60)
        elif reason == "query":
            route += "?admin=1"
        elif reason == "restart":
            target = server.create_app(path, FakeCoordinator)
        else:
            value["enrollments"][0]["actions"].append("members")
            path.write_text(json.dumps(value))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=target), base_url="http://127.0.0.1:8850"
        ) as http:
            response = await http.post(route, content=raw, headers=proof)
            assert response.status_code == 401
        assert not target.state.coordinator.m_calls
        await selected.aclose()

    asyncio.run(run())
