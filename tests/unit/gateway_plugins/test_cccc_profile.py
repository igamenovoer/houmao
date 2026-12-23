"""Exercise explicit standalone selection and shared-service message projections."""

import asyncio
import json
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def profile_modules(monkeypatch):
    """Load the optional distribution without requiring installed metadata."""
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "packages/houmao-cccc/src")
    )
    return SimpleNamespace(
        direct=import_module("houmao_cccc.direct"), cli=import_module("houmao_cccc.cli")
    )


def test_profile_help_without_configuration(profile_modules):
    """Both help levels explain explicit profile use before credentials exist."""
    with pytest.raises(SystemExit) as error:
        profile_modules.cli.run(["chat", "--help"])
    assert error.value.code == 0


def test_legacy_profile_rejected_without_secret_echo(profile_modules, capsys):
    """The old direct selector cannot invoke a provider or reveal its argument."""
    with pytest.raises(SystemExit) as error:
        profile_modules.cli.run(["--direct-profile", "/secret/marker", "chat", "inbox"])
    assert error.value.code == 2
    output = capsys.readouterr().err
    assert "marker" not in output
    assert "--profile" in output


def test_profile_does_not_depend_on_managed_owner(profile_modules, tmp_path, monkeypatch):
    """A named private profile selects its enrolled owner without a runtime."""
    source = tmp_path / "researcher.json"
    source.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "agent_id": "owner",
                "endpoint": "http://127.0.0.1:8848",
                "service_id": "service",
                "binding_id": "binding",
                "group_id": "g",
                "group_generation": "gg",
                "actor_id": "a",
                "actor_generation": "gen",
                "credential_ref": str(tmp_path / "key.json"),
            }
        )
    )
    source.chmod(0o600)
    key = tmp_path / "key.json"
    key.write_text("{}")
    key.chmod(0o600)
    monkeypatch.setenv("HOUMAO_CCCC_PROFILE_DIR", str(tmp_path))
    monkeypatch.setenv("HOUMAO_MANIFEST_PATH", "/does/not/exist")
    monkeypatch.setattr(
        profile_modules.direct, "validate_credentials", lambda config, owner, credential: owner
    )
    _, credential, selected = profile_modules.direct.load_profile("researcher", 10)
    assert credential == "owner"
    assert selected == source
    with pytest.raises(ValueError):
        profile_modules.direct.load_profile("../researcher", 10)


def test_profile_mutations_and_exact_body_without_notice_lease(profile_modules, monkeypatch):
    """Server handles survive invocations and explicit reads preserve original bytes."""
    calls = []

    class Client:
        @classmethod
        def from_config(cls, *args, **kwargs):
            return cls()

        async def verify_binding(self):
            return SimpleNamespace(model_dump=lambda **_: {"actor_id": "a"})

        async def capabilities(self):
            return {
                "operations": ["chat.handle", "chat.send", "chat.inbox.details", "chat.inbox.ack"]
            }

        async def request(self, operation, args):
            calls.append((operation, dict(args)))
            if operation == "chat.handle":
                return {"handle": "msg_profile.test"} if "event_id" in args else {"event_id": "e1"}
            if operation == "chat.send":
                return {"stored": True, "event": {"id": "e1", "data": {"text": "private"}}}
            if operation == "chat.inbox.details":
                return {
                    "event_id": "e1",
                    "sender": "a",
                    "timestamp": "now",
                    "mode": "send",
                    "body_bytes": 5,
                    "text": "a\r\nb\n",
                    "reply_to": None,
                    "cursor": None,
                    "complete": True,
                    "receipt": None,
                }
            if operation == "chat.inbox.ack":
                return {"event_id": "e1", "acknowledged": True}
            raise AssertionError(operation)

        async def aclose(self):
            pass

    monkeypatch.setattr(profile_modules.direct, "ProviderClient", Client)
    config = SimpleNamespace(max_response_bytes=65536)

    async def exercise():
        result = await profile_modules.direct.invoke_profile(
            config,
            "credential",
            "chat.send",
            {"to": ["b"], "text": "private", "operation_id": "op", "mode": "send"},
        )
        assert result == {"status": "stored", "operation_id": "op", "handle": "msg_profile.test"}
        body = await profile_modules.direct.invoke_profile(
            config, "credential", "chat.get-body", {"handle": result["handle"]}
        )
        assert body == {"body": "a\r\nb\n"}
        ack = await profile_modules.direct.invoke_profile(
            config, "credential", "chat.mark-read", {"handle": result["handle"]}
        )
        assert ack == {"status": "read", "handle": result["handle"]}

    asyncio.run(exercise())
    assert all(not op.startswith("lease.") for op, _ in calls)


def test_profile_operation_journal_records_digest_only(profile_modules, tmp_path):
    """An uncertain write retains an ID without storing content or changing input."""
    source = tmp_path / "researcher.json"
    args = {"operation_id": "operation", "text": "private-body", "to": ["peer"]}
    profile_modules.cli._reserve_operation(source, "chat.send", args)
    profile_modules.cli._reserve_operation(source, "chat.send", args)
    target = tmp_path / ".operations/researcher.sqlite3"
    assert b"private-body" not in target.read_bytes()
    with pytest.raises(profile_modules.direct.ProviderError) as error:
        profile_modules.cli._reserve_operation(source, "chat.send", {**args, "text": "changed"})
    assert error.value.code == "operation_conflict"


def test_plugin_refuses_anonymous_host_admission(profile_modules):
    """Open host policy cannot lend a CCCC client identity to anonymous callers."""
    from houmao_cccc.plugin import CcccPlugin
    from starlette.requests import Request
    from fastapi import HTTPException
    from houmao.gateway.authorization_models import (
        AuthorizationActor,
        AuthorizationDecision,
        Permission,
    )
    from houmao.gateway.access_models import GatewayOwner, GatewayTarget

    request = Request({"type": "http", "query_string": b""})
    request.state.gateway_grant = AuthorizationDecision(
        actor=AuthorizationActor(kind="anonymous"),
        target=GatewayTarget(
            owner=GatewayOwner(agent_id="owner", context_id="context"), incarnation="runtime"
        ),
        listener_id="listener",
        permissions=(Permission(action="plugin.cccc.chat.send", resource="plugin:team:binding"),),
        basis="open",
        policy_id="policy",
        policy_revision=0,
        open_epoch=0,
    )
    with pytest.raises(HTTPException) as error:
        CcccPlugin._queries(request, set())
    assert error.value.status_code == 401
