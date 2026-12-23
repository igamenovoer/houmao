"""Real installed CLI calls against isolated listeners and private SQLite state."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import yaml

from houmao_cccc.client_keys import generate_key


@contextmanager
def _listener(
    root: Path, *, seeded: bool, source: str, native_home: Path | None = None
) -> Iterator[tuple[str, dict[str, Any], Path]]:
    """Launch the installed executable and terminate only its captured process."""
    root.mkdir(mode=0o700)
    home = native_home or root / "native"
    if native_home is None:
        home.mkdir(mode=0o700)
    signer = root / "admin-signer"
    public = generate_key(signer)["public_key"]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    state = root / "state"
    settings: dict[str, Any] = {
        "cccc_home": str(home),
        "state_dir": str(state),
        "base_path": "/team",
        "port": port,
    }
    if seeded:
        settings["admin_keys"] = [{"principal": "operator", "public_key": public}]
    executable = Path(os.sys.executable).parent / "houmao-cccc-gateway"
    args = [str(executable)]
    if source == "yaml":
        config = root / "startup.yaml"
        config.write_text(yaml.safe_dump(settings))
        config.chmod(0o600)
        args += ["--config", str(config)]
    else:
        args += [
            "--cccc-home",
            str(home),
            "--state-dir",
            str(state),
            "--base-path",
            "/team",
            "--port",
            str(port),
        ]
        if seeded:
            args += ["--admin-key", "operator=" + public]
    env = dict(os.environ)
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)
    with (root / "listener.log").open("wb") as log:
        process = subprocess.Popen(args, stdout=log, stderr=log, env=env)
        endpoint = f"http://127.0.0.1:{port}/team"
        try:
            for _ in range(200):
                if process.poll() is not None:
                    pytest.fail("isolated service startup failed")
                try:
                    response = httpx.get(endpoint + "/v1/cccc/identity", timeout=0.2)
                    if response.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.02)
            else:
                pytest.fail("isolated service startup timed out")
            snapshot = json.loads((state / "service.json").read_bytes())
            yield endpoint, snapshot, signer
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


def _admin(
    endpoint: str, snapshot: dict[str, Any], cwd: Path, *args: str, signer: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """Invoke the installed admin CLI from a client-only working directory."""
    command = [
        str(Path(os.sys.executable).parent / "houmao-cccc-gateway"),
        "admin",
        "--endpoint",
        endpoint,
        "--service-id",
        snapshot["service_id"],
        "--service-public-key",
        snapshot["service_public_key"],
    ]
    if signer is not None:
        command += ["--signer", str(signer)]
    return subprocess.run([*command, *args], cwd=cwd, capture_output=True, text=True, timeout=20)


@pytest.mark.parametrize("source", ["cli", "yaml"])
def test_documented_seeded_launch_and_remote_cli(tmp_path: Path, source: str) -> None:
    """Both documented startup paths protect the first request and admit the seed holder."""
    client = tmp_path / "client"
    client.mkdir(mode=0o700)
    with _listener(tmp_path / "server", seeded=True, source=source) as (endpoint, snapshot, signer):
        assert httpx.get(endpoint + "/v1/cccc/admin/status").status_code == 401
        local_signer = client / "signer"
        local_signer.write_bytes(signer.read_bytes())
        local_signer.chmod(0o600)
        status = _admin(endpoint, snapshot, client, "status", signer=local_signer)
        assert status.returncode == 0, status.stdout
        assert json.loads(status.stdout)["mode"] == "keyed"
        for resource in ("keys", "bindings", "clients"):
            result = _admin(endpoint, snapshot, client, resource, "list", signer=local_signer)
            assert result.returncode == 0, result.stdout
            assert "items" in json.loads(result.stdout)


def test_live_first_admin_rotation_removal_and_revision_conflict(tmp_path: Path) -> None:
    """Close open administration, rotate the roster and reopen through real HTTP CLI calls."""
    client = tmp_path / "client"
    client.mkdir(mode=0o700)
    signer = client / "first"
    first = generate_key(signer)
    second_signer = client / "second"
    second = generate_key(second_signer)
    with _listener(tmp_path / "server", seeded=False, source="cli") as (endpoint, snapshot, _):
        assert json.loads(_admin(endpoint, snapshot, client, "status").stdout)["mode"] == "open"
        result = _admin(
            endpoint,
            snapshot,
            client,
            "keys",
            "add",
            "--principal",
            "first",
            "--public-key",
            first["public_key"],
            "--first",
            "--expected-revision",
            "0",
            signer=signer,
        )
        assert result.returncode == 0, result.stdout
        assert _admin(endpoint, snapshot, client, "status").returncode == 1
        result = _admin(
            endpoint,
            snapshot,
            client,
            "keys",
            "add",
            "--principal",
            "second",
            "--public-key",
            second["public_key"],
            "--expected-revision",
            "0",
            signer=signer,
        )
        assert result.returncode == 1
        assert json.loads(result.stdout)["status"] == 409
        result = _admin(
            endpoint,
            snapshot,
            client,
            "keys",
            "add",
            "--principal",
            "second",
            "--public-key",
            second["public_key"],
            "--expected-revision",
            "1",
            signer=signer,
        )
        assert result.returncode == 0, result.stdout
        result = _admin(
            endpoint,
            snapshot,
            client,
            "keys",
            "remove",
            first["key_id"],
            "--expected-revision",
            "2",
            signer=second_signer,
        )
        assert result.returncode == 0, result.stdout
        assert _admin(endpoint, snapshot, client, "status", signer=signer).returncode == 1
        result = _admin(
            endpoint,
            snapshot,
            client,
            "keys",
            "remove",
            second["key_id"],
            "--expected-revision",
            "3",
            signer=second_signer,
        )
        assert result.returncode == 0, result.stdout
        assert json.loads(_admin(endpoint, snapshot, client, "status").stdout)["mode"] == "open"


def test_legacy_database_rejection_preserves_bytes(tmp_path: Path) -> None:
    """An actual startup cannot modify a legacy unversioned coordination database."""
    import hashlib
    import sqlite3

    home, state = tmp_path / "home", tmp_path / "state"
    home.mkdir(mode=0o700)
    state.mkdir(mode=0o700)
    database = state / "coordination.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE legacy(value TEXT)")
        db.execute("INSERT INTO legacy VALUES ('retained')")
    database.chmod(0o600)
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    result = subprocess.run(
        [
            str(Path(os.sys.executable).parent / "houmao-cccc-gateway"),
            "--cccc-home",
            str(home),
            "--state-dir",
            str(state),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode != 0
    assert "legacy cutover" in result.stderr
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before
    assert str(tmp_path) not in result.stderr
