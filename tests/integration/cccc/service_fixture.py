"""Configure an isolated trusted coordinator over an explicitly selected stock daemon."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from houmao_cccc.coordinator import Coordinator
from houmao_cccc.service_auth import encode
from houmao_cccc.service_config import AuthenticatedClient, Binding, ServiceConfig
from houmao_cccc.service_protocol import _FIELDS
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from tests.integration.cccc.stock_fixture import StockProvider


class StockService:
    """Own the disposable upstream and scoped service clients for one test."""

    def __init__(self, provider: StockProvider, root: Path) -> None:
        self.m_provider: StockProvider = provider
        self.m_root: Path = root
        self.m_coordinator: Coordinator | None = None
        self.m_clients: dict[str, AuthenticatedClient] = {}

    async def start(self, owner: str | None = None) -> None:
        """Create the Group before recording fresh enrollment boundaries."""
        group = await self.m_provider.group()
        bindings = [
            Binding(
                binding_id=a["id"],
                agent_id=owner if owner and a["id"] == "receiver" else "owner-" + a["id"],
                group_id=group["group_id"],
                group_generation=group["generation"],
                actor_id=a["id"],
                actor_generation=a["generation"],
            )
            for a in group["actors"]
        ]
        config = ServiceConfig(
            service_id="stock-tests",
            private_key=encode(Ed25519PrivateKey.generate().private_bytes_raw()),
            cccc_home=self.m_provider.home,
            state_dir=self.m_root / "service",
            bindings=bindings,
            enrollments=[],
        )
        self.m_coordinator = Coordinator(config)
        await self.m_coordinator.start()
        self.m_clients = {
            b.actor_id: AuthenticatedClient(
                enrollment_id=b.actor_id,
                principal_id=b.agent_id,
                client_type="managed",
                binding=b,
                actions=(*_FIELDS, "lease.stream", "progress.inspect"),
            )
            for b in bindings
        }

    async def call(
        self, actor: str, operation: str, args: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Invoke one operation under an already authenticated service client."""
        assert self.m_coordinator is not None
        return await self.m_coordinator.request(self.m_clients[actor], operation, args or {})

    async def close(self) -> None:
        """Retire only this fixture's resources."""
        if self.m_coordinator is not None:
            await self.m_coordinator.close()


@pytest.fixture
def service(tmp_path: Path):
    """Start an owned daemon, leaving async coordinator lifetime to the test."""
    binary = os.environ.get("HOUMAO_CCCC_STOCK_BINARY")
    if not binary:
        pytest.skip("Select HOUMAO_CCCC_STOCK_BINARY for stock service qualification")
    root = Path(__file__).resolve().parents[3] / "tmp/cccc-stock"
    root.mkdir(parents=True, exist_ok=True)
    provider = StockProvider(Path(binary), root)
    provider.start()
    try:
        yield StockService(provider, tmp_path)
    finally:
        provider.stop()
