"""Keep persisted email slots independent of a stock-backed CCCC plugin."""

import asyncio
import importlib
import json
import subprocess
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import httpx
from tests.integration.cccc.admin_fixture import provision

import pytest

from houmao.agents.realm_controller.gateway_models import GatewayDesiredConfigV1
from houmao.agents.realm_controller.gateway_service import create_app
from houmao.agents.realm_controller.gateway_storage import write_gateway_desired_config
from houmao.agents.realm_controller.manifest import default_manifest_path, load_session_manifest
from houmao.gateway.plugins import (
    GatewayPluginConfiguration,
    PluginCredentialReference,
    PluginInstanceConfiguration,
)
from houmao.gateway.plugins.discovery import LoadedPluginDefinition
from houmao_cccc.client import ProviderClient
from houmao.mailbox.stalwart import StalwartConnectionPolicyError
from houmao_cccc.server import create_app as service_app
from houmao_cccc.service_auth import encode, public_key
from houmao_cccc.service_protocol import actions_for
from tests.fixtures.gateway_access import configure_fixture_gateway_access, self_fixture_auth
from tests.integration.cccc.service_fixture import service as service
from tests.unit.agents.realm_controller.test_gateway_dual_mail import _runtime


@pytest.mark.parametrize("dual_mail", [True, False])
def test_stock_plugin_attachment_preserves_email_slots(tmp_path, monkeypatch, service, dual_mail):
    """Attach a real plugin to the gateway host and exercise CCCC without changing mail."""
    configure_fixture_gateway_access(tmp_path, monkeypatch)
    session = tmp_path / "session"
    session.mkdir()
    # Model a separate agent project so private sibling credentials stay outside its checkout.
    subprocess.run(["git", "init", "-q", str(session)], check=True)
    runtime = _runtime(session, monkeypatch, dual=dual_mail, enabled=dual_mail)
    manifest = default_manifest_path(session, "cao_rest", "cao-rest-1")
    before = manifest.read_bytes()
    owner = load_session_manifest(manifest).payload["agent_id"]
    original_mail = runtime.get_mail_status().model_dump(mode="json")

    async def exercise():
        await service.start(owner)
        try:
            binding = service.m_clients["receiver"].binding
            key = encode(Ed25519PrivateKey.generate().private_bytes_raw())
            config = service.m_coordinator.m_config
            enrollment = {
                "enrollment_id": "receiver-http",
                "principal_id": owner,
                "client_type": "managed",
                "binding_id": binding.binding_id,
                "public_key": public_key(key),
                "actions": sorted(actions_for("managed")),
            }
            app = service_app(config, coordinator_factory=lambda _: service.m_coordinator)
            await provision(app, [], [enrollment])
            snapshot = json.loads((config.state_dir / "service.json").read_text())
            endpoint = "http://127.0.0.1:8850"
            credential = {
                **binding.model_dump(),
                "endpoint": endpoint,
                "service_id": snapshot["service_id"],
                "enrollment_id": "receiver-http",
                "private_key": key,
                "server_public_key": snapshot["service_public_key"],
            }
            selected = tmp_path / "client.json"
            selected.write_text(json.dumps(credential))
            selected.chmod(0o600)
            settings = {
                **binding.model_dump(),
                "endpoint": endpoint,
                "service_id": snapshot["service_id"],
                "delivery": {"transport": "pull", "pull_interval": 0.05},
            }
            del settings["agent_id"]
            del settings["binding_id"]
            settings["binding_id"] = binding.binding_id
            write_gateway_desired_config(
                runtime.m_paths.desired_config_path,
                GatewayDesiredConfigV1(
                    desired_plugins=GatewayPluginConfiguration(
                        plugins={
                            "team": PluginInstanceConfiguration(
                                implementation="cccc",
                                credential_ref=PluginCredentialReference(file=selected),
                                config=settings,
                            )
                        }
                    )
                ),
            )
            definition = importlib.import_module("houmao_cccc.definition").definition
            monkeypatch.setattr(
                "houmao.agents.realm_controller.gateway_plugin_host.load_plugin_definition",
                lambda _: LoadedPluginDefinition(
                    definition=definition, distribution="houmao-cccc", distribution_version="0.4.0"
                ),
            )
            factory = ProviderClient.from_config
            monkeypatch.setattr(
                ProviderClient,
                "from_config",
                lambda cfg, token, **_: factory(cfg, token, transport=httpx.ASGITransport(app=app)),
            )
            gateway = create_app(runtime=runtime)
            await runtime.start_plugins()
            try:
                try:
                    async with asyncio.timeout(10):
                        while runtime.m_plugin_host.status_for("team").connection != "connected":
                            await asyncio.sleep(0.02)
                except TimeoutError:
                    pytest.fail(str(runtime.m_plugin_host.status_for("team")))
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=gateway),
                    base_url=runtime.owner_connect_url,
                    auth=self_fixture_auth(runtime),
                ) as client:
                    notifier_settings = {}
                    failures = []
                    if dual_mail:

                        def unavailable(*args, **kwargs):
                            failures.append(True)
                            raise StalwartConnectionPolicyError(
                                "jmap_unavailable", "Simulated unavailable transport"
                            )

                        for module in ("services", "online_authority", "online_binding"):
                            monkeypatch.setattr(
                                "houmao.mailbox." + module + ".StalwartJmapClient", unavailable
                            )
                        for channel, interval in (("offline", 60), ("online", 120)):
                            changed = await client.put(
                                f"/v1/mail-notifier/{channel}",
                                json={
                                    "interval_seconds": interval,
                                    "mode": "unread_only",
                                    "appendix_text": channel + " reminder",
                                },
                            )
                            assert changed.status_code == 200, changed.text
                            notifier_settings[channel] = (
                                await client.get(f"/v1/mail-notifier/{channel}")
                            ).json()
                        outage = await client.get(
                            "/v1/email/online/messages",
                            params={"expected_binding_id": original_mail["online"]["binding_id"]},
                        )
                        assert outage.status_code >= 400, outage.text
                        assert failures
                        offline = await client.get(
                            "/v1/email/offline/messages",
                            params={"expected_binding_id": original_mail["offline"]["binding_id"]},
                        )
                        assert offline.status_code == 200, offline.text
                    sent = await client.post(
                        "/v1/plugins/team/chat/messages",
                        json={"operation_id": "send", "to": ["sender"], "text": "Independent CCCC"},
                    )
                    assert sent.status_code == 200, sent.text
                    mail = await client.post(
                        "/v1/plugins/team/mail/send",
                        json={
                            "operation_id": "mail",
                            "expected_binding_id": (
                                await client.get("/v1/plugins/team/binding")
                            ).json()["binding_id"],
                            "to": ["sender"],
                            "text": "Deferred independent CCCC",
                        },
                    )
                    assert mail.status_code == 200, mail.text
                    native_mail = await service.call(
                        "sender",
                        "mail.send",
                        {
                            "operation_id": "incoming",
                            "to": ["receiver"],
                            "text": "During online outage",
                        },
                    )
                    cursor = (await client.get("/v1/plugins/team/mail/cursor")).json()
                    consumed = await client.post(
                        "/v1/plugins/team/mail/consume",
                        json={
                            "operation_id": "read-during-outage",
                            "expected_binding_id": cursor["binding_id"],
                            "expected_cursor": cursor["cursor_ref"],
                            "limit": 1,
                            "max_bytes": 32768,
                        },
                    )
                    assert consumed.status_code == 200, consumed.text
                    assert consumed.json()["consumed"] is True
                    assert consumed.json()["receipt"]["event_ids"] == [native_mail["event"]["id"]]
                    for channel, settings_before in notifier_settings.items():
                        assert (
                            await client.get(f"/v1/mail-notifier/{channel}")
                        ).json() == settings_before
                    assert (await client.get("/v1/email/status")).json() == original_mail
                    assert (await client.get("/health")).status_code == 200
                    assert manifest.read_bytes() == before
            finally:
                await runtime.stop_plugins()
            assert runtime.get_mail_status().model_dump(mode="json") == original_mail
        finally:
            await service.close()

    asyncio.run(exercise())
