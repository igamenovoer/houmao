"""Exercise service authentication independently of the native coordinator."""

from __future__ import annotations

import asyncio
import json
import secrets
from pathlib import Path
from typing import Any

import httpx
import pytest

from houmao_cccc import configuration as conf, service_auth as auth, server
from houmao_cccc.client import ProviderClient
from houmao_cccc.coordinator import Coordinator
from houmao_cccc.service_config import Binding, ServiceConfig

API = auth.API_PATH
BASE = "http://127.0.0.1:8850"
BINDING = dict(
    binding_id="b",
    agent_id="a",
    group_id="g",
    group_generation="gg",
    actor_id="actor",
    actor_generation="ag",
)


class FakeCoordinator(Coordinator):
    """Use real authorization with a synthetic native boundary."""

    def __init__(self, config: ServiceConfig) -> None:
        """Capture calls and lease retirements."""
        super().__init__(config)
        self.m_calls: list[Any] = []
        self.m_revoked: list[str] = []

    async def resolve_binding(self, value: dict[str, Any]) -> Binding:
        """Stand in for private IPC while testing HTTP."""
        return Binding.model_validate(value)

    async def binding_boundary(self, binding: Binding) -> str:
        """Expose a deterministic first observation boundary."""
        return "initial"

    async def revoke(self, enrollment_id: str) -> None:
        """Retire leases and track affected enrollments."""
        self.m_revoked.append(enrollment_id)
        await super().revoke(enrollment_id)

    async def request(self, client: Any, operation: str, args: Any) -> dict[str, Any]:
        """Return only the enrolled registration."""
        self.m_calls.append((client, operation, args))
        return {"protocol_version": 2, **client.binding.model_dump()}


def key() -> str:
    """Create an ephemeral signer."""
    return auth.encode(secrets.token_bytes(32))


def http_client(app: Any) -> httpx.AsyncClient:
    """Connect to the selected ASGI listener."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE)


async def change(app: Any, method: str, path: str, data: Any = None) -> dict[str, Any]:
    """Apply one open resource decision through the running service."""
    async with http_client(app) as http:
        revision = (await http.get(API + "/admin/status")).json()["revision"]
        response = await http.request(
            method, API + "/admin" + path, params={"expected_revision": revision}, json=data
        )
        assert response.status_code == 200, response.text
        return response.json()


def enrollment(signer: str, **overrides: Any) -> dict[str, Any]:
    """Construct a public enrollment request."""
    return {
        **dict(
            enrollment_id="e",
            principal_id="p",
            client_type="standalone",
            binding_id="b",
            public_key=auth.openssh(auth.public_key(signer)),
            actions=["binding", "chat.send"],
        ),
        **overrides,
    }


def provider(app: Any, signer: str, enrollment_id: str = "e") -> ProviderClient:
    """Pin one client to its own enrollment and the selected gateway."""
    store = app.state.coordinator.store
    configuration = conf.CcccConfiguration(
        endpoint=BASE,
        service_id=store.service_id,
        **{k: v for k, v in BINDING.items() if k != "agent_id"},
    )
    credential = {
        **BINDING,
        "endpoint": BASE,
        "service_id": store.service_id,
        "enrollment_id": enrollment_id,
        "private_key": signer,
        "server_public_key": store.service_public_key,
    }
    return ProviderClient.from_config(
        configuration,
        conf.validate_credentials(configuration, "a", credential),
        transport=httpx.ASGITransport(app=app),
    )


@pytest.fixture
def setup(tmp_path: Path) -> Any:
    """Provision public records through the open admin API."""
    home = tmp_path / "native"
    home.mkdir()
    config = ServiceConfig(cccc_home=home, state_dir=tmp_path / "state")
    app = server.create_app(config, FakeCoordinator)
    signer = key()
    asyncio.run(app.state.coordinator.start())
    try:
        asyncio.run(change(app, "POST", "/bindings", BINDING))
        asyncio.run(change(app, "POST", "/clients", enrollment(signer)))
        yield app, provider(app, signer), config, signer, auth
    finally:
        asyncio.run(app.state.coordinator.close())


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
        await change(app, "DELETE", "/clients/e")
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
    credential["server_public_key"] = auth.public_key(key())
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
            await change(app, "DELETE", "/bindings/b")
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
        replacement = key()
        await change(
            app, "PUT", "/clients/e/key", {"public_key": auth.openssh(auth.public_key(replacement))}
        )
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

    async def run() -> None:
        with pytest.raises(Exception) as error:
            await selected.request(
                "mail.recover", {"operation_id": "prior", "expected_cursor": "cursor"}
            )
        assert error.value.status_code == 403
        assert not app.state.coordinator.m_calls
        signer = key()
        await change(
            app,
            "POST",
            "/clients",
            enrollment(
                signer, enrollment_id="op", client_type="operator", actions=["mail.recover"]
            ),
        )
        operator = provider(app, signer, "op")
        await operator.request(
            "mail.recover", {"operation_id": "prior", "expected_cursor": "cursor"}
        )
        assert app.state.coordinator.m_calls[0][0].client_type == "operator"
        await operator.aclose()
        await selected.aclose()

    asyncio.run(run())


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

    async def run() -> None:
        """Retire the proof by changing exactly one signed or server-bound fact."""
        raw = b'{"operation":"binding","arguments":{}}'
        route = auth.API_PATH + "/rpc"
        proof = await selected._proof("POST", route, "", raw)
        target = app
        if reason == "expired":
            now = auth.time.time()
            monkeypatch.setattr(auth.time, "time", lambda: now + 60)
        elif reason == "query":
            route += "?admin=1"
        elif reason == "restart":
            target = server.create_app(path, FakeCoordinator)
        else:
            await change(app, "PUT", "/clients/e/permissions", {"actions": ["binding", "members"]})
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=target), base_url="http://127.0.0.1:8850"
        ) as http:
            response = await http.post(route, content=raw, headers=proof)
            assert response.status_code == 401
        assert not target.state.coordinator.m_calls
        await selected.aclose()

    asyncio.run(run())
