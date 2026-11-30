"""Independently installed CCCC integration for the public Houmao gateway SDK."""

from houmao.gateway.plugins import PluginCredentialReader, PluginDefinition
from houmao_cccc.client import ProviderClient
from houmao_cccc.configuration import CcccConfiguration, binding_identity, validate_credentials
from houmao_cccc.plugin import CcccPlugin


async def verify_registration(
    settings: CcccConfiguration, owner_id: str, credentials: PluginCredentialReader
) -> None:
    """Check the provider's original group, Actor, and generation without acquiring a lease."""

    client = ProviderClient.from_credentials(
        settings, validate_credentials(settings, owner_id, credentials.read())
    )
    try:
        await client.verify_binding()
    finally:
        await client.aclose()


definition = PluginDefinition(
    config_model=CcccConfiguration,
    binding_identity=binding_identity,
    create=CcccPlugin.from_config,
    sdk_version=2,
    verify_registration=verify_registration,
)

__all__ = ["CcccConfiguration", "CcccPlugin", "definition"]
