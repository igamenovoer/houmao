"""Authenticated service entry point for private stock CCCC access."""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
from dataclasses import replace
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any, NoReturn

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from houmao_cccc.client import ProviderError, _OPERATIONS
from houmao_cccc.coordinator import Coordinator
from houmao_cccc.service_auth import (
    API_PATH,
    ADMIN_PURPOSE,
    FIRST_PURPOSE,
    PROOF_PURPOSE,
    Challenges,
    fingerprint,
    request_target,
)
from houmao_cccc.service_admin import Admission, administer, conflict
from houmao_cccc.service_protocol import allowed, invalid
from houmao_cccc.service_config import AuthenticatedClient, ServiceConfig, canonical


def create_app(
    config: ServiceConfig, coordinator_factory: Callable[[ServiceConfig], Coordinator] = Coordinator
) -> FastAPI:
    """Use a single durable coordinator and per-listener challenges."""
    coordinator = coordinator_factory(config)
    route_base = config.base_path + API_PATH
    challenges = Challenges()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Supervise the sole upstream coordinator."""

        nonlocal challenges
        challenges = Challenges()
        try:
            await coordinator.start()
        except (OSError, ValueError, sqlite3.Error, ProviderError):
            raise RuntimeError(
                "Cannot restore private CCCC state. Check installation lock, permissions and backups. Use fresh state for legacy cutover. For a retained empty roster, start without a seed and register on a trusted network."
            ) from None
        if not coordinator.store.one("SELECT 1 FROM admins"):
            print(
                "WARNING: Open administration allows anyone to enroll clients or claim administration.",
                file=sys.stderr,
            )
        try:
            yield
        finally:
            await coordinator.close()

    app = FastAPI(
        lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False
    )
    app.state.coordinator = coordinator

    @app.exception_handler(ProviderError)
    async def provider_error(request: Request, error: ProviderError) -> JSONResponse:
        """Return only bounded safe service failure metadata."""

        return JSONResponse(
            {
                "ok": False,
                "error": {
                    "code": error.code,
                    "retryable": error.retryable,
                    "outcome": error.outcome,
                },
            },
            status_code=error.status_code,
        )

    async def body(request: Request) -> bytes:
        """Read a bounded request before decoding untrusted input."""

        result = bytearray()
        async for chunk in request.stream():
            result.extend(chunk)
            if len(result) > config.max_request_bytes:
                raise ProviderError("payload_too_large", 413)
        return bytes(result)

    @app.exception_handler(sqlite3.Error)
    async def storage_error(request: Request, error: sqlite3.Error) -> JSONResponse:
        """Never expose SQLite diagnostics to callers."""
        return await provider_error(request, ProviderError("recovery_required", 503))

    def target(request: Request, raw: bytes) -> dict[str, str]:
        """Sign exact wire bytes, including encoded paths and query order."""
        return request_target(
            request.method,
            request.scope["raw_path"].decode("latin1"),
            request.scope["query_string"].decode("latin1"),
            raw,
        )

    @app.get(route_base + "/identity")
    async def identity() -> dict[str, Any]:
        """Expose only public protocol metadata."""
        coordinator.store.authority()
        return {
            "service_id": coordinator.store.service_id,
            "protocol_version": 1,
            "incarnation": challenges.incarnation,
        }

    @app.post(route_base + "/challenge")
    @app.post(route_base + "/admin-challenge")
    async def challenge(request: Request) -> dict[str, Any]:
        """Sign an expiring challenge without conferring membership."""
        store = coordinator.store
        try:
            data = json.loads(await body(request))
            if not isinstance(data, dict):
                raise ValueError()
            if request.url.path.endswith("/admin-challenge"):
                if (
                    set(data) != {"purpose", "public_key", "target"}
                    or data["purpose"] not in (ADMIN_PURPOSE, FIRST_PURPOSE)
                    or not isinstance(data["public_key"], str)
                ):
                    raise ValueError()
                key = data["public_key"]
                value = challenges.issue(
                    store.service_id,
                    data["purpose"],
                    data["target"],
                    key,
                    key_id=fingerprint(key),
                    roster_revision=store.authority()["roster_revision"],
                )
            else:
                if not isinstance(data["enrollment_id"], str):
                    raise ValueError()
                client, key = store.client(data["enrollment_id"])
                if (
                    data.get("binding_id") != client.binding.binding_id
                    or data.get("agent_id") != client.binding.agent_id
                ):
                    raise ProviderError("unauthorized", 401)
                value = challenges.issue(
                    store.service_id,
                    PROOF_PURPOSE,
                    data["target"],
                    key,
                    enrollment_id=client.enrollment_id,
                    binding=client.binding.model_dump(),
                    enrollment_revision=client.enrollment_revision,
                )
            return {"challenge": value, "signature": store.sign_challenge(value)}
        except (ValueError, KeyError, TypeError, RecursionError):
            raise invalid() from None

    @app.get(route_base + "/admin/status")
    @app.get(route_base + "/admin/keys")
    @app.post(route_base + "/admin/keys")
    @app.delete(route_base + "/admin/keys/{key_id}")
    @app.get(route_base + "/admin/bindings")
    @app.post(route_base + "/admin/bindings")
    @app.delete(route_base + "/admin/bindings/{binding_id}")
    @app.get(route_base + "/admin/clients")
    @app.post(route_base + "/admin/clients")
    @app.put(route_base + "/admin/clients/{id}/permissions")
    @app.put(route_base + "/admin/clients/{id}/key")
    @app.delete(route_base + "/admin/clients/{id}")
    async def admin(request: Request) -> dict[str, Any]:
        """Apply a single admission rule to every management resource."""
        state = coordinator.store.authority()
        headers = request.headers.getlist("X-Houmao-CCCC-Proof")
        if not headers and coordinator.store.one("SELECT 1 FROM admins"):
            raise ProviderError("unauthorized", 401)
        raw = await body(request)
        proof = challenges.consume(headers, target(request, raw)) if headers else None
        try:
            result, retired = await administer(
                coordinator, request, raw, Admission(state["open_epoch"], proof)
            )
            for enrollment_id in retired:
                challenges.retire(enrollment_id)
            return result
        except sqlite3.IntegrityError:
            raise conflict() from None
        except (KeyError, TypeError, ValueError, RecursionError):
            raise invalid() from None

    def authenticate(request: Request, raw: bytes) -> AuthenticatedClient:
        """Derive authority from the current client revision, never the admin roster."""
        value = challenges.consume(
            request.headers.getlist("X-Houmao-CCCC-Proof"), target(request, raw)
        )
        if value["purpose"] != PROOF_PURPOSE:
            raise ProviderError("unauthorized", 401)
        client, _ = coordinator.store.client(value["enrollment_id"])
        if (
            value["enrollment_revision"] != client.enrollment_revision
            or value["binding"] != client.binding.model_dump()
        ):
            raise ProviderError("unauthorized", 401)
        return client

    def authorize(client: AuthenticatedClient, operation: str) -> None:
        """Enforce the same catalog at enrollment, RPC and subscription."""
        if not allowed(client, operation):
            raise ProviderError("permission_denied", 403)

    @app.post(route_base + "/rpc")
    async def rpc(request: Request) -> dict[str, Any]:
        """Dispatch one allowlisted authenticated operation."""

        raw = await body(request)
        client = authenticate(request, raw)
        try:
            value = json.loads(raw)
            if set(value) not in (
                {"operation", "arguments"},
                {"operation", "arguments", "caller_id"},
            ):
                raise ValueError()
            operation, args = value["operation"], value["arguments"]
            if operation not in _OPERATIONS or not isinstance(args, dict):
                raise ValueError()
            if any(
                k in args
                for k in (
                    "by",
                    "owner",
                    "agent_id",
                    "group_id",
                    "actor_id",
                    "actor_generation",
                    "token",
                )
            ):
                raise ValueError()
        except (ValueError, KeyError, TypeError, RecursionError):
            raise ProviderError("invalid_args", 422) from None
        caller_id = value.get("caller_id")
        if caller_id is not None:
            if (
                client.client_type != "managed"
                or not isinstance(caller_id, str)
                or not 1 <= len(caller_id) <= 2048
            ):
                raise ProviderError("invalid_args", 422)
            client = replace(client, caller_id=caller_id)
        authorize(client, operation)
        result = await coordinator.request(client, operation, args)
        return {"ok": True, "result": result}

    @app.get(route_base + "/stream")
    async def stream(request: Request) -> StreamingResponse:
        """Expose bounded scoped managed offers and recheck revocation."""

        client = authenticate(request, await body(request))
        authorize(client, "lease.stream")
        if client.client_type != "managed":
            raise ProviderError("permission_denied", 403)
        if len(request.query_params.multi_items()) != len(request.query_params):
            raise ProviderError("invalid_args", 422)

        async def frames() -> AsyncIterator[bytes]:
            """Bound subscription duration and reject retired enrollment."""

            iterator = coordinator.offers(client, dict(request.query_params)).__aiter__()
            pending: asyncio.Future[Any] | None = None
            try:
                async with asyncio.timeout(20):
                    while True:
                        coordinator.store.check_client(client)
                        if pending is None:
                            pending = asyncio.ensure_future(anext(iterator))
                        done, _ = await asyncio.wait({pending}, timeout=1)
                        if not done:
                            coordinator.store.check_client(client)
                            yield canonical({"kind": "heartbeat"}) + b"\n"
                            continue
                        try:
                            offer = pending.result()
                            pending = None
                        except StopAsyncIteration:
                            pending = None
                            break
                        frame = canonical({"kind": "offer", "offer": offer}) + b"\n"
                        if len(frame) > 1048576:
                            raise ProviderError("event_too_large", 503)
                        async with coordinator.binding_lock(client.binding):
                            coordinator.store.check_client(client)
                        yield frame
            except TimeoutError:
                pass
            except ProviderError as error:
                yield canonical({"kind": "error", "error": {"code": error.code}}) + b"\n"
            finally:
                if pending is not None:
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
                close = getattr(iterator, "aclose", None)
                if close is not None:
                    await close()

        return StreamingResponse(frames(), media_type="application/x-ndjson")

    return app


class _StartupParser(argparse.ArgumentParser):
    """Suppress sensitive argument values in startup errors."""

    def error(self, message: str) -> NoReturn:
        """Report invalid or obsolete flags without reproducing any arguments."""
        self.exit(
            2,
            "Invalid gateway options. Use --help for deployment settings or admin --help for provisioning.\n",
        )


def main() -> None:
    """Start one explicitly configured private CCCC gateway."""

    if sys.argv[1:2] == ["admin"]:
        from houmao_cccc.service_operator import admin_main

        raise SystemExit(admin_main(sys.argv[2:]))
    parser = _StartupParser(
        description=__doc__,
        allow_abbrev=False,
        epilog="Run houmao-cccc-gateway admin --help to administer a live endpoint.",
    )
    ServiceConfig.add_arguments(parser)
    parser.add_argument("--recover", metavar="OPERATION_ID")
    parser.add_argument("--profile")
    parser.add_argument("--expected-cursor")
    args = parser.parse_args()
    try:
        if args.recover:
            from houmao_cccc.direct import load_profile
            from houmao_cccc.client import ProviderClient

            if not args.profile or args.expected_cursor is None:
                raise ValueError("Recovery requires an explicit operator profile and cursor")
            configuration, credential, _ = load_profile(args.profile, 10.0)

            async def recover() -> dict[str, Any]:
                """Submit one separately enrolled operator recovery action."""
                client = ProviderClient.from_credentials(configuration, credential)
                try:
                    await client.verify_binding()
                    return await client.request(
                        "mail.recover",
                        {"operation_id": args.recover, "expected_cursor": args.expected_cursor},
                    )
                finally:
                    await client.aclose()

            print(json.dumps(asyncio.run(recover()), separators=(",", ":")))
            return
        config = ServiceConfig.from_args(args)
        app = create_app(config)
    except (OSError, ValueError, ProviderError):
        parser.exit(
            2,
            "Invalid CCCC startup or recovery inputs. Use deployment flags or YAML and public admin keys only. For legacy cutover select fresh state and provision bindings and clients via admin.\n",
        )
    uvicorn.run(app, host=config.host, port=config.port, access_log=False)


if __name__ == "__main__":
    main()
