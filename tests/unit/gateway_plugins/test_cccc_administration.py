"""Exercise live administrator proofs, atomic authorization and signed Actor continuity."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from houmao_cccc import service_auth as auth
from houmao_cccc.service_config import AdminKey, ServiceConfig, canonical
from houmao_cccc.server import create_app
from houmao_cccc.service_store import ServiceStore
from tests.unit.gateway_plugins.test_cccc_gateway_auth import (
    API,
    BINDING,
    FakeCoordinator,
    change,
    enrollment,
    http_client,
    key,
    provider,
)

ADMIN = API + "/admin"
RPC = API + "/rpc"
RAW = canonical({"operation": "binding", "arguments": {}})


def candidate(signer: str) -> dict[str, str]:
    """Return the key owner's public registration request."""
    return {"principal": "private-label", "public_key": auth.openssh(auth.public_key(signer))}


def key_id(signer: str) -> str:
    """Select a membership by its public fingerprint."""
    return auth.fingerprint(auth.public_key(signer))


@pytest.fixture
def app(tmp_path: Path) -> Any:
    """Start an empty installation, independent of any Actor credentials."""
    home = tmp_path / "native"
    home.mkdir()
    app = create_app(ServiceConfig(cccc_home=home, state_dir=tmp_path / "state"), FakeCoordinator)
    asyncio.run(app.state.coordinator.start())
    try:
        yield app
    finally:
        asyncio.run(app.state.coordinator.close())


async def proof(
    http: httpx.AsyncClient,
    signer: str,
    method: str,
    path: str,
    raw: bytes = b"",
    *,
    first: bool = False,
) -> dict[str, str]:
    """Verify the listener challenge and sign the exact selected target."""
    route, _, query = path.partition("?")
    target = auth.request_target(method, route, query, raw)
    response = await http.post(
        API + "/admin-challenge",
        json=dict(
            purpose=auth.FIRST_PURPOSE if first else auth.ADMIN_PURPOSE,
            public_key=auth.public_key(signer),
            target=target,
        ),
    )
    assert response.status_code == 200
    packet = response.json()
    challenge = packet["challenge"]
    assert challenge["target"] == target and challenge["key_id"] == key_id(signer)
    assert "private-label" not in response.text and "public_key" not in response.text
    return {
        "X-Houmao-CCCC-Proof": json.dumps(
            {"nonce": challenge["nonce"], "signature": auth.sign(signer, challenge)}
        )
    }


async def signed(
    http: httpx.AsyncClient,
    signer: str,
    method: str,
    path: str,
    data: Any = None,
    *,
    first: bool = False,
) -> httpx.Response:
    """Submit one fresh proof without retrying as an unsigned caller."""
    raw = b"" if data is None else canonical(data)
    headers = await proof(http, signer, method, ADMIN + path, raw, first=first)
    return await http.request(method, ADMIN + path, content=raw, headers=headers)


async def first_admin(http: httpx.AsyncClient, signer: str, revision: int) -> httpx.Response:
    """Claim membership with a proof for this specific proposed key."""
    return await signed(
        http, signer, "POST", f"/keys?expected_revision={revision}", candidate(signer), first=True
    )


def test_seed_rotation_and_empty_restart(app: Any) -> None:
    """Removed seed keys never return and a retained open roster needs deliberate startup."""

    async def run() -> None:
        initial, replacement = key(), key()
        c = app.state.coordinator
        await c.close()
        config = c.m_config.model_copy(
            update={
                "state_dir": c.m_config.state_dir.parent / "seeded",
                "admin_keys": (AdminKey(**candidate(initial)),),
            }
        )
        seeded = create_app(config, FakeCoordinator)
        coordinator = seeded.state.coordinator
        await coordinator.start()
        try:
            async with http_client(seeded) as http:
                assert (await http.get(ADMIN + "/status")).status_code == 401
                assert (
                    await signed(
                        http, initial, "POST", "/keys?expected_revision=0", candidate(replacement)
                    )
                ).status_code == 200
                assert (
                    await signed(
                        http, replacement, "DELETE", f"/keys/{key_id(initial)}?expected_revision=1"
                    )
                ).status_code == 200
                await coordinator.close()
                await coordinator.start()
                assert (await signed(http, initial, "GET", "/status")).status_code == 403
                assert (await signed(http, replacement, "GET", "/status")).json()["mode"] == "keyed"
                assert (
                    await signed(
                        http,
                        replacement,
                        "DELETE",
                        f"/keys/{key_id(replacement)}?expected_revision=2",
                    )
                ).json()["mode"] == "open"
                await coordinator.close()
                with pytest.raises(ValueError, match="Retained roster"):
                    ServiceStore(config)
                store = ServiceStore(config.model_copy(update={"admin_keys": ()}))
                assert not store.one("SELECT * FROM admins") and store.authority()["revision"] == 3
                store.close()
        finally:
            await coordinator.close()

    asyncio.run(run())


def test_authorization_matrix_and_no_disclosure(app: Any) -> None:
    """All twelve management routes reject invalid proof and require keyed membership."""

    async def run() -> None:
        admin, foreign = key(), key()
        routes = [
            (
                next(iter(r.methods)),
                r.path_format.split("/admin/")[1]
                .replace("{id}", "e")
                .replace("{key_id}", "missing")
                .replace("{binding_id}", "b"),
            )
            for r in app.routes
            if "/admin/" in r.path
        ]
        assert len(routes) == 12
        async with http_client(app) as http:
            for mode in ("open", "keyed", "reopened"):
                for method, route in routes:
                    path = "/" + route + ("?expected_revision=99" if method != "GET" else "")
                    bad = await http.request(
                        method, ADMIN + path, headers={"X-Houmao-CCCC-Proof": "invalid"}
                    )
                    assert bad.status_code == 401
                    unsigned = await http.request(method, ADMIN + path)
                    if mode == "keyed":
                        assert unsigned.status_code == 401
                        denied = await signed(http, foreign, method, path)
                        assert denied.status_code == 403 and "private-label" not in denied.text
                        member = await signed(http, admin, method, path)
                        assert member.status_code == (200 if method == "GET" else 409)
                    else:
                        assert unsigned.status_code == (
                            200 if method == "GET" else 401 if path.startswith("/keys?") else 409
                        )
                if mode == "open":
                    assert (await first_admin(http, admin, 0)).status_code == 200
                elif mode == "keyed":
                    identity = (await http.get(API + "/identity")).json()
                    assert set(identity) == {"service_id", "incarnation", "protocol_version"}
                    assert (
                        await signed(
                            http, admin, "DELETE", f"/keys/{key_id(admin)}?expected_revision=1"
                        )
                    ).status_code == 200
            rows = app.state.coordinator.store.db.execute("SELECT * FROM audit").fetchall()
            assert len(rows) == 2
            for row in rows:
                assert row["caller"] == key_id(admin)
                assert not any(
                    secret in str(tuple(row))
                    for secret in (
                        admin,
                        "private-label",
                        "signature",
                        "/native",
                        candidate(admin)["public_key"],
                    )
                )

    asyncio.run(run())


def test_expiry_target_purpose_replay_and_listener(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No Actor or existing membership is needed to demonstrate first possession."""

    async def run() -> None:
        admin = key()
        raw = canonical(candidate(admin))
        route = ADMIN + "/keys?expected_revision=0"
        async with http_client(app) as http:
            for fault in (
                "wrong-key",
                "wrong-purpose",
                "body",
                "query",
                "method",
                "path",
                "expired",
                "incarnation",
            ):
                headers = await proof(
                    http,
                    key() if fault == "wrong-key" else admin,
                    "POST",
                    route,
                    raw,
                    first=fault != "wrong-purpose",
                )
                target = app
                if fault == "incarnation":
                    target = create_app(
                        app.state.coordinator.m_config, lambda _: app.state.coordinator
                    )
                with monkeypatch.context() as patch:
                    if fault == "expired":
                        now = auth.time.time()
                        patch.setattr(auth.time, "time", lambda: now + 60)
                    async with http_client(target) as selected:
                        response = await selected.request(
                            "GET" if fault == "method" else "POST",
                            ADMIN + "/clients?expected_revision=0"
                            if fault == "path"
                            else route + ("0" if fault == "query" else ""),
                            content=raw + (b" " if fault == "body" else b""),
                            headers=headers,
                        )
                        assert response.status_code in {401, 403}
            headers = await proof(http, admin, "POST", route, raw, first=True)
            assert (await http.post(route, content=raw, headers=headers)).status_code == 200
            assert (await http.post(route, content=raw, headers=headers)).status_code == 401

    asyncio.run(run())


def test_competing_first_keys_and_removed_writer(app: Any) -> None:
    """A signed request cannot retain prior authority after a roster transition."""

    async def run() -> None:
        async with http_client(app) as http:
            keys = [key(), key()]
            route = ADMIN + "/keys?expected_revision=0"
            bodies = [canonical(candidate(k)) for k in keys]
            headers = [
                await proof(http, k, "POST", route, raw, first=True) for k, raw in zip(keys, bodies)
            ]
            results = await asyncio.gather(
                *(http.post(route, content=raw, headers=h) for raw, h in zip(bodies, headers))
            )
            assert sorted(r.status_code for r in results) == [200, 409]
            winner = keys[next(i for i, r in enumerate(results) if r.status_code == 200)]
            pending = ADMIN + "/bindings?expected_revision=1"
            body = canonical(BINDING)
            signed_headers = await proof(http, winner, "POST", pending, body)
            assert (
                await signed(http, winner, "DELETE", f"/keys/{key_id(winner)}?expected_revision=1")
            ).status_code == 200
            assert (
                await http.post(pending, content=body, headers=signed_headers)
            ).status_code == 401
            store = app.state.coordinator.store
            assert not store.bindings()
            assert [
                row[0] for row in store.db.execute("SELECT revision FROM audit ORDER BY revision")
            ] == [1, 2]

    asyncio.run(run())


@pytest.mark.parametrize(
    "order", ["client-first", "admin-first", "reopen", "stale-writer", "removed-signer"]
)
def test_pending_client_mutation(app: Any, order: str) -> None:
    """Force authority changes while client enrollment waits for its registration."""

    async def run() -> None:
        await change(app, "POST", "/bindings", BINDING)
        c = app.state.coordinator
        lock = c.binding_lock(c.store.bindings()[0])
        admin = key()
        async with http_client(app) as http:
            body = canonical(enrollment(key()))
            route = ADMIN + "/clients?expected_revision=1"
            first_route = ADMIN + "/keys?expected_revision=1"
            first_body = canonical(candidate(admin))
            first_headers = await proof(http, admin, "POST", first_route, first_body, first=True)
            if order == "client-first":
                assert (await http.post(route, content=body)).status_code == 200
                assert (
                    await http.post(first_route, content=first_body, headers=first_headers)
                ).status_code == 409
                assert (await http.get(ADMIN + "/keys")).json()["items"] == []
                assert (await first_admin(http, admin, 2)).status_code == 200
                assert (await signed(http, admin, "GET", "/clients")).json()["items"][0][
                    "enrollment_id"
                ] == "e"
                assert c.store.one("SELECT caller FROM audit WHERE revision=2")[0] == "anonymous"
                return
            headers = {}
            if order == "removed-signer":
                assert (await first_admin(http, admin, 1)).status_code == 200
                route = ADMIN + "/clients?expected_revision=2"
                headers = await proof(http, admin, "POST", route, body)
            async with lock:
                pending = asyncio.create_task(http.post(route, content=body, headers=headers))
                await asyncio.sleep(0)
                assert not pending.done()
                if order == "stale-writer":
                    other = asyncio.create_task(http.post(route, content=body))
                    await asyncio.sleep(0)
                elif order != "removed-signer":
                    assert (
                        await http.post(first_route, content=first_body, headers=first_headers)
                    ).status_code == 200
                if order in {"reopen", "removed-signer"}:
                    assert (
                        await signed(
                            http, admin, "DELETE", f"/keys/{key_id(admin)}?expected_revision=2"
                        )
                    ).status_code == 200
            result = await pending
            if order == "stale-writer":
                assert sorted([result.status_code, (await other).status_code]) == [200, 409]
            else:
                assert result.status_code in {401, 409} and not c.store.one(
                    "SELECT 1 FROM enrollments"
                )
            assert c.store.one("SELECT COUNT(*) FROM audit")[0] == (
                3 if order in {"reopen", "removed-signer"} else 2
            )

    asyncio.run(run())


def test_client_catalog_history_and_pagination(app: Any) -> None:
    """Reject unknown grants, duplicate identities, repurposing and retired authority."""

    async def run() -> None:
        await change(app, "POST", "/bindings", BINDING)
        signer = key()
        first = enrollment(signer)
        result = await change(app, "POST", "/clients", first)
        assert result["descriptor"]["key_id"] == key_id(signer)
        assert "private_key" not in result["descriptor"]
        async with http_client(app) as http:
            for fields, status in [
                ({"client_type": "root"}, 422),
                ({"actions": ["chat.unknown"]}, 422),
                ({"actions": ["lease.stream"]}, 422),
                ({"actions": ["mail.recover"]}, 422),
                ({"actions": ["chat.handle"], "client_type": "managed"}, 422),
                ({"actions": ["binding", "binding"]}, 422),
                ({"revoked": True}, 422),
                ({"binding_id": "unknown"}, 409),
                ({"enrollment_id": "e"}, 409),
                ({"public_key": first["public_key"]}, 409),
            ]:
                data = {**enrollment(key(), enrollment_id="second"), **fields}
                assert (
                    await http.post(ADMIN + "/clients?expected_revision=2", json=data)
                ).status_code == status
            for field in ("binding_id", "principal_id", "client_type"):
                for resource in ("key", "permissions"):
                    assert (
                        await http.put(
                            ADMIN + f"/clients/e/{resource}?expected_revision=2",
                            json={field: "different", "actions": ["members"]},
                        )
                    ).status_code == 422
            await change(app, "POST", "/clients", enrollment(key(), enrollment_id="peer"))
            page = (await http.get(ADMIN + "/clients?limit=1")).json()
            assert len(page["items"]) == 1 and "public_key" not in page["items"][0]
            second = (
                await http.get(ADMIN + "/clients", params={"cursor": page["next_cursor"]})
            ).json()
            assert len(second["items"]) == 1 and second["items"][0]["enrollment_id"] == "peer"
            await change(app, "DELETE", "/clients/e")
            assert (
                await http.put(
                    ADMIN + "/clients/e/key?expected_revision=4",
                    json={"public_key": candidate(key())["public_key"]},
                )
            ).status_code == 409
            for record in (enrollment(signer, enrollment_id="new"), enrollment(key())):
                assert (
                    await http.post(ADMIN + "/clients?expected_revision=4", json=record)
                ).status_code == 409
            await change(app, "DELETE", "/bindings/b")
            assert all(
                item["revoked"] for item in (await http.get(ADMIN + "/clients")).json()["items"]
            )
            assert (
                await http.post(
                    ADMIN + "/clients?expected_revision=5",
                    json=enrollment(key(), enrollment_id="new"),
                )
            ).status_code == 409

    asyncio.run(run())


def test_proofs_actors_and_retained_grants(app: Any) -> None:
    """Admin changes never affect signed clients or confer Actor privileges."""

    async def run() -> None:
        admin, signer = key(), key()
        await change(app, "POST", "/bindings", BINDING)
        await change(app, "POST", "/clients", enrollment(signer))
        await change(app, "POST", "/clients", enrollment(key(), enrollment_id="revoked"))
        await change(app, "DELETE", "/clients/revoked")
        client = provider(app, signer)
        c = app.state.coordinator
        try:
            async with http_client(app) as http:
                for mode in ("open", "keyed"):
                    assert (await http.post(RPC, content=RAW)).status_code == 401
                    assert (await http.get(API + "/stream")).status_code == 401
                    crossed = await proof(http, admin, "POST", RPC, RAW)
                    assert (await http.post(RPC, content=RAW, headers=crossed)).status_code == 401
                    foreign = await client._proof("GET", ADMIN + "/clients", "", b"")
                    assert (await http.get(ADMIN + "/clients", headers=foreign)).status_code == 401
                    old = await client._proof("POST", RPC, "", RAW)
                    if mode == "open":
                        assert (await first_admin(http, admin, 4)).status_code == 200
                    else:
                        assert (
                            await signed(
                                http, admin, "DELETE", f"/keys/{key_id(admin)}?expected_revision=5"
                            )
                        ).status_code == 200
                    assert (await http.post(RPC, content=RAW, headers=old)).status_code == 200
                assert c.m_revoked == ["revoked"]
                assert (await first_admin(http, admin, 6)).status_code == 200
                snapshot = c.m_config.state_dir / "service.json"
                snapshot.write_text('{"admin_keys":[],"enrollments":[]}')
                assert (await http.get(ADMIN + "/status")).status_code == 401
                snapshot.unlink()
                assert (await client.request("binding"))["actor_id"] == "actor"
                await c.close()
                restarted = create_app(c.m_config, FakeCoordinator)
                other = restarted.state.coordinator
                await other.start()
                try:
                    selected = provider(restarted, signer)
                    assert (await selected.request("binding"))["actor_id"] == "actor"
                    await selected.aclose()
                    async with http_client(restarted) as restored:
                        assert (await restored.get(ADMIN + "/status")).status_code == 401
                        records = (await signed(restored, admin, "GET", "/clients")).json()["items"]
                        assert [r["revoked"] for r in records] == [False, True]
                        assert records[0]["actions"] == ["binding", "chat.send"]
                        assert (
                            await restored.post(
                                API + "/challenge",
                                json={
                                    "enrollment_id": "revoked",
                                    "binding_id": "b",
                                    "agent_id": "a",
                                    "target": {},
                                },
                            )
                        ).status_code == 401
                        with other.store.db:
                            other.store.db.execute("DELETE FROM admins")
                        assert (await restored.get(ADMIN + "/status")).status_code == 503
                finally:
                    await other.close()
        finally:
            await client.aclose()

    asyncio.run(run())


@pytest.mark.parametrize("action", ["first", "permissions", "rotate", "revoke", "retire"])
def test_pending_stream_disclosure_and_leases(
    app: Any, action: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Order a queued offer, scoped lease and durable receipt against access changes."""
    from houmao_cccc.service_delivery import Lease
    from houmao_cccc.service_store import registration

    async def run() -> None:
        signer, replacement = key(), key()
        await change(app, "POST", "/bindings", BINDING)
        await change(
            app,
            "POST",
            "/clients",
            enrollment(signer, client_type="managed", actions=["binding", "lease.stream"]),
        )
        await change(app, "POST", "/clients", enrollment(key(), enrollment_id="peer"))
        c = app.state.coordinator
        current, _ = c.store.client("e")
        peer, _ = c.store.client("peer")
        scope = registration(current.binding)
        lease = Lease("e", 1, "push", "tag")
        c.m_leases[scope] = lease
        c.store.reserve(current, "chat.send", {"operation_id": "original"}, {})
        with c.store.db:
            c.store.finish(current, "original", {"event_id": "event"})
        entered, release, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def offers(*args: Any) -> Any:
            """Delay the disclosure until after an API change."""
            try:
                entered.set()
                await release.wait()
                yield {"marker": "private-offer"}
            finally:
                closed.set()

        monkeypatch.setattr(c, "offers", offers)
        selected = provider(app, signer)
        async with http_client(app) as http:
            headers = await selected._proof("GET", API + "/stream", "", b"")
            pending = asyncio.create_task(http.get(API + "/stream", headers=headers))
            await asyncio.wait_for(entered.wait(), 3)
            if action == "first":
                assert (await first_admin(http, key(), 3)).status_code == 200
            elif action == "permissions":
                await change(app, "PUT", "/clients/e/permissions", {"actions": ["binding"]})
            elif action == "rotate":
                await change(
                    app,
                    "PUT",
                    "/clients/e/key",
                    {"public_key": candidate(replacement)["public_key"]},
                )
                fresh = provider(app, replacement)
                assert (await fresh.request("binding"))["actor_id"] == "actor"
                await fresh.aclose()
                rotated, _ = c.store.client("e")
                assert c.store.operation(rotated, "original")["status"] == "confirmed"
            else:
                await change(app, "DELETE", "/clients/e" if action == "revoke" else "/bindings/b")
            release.set()
            result = await asyncio.wait_for(pending, 3)
            assert closed.is_set()
            assert ("private-offer" in result.text) == (action == "first")
            assert (c.m_leases.get(scope) is lease) == (action == "first")
            if action != "retire":
                c.store.check_client(peer)
            if action in {"permissions", "first"}:
                assert (await selected.request("binding"))["actor_id"] == "actor"
            await selected.aclose()

    asyncio.run(run())


def test_audit_failure_rolls_back_entire_access_change(app: Any) -> None:
    """An interrupted write leaves no key, grant, revision or audit fragment."""

    async def exercise() -> None:
        """Interrupt both mutations at their last write and inspect reopened state."""
        c = app.state.coordinator
        await change(app, "POST", "/bindings", BINDING)
        c.store.db.execute("""CREATE TRIGGER interrupt BEFORE INSERT ON audit
                              BEGIN SELECT RAISE(ABORT,'injected'); END""")
        signer = key()
        async with http_client(app) as http:
            result = await first_admin(http, signer, 1)
            assert result.status_code == 409 and "injected" not in result.text
            result = await http.post(
                ADMIN + "/clients?expected_revision=1", json=enrollment(signer)
            )
            assert result.status_code == 409 and "injected" not in result.text
        await c.close()
        await c.start()
        store = c.store
        assert store.authority()["revision"] == 1
        assert store.authority()["roster_revision"] == 0
        assert store.one("SELECT COUNT(*) FROM audit")[0] == 1
        assert not store.one("SELECT 1 FROM admins")
        assert not store.one("SELECT 1 FROM enrollments")
        assert not store.one("SELECT 1 FROM client_keys")
        store.db.execute("DROP TRIGGER interrupt")
        result = await change(app, "POST", "/clients", enrollment(signer))
        assert result["revision"] == 2 and result["mode"] == "open"

    asyncio.run(exercise())


def test_open_epoch_fences_body_still_arriving(app: Any) -> None:
    """Reject an unsigned request from a prior open epoch even with a matching revision."""

    async def exercise() -> None:
        """Let two admin commits occur while an unsigned request body is pending."""
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed_body() -> Any:
            """Wait for the roster to close and reopen before streaming the remaining bytes."""
            entered.set()
            await release.wait()
            yield canonical(BINDING)

        signer = key()
        async with http_client(app) as http:
            pending = asyncio.create_task(
                http.post(ADMIN + "/bindings?expected_revision=2", content=delayed_body())
            )
            await asyncio.wait_for(entered.wait(), 3)
            assert (await first_admin(http, signer, 0)).status_code == 200
            assert (
                await signed(http, signer, "DELETE", f"/keys/{key_id(signer)}?expected_revision=1")
            ).status_code == 200
            release.set()
            assert (await pending).status_code == 409
            assert not app.state.coordinator.store.bindings()
            assert (
                await http.post(ADMIN + "/bindings?expected_revision=2", json=BINDING)
            ).status_code == 200

    asyncio.run(exercise())
