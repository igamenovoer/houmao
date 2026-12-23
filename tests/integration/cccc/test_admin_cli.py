"""Live administrative CLI provisioning against an explicitly selected stock daemon."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from houmao_cccc.client_keys import generate_key, prepare_credential
from tests.integration.cccc.stock_fixture import StockProvider
from tests.integration.cccc.test_cli_startup import _admin, _listener


def test_stock_binding_and_client_cli_resources(tmp_path: Path) -> None:
    """Exercise binding and every client mutation over the installed HTTP CLI."""
    selected = os.environ.get("HOUMAO_CCCC_STOCK_BINARY")
    if not selected:
        pytest.skip("Select HOUMAO_CCCC_STOCK_BINARY for live admin qualification")
    root = Path(__file__).parents[3] / "tmp/cccc-admin-cli"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    provider = StockProvider(Path(selected), root)
    client = tmp_path / "client"
    client.mkdir(mode=0o700)
    try:
        provider.start()
        group = asyncio.run(provider.group())
        signer = client / "client-key"
        public = generate_key(signer)
        with _listener(
            tmp_path / "server", seeded=True, source="yaml", native_home=provider.home
        ) as (endpoint, snapshot, admin_signer):
            private_admin = client / "admin"
            private_admin.write_bytes(admin_signer.read_bytes())
            private_admin.chmod(0o600)

            def call(*args: str) -> dict:
                """Require successful administration through the remote-only CLI."""
                result = _admin(endpoint, snapshot, client, *args, signer=private_admin)
                assert result.returncode == 0, result.stdout
                return json.loads(result.stdout)

            binding = client / "binding.json"
            binding.write_text(
                json.dumps(
                    {
                        "binding_id": "receiver",
                        "agent_id": "owner",
                        "group_id": group["group_id"],
                        "actor_id": "receiver",
                    }
                )
            )
            assert (
                call("bindings", "create", "--data", str(binding), "--expected-revision", "0")[
                    "revision"
                ]
                == 1
            )
            enrollment = client / "enrollment.json"
            enrollment.write_text(
                json.dumps(
                    {
                        "enrollment_id": "profile",
                        "principal_id": "principal",
                        "client_type": "standalone",
                        "binding_id": "receiver",
                        "public_key": public["public_key"],
                        "actions": ["binding"],
                    }
                )
            )
            enrolled = call(
                "clients", "enroll", "--data", str(enrollment), "--expected-revision", "1"
            )
            assert enrolled["descriptor"]["binding"]["actor_id"] == "receiver"
            assert (
                call(
                    "clients",
                    "permissions",
                    "profile",
                    "--action",
                    "binding",
                    "--action",
                    "chat.history",
                    "--expected-revision",
                    "2",
                )["revision"]
                == 3
            )
            replacement = client / "replacement"
            new_public = generate_key(replacement)
            rotated = call(
                "clients",
                "rotate",
                "profile",
                "--public-key",
                new_public["public_key"],
                "--expected-revision",
                "3",
            )
            credential, profile = client / "credential", client / "reader.json"
            prepare_credential(
                replacement,
                rotated["descriptor"],
                endpoint=endpoint,
                service_id=snapshot["service_id"],
                service_public_key=snapshot["service_public_key"],
                binding_id="receiver",
                output=credential,
                profile_output=profile,
            )
            env = {**os.environ, "HOUMAO_CCCC_PROFILE_DIR": str(client)}
            command = [
                str(Path(sys.executable).parent / "houmao-cccc"),
                "--profile",
                "reader",
                "binding",
            ]
            result = subprocess.run(
                command, cwd=client, env=env, capture_output=True, text=True, timeout=20
            )
            assert result.returncode == 0, result.stderr
            assert call("clients", "revoke", "profile", "--expected-revision", "4")["revision"] == 5
            result = subprocess.run(
                command, cwd=client, env=env, capture_output=True, text=True, timeout=20
            )
            assert result.returncode == 1
            assert (
                call("bindings", "retire", "receiver", "--expected-revision", "5")["revision"] == 6
            )
            assert call("clients", "list")["items"][0]["revoked"] is True
    finally:
        provider.stop()
