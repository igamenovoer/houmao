"""Regression coverage for endpoint metadata field validation."""

import pytest
from pydantic import ValidationError

from houmao.gateway.deployment import GatewayEndpointDescriptor


@pytest.mark.parametrize("url", [None, "http://127.0.0.1:10095"])
def test_endpoint_validates_optional_advertised_url(url: str | None) -> None:
    """Bound model validators must receive the value rather than validation info."""
    endpoint = GatewayEndpointDescriptor(
        protocol="http",
        target={"owner": {"agent_id": "agent", "context_id": "context"}, "incarnation": "one"},
        presence_id="presence",
        advertised_url=url,
        admin_mode="open",
    )
    assert endpoint.advertised_url == url


def test_endpoint_rejects_invalid_advertised_url() -> None:
    """Endpoint metadata uses the same URL policy as deployment settings."""
    with pytest.raises(ValidationError):
        GatewayEndpointDescriptor(
            protocol="http",
            target={"owner": {"agent_id": "agent", "context_id": "context"}, "incarnation": "one"},
            presence_id="presence",
            advertised_url="bad url",
            admin_mode="open",
        )
