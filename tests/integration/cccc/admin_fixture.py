"""Provision isolated running test gateways through their public admin resources."""

from __future__ import annotations

from typing import Any

from houmao_cccc.service_auth import openssh

import httpx
from fastapi import FastAPI


async def provision(
    app: FastAPI, bindings: list[dict[str, Any]], enrollments: list[dict[str, Any]]
) -> dict[str, Any]:
    """Enroll public records on an intentionally open fixture without shared storage."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as http:
        prefix = app.state.coordinator.m_config.base_path + "/v1/cccc"
        identity = (await http.get(prefix + "/identity")).json()
        for resource, records in (("bindings", bindings), ("clients", enrollments)):
            for record in records:
                record = dict(record)
                if "public_key" in record and not record["public_key"].startswith("ssh-ed25519 "):
                    record["public_key"] = openssh(record["public_key"])
                response = await http.get(prefix + "/admin/status")
                assert response.status_code == 200, response.text
                revision = response.json()["revision"]
                response = await http.post(
                    prefix + "/admin/" + resource,
                    params={"expected_revision": revision},
                    json=record,
                )
                assert response.status_code == 200, response.text
        return identity
