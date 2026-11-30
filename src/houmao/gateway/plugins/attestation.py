"""Trusted caller provenance and detached signatures for gateway plugins."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from starlette.requests import Request

from houmao.gateway._access_sshsig import (
    key_fingerprint,
    public_key_text,
    sign_sshsig,
    sshsig_header,
    verify_sshsig,
)
from houmao.gateway.authorization_models import AuthorizationBasis, AuthorizationDecision

PLUGIN_ATTESTATION_NAMESPACE = "houmao-gateway-plugin-attestation-v1"


@dataclass(frozen=True)
class PluginCaller:
    """Safe identity facts established by the gateway's request admission."""

    kind: Literal["anonymous", "credential", "self", "mail"]
    basis: AuthorizationBasis
    principal_id: str | None
    key_id: str | None
    enrollment_id: str | None
    generation_id: str | None


def plugin_request_caller(
    request: Request, *, action: str | None = None, resource: str | None = None
) -> PluginCaller | None:
    """Project the ingress decision without exposing proofs or request headers."""

    decision = getattr(request.state, "gateway_grant", None)
    if not isinstance(decision, AuthorizationDecision):
        return None
    if action is not None or resource is not None:
        if not any(
            (action is None or row.action == action)
            and (resource is None or row.resource == resource)
            for row in decision.permissions
        ):
            return None
    actor = decision.actor
    return PluginCaller(
        kind=actor.kind,
        basis=decision.basis,
        principal_id=actor.principal_id,
        key_id=actor.key_id,
        enrollment_id=actor.enrollment_id,
        generation_id=actor.generation_id,
    )


class PluginAttestationKey:
    """Use an Ed25519 key in a namespace distinct from gateway request proofs."""

    def __init__(self, key: Ed25519PrivateKey) -> None:
        """Bind one local signing key."""

        self.m_key: Ed25519PrivateKey = key

    @classmethod
    def generate(cls) -> PluginAttestationKey:
        """Generate fresh key material for detached plugin attestations."""

        return cls(Ed25519PrivateKey.generate())

    @classmethod
    def from_private_bytes(cls, private_key: bytes) -> PluginAttestationKey:
        """Reconstitute the owner-local signing key."""

        return cls(Ed25519PrivateKey.from_private_bytes(private_key))

    @property
    def private_bytes(self) -> bytes:
        """Return the private bytes for owner-only persistence."""

        return self.m_key.private_bytes_raw()

    @property
    def public_key(self) -> str:
        """Return the OpenSSH public key used to verify detached evidence."""

        return public_key_text(self.m_key.public_key())

    @property
    def key_id(self) -> str:
        """Return the SHA256 identifier of the attesting key."""

        return key_fingerprint(self.public_key)

    def sign(self, payload: bytes) -> str:
        """Sign canonical evidence in the plugin attestation namespace."""

        return sshsig_header(
            sign_sshsig(self.m_key, payload, namespace=PLUGIN_ATTESTATION_NAMESPACE)
        )


def verify_plugin_attestation(public_key: str, payload: bytes, signature: str) -> bool:
    """Verify canonical evidence through the same purpose-specific namespace."""

    return verify_sshsig(public_key, payload, signature, namespace=PLUGIN_ATTESTATION_NAMESPACE)
