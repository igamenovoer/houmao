"""Exercise an installed plugin inside the isolated qualification container."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
from fastapi import FastAPI
from starlette.requests import Request

from houmao.gateway.access_models import GatewayOwner, GatewayTarget
from houmao.gateway.authorization_models import (
    AuthorizationActor,
    AuthorizationDecision,
    Permission,
)
from houmao.gateway.plugins import PluginDispatchResult, PluginOwner
from houmao_cccc.configuration import CcccConfiguration
from houmao_cccc.plugin import CcccPlugin


async def exercise(root: Path, transport: str, installed: Path) -> None:
    """Use installed runtime code and a real signed upstream connection."""

    import houmao
    import houmao_cccc

    assert str(houmao.__file__).startswith(str(installed))
    assert str(houmao_cccc.__file__).startswith(str(installed))
    assert os.getuid() == 2002
    selection = json.loads((root / "managed.json").read_text())
    credential = json.loads((root / "managed-credential.json").read_text())
    settings = CcccConfiguration.model_validate(
        {
            **selection,
            "delivery": {
                "transport": transport,
                "pull_interval": 0.05,
                "push_policy": "asap" if transport == "push" else None,
            },
        }
    )
    state = root / "managed-state"
    state.mkdir(mode=0o700)
    workers: list[asyncio.Task[None]] = []

    def start(name, fn):
        workers.append(asyncio.create_task(fn()))

    context = SimpleNamespace(
        owner=PluginOwner(agent_id="owner-receiver", runtime_session_id="runtime"),
        instance_id="team",
        binding_id="selected",
        listener=None,
        credentials=SimpleNamespace(read=lambda: credential),
        state=SimpleNamespace(path=lambda name: state / name),
        events=SimpleNamespace(
            dispatch=AsyncMock(return_value=PluginDispatchResult(source_event_id="notice")),
            wait_until_ready=AsyncMock(return_value=object()),
            validate=Mock(),
        ),
        workers=SimpleNamespace(start_soon=start),
        report_connection=Mock(),
        log=Mock(),
    )
    plugin = CcccPlugin.from_config(context, settings)
    app = FastAPI()

    @app.middleware("http")
    async def admit(request: Request, call_next):
        request.state.gateway_grant = AuthorizationDecision(
            actor=AuthorizationActor(
                kind="credential",
                principal_id="caller",
                key_id="SHA256:" + "a" * 43,
                enrollment_id="caller",
            ),
            target=GatewayTarget(
                owner=GatewayOwner(agent_id="owner-receiver", context_id="context"),
                incarnation="runtime",
            ),
            listener_id="listener",
            permissions=(
                Permission(action="plugin.cccc.chat.send", resource="plugin:team:selected"),
            ),
            basis="open",
            policy_id="policy",
            policy_revision=0,
            open_epoch=0,
        )
        return await call_next(request)

    app.include_router(plugin.router, prefix="/v1/plugins/team")
    try:
        async with plugin.lifespan():
            async with asyncio.timeout(15):
                while plugin.m_phase != "connected":
                    await asyncio.sleep(0.02)
                while not context.events.dispatch.called:
                    await asyncio.sleep(0.02)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://agent"
            ) as http:
                inbox = await http.get("/v1/plugins/team/chat/inbox")
                assert inbox.status_code == 200, inbox.text
                handle = inbox.json()["messages"][0]["handle"]
                body = await http.get(f"/v1/plugins/team/chat/messages/{handle}/body")
                assert body.content == b"cross-domain qualification"
                reply = await http.post(
                    f"/v1/plugins/team/chat/messages/{handle}/replies",
                    json={"operation_id": "managed-reply", "text": "managed review"},
                )
                assert reply.status_code == 200, reply.text
                ack = await http.put(f"/v1/plugins/team/chat/messages/{handle}/read")
                assert ack.status_code == 200, ack.text
                assert (await http.get("/v1/plugins/team/chat/inbox")).json()["messages"] == []
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
    print(
        json.dumps(
            {
                "managed": True,
                "notice_transport": transport,
                "notice": context.events.dispatch.called,
            }
        )
    )


if __name__ == "__main__":
    asyncio.run(exercise(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])))
