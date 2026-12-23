"""Pinned remote administration and client-owned credential preparation."""

from __future__ import annotations

import json
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from houmao_cccc.cli import run
from houmao_cccc.client_keys import export_key, generate_key, prepare_credential
from houmao_cccc.direct import load_profile
from houmao_cccc.service_auth import (
    SERVER_PURPOSE,
    encode,
    fingerprint,
    public_key,
    sign,
    verify,
)
from houmao_cccc.service_operator import AdminClient, AdminError


def _key() -> str:
    """Create a disposable signer."""
    return encode(Ed25519PrivateKey.generate().private_bytes_raw())


def _transport(server: str, *, fault: str = "", signed: bool = False) -> httpx.MockTransport:
    """Model request-bound challenge issuance and a protected resource."""
    issued: dict[str, Any] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        """Verify the exact signed request before returning a public result."""
        nonlocal issued
        if fault == "redirect":
            return httpx.Response(307, headers={"Location": "https://other.invalid/"})
        if fault == "offline":
            raise httpx.ConnectError("unavailable")
        if request.url.path.endswith("/admin-challenge"):
            value = json.loads(request.content)
            issued = {
                **value,
                "service_id": "service",
                "nonce": "nonce",
                "expires_at": int(time.time()) + 30,
                "key_id": fingerprint(value["public_key"]),
                "incarnation": "live",
                "roster_revision": 0,
            }
            if fault == "target":
                issued["target"] = {**issued["target"], "path": "/wrong"}
            return httpx.Response(
                200,
                json={
                    "challenge": issued,
                    "signature": sign(server, {"purpose": SERVER_PURPOSE, "challenge": issued}),
                },
            )
        assert request.url.path.startswith("/base/v1/cccc/admin/")
        assert request.method == issued["target"]["method"]
        assert request.url.query.decode() == issued["target"]["query"]
        if signed:
            proof = json.loads(request.headers["X-Houmao-CCCC-Proof"])
            assert proof["nonce"] == issued["nonce"]
            assert verify(issued["public_key"], proof["signature"], issued)
        else:
            assert "X-Houmao-CCCC-Proof" not in request.headers
        return httpx.Response(409 if fault == "conflict" else 200, json={"revision": 1})

    return httpx.MockTransport(handle)


@pytest.mark.parametrize("signed,first", [(False, False), (True, False), (True, True)])
def test_admin_remote_proofs(tmp_path: Path, signed: bool, first: bool) -> None:
    """Use open, keyed and first-registration calls without service files."""
    server, signer = _key(), tmp_path / "signer.json"
    generate_key(signer)
    client = AdminClient(
        "https://selected.example/base",
        "service",
        public_key(server),
        signer if signed else None,
        transport=_transport(server, signed=signed),
    )
    try:
        assert client.request("POST", "/keys", {"principal": "admin"}, 0, first) == {"revision": 1}
    finally:
        client.close()


@pytest.mark.parametrize(
    "fault,code,status",
    [
        ("redirect", "redirect_refused", 307),
        ("offline", "service_unavailable", 0),
        ("target", "service_identity_mismatch", 0),
        ("conflict", "admin_request_failed", 409),
    ],
)
def test_admin_failure_has_no_fallback(fault: str, code: str, status: int) -> None:
    """Keep transport, pin and revision failures explicit."""
    server = _key()
    client = AdminClient(
        "https://selected.example/base",
        "service",
        public_key(server),
        transport=_transport(server, fault=fault),
    )
    with pytest.raises(AdminError) as error:
        client.request("GET", "/status")
    assert (error.value.m_code, error.value.m_status) == (code, status)
    client.close()


def test_wrong_service_pin_and_plaintext_are_refused() -> None:
    """Refuse unsafe remote HTTP and an unexpected listener signer."""
    with pytest.raises(ValueError):
        AdminClient("http://remote.example", "service", public_key(_key()))
    client = AdminClient(
        "https://selected.example/base", "service", public_key(_key()), transport=_transport(_key())
    )
    with pytest.raises(AdminError, match="service_identity_mismatch"):
        client.request("GET", "/status")
    client.close()


def _descriptor(signer: Path) -> dict[str, Any]:
    """Create public metadata suitable for a standalone enrollment."""
    return {
        "service_id": "service",
        "service_public_key": public_key(_key()),
        "binding": {
            "binding_id": "binding",
            "agent_id": "owner",
            "group_id": "group",
            "group_generation": "gg",
            "actor_id": "actor",
            "actor_generation": "ag",
        },
        "enrollment_id": "enrolled",
        "principal_id": "principal",
        "client_type": "standalone",
        "actions": ["binding"],
        "key_id": fingerprint(public_key(json.loads(signer.read_bytes())["private_key"])),
    }


def test_client_local_keys_and_standalone_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Import with explicit pins and use the existing profile loader without an agent runtime."""
    signer, credential, profile = (
        tmp_path / "signer",
        tmp_path / "credential",
        tmp_path / "researcher.json",
    )
    public = generate_key(signer)
    assert public["public_key"].startswith("ssh-ed25519 ")
    assert export_key(signer) == public["public_key"]
    assert signer.stat().st_mode & 0o777 == 0o600
    descriptor = _descriptor(signer)
    prepare_credential(
        signer,
        descriptor,
        endpoint="http://127.0.0.1:8850/base",
        service_id="service",
        service_public_key=descriptor["service_public_key"],
        binding_id="binding",
        output=credential,
        profile_output=profile,
    )
    monkeypatch.setenv("HOUMAO_CCCC_PROFILE_DIR", str(tmp_path))
    config, _, _ = load_profile("researcher", 5)
    assert config.binding_id == "binding"
    assert credential.stat().st_mode & 0o777 == 0o600
    assert profile.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        generate_key(signer)


@pytest.mark.parametrize("change", ["key_id", "service_id", "service_public_key", "binding_id"])
def test_descriptor_mismatches_do_not_write(tmp_path: Path, change: str) -> None:
    """Require agreement between intended service, binding, signer and enrollment."""
    signer, output = tmp_path / "signer", tmp_path / "credential"
    generate_key(signer)
    descriptor = _descriptor(signer)
    pin = descriptor["service_public_key"]
    if change == "binding_id":
        descriptor["binding"]["binding_id"] = "different"
    else:
        descriptor[change] = "different"
    with pytest.raises(ValueError):
        prepare_credential(
            signer,
            descriptor,
            endpoint="http://127.0.0.1",
            service_id="service",
            service_public_key=pin,
            binding_id="binding",
            output=output,
        )
    assert not output.exists()


def test_key_cli_requires_no_profile(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Generate and export locally while keeping private material out of stdout."""
    signer = tmp_path / "key"
    assert run(["key", "generate", "--output", str(signer)]) == 0
    public = json.loads(capsys.readouterr().out)
    assert "private_key" not in public
    assert run(["key", "export", "--signer", str(signer)]) == 0
    assert json.loads(capsys.readouterr().out)["public_key"] == public["public_key"]
    signer.chmod(0o644)
    assert run(["key", "export", "--signer", str(signer)]) == 1


def test_verified_https_transport(tmp_path: Path) -> None:
    """Use an actual TLS listener with an explicit trusted certificate."""
    certificate, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=DNS:localhost",
            "-keyout",
            str(key),
            "-out",
            str(certificate),
        ],
        check=True,
        capture_output=True,
    )
    signer = _key()

    class Handler(BaseHTTPRequestHandler):
        """Serve the challenge over a real verified TLS connection."""

        def do_POST(self) -> None:
            """Return a signed listener challenge."""
            value = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            value.update(
                service_id="service",
                nonce="nonce",
                expires_at=int(time.time()) + 30,
                incarnation="live",
                roster_revision=0,
                key_id=fingerprint(value["public_key"]),
            )
            self._reply(
                {
                    "challenge": value,
                    "signature": sign(signer, {"purpose": SERVER_PURPOSE, "challenge": value}),
                }
            )

        def do_GET(self) -> None:
            """Return an open status response."""
            self._reply({"mode": "open"})

        def _reply(self, value: dict[str, Any]) -> None:
            """Return bounded JSON."""
            data = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: Any) -> None:
            """Suppress request logging in this isolated fixture."""

    listener = HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    listener.socket = context.wrap_socket(listener.socket, server_side=True)
    thread = threading.Thread(target=listener.serve_forever, daemon=True)
    thread.start()
    endpoint = f"https://localhost:{listener.server_port}/base"
    client = AdminClient(endpoint, "service", public_key(signer), ca_bundle=certificate)
    try:
        assert client.request("GET", "/status") == {"mode": "open"}
        untrusted = AdminClient(endpoint, "service", public_key(signer))
        with pytest.raises(AdminError, match="service_unavailable"):
            untrusted.request("GET", "/status")
        untrusted.close()
    finally:
        client.close()
        listener.shutdown()
        listener.server_close()
        thread.join()


@pytest.mark.parametrize(
    "resource,arguments,method,path,payload",
    [
        ("status", [], "GET", "/status", None),
        ("keys", ["list"], "GET", "/keys", None),
        (
            "keys",
            ["add", "--principal", "admin", "--public-key", "ssh-ed25519 public"],
            "POST",
            "/keys",
            {"principal": "admin", "public_key": "ssh-ed25519 public"},
        ),
        ("keys", ["remove", "key-id"], "DELETE", "/keys/key-id", None),
        ("bindings", ["list"], "GET", "/bindings", None),
        ("bindings", ["create"], "POST", "/bindings", {"binding_id": "binding"}),
        ("bindings", ["retire", "binding"], "DELETE", "/bindings/binding", None),
        ("clients", ["list"], "GET", "/clients", None),
        ("clients", ["enroll"], "POST", "/clients", {"binding_id": "binding"}),
        (
            "clients",
            ["permissions", "enrolled", "--action", "binding"],
            "PUT",
            "/clients/enrolled/permissions",
            {"actions": ["binding"]},
        ),
        (
            "clients",
            ["rotate", "enrolled", "--public-key", "ssh-ed25519 public"],
            "PUT",
            "/clients/enrolled/key",
            {"public_key": "ssh-ed25519 public"},
        ),
        ("clients", ["revoke", "enrolled"], "DELETE", "/clients/enrolled", None),
    ],
)
def test_admin_cli_resource_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    resource: str,
    arguments: list[str],
    method: str,
    path: str,
    payload: dict[str, Any] | None,
) -> None:
    """Map every documented command to the selected remote resource and revision."""
    from houmao_cccc import service_operator

    data = tmp_path / "public.json"
    data.write_text('{"binding_id":"binding"}')
    captured: list[Any] = []

    class Remote:
        """Capture HTTP operations without any service storage access."""

        def __init__(self, *args: Any) -> None:
            """Accept the explicit endpoint and pin selection."""

        def request(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            """Record the resource and return a revision."""
            captured.append(args)
            return {"revision": 8}

        def close(self) -> None:
            """Release the selected client."""

    monkeypatch.setattr(service_operator, "AdminClient", Remote)
    tail = list(arguments)
    if method != "GET":
        tail += ["--expected-revision", "7"]
    if arguments and arguments[0] in {"create", "enroll"}:
        tail += ["--data", str(data)]
    assert (
        service_operator.admin_main(
            [
                "--endpoint",
                "https://selected.example",
                "--service-id",
                "service",
                "--service-public-key",
                public_key(_key()),
                resource,
                *tail,
            ]
        )
        == 0
    )
    assert captured[0][:4] == (method, path, payload, 7 if method != "GET" else None)
    assert json.loads(capsys.readouterr().out) == {"revision": 8}


def test_managed_credential_and_private_references(tmp_path: Path) -> None:
    """Prepare a managed credential and refuse public or symlinked signers."""
    signer = tmp_path / "signer"
    generate_key(signer)
    descriptor = _descriptor(signer)
    descriptor["client_type"] = "managed"
    output = tmp_path / "managed"
    prepare_credential(
        signer,
        descriptor,
        endpoint="https://selected.example",
        service_id="service",
        service_public_key=descriptor["service_public_key"],
        binding_id="binding",
        output=output,
    )
    assert json.loads(output.read_bytes())["agent_id"] == "owner"
    link = tmp_path / "link"
    link.symlink_to(signer)
    with pytest.raises(ValueError):
        export_key(link)
    signer.chmod(0o644)
    with pytest.raises(ValueError):
        export_key(signer)


def test_credential_import_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Prepare an explicitly selected enrollment through the installed client parser."""
    signer, descriptor_file, output = (
        tmp_path / "signer",
        tmp_path / "descriptor",
        tmp_path / "credential",
    )
    generate_key(signer)
    descriptor = _descriptor(signer)
    descriptor_file.write_text(json.dumps(descriptor))
    assert (
        run(
            [
                "credential",
                "import",
                "--signer",
                str(signer),
                "--descriptor",
                str(descriptor_file),
                "--endpoint",
                "https://selected.example",
                "--service-id",
                "service",
                "--service-public-key",
                descriptor["service_public_key"],
                "--binding-id",
                "binding",
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == {
        "enrollment_id": "enrolled",
        "binding_id": "binding",
        "service_id": "service",
    }
    assert (
        json.loads(output.read_bytes())["private_key"]
        == json.loads(signer.read_bytes())["private_key"]
    )


def test_documented_grants_match_client_type_catalog() -> None:
    """Keep the package guide's explicit grant examples valid for their client types."""
    import re
    from houmao_cccc.service_protocol import actions_for

    guide = Path(__file__).parents[3] / "packages/houmao-cccc/README.md"
    paragraph = next(
        line for line in guide.read_text().splitlines() if line.startswith("The shared catalog")
    )
    common, managed = paragraph.split("Managed clients alone", 1)
    managed, standalone = managed.split("Standalone clients alone", 1)
    standalone, operator = standalone.split("Recovery operators alone", 1)

    def grants(text: str) -> set[str]:
        """Extract the explicit action names from one audience section."""
        return set(re.findall(r"`([a-z]+(?:\.[a-z-]+)*)`", text))

    for client_type in ("managed", "standalone", "operator"):
        assert grants(common) <= actions_for(client_type)
    assert grants(managed) <= actions_for("managed")
    assert grants(standalone) <= actions_for("standalone")
    assert grants(operator) <= actions_for("operator")


def test_documented_admin_routes_equal_registered_routes(tmp_path: Path) -> None:
    """Keep the reference resource table synchronized with the actual HTTP router."""
    from houmao_cccc.server import create_app
    from houmao_cccc.service_config import ServiceConfig

    app = create_app(ServiceConfig(cccc_home=tmp_path / "home", state_dir=tmp_path / "state"))
    registered = {
        (method, route.path.removeprefix("/v1/cccc/admin"))
        for route in app.routes
        if route.path.startswith("/v1/cccc/admin/")
        for method in route.methods
    }
    import re

    guide = Path(__file__).parents[3] / "docs/reference/gateway/cccc.md"
    documented = set(
        re.findall(
            r"\| (GET|POST|PUT|DELETE) \| `(/[^`]+)` \|",
            guide.read_text().split("### Resource Table", 1)[1],
        )
    )
    assert documented == registered


def test_recovery_operator_profile_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Build the explicit operator profile consumed by the separate recovery command."""
    signer, credential, profile = (
        tmp_path / "signer",
        tmp_path / "credential",
        tmp_path / "recovery.json",
    )
    generate_key(signer)
    descriptor = _descriptor(signer)
    descriptor.update(client_type="operator", actions=["binding", "mail.recover"])
    prepare_credential(
        signer,
        descriptor,
        endpoint="http://127.0.0.1:8850",
        service_id="service",
        service_public_key=descriptor["service_public_key"],
        binding_id="binding",
        output=credential,
        profile_output=profile,
    )
    monkeypatch.setenv("HOUMAO_CCCC_PROFILE_DIR", str(tmp_path))
    config, selected, _ = load_profile("recovery", 10)
    assert config.binding_id == "binding"
    assert json.loads(selected)["enrollment_id"] == "enrolled"
