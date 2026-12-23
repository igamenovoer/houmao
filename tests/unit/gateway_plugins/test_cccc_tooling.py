"""Verify stock-source identity and private read-only gateway preparation."""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import subprocess
import sys
from types import ModuleType
from typing import Any

import pytest


def _module(name: str) -> ModuleType:
    """Load development utility source without putting it in the product wheel."""
    path = Path(__file__).resolve().parents[3] / "tools/cccc" / (name + ".py")
    spec = importlib.util.spec_from_file_location("cccc_tool_" + name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_stock_source_identity_needs_no_receiver_manifest(tmp_path: Path) -> None:
    """A stock checkout records its actual revision and local difference."""
    module = _module("manage")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "stock.txt").write_text("stock source\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.test",
            "commit",
            "-qm",
            "fixture",
        ],
        check=True,
    )
    before = module._source_identity(tmp_path)
    (tmp_path / "stock.txt").write_text("changed\n")
    after = module._source_identity(tmp_path)
    assert before["source_revision"] == after["source_revision"]
    assert before["source_diff_sha256"] != after["source_diff_sha256"]
    assert not any("receiver" in key for key in before)


def test_stock_setup_uses_pinned_remote_admin_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Binding uses revisioned HTTP calls without native or service storage access."""
    module = _module("stock_setup")
    calls: list[Any] = []

    class Admin:
        """Capture the selected pin and remote resource operations."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            calls.append((args, kwargs))

        def request(self, method: str, path: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
            calls.append((method, path, args, kwargs))
            return {"revision": 7}

        def close(self) -> None:
            calls.append("close")

    monkeypatch.setattr(module, "AdminClient", Admin)
    args = argparse.Namespace(
        endpoint="https://gateway.example/team",
        service_id="service",
        service_public_key="pin",
        signer=None,
        ca_bundle=None,
        group="g",
        actor=["owner=peer"],
    )
    module.prepare(args)
    assert calls[0][0] == (args.endpoint, "service", "pin")
    assert calls[1][:2] == ("GET", "/status")
    assert calls[2][:2] == ("POST", "/bindings")
    assert calls[2][2][0]["agent_id"] == "owner"
    assert calls[2][2][0]["actor_id"] == "peer"
    assert calls[2][3] == {"expected_revision": 7}
    assert calls[-1] == "close"
