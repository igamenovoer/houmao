"""Serve an isolated signed registration for gateway lifecycle integration tests."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread
from typing import Any

import pytest


@contextmanager
def signed_registration(
    socket_root: Path, agent_id: str
) -> Iterator[tuple[Path, dict[str, str], list[str]]]:
    """Yield the plugin configuration, mutable registration, and observed RPC names."""

    pytest.importorskip("houmao_cccc")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from houmao_cccc.service_auth import (
        API_PATH,
        PROOF_PURPOSE,
        SERVER_PURPOSE,
        Challenges,
        encode,
        public_key,
        sign,
    )

    service_id = "svc-lifecycle-e2e"
    binding_id = "bind-lifecycle-e2e"
    enrollment_id = "enroll-lifecycle-e2e"
    server_priv = encode(Ed25519PrivateKey.generate().private_bytes_raw())
    server_pub = public_key(server_priv)
    client_priv = encode(Ed25519PrivateKey.generate().private_bytes_raw())
    client_pub = public_key(client_priv)
    identity = {
        "group_id": "group-e2e",
        "group_generation": "group-gen-1",
        "actor_id": "reviewer",
        "actor_generation": "gen-1",
    }
    binding_doc = {"binding_id": binding_id, "agent_id": agent_id, **identity}
    challenges = Challenges()
    plugin_calls: list[str] = []

    class Receiver(BaseHTTPRequestHandler):
        """Speak the signed CCCC v1 challenge/RPC protocol for gateway plugin continuity."""

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            """Write one JSON response."""

            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            """Serve public CCCC service identity metadata."""

            if self.path == f"{API_PATH}/identity":
                self._send_json(
                    200,
                    {
                        "service_id": service_id,
                        "protocol_version": 1,
                        "incarnation": challenges.incarnation,
                    },
                )
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            """Issue signed challenges and answer authenticated binding RPC calls."""

            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if self.path == f"{API_PATH}/challenge":
                challenge = challenges.issue(
                    service_id,
                    PROOF_PURPOSE,
                    body["target"],
                    client_pub,
                    enrollment_id=enrollment_id,
                    binding=binding_doc,
                    enrollment_revision=1,
                )
                signature = sign(server_priv, {"purpose": SERVER_PURPOSE, "challenge": challenge})
                self._send_json(200, {"challenge": challenge, "signature": signature})
                return
            if self.path == f"{API_PATH}/rpc":
                operation = str(body.get("operation", ""))
                plugin_calls.append(operation)
                if operation == "binding":
                    self._send_json(
                        200,
                        {"ok": True, "result": {"protocol_version": 2, **identity}},
                    )
                    return
                if operation == "capabilities":
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "result": {
                                "protocol_version": 2,
                                "operations": ["binding", "capabilities", "events"],
                            },
                        },
                    )
                    return
                self._send_json(200, {"ok": True, "result": {"events": [], "cursor": "0"}})
                return
            self._send_json(404, {"ok": False, "error": {"code": "not_found"}})

        def log_message(self, format: str, *args: object) -> None:
            """Suppress HTTP server logging during pytest runs."""

    with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as receiver:
        thread = Thread(target=receiver.serve_forever, daemon=True)
        thread.start()
        try:
            endpoint = f"http://127.0.0.1:{receiver.server_port}"
            credential = socket_root / "actor.json"
            credential.write_text(
                json.dumps(
                    {
                        "agent_id": agent_id,
                        "endpoint": endpoint,
                        "service_id": service_id,
                        "binding_id": binding_id,
                        "enrollment_id": enrollment_id,
                        "private_key": client_priv,
                        "server_public_key": server_pub,
                        **identity,
                    }
                ),
                encoding="utf-8",
            )
            credential.chmod(0o600)
            plugins_config = socket_root / "plugins.json"
            plugins_config.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "gateway": {
                            "plugins": {
                                "team": {
                                    "implementation": "cccc",
                                    "config": {
                                        "endpoint": endpoint,
                                        "service_id": service_id,
                                        "binding_id": binding_id,
                                        **identity,
                                        "delivery": {"transport": "pull", "pull_interval": 0.25},
                                    },
                                    "credential_ref": {"file": str(credential)},
                                }
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            yield plugins_config, identity, plugin_calls
        finally:
            receiver.shutdown()
            thread.join()
