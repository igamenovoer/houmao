"""Authenticated service entry point for private stock CCCC access."""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import time
from dataclasses import replace
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from houmao_cccc.client import ProviderError, _OPERATIONS
from houmao_cccc.service_auth import (
    API_PATH,
    SERVER_PURPOSE,
    new_challenge,
    request_target,
    sign,
    verify,
)
from houmao_cccc.service_config import AuthenticatedClient, ServiceConfig, canonical


def create_app(
    config_path: Path, coordinator_factory: Callable[[ServiceConfig], Any] | None = None
) -> FastAPI:
    """Create a service with private enrollment reload and bounded proofs."""

    config = ServiceConfig.from_file(config_path)
    if coordinator_factory is None:
        from houmao_cccc.coordinator import Coordinator

        coordinator_factory = Coordinator
    coordinator = coordinator_factory(config)
    route_base = config.base_path + API_PATH
    incarnation = secrets.token_urlsafe(24)
    challenges: dict[str, dict[str, Any]] = {}
    original = {e.enrollment_id: e for e in config.enrollments}

    async def reload() -> ServiceConfig:
        """Reload revocations while retaining the selected service identity."""

        try:
            current = ServiceConfig.from_file(config_path)
        except (OSError, ValueError):
            raise ProviderError("service_unavailable", 503) from None
        if (
            current.service_id,
            current.private_key,
            current.cccc_home,
            current.state_dir,
            current.bindings,
            current.base_path,
        ) != (
            config.service_id,
            config.private_key,
            config.cccc_home,
            config.state_dir,
            config.bindings,
            config.base_path,
        ):
            raise ProviderError("stale_binding", 409)
        active = {e.enrollment_id: e for e in current.enrollments if not e.revoked}
        for enrollment_id, previous in list(original.items()):
            if active.get(enrollment_id) != previous:
                if hasattr(coordinator, "revoke"):
                    await coordinator.revoke(enrollment_id)
                for nonce, value in list(challenges.items()):
                    if value["enrollment_id"] == enrollment_id:
                        challenges.pop(nonce, None)
                original.pop(enrollment_id, None)
        original.update(active)
        return current

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Supervise the sole upstream coordinator."""

        await coordinator.start()
        try:
            yield
        finally:
            await coordinator.close()

    app = FastAPI(lifespan=lifespan)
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

    @app.get(route_base + "/identity")
    async def identity() -> dict[str, Any]:
        """Expose non-secret service protocol metadata."""

        return {"service_id": config.service_id, "protocol_version": 1, "incarnation": incarnation}

    @app.post(route_base + "/challenge")
    async def challenge(request: Request) -> dict[str, Any]:
        """Issue a signed challenge without granting operational authority."""

        current = await reload()
        try:
            value = json.loads(await body(request))
            enrollment_id = value["enrollment_id"]
            target = value["target"]
            if not isinstance(enrollment_id, str) or not isinstance(target, dict):
                raise ValueError()
            if set(target) != {"method", "path", "query", "body_sha256"} or any(
                not isinstance(v, str) or len(v) > 4096 for v in target.values()
            ):
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            raise ProviderError("invalid_args", 422) from None
        enrollment = next(
            (e for e in current.enrollments if e.enrollment_id == enrollment_id and not e.revoked),
            None,
        )
        binding = next(
            (b for b in current.bindings if enrollment and b.binding_id == enrollment.binding_id),
            None,
        )
        if (
            binding is None
            or value.get("binding_id") != binding.binding_id
            or value.get("agent_id") != binding.agent_id
        ):
            raise ProviderError("unauthorized", 401)
        now = time.time()
        for nonce, entry in list(challenges.items()):
            if entry["expires_at"] < now:
                del challenges[nonce]
        if len(challenges) >= 4096:
            raise ProviderError("service_unavailable", 429)
        value = new_challenge(config.service_id, incarnation, enrollment_id, target)
        value["binding"] = binding.model_dump()
        challenges[value["nonce"]] = value
        return {
            "challenge": value,
            "signature": sign(config.private_key, {"purpose": SERVER_PURPOSE, "challenge": value}),
        }

    async def authenticate(request: Request, raw: bytes) -> AuthenticatedClient:
        """Consume one proof and derive its enrolled binding."""

        current = await reload()
        try:
            proof = json.loads(request.headers.get("X-Houmao-CCCC-Proof", ""))
            value = challenges.pop(proof["nonce"], None)
            signature = proof["signature"]
            if value is None or value["expires_at"] < time.time():
                raise ValueError()
            if value["target"] != request_target(
                request.method, request.url.path, request.url.query, raw
            ):
                raise ValueError()
            enrollment = next(
                e
                for e in current.enrollments
                if e.enrollment_id == value["enrollment_id"] and not e.revoked
            )
            if not verify(enrollment.public_key, signature, value):
                raise ValueError()
            binding = next(b for b in current.bindings if b.binding_id == enrollment.binding_id)
        except (ValueError, KeyError, TypeError, StopIteration):
            raise ProviderError("unauthorized", 401) from None
        return AuthenticatedClient(
            enrollment.enrollment_id,
            enrollment.principal_id,
            enrollment.client_type,
            binding,
            tuple(enrollment.actions),
        )

    def authorize(client: AuthenticatedClient, operation: str) -> None:
        """Require the exact explicitly enrolled action and client type."""

        if operation not in client.actions:
            raise ProviderError("permission_denied", 403)
        managed = (
            operation.startswith("lease.")
            or operation.startswith("chat.notice.")
            or operation == "progress.observations"
        )
        if managed and client.client_type != "managed":
            raise ProviderError("permission_denied", 403)
        if operation == "mail.recover" and client.client_type != "operator":
            raise ProviderError("permission_denied", 403)

    @app.post(route_base + "/rpc")
    async def rpc(request: Request) -> dict[str, Any]:
        """Dispatch one allowlisted authenticated operation."""

        raw = await body(request)
        client = await authenticate(request, raw)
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
        except (ValueError, KeyError, TypeError):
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

        client = await authenticate(request, b"")
        authorize(client, "lease.stream")
        if client.client_type != "managed":
            raise ProviderError("permission_denied", 403)
        if len(request.query_params.multi_items()) != len(request.query_params):
            raise ProviderError("invalid_args", 422)

        async def frames() -> AsyncIterator[bytes]:
            """Bound subscription duration and reject retired enrollment."""

            iterator = coordinator.offers(client, dict(request.query_params)).__aiter__()
            pending: asyncio.Future[Any] | None = None
            original_key = original[client.enrollment_id].public_key
            try:
                async with asyncio.timeout(20):
                    while True:
                        current = await reload()
                        if not any(
                            e.enrollment_id == client.enrollment_id
                            and not e.revoked
                            and e.public_key == original_key
                            and "lease.stream" in e.actions
                            for e in current.enrollments
                        ):
                            raise ProviderError("unauthorized", 401)
                        if pending is None:
                            pending = asyncio.ensure_future(anext(iterator))
                        done, _ = await asyncio.wait({pending}, timeout=1)
                        if not done:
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


def main() -> None:
    """Start one explicitly configured private CCCC gateway."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--recover", metavar="OPERATION_ID")
    parser.add_argument("--profile")
    parser.add_argument("--expected-cursor")
    action.add_argument("--enroll", metavar="ENROLLMENT")
    action.add_argument("--rotate", metavar="ENROLLMENT")
    action.add_argument("--revoke", metavar="ENROLLMENT")
    parser.add_argument("--binding")
    parser.add_argument("--principal")
    parser.add_argument("--client-type", choices=("managed", "standalone", "operator"))
    parser.add_argument("--action", action="append", default=[])
    parser.add_argument("--endpoint")
    parser.add_argument("--credential-output", type=Path)
    args = parser.parse_args()
    try:
        if args.recover:
            from houmao_cccc.direct import load_profile
            from houmao_cccc.client import ProviderClient

            if not args.profile or args.expected_cursor is None or args.enroll or args.revoke:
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
        if args.config is None:
            raise ValueError("Select a private service configuration")
        config = ServiceConfig.from_file(args.config)
        if args.enroll or args.revoke or args.rotate:
            from houmao_cccc.service_operator import enroll, revoke, rotate

            if args.rotate:
                if (
                    not args.credential_output
                    or not args.endpoint
                    or any((args.binding, args.principal, args.client_type, args.action))
                ):
                    raise ValueError("Rotation requires only an endpoint and new credential path")
                rotate(args.config, args.rotate, args.endpoint, args.credential_output)
            elif args.revoke:
                revoke(args.config, args.revoke)
            else:
                if not all(
                    (
                        args.binding,
                        args.principal,
                        args.client_type,
                        args.endpoint,
                        args.credential_output,
                    )
                ):
                    raise ValueError("Enrollment requires explicit fields")
                enroll(
                    args.config,
                    args.enroll,
                    args.binding,
                    args.principal,
                    args.client_type,
                    args.action,
                    args.endpoint,
                    args.credential_output,
                )
            return
        app = create_app(args.config)
    except (OSError, ValueError, ProviderError):
        parser.exit(2, "Invalid private CCCC gateway configuration\n")
    uvicorn.run(app, host=config.host, port=config.port, access_log=False)
