"""Start only an explicitly selected, unpatched CCCC binary in disposable state."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from houmao_cccc.native import NativeDaemon


class StockProvider:
    """Own a daemon and the short private Unix socket path used by its tests."""

    def __init__(self, binary: Path, root: Path) -> None:
        """Declare an isolated daemon without consulting ambient CCCC settings."""
        self.m_binary: Path = binary.resolve()
        emulator = os.environ.get("HOUMAO_CCCC_QEMU")
        self.m_command: list[str] = ([emulator] if emulator else []) + [str(self.m_binary)]
        self.m_root: Path = Path(tempfile.mkdtemp(prefix="s-", dir=root))
        self.m_home: Path = self.m_root / "h"
        self.m_process: subprocess.Popen[bytes] | None = None
        self.m_native: NativeDaemon = NativeDaemon(self.m_home, timeout=10)

    @property
    def home(self) -> Path:
        """Return the selected native home for service configuration."""
        return self.m_home

    @property
    def native(self) -> NativeDaemon:
        """Return the explicitly bound IPC client."""
        return self.m_native

    def start(self) -> None:
        """Launch only this daemon and wait for its real protocol response."""
        environment = {k: v for k, v in os.environ.items() if not k.startswith("CCCC_")}
        environment.update(CCCC_HOME=str(self.m_home), CCCC_DAEMON_TRANSPORT="unix")
        environment.pop("TMUX", None)
        environment.pop("TMUX_PANE", None)
        with (self.m_root / "daemon.log").open("ab") as output:
            self.m_process = subprocess.Popen(
                [*self.m_command, "daemon", "run"],
                env=environment,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.m_process.poll() is not None:
                raise RuntimeError("Owned stock daemon exited during startup")
            try:
                result = asyncio.run(self.m_native.call("ping", {}))
                with self.m_binary.open("rb") as binary_stream:
                    binary_sha256 = hashlib.file_digest(binary_stream, "sha256").hexdigest()
                evidence = {
                    "version": subprocess.check_output(
                        [*self.m_command, "--version"], text=True
                    ).strip(),
                    "binary_sha256": binary_sha256,
                    "ping": result,
                }
                (self.m_root / "provenance.json").write_text(json.dumps(evidence, indent=2))
                return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("Stock daemon startup deadline expired")

    def stop(self) -> None:
        """Terminate only the process started by this fixture."""
        if self.m_process is not None and self.m_process.poll() is None:
            self.m_process.terminate()
            try:
                self.m_process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.m_process.kill()
                self.m_process.wait(timeout=5)
        self.m_process = None

    async def group(self) -> dict[str, Any]:
        """Create two passive custom Actors in a new native Group."""
        result = await self.m_native.call("group_create", {"title": "Houmao stock qualification"})
        group = result["group"]
        for actor_id in ("sender", "receiver"):
            await self.m_native.call(
                "actor_add",
                {
                    "group_id": group["group_id"],
                    "actor_id": actor_id,
                    "runtime": "custom",
                    "enabled": False,
                    "command": [],
                    "by": "user",
                },
            )
        return (await self.m_native.call("group_show", {"group_id": group["group_id"]}))["group"]
