"""Qualify installed clients across OS users and a TLS container boundary.

These tests require an explicit stock binary, Docker and a locally built Houmao wheel.
They start only owned processes and use disposable project-local state.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from houmao_cccc.client_keys import generate_key, prepare_credential
from houmao_cccc.service_protocol import actions_for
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
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("gateway.test"),
                    x509.IPAddress(__import__("ipaddress").ip_address("127.0.0.1")),
                ]
            ),
            critical=False,
        )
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
    core_wheels = sorted(wheelhouse.glob("houmao-*.whl"))
    if (
        not binary
        or not core_wheels
        or subprocess.run(["docker", "info"], capture_output=True).returncode
    ):
        pytest.skip("Requires explicit stock binary, built Houmao wheel and Docker")
    root = Path(tempfile.mkdtemp(prefix="deployment-", dir=PROJECT / "tmp/cccc-stock"))
    root.chmod(0o755)
    provider = StockProvider(Path(binary), PROJECT / "tmp/cccc-stock")
    provider.start()
    process: subprocess.Popen[bytes] | None = None
    private_client = root / "client"
    private_client.mkdir(mode=0o700)
    try:
        group = asyncio.run(provider.group())
        actor = next(a for a in group["actors"] if a["id"] == "sender")
        port = _port()
        endpoint = f"https://gateway.test:{port}/team" if remote else f"http://127.0.0.1:{port}"
        signer = root / "admin-signer.json"
        admin_public = generate_key(signer)["public_key"]
        standalone_signer = private_client / "standalone-signer.json"
        managed_signer = private_client / "managed-signer.json"
        standalone_public = generate_key(standalone_signer)["public_key"]
        managed_public = generate_key(managed_signer)["public_key"]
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
        bindings = [binding, managed_binding]
        enrollments = [
            dict(
                enrollment_id="managed",
                principal_id="receiver",
                client_type="managed",
                binding_id="receiver-binding",
                public_key=managed_public,
                actions=sorted(actions_for("managed")),
            ),
            dict(
                enrollment_id="e",
                principal_id="owner",
                client_type="standalone",
                binding_id="b",
                public_key=standalone_public,
                actions=sorted(actions_for("standalone")),
            ),
        ]
        deployment = dict(
            admin_keys=[{"principal": "fixture-admin", "public_key": admin_public}],
            base_path="/team" if remote else "",
            cccc_home=str(provider.home),
            state_dir=str(root / "state"),
        )
        import yaml

        conf = root / "gateway.yaml"
        conf.write_text(yaml.safe_dump(deployment))
        conf.chmod(0o600)
        credentials = private_client / "credential.json"
        selection = private_client / "researcher.json"
        # A short owned launcher keeps the actual private config out of environment discovery.
        launcher = root / "serve.py"
        launcher.write_text(
            "import argparse\nimport uvicorn\nfrom houmao_cccc.server import create_app\nfrom houmao_cccc.service_config import ServiceConfig\nimport houmao,houmao_cccc\n"
            + f"assert str(houmao.__file__).startswith({str(root / 'installed')!r})\nassert str(houmao_cccc.__file__).startswith({str(root / 'installed')!r})\n"
            + "parser=argparse.ArgumentParser()\nServiceConfig.add_arguments(parser)\n"
            + f"config=ServiceConfig.from_args(parser.parse_args(['--config',{str(conf)!r}]))\n"
            + f"uvicorn.run(create_app(config),host='0.0.0.0',port={port},access_log=False"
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
        # Install the single released Houmao wheel into a private client target without using source imports.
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
            ],
            # Share only the installed code with the second account, even under a private umask.
            umask=0o022,
            check=True,
            capture_output=True,
        )

        for executable in (
            "houmao-mgr",
            "houmao-passive-server",
            "houmao-cccc",
            "houmao-cccc-gateway",
        ):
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
        from houmao_cccc.service_operator import AdminClient

        snapshot = json.loads((root / "state/service.json").read_text())
        # The same certificate validates the loopback address from this trusted host.
        admin_endpoint = f"{'https' if remote else 'http'}://127.0.0.1:{port}" + (
            "/team" if remote else ""
        )
        with httpx.Client(
            verify=ssl.create_default_context(cafile=str(root / "ca.pem")) if remote else True,
            trust_env=False,
        ) as http:
            assert http.get(admin_endpoint + "/v1/cccc/admin/status").status_code == 401
        admin = AdminClient(
            admin_endpoint,
            snapshot["service_id"],
            snapshot["service_public_key"],
            signer=signer,
            ca_bundle=root / "ca.pem" if remote else None,
        )
        descriptors = {}
        try:
            for binding_record in bindings:
                revision = admin.request("GET", "/status")["revision"]
                admin.request("POST", "/bindings", binding_record, expected_revision=revision)
            for enrollment in enrollments:
                revision = admin.request("GET", "/status")["revision"]
                result = admin.request("POST", "/clients", enrollment, expected_revision=revision)
                descriptors[enrollment["enrollment_id"]] = result["descriptor"]
        finally:
            admin.close()
        prepare_credential(
            standalone_signer,
            descriptors["e"],
            endpoint=endpoint,
            service_id=snapshot["service_id"],
            service_public_key=snapshot["service_public_key"],
            binding_id="b",
            output=credentials,
            profile_output=selection,
        )
        prepare_credential(
            managed_signer,
            descriptors["managed"],
            endpoint=endpoint,
            service_id=snapshot["service_id"],
            service_public_key=snapshot["service_public_key"],
            binding_id="receiver-binding",
            output=private_client / "managed-credential.json",
        )
        profile = json.loads(selection.read_text())
        if remote:
            profile["ca_bundle_path"] = str(root / "ca.pem")
            selection.write_text(json.dumps(profile))
        managed_config = {
            **{k: v for k, v in descriptors["managed"]["binding"].items() if k != "agent_id"},
            "endpoint": endpoint,
            "service_id": snapshot["service_id"],
        }
        if remote:
            managed_config["ca_bundle_path"] = str(root / "ca.pem")
        managed_selection = private_client / "managed.json"
        managed_selection.write_text(json.dumps(managed_config))
        managed_selection.chmod(0o600)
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
