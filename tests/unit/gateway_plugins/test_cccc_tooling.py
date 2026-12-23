"""Verify stock-source identity and private read-only gateway preparation."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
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


def test_stock_setup_reads_only_and_writes_private_new_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Preparing an enrollment never provisions or changes native membership."""
    module = _module("stock_setup")
    calls: list[str] = []

    class Native:
        """Expose only existing native Group and Actor inspection."""

        def __init__(self, home: Path) -> None:
            self.m_home: Path = home

        async def call(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
            calls.append(op)
            return {
                "group_show": {"group": {"generation": "gg"}},
                "actor_list": {"actors": [{"id": "peer", "generation": "ag"}]},
            }[op]

        async def verify(self, *args: Any) -> None:
            calls.append("verify")

    monkeypatch.setattr(module, "NativeDaemon", Native)
    output = tmp_path / "private" / "service.json"
    args = argparse.Namespace(
        cccc_home=tmp_path / "native",
        state_dir=tmp_path / "state",
        group="g",
        actor=["owner=peer"],
        output=output,
        host="127.0.0.1",
        port=8850,
    )
    asyncio.run(module.prepare(args))
    document = json.loads(output.read_text())
    assert output.stat().st_uid == os.getuid()
    assert output.stat().st_mode & 0o777 == 0o600
    assert document["bindings"][0]["agent_id"] == "owner"
    assert document["bindings"][0]["actor_generation"] == "ag"
    assert document["enrollments"] == []
    assert calls == ["group_show", "actor_list", "verify"]
    with pytest.raises(FileExistsError):
        asyncio.run(module.prepare(args))
