"""Check effective deployment settings and recovery of one private installation."""

from __future__ import annotations

import argparse
import json
import secrets
import sqlite3
from pathlib import Path

import pytest

from houmao_cccc.service_auth import encode, openssh, public_key
from houmao_cccc.service_config import ServiceConfig


def key() -> str:
    """Create fresh public provisioning material."""
    return openssh(public_key(encode(secrets.token_bytes(32))))


def settings(*args: str) -> ServiceConfig:
    """Use the executable's startup options without launching a listener."""
    parser = argparse.ArgumentParser()
    ServiceConfig.add_arguments(parser)
    return ServiceConfig.from_args(parser.parse_args(args))


def test_startup_inputs(tmp_path: Path) -> None:
    """YAML sets defaults and explicit flags replace whole fields."""
    one, two = key(), key()
    args = ["--cccc-home", "/native", "--state-dir", "/private"]
    assert settings(*args).port == 8850
    config = tmp_path / "config.yaml"
    config.write_text(
        f'cccc_home: /native\nstate_dir: /private\nport: 9000\nhost: localhost\nadmin_keys:\n  - principal: Alice\n    public_key: "{one}"\n'
    )
    yaml_args = ["--config", str(config)]
    assert settings(*yaml_args) == settings(
        *args, "--host", "localhost", "--port", "9000", "--admin-key", "Alice=" + one
    )
    assert settings(*yaml_args, "--port", "8000", "--admin-key", "Bob=" + two) == settings(
        *args, "--host", "localhost", "--port", "8000", "--admin-key", "Bob=" + two
    )
    assert (
        len(settings(*args, "--admin-key", "Alice=" + one, "--admin-key", "Bob=" + two).admin_keys)
        == 2
    )
    with pytest.raises(SystemExit):
        settings(*args, "--port", "1", "--port", "2")
    for item in ["Other=" + one + " comment", "= " + two, "bad=ssh-ed25519 !!!", "bad=secret"]:
        with pytest.raises(ValueError):
            settings(*args, "--admin-key", "Alice=" + one, "--admin-key", item)


@pytest.mark.parametrize(
    "extra",
    [
        "port: 2\nport: 3",
        "base_path: /bad/",
        "port: true",
        "state_dir: /new",
        "private_key: sensitive",
        "bindings: []",
        "enrollments: []",
        "schema_version: 1",
        "other: bad",
        "admin_keys: [{principal: A, principal: B, public_key: key}]",
    ],
)
def test_invalid_startup(tmp_path: Path, extra: str) -> None:
    """Reject legacy, duplicate, unsafe and unknown fields before initialization."""
    config = tmp_path / "service.yaml"
    config.write_text(f"cccc_home: /native\nstate_dir: {tmp_path}/private\n{extra}\n")
    with pytest.raises(ValueError) as error:
        settings("--config", str(config))
    assert "sensitive" not in str(error.value)
    assert not (tmp_path / "private").exists()


@pytest.fixture
def config(tmp_path: Path) -> ServiceConfig:
    """Initialize one disposable native home."""
    home = tmp_path / "native"
    home.mkdir()
    return settings(
        "--cccc-home",
        str(home),
        "--state-dir",
        str(tmp_path / "state"),
        "--admin-key",
        "owner=" + key(),
    )


def test_private_snapshot_and_recovery(config: ServiceConfig) -> None:
    """Leave live authority independent of the generated document."""
    from houmao_cccc.service_store import ServiceStore

    store = ServiceStore(config)
    root = config.state_dir
    snapshot = root / "service.json"
    data = json.loads(snapshot.read_bytes())
    assert data == dict(
        config.model_dump(mode="json"),
        schema_version=1,
        service_id=store.service_id,
        service_public_key=store.service_public_key,
    )
    assert "admin_keys" not in data and "private_key" not in data
    assert all(
        p.stat().st_mode & 0o077 == 0
        for p in [root, snapshot, root / "installation", root / "coordination.sqlite3"]
    )
    with pytest.raises(BlockingIOError):
        ServiceStore(config.model_copy(update={"state_dir": root.parent / "other"}))
    snapshot.write_text("malformed")
    assert store.authority()["initialized"] == 1
    snapshot.unlink()
    assert store.authority()["revision"] == 0
    with pytest.raises(RuntimeError), store.db:
        store.db.execute("DELETE FROM admins")
        store.db.execute("UPDATE identity SET revision=1")
        raise RuntimeError()
    store.close()
    store = ServiceStore(config)
    assert json.loads(snapshot.read_bytes()) == data
    assert store.authority()["revision"] == 0 and store.one("SELECT 1 FROM admins")
    store.close()


@pytest.mark.parametrize(
    "fault",
    [
        "db",
        "marker",
        "guard",
        "permissions",
        "sidecar",
        "corrupt",
        "version",
        "identity",
        "roster",
        "legacy",
    ],
)
def test_state_loss_never_reinitializes(config: ServiceConfig, fault: str) -> None:
    """Reject incomplete state, including loss of a seeded roster."""
    from houmao_cccc.service_store import ServiceStore
    from houmao_cccc.client import ProviderError

    store = ServiceStore(config)
    root = config.state_dir
    path = root / "coordination.sqlite3"
    if fault in {"marker", "guard", "db"}:
        {"marker": root / "installation", "guard": root.parent / ".state.installation", "db": path}[
            fault
        ].unlink()
    elif fault == "permissions":
        path.chmod(0o644)
    elif fault == "sidecar":
        side = root / "coordination.sqlite3-wal"
        side.touch()
        side.chmod(0o644)
    elif fault == "corrupt":
        store.close()
        path.write_bytes(b"not a database")
    else:
        with store.db:
            store.db.execute(
                {
                    "version": "PRAGMA user_version=2",
                    "legacy": "PRAGMA user_version=0",
                    "identity": "DELETE FROM identity",
                    "roster": "DELETE FROM admins",
                }[fault]
            )
    if fault != "corrupt":
        with pytest.raises(ProviderError, check=lambda e: e.status_code == 503):
            store.authority()
    store.close()
    before = path.read_bytes() if path.exists() else None
    with pytest.raises((ValueError, sqlite3.Error)):
        ServiceStore(config)
    assert (path.read_bytes() if path.exists() else None) == before
