"""Remote administration of the running CCCC gateway."""

from __future__ import annotations

import argparse
import json
import os
import ssl
import time
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import urlencode, urlsplit

import httpx

from houmao_cccc.configuration import normalize_endpoint
from houmao_cccc.service_auth import (
    ADMIN_PURPOSE,
    FIRST_PURPOSE,
    API_PATH,
    SERVER_PURPOSE,
    public_key,
    request_target,
    sign,
    verify,
    fingerprint,
)
from houmao_cccc.service_config import canonical, check_private_file


def write_private(path: Path, value: Any, *, replace: bool = False) -> None:
    """Write private JSON using an exclusive file and optional atomic replacement."""
    if not path.is_absolute():
        raise ValueError("Private output requires an absolute path")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("Unsafe private output")
    temporary = path.with_name(path.name + ".new") if replace else path
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
        json.dump(value, stream, ensure_ascii=True, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    if replace:
        os.replace(temporary, path)


class _AdminParser(argparse.ArgumentParser):
    """Keep selected private references out of syntax diagnostics."""

    def error(self, message: str) -> NoReturn:
        """Emit a fixed usage failure."""
        self.exit(2, '{"error_code":"invalid_admin_usage"}\n')


class AdminError(Exception):
    """Report a bounded administration failure without server response bodies."""

    def __init__(self, code: str, status: int = 0) -> None:
        """Retain only the safe error category and HTTP status."""
        super().__init__(code)
        self.m_code: str = code
        self.m_status: int = status


class AdminClient:
    """Use pinned, request-bound proofs over a selected verified endpoint."""

    def __init__(
        self,
        endpoint: str,
        service_id: str,
        service_public_key: str,
        signer: Path | None = None,
        ca_bundle: Path | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """Select the endpoint, public pin and optional locally held signer."""
        self.m_endpoint: str = normalize_endpoint(endpoint)
        self.m_service_id: str = service_id
        self.m_public_key: str = service_public_key
        self.m_signer: str | None = None
        if signer is not None:
            check_private_file(signer)
            self.m_signer = str(json.loads(signer.read_bytes())["private_key"])
            public_key(self.m_signer)
        self.m_client: httpx.Client = httpx.Client(
            transport=transport,
            follow_redirects=False,
            trust_env=False,
            timeout=15,
            verify=ssl.create_default_context(cafile=str(ca_bundle)) if ca_bundle else True,
        )

    def close(self) -> None:
        """Close the HTTP connection pool."""
        self.m_client.close()

    def _send(self, method: str, path: str, raw: bytes, headers: dict[str, str]) -> dict[str, Any]:
        """Send a bounded request and reject every redirect."""
        try:
            with self.m_client.stream(
                method, self.m_endpoint + API_PATH + path, content=raw, headers=headers
            ) as response:
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > 1048576:
                        raise AdminError("invalid_response")
                if response.is_redirect:
                    raise AdminError("redirect_refused", response.status_code)
                if response.status_code >= 400:
                    raise AdminError("admin_request_failed", response.status_code)
                value = json.loads(data)
                if not isinstance(value, dict):
                    raise ValueError()
                return value
        except httpx.HTTPError:
            raise AdminError("service_unavailable") from None
        except (ValueError, TypeError):
            raise AdminError("invalid_response") from None

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        expected_revision: int | None = None,
        first: bool = False,
        *,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Pin the listener before issuing one optional signed resource request."""
        if (
            not path.startswith("/")
            or "?" in path
            or "#" in path
            or any(segment in {".", ".."} for segment in path.split("/"))
        ):
            raise ValueError("Invalid admin resource")
        raw = canonical(body) if body is not None else b""
        params: dict[str, str | int] = {}
        if expected_revision is not None:
            params["expected_revision"] = expected_revision
        if cursor is not None:
            params["cursor"] = cursor
        if limit is not None:
            params["limit"] = limit
        query = urlencode(params)
        target_path = urlsplit(self.m_endpoint).path + API_PATH + "/admin" + path
        target = request_target(method, target_path, query, raw)
        # Even unsigned administration verifies the selected listener's private-key possession.
        from houmao_cccc.service_auth import encode
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        probe = self.m_signer or encode(Ed25519PrivateKey.generate().private_bytes_raw())
        purpose = FIRST_PURPOSE if first else ADMIN_PURPOSE
        response = self._send(
            "POST",
            "/admin-challenge",
            canonical(
                {
                    "purpose": purpose,
                    "public_key": public_key(probe),
                    "target": target,
                }
            ),
            {},
        )
        value = response.get("challenge")
        if (
            not isinstance(value, dict)
            or value.get("service_id") != self.m_service_id
            or value.get("purpose") != purpose
            or value.get("target") != target
            or value.get("key_id") != fingerprint(public_key(probe))
            or not isinstance(value.get("nonce"), str)
            or not value["nonce"]
            or not isinstance(value.get("incarnation"), str)
            or not value["incarnation"]
            or type(value.get("roster_revision")) is not int
            or value["roster_revision"] < 0
            or type(value.get("expires_at")) is not int
            or not time.time() <= value["expires_at"] <= time.time() + 60
            or not verify(
                self.m_public_key,
                str(response.get("signature", "")),
                {"purpose": SERVER_PURPOSE, "challenge": value},
            )
        ):
            raise AdminError("service_identity_mismatch")
        headers = {"Content-Type": "application/json"}
        if self.m_signer is not None:
            headers["X-Houmao-CCCC-Proof"] = json.dumps(
                {
                    "nonce": value["nonce"],
                    "signature": sign(self.m_signer, value),
                }
            )
        elif first:
            raise ValueError("First registration requires a signer")
        return self._send(method, "/admin" + path + ("?" + query if query else ""), raw, headers)


def admin_main(argv: list[str]) -> int:
    """Run HTTP administration without reading service storage."""
    parser = _AdminParser(
        description="Administer a running CCCC gateway. Open services allow anyone to enroll clients."
    )
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--service-id", required=True)
    parser.add_argument("--service-public-key", required=True)
    parser.add_argument("--signer", type=Path)
    parser.add_argument("--ca-bundle", type=Path)
    sub = parser.add_subparsers(dest="resource", required=True)
    sub.add_parser("status")
    choices = {
        "keys": ("list", "add", "remove"),
        "bindings": ("list", "create", "retire"),
        "clients": ("list", "enroll", "permissions", "rotate", "revoke"),
    }
    for resource, actions in choices.items():
        group = sub.add_parser(resource).add_subparsers(dest="action", required=True)
        for action in actions:
            item = group.add_parser(action)
            if action == "list":
                item.add_argument("--cursor")
                item.add_argument("--limit", type=int)
            else:
                item.add_argument("--expected-revision", required=True, type=int)
            if action in {"remove", "retire", "permissions", "rotate", "revoke"}:
                item.add_argument("id")
            if action in {"create", "enroll"}:
                item.add_argument("--data", type=Path, required=True)
            if action in {"add", "rotate"}:
                item.add_argument("--public-key", required=True)
            if action == "add":
                item.add_argument("--principal", required=True)
                item.add_argument("--first", action="store_true")
            if action == "permissions":
                item.add_argument("--action", dest="grants", action="append", default=[])
    args = parser.parse_args(argv)
    client: AdminClient | None = None
    try:
        path = "/" + args.resource
        method, payload = "GET", None
        action = getattr(args, "action", "list")
        if action in {"add", "create", "enroll"}:
            method = "POST"
            payload = (
                json.loads(args.data.read_bytes())
                if action != "add"
                else {"principal": args.principal, "public_key": args.public_key}
            )
        elif action in {"remove", "retire", "revoke"}:
            method, path = "DELETE", path + "/" + args.id
        elif action in {"rotate", "permissions"}:
            method, path = (
                "PUT",
                path + "/" + args.id + ("/key" if action == "rotate" else "/permissions"),
            )
            payload = (
                {"public_key": args.public_key} if action == "rotate" else {"actions": args.grants}
            )
        client = AdminClient(
            args.endpoint, args.service_id, args.service_public_key, args.signer, args.ca_bundle
        )
        result = client.request(
            method,
            path,
            payload,
            getattr(args, "expected_revision", None),
            getattr(args, "first", False),
            cursor=getattr(args, "cursor", None),
            limit=getattr(args, "limit", None),
        )
        print(json.dumps(result))
        return 0
    except AdminError as error:
        print(json.dumps({"error_code": error.m_code, "status": error.m_status}))
        return 1
    except (ValueError, OSError, KeyError, TypeError):
        print(json.dumps({"error_code": "invalid_admin_input"}))
        return 1
    finally:
        if client is not None:
            client.close()
