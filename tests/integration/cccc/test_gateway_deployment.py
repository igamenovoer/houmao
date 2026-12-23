"""Qualify installed clients across OS users and a TLS container boundary.

These tests require an explicit stock binary, Docker and locally built wheels.
They start only owned processes and use disposable project-local state.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.x509.oid import NameOID

from houmao_cccc.service_auth import encode, public_key
from houmao_cccc.service_protocol import _FIELDS
from tests.integration.cccc.stock_fixture import StockProvider

PROJECT = Path(__file__).resolve().parents[3]


def _port() -> int:
    """Reserve a fresh test listener port."""

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _tls(root: Path) -> tuple[Path, Path]:
    """Create an isolated CA certificate for the test service hostname."""

    from datetime import UTC, datetime, timedelta

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "gateway.test")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("gateway.test")]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = root / "ca.pem", root / "tls.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    key_path.chmod(0o600)
    return cert_path, key_path


@pytest.mark.parametrize("remote", [False, True], ids=["local-other-user", "container-https"])
def test_installed_profile_crosses_trusted_boundary(remote: bool) -> None:
    """Run a real standalone client without sharing the service's socket."""

    import tempfile

    binary = os.environ.get("HOUMAO_CCCC_STOCK_BINARY")
    wheelhouse = Path(
        os.environ.get("HOUMAO_CCCC_WHEELHOUSE", str(PROJECT / "tmp/cccc-gateway-dist"))
    )
    wheels = sorted(wheelhouse.glob("houmao_cccc-*.whl"))
    core_wheels = sorted(wheelhouse.glob("houmao-*.whl"))
    if (
        not binary
        or not wheels
        or not core_wheels
        or subprocess.run(["docker", "info"], capture_output=True).returncode
    ):
        pytest.skip("Requires explicit stock binary, built optional wheel and Docker")
    root = Path(tempfile.mkdtemp(prefix="deployment-", dir=PROJECT / "tmp/cccc-stock"))
    root.chmod(0o755)
    provider = StockProvider(Path(binary), root)
    provider.start()
    process: subprocess.Popen[bytes] | None = None
    private_client = root / "client"
    private_client.mkdir(mode=0o700)
    try:
        group = asyncio.run(provider.group())
        actor = next(a for a in group["actors"] if a["id"] == "sender")
        port = _port()
        endpoint = f"https://gateway.test:{port}/team" if remote else f"http://127.0.0.1:{port}"
        server_key = encode(ed25519.Ed25519PrivateKey.generate().private_bytes_raw())
        client_key = encode(ed25519.Ed25519PrivateKey.generate().private_bytes_raw())
        binding = {
            "binding_id": "b",
            "agent_id": "owner",
            "group_id": group["group_id"],
            "group_generation": group["generation"],
            "actor_id": "sender",
            "actor_generation": actor["generation"],
        }
        receiver = next(a for a in group["actors"] if a["id"] == "receiver")
        managed_binding = {
            **binding,
            "binding_id": "receiver-binding",
            "agent_id": "owner-receiver",
            "actor_id": "receiver",
            "actor_generation": receiver["generation"],
        }
        managed_key = encode(ed25519.Ed25519PrivateKey.generate().private_bytes_raw())
        config = {
            "service_id": "service",
            "base_path": "/team" if remote else "",
            "private_key": server_key,
            "cccc_home": str(provider.home),
            "state_dir": str(root / "state"),
            "bindings": [binding, managed_binding],
            "enrollments": [
                {
                    "enrollment_id": "managed",
                    "principal_id": "receiver",
                    "client_type": "managed",
                    "binding_id": "receiver-binding",
                    "public_key": public_key(managed_key),
                    "actions": [*_FIELDS, "lease.stream"],
                },
                {
                    "enrollment_id": "e",
                    "principal_id": "owner",
                    "client_type": "standalone",
                    "binding_id": "b",
                    "public_key": public_key(client_key),
                    "actions": [
                        "binding",
                        "capabilities",
                        "members",
                        "chat.send",
                        "chat.reply",
                        "chat.handle",
                        "chat.inbox.status",
                        "chat.inbox.list",
                        "chat.inbox.details",
                        "chat.inbox.ack",
                        "mail.send",
                        "mail.reply",
                        "mail.peek",
                        "mail.cursor",
                        "mail.read",
                        "mail.read-receipts",
                        "mail.history",
                        "mail.handle",
                        "chat.history",
                        "chat.reconcile",
                        "progress.status",
                        "chat.deliveries",
                    ],
                },
            ],
        }
        conf = root / "service.json"
        conf.write_text(json.dumps(config))
        conf.chmod(0o600)
        credential = {
            **binding,
            "endpoint": endpoint,
            "service_id": "service",
            "enrollment_id": "e",
            "private_key": client_key,
            "server_public_key": public_key(server_key),
        }
        credentials = private_client / "credential.json"
        credentials.write_text(json.dumps(credential))
        credentials.chmod(0o600)
        profile = {
            "schema_version": 2,
            "agent_id": "owner",
            "endpoint": endpoint,
            "service_id": "service",
            "binding_id": "b",
            "group_id": group["group_id"],
            "group_generation": group["generation"],
            "actor_id": "sender",
            "actor_generation": actor["generation"],
            "credential_ref": str(credentials),
        }
        # A short owned launcher keeps the actual private config out of environment discovery.
        launcher = root / "serve.py"
        launcher.write_text(
            "from pathlib import Path\nimport uvicorn\nfrom houmao_cccc.server import create_app\nimport houmao,houmao_cccc\n"
            + f"assert str(houmao.__file__).startswith({str(root / 'installed')!r})\nassert str(houmao_cccc.__file__).startswith({str(root / 'installed')!r})\n"
            + f"uvicorn.run(create_app(Path({str(conf)!r})),host='0.0.0.0',port={port},access_log=False"
            + (
                ",ssl_certfile="
                + repr(str(_tls(root)[0]))
                + ",ssl_keyfile="
                + repr(str(root / "tls.key"))
                if remote
                else ""
            )
            + ")\n"
        )
        if remote:
            profile["ca_bundle_path"] = str(root / "ca.pem")
        managed_config = {
            k: v
            for k, v in profile.items()
            if k not in {"schema_version", "agent_id", "credential_ref"}
        }
        managed_config.update(
            binding_id="receiver-binding",
            actor_id="receiver",
            actor_generation=receiver["generation"],
        )
        managed_credential = {
            **credential,
            **managed_binding,
            "enrollment_id": "managed",
            "private_key": managed_key,
        }
        for name, value in (
            ("managed.json", managed_config),
            ("managed-credential.json", managed_credential),
        ):
            selected_file = private_client / name
            selected_file.write_text(json.dumps(value))
            selected_file.chmod(0o600)
        selection = private_client / "researcher.json"
        selection.write_text(json.dumps(profile))
        selection.chmod(0o600)
        # Install the released wheel into a private client target without using its source package.
        target = root / "installed"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--no-deps",
                "--target",
                str(target),
                str(core_wheels[-1]),
                str(wheels[-1]),
            ],
            # Share only the installed code with the second account, even under a private umask.
            umask=0o022,
            check=True,
            capture_output=True,
        )

        for executable in ("houmao-cccc", "houmao-cccc-gateway"):
            help_result = subprocess.run(
                [sys.executable, str(target / "bin" / executable), "--help"],
                cwd=root,
                env={**os.environ, "PYTHONPATH": str(target)},
                capture_output=True,
                text=True,
            )
            assert help_result.returncode == 0, help_result.stderr
            assert executable in help_result.stdout

        def start_service() -> subprocess.Popen[bytes]:
            """Restart the installed service against its existing durable state."""
            process = subprocess.Popen(
                [sys.executable, str(launcher)],
                env={**os.environ, "PYTHONPATH": str(target)},
                stdout=(root / "server.log").open("wb"),
                stderr=subprocess.STDOUT,
            )
            deadline = time.monotonic() + 20
            with httpx.Client(verify=False, trust_env=False) as http:
                while time.monotonic() < deadline:
                    try:
                        if (
                            http.get(
                                f"{'https' if remote else 'http'}://127.0.0.1:{port}{'/team' if remote else ''}/v1/cccc/identity"
                            ).status_code
                            == 200
                        ):
                            break
                    except httpx.HTTPError:
                        time.sleep(0.1)
                else:
                    pytest.fail((root / "server.log").read_text())
            return process

        process = start_service()
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-v",
                f"{private_client}:{private_client}",
                "ubuntu:24.04",
                "chown",
                "-R",
                "2002:2002",
                str(private_client),
            ],
            check=True,
            capture_output=True,
        )
        managed_script = root / "managed_client.py"
        managed_script.write_text(
            (Path(__file__).with_name("installed_managed_client.py")).read_text()
        )
        script = root / "client.py"
        script.write_text(
            "import os,socket\nfrom pathlib import Path\n"
            + f"assert os.getuid()==2002\nassert not os.access({str(provider.home)!r},os.R_OK)\n"
            + f"import houmao, houmao_cccc\nassert str(houmao.__file__).startswith({str(target)!r})\nassert str(houmao_cccc.__file__).startswith({str(target)!r})\n"
            + "from houmao_cccc.cli import main\nimport sys,runpy\n"
            + f"if '--managed' in sys.argv:\n sys.argv=[sys.argv[0],{str(private_client)!r},{'push' if remote else 'pull'!r},{str(target)!r}]\n runpy.run_path({str(managed_script)!r},run_name='__main__')\nelse:\n main()\n"
        )

        script.chmod(0o644)
        managed_script.chmod(0o644)
        if remote:
            (root / "ca.pem").chmod(0o644)

        def invoke(*arguments: str, failed: bool = False) -> dict[str, Any]:
            """Invoke the installed CLI under another OS account."""
            result = subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--user",
                    "2002:2002",
                    "--network",
                    "bridge" if remote else "host",
                    "--add-host",
                    "gateway.test:host-gateway",
                    "-v",
                    f"{Path(sys.prefix)}:{Path(sys.prefix)}:ro",
                    "-v",
                    f"{target}:{target}:ro",
                    "-v",
                    f"{script}:{script}:ro",
                    "-v",
                    f"{managed_script}:{managed_script}:ro",
                    "-v",
                    f"{root / 'ca.pem'}:{root / 'ca.pem'}:ro"
                    if remote
                    else f"{script}:{script}:ro",
                    "-v",
                    f"{private_client}:{private_client}",
                    "-e",
                    f"PYTHONPATH={target}",
                    "-e",
                    f"HOUMAO_CCCC_PROFILE_DIR={private_client}",
                    "ubuntu:24.04",
                    sys.executable,
                    str(script),
                    "--profile",
                    "researcher",
                    "--json",
                    *arguments,
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert result.returncode == (1 if failed else 0), result.stderr
            return json.loads(result.stderr if failed else result.stdout)

        sent = invoke("chat", "send", "--to", "receiver", "--text", "cross-domain qualification")
        assert sent["status"] == "stored"
        assert invoke("--managed")["managed"] is True
        assert invoke("chat", "preview", sent["handle"])["preview"] == "cross-domain qualification"
        assert invoke("chat", "history")["messages"]
        assert invoke("chat", "progress", sent["handle"])["progress"]["recipient_count"] == 1
        assert invoke("chat", "reconcile", sent["operation_id"])["status"] == "stored"
        assert invoke("chat", "inbox")["messages"]
        managed_reply_handle = invoke("chat", "inbox")["messages"][0]["handle"]
        assert invoke("chat", "get-body", managed_reply_handle)["body"] == "managed review"
        invoke("chat", "mark-read", managed_reply_handle)
        asyncio.run(
            provider.native.call(
                "message_send",
                {
                    "group_id": group["group_id"],
                    "by": "receiver",
                    "to": ["sender"],
                    "text": "review requested",
                    "message_mode": "send",
                },
            )
        )
        inbox = invoke("chat", "inbox")
        handle = inbox["messages"][0]["handle"]
        assert invoke("chat", "get-body", handle)["body"] == "review requested"
        assert invoke("chat", "reply", handle, "--text", "review complete")["status"] == "stored"
        assert invoke("chat", "mark-read", handle)["status"] == "read"
        assert invoke("chat", "inbox")["messages"] == []
        asyncio.run(
            provider.native.call(
                "message_send",
                {
                    "group_id": group["group_id"],
                    "by": "receiver",
                    "to": ["sender"],
                    "text": "deferred review",
                    "message_mode": "mail",
                },
            )
        )
        assert invoke("mail", "peek")["messages"]
        consumed = invoke("mail", "consume")
        assert consumed["consumed"] is True
        assert invoke("mail", "receipt", consumed["receipt"]["operation_id"])
        process.terminate()
        process.wait(timeout=10)
        process = None
        unavailable = invoke(
            "chat", "send", "--to", "receiver", "--text", "outage must not send", failed=True
        )
        assert unavailable["dispatch_outcome"] == "not_sent"
        process = start_service()
        assert invoke("chat", "inbox")["messages"] == []
        assert invoke("mail", "receipt", consumed["receipt"]["operation_id"])["found"] is True

        history = asyncio.run(
            provider.native.call(
                "message_history",
                {
                    "group_id": group["group_id"],
                    "actor_id": "receiver",
                    "by": "receiver",
                    "limit": 5,
                },
            )
        )
        assert any(
            e["by"] == "sender" and e["data"]["text"] == "cross-domain qualification"
            for e in history["messages"]
        )
    finally:
        if process:
            process.terminate()
            process.wait(timeout=10)
        provider.stop()
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-v",
                f"{private_client}:{private_client}",
                "ubuntu:24.04",
                "chown",
                "-R",
                f"{os.getuid()}:{os.getgid()}",
                str(private_client),
            ],
            capture_output=True,
        )
