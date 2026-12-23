"""Run the real managed plugin and standalone client against the stock-backed service."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from contextlib import asynccontextmanager

import uvicorn
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from starlette.requests import Request
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from houmao.gateway.plugins import PluginOwner, PluginDispatchResult
from houmao_cccc.client import ProviderClient
from houmao_cccc.configuration import CcccConfiguration, validate_credentials
from houmao_cccc.direct import invoke_profile
from houmao_cccc.plugin import CcccPlugin
from houmao_cccc.server import create_app
from houmao_cccc.service_auth import encode, public_key
from houmao_cccc.service_protocol import _FIELDS
from tests.integration.cccc.stock_fixture import StockProvider
from tests.unit.gateway_plugins.test_cccc_plugin import admitted
from houmao.gateway.authorization_models import Permission


@asynccontextmanager
async def serve(app, listener):
    """Run a real loopback HTTP listener so the push stream remains incremental."""
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="on"))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(15):
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.01)
        yield
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 15)
        listener.close()


@pytest.mark.parametrize("notice_transport", ["pull", "push"])
def test_managed_and_profile_share_stock_inbox(tmp_path, monkeypatch, notice_transport):
    """Preserve exact native ancestry, shared ACK and independent agent state."""
    binary = os.environ.get("HOUMAO_CCCC_STOCK_BINARY")
    if not binary:
        pytest.skip("Select HOUMAO_CCCC_STOCK_BINARY for real CCCC qualification")
    root = Path(__file__).resolve().parents[3] / "tmp/cccc-stock"
    root.mkdir(parents=True, exist_ok=True)
    stock = StockProvider(Path(binary), root)
    stock.start()

    async def exercise():
        group = await stock.group()
        actors = {a["id"]: a for a in group["actors"]}
        service_key = encode(Ed25519PrivateKey.generate().private_bytes_raw())
        client_keys = {
            actor: encode(Ed25519PrivateKey.generate().private_bytes_raw()) for actor in actors
        }
        bindings = [
            {
                "binding_id": actor,
                "agent_id": "owner-" + actor,
                "group_id": group["group_id"],
                "group_generation": group["generation"],
                "actor_id": actor,
                "actor_generation": actors[actor]["generation"],
            }
            for actor in actors
        ]
        service_path = tmp_path / "service.json"
        service_path.write_text(
            json.dumps(
                {
                    "service_id": "stock-test",
                    "private_key": service_key,
                    "cccc_home": str(stock.home),
                    "state_dir": str(tmp_path / "state"),
                    "bindings": bindings,
                    "enrollments": [
                        {
                            "enrollment_id": actor,
                            "principal_id": actor,
                            "client_type": "managed" if actor == "receiver" else "standalone",
                            "binding_id": actor,
                            "public_key": public_key(client_keys[actor]),
                            "actions": [*_FIELDS, "lease.stream"],
                        }
                        for actor in actors
                    ],
                }
            )
        )
        service_path.chmod(0o600)
        app = create_app(service_path)
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(64)
        endpoint = "http://127.0.0.1:" + str(listener.getsockname()[1])
        transport = None
        configs = {
            b["actor_id"]: CcccConfiguration(
                endpoint=endpoint,
                service_id="stock-test",
                binding_id=b["binding_id"],
                group_id=b["group_id"],
                group_generation=b["group_generation"],
                actor_id=b["actor_id"],
                actor_generation=b["actor_generation"],
                delivery={
                    "transport": notice_transport,
                    "pull_interval": 0.05,
                    "push_policy": "asap" if notice_transport == "push" else None,
                },
                renew_interval_seconds=0.05,
            )
            for b in bindings
        }
        creds = {
            b["actor_id"]: {
                **b,
                "endpoint": configs[b["actor_id"]].endpoint,
                "service_id": "stock-test",
                "enrollment_id": b["actor_id"],
                "private_key": client_keys[b["actor_id"]],
                "server_public_key": public_key(service_key),
            }
            for b in bindings
        }
        original_factory = ProviderClient.from_config
        monkeypatch.setattr(
            ProviderClient,
            "from_config",
            lambda configuration, token, **kw: original_factory(
                configuration, token, transport=transport
            ),
        )
        workers = []

        def start_worker(name, fn):
            workers.append(asyncio.create_task(fn()))

        context = SimpleNamespace(
            owner=PluginOwner(agent_id="owner-receiver", runtime_session_id="runtime"),
            instance_id="team",
            binding_id="selected-binding",
            listener=None,
            credentials=SimpleNamespace(read=lambda: creds["receiver"]),
            state=SimpleNamespace(path=lambda name: tmp_path / name),
            events=SimpleNamespace(
                dispatch=AsyncMock(return_value=PluginDispatchResult(source_event_id="notice")),
                wait_until_ready=AsyncMock(return_value=object()),
                validate=Mock(),
            ),
            workers=SimpleNamespace(start_soon=start_worker),
            report_connection=Mock(),
            log=Mock(),
        )
        plugin = CcccPlugin.from_config(context, configs["receiver"])
        managed_app = FastAPI()

        @managed_app.middleware("http")
        async def admission(request: Request, call_next):
            request.state.gateway_grant = admitted(
                (
                    Permission(
                        action="plugin.cccc.chat.send", resource="plugin:team:selected-binding"
                    ),
                )
            )
            return await call_next(request)

        managed_app.include_router(plugin.router, prefix="/v1/plugins/team")
        async with serve(app, listener):
            async with plugin.lifespan():
                async with asyncio.timeout(10):
                    while plugin.m_phase != "connected":
                        await asyncio.sleep(0.02)
                token = validate_credentials(configs["sender"], "owner-sender", creds["sender"])
                text = "Exact café\r\nlast newline\n"
                stored = await invoke_profile(
                    configs["sender"],
                    token,
                    "chat.send",
                    {
                        "operation_id": "original",
                        "text": text,
                        "to": ["receiver"],
                        "mode": "request_reply",
                    },
                    transport=transport,
                )
                async with asyncio.timeout(10):
                    while not context.events.dispatch.called:
                        await asyncio.sleep(0.02)
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=managed_app), base_url="http://agent"
                ) as managed:
                    inbox = await managed.get("/v1/plugins/team/chat/inbox")
                    assert inbox.status_code == 200, inbox.text
                    handle = inbox.json()["messages"][0]["handle"]
                    body = await managed.get(f"/v1/plugins/team/chat/messages/{handle}/body")
                    assert body.content == text.encode()
                    reply = await managed.post(
                        f"/v1/plugins/team/chat/messages/{handle}/replies",
                        json={"operation_id": "reply", "text": "Reviewed"},
                    )
                    assert reply.status_code == 200, reply.text
                    ack = await managed.put(f"/v1/plugins/team/chat/messages/{handle}/read")
                    assert ack.status_code == 200, ack.text
                    assert (await managed.get("/v1/plugins/team/chat/inbox")).json()[
                        "messages"
                    ] == []
                    foreign = await managed.get(
                        f"/v1/plugins/team/chat/messages/{stored['handle']}/body"
                    )
                    assert foreign.status_code == 409
                history = await stock.native.call(
                    "message_history",
                    {"group_id": group["group_id"], "actor_id": "sender", "by": "sender"},
                )
                assert any(
                    e["by"] == "receiver" and e["data"].get("reply_to") for e in history["messages"]
                )
                assert context.owner.agent_id == "owner-receiver"
            for worker in workers:
                worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)

    try:
        asyncio.run(exercise())
    finally:
        stock.stop()
