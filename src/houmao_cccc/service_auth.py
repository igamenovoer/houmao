"""Ed25519 request proofs scoped to the CCCC gateway protocol."""

from __future__ import annotations

import base64
import secrets
import time
from hashlib import sha256
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from houmao_cccc.service_config import canonical

API_PATH = "/v1/cccc"
PROOF_PURPOSE = "houmao-cccc-request-v1"
SERVER_PURPOSE = "houmao-cccc-challenge-v1"


def encode(data: bytes) -> str:
    """Encode a key or signature for JSON."""

    return base64.b64encode(data).decode("ascii")


def decode(data: str) -> bytes:
    """Decode strictly bounded base64 protocol material."""

    if len(data) > 4096:
        raise ValueError("Invalid proof")
    return base64.b64decode(data, validate=True)


def public_key(private_key: str) -> str:
    """Derive the enrollment public key using established Ed25519."""

    return encode(
        Ed25519PrivateKey.from_private_bytes(decode(private_key)).public_key().public_bytes_raw()
    )


def sign(private_key: str, value: Any) -> str:
    """Sign a canonical purpose-scoped protocol object."""

    return encode(Ed25519PrivateKey.from_private_bytes(decode(private_key)).sign(canonical(value)))


def verify(key: str, signature: str, value: Any) -> bool:
    """Verify a canonical protocol object without leaking key data."""

    try:
        Ed25519PublicKey.from_public_bytes(decode(key)).verify(decode(signature), canonical(value))
        return True
    except (ValueError, InvalidSignature):
        return False


def request_target(method: str, path: str, query: str, body: bytes) -> dict[str, str]:
    """Bind the actual method, target and exact body bytes."""

    return {"method": method, "path": path, "query": query, "body_sha256": sha256(body).hexdigest()}


ADMIN_PURPOSE = "houmao-cccc-admin-v1"
FIRST_PURPOSE = "houmao-cccc-first-admin-v1"


def fingerprint(raw: str) -> str:
    """Identify a canonical raw Ed25519 public key."""
    key = decode(raw)
    if len(key) != 32 or encode(key) != raw:
        raise ValueError("Invalid public key")
    return sha256(key).hexdigest()


def openssh(raw: str) -> str:
    """Export a raw Ed25519 key for public provisioning."""
    from cryptography.hazmat.primitives import serialization

    return (
        Ed25519PublicKey.from_public_bytes(decode(raw))
        .public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
        .decode("ascii")
    )


def parse_public_key(line: str) -> str:
    """Normalize a single Ed25519 OpenSSH public key line."""
    from cryptography.hazmat.primitives.serialization import load_ssh_public_key

    if len(line) > 4096 or len(line.splitlines()) != 1 or not line.startswith("ssh-ed25519 "):
        raise ValueError("Expected an Ed25519 public key")
    key = load_ssh_public_key(line.encode())
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("Expected an Ed25519 public key")
    return encode(key.public_bytes_raw())


class Challenges:
    """Keep short-lived, single-use proofs local to one listener."""

    def __init__(self) -> None:
        """Start a fresh incarnation with no reusable sessions."""
        self.m_incarnation: str = secrets.token_urlsafe(24)
        self.m_pending: dict[str, tuple[dict[str, Any], str]] = {}

    @property
    def incarnation(self) -> str:
        """Return the current listener identity."""
        return self.m_incarnation

    def issue(
        self, service_id: str, purpose: str, target: Any, key: str, **claims: Any
    ) -> dict[str, Any]:
        """Validate an exact request target before reserving bounded challenge state."""
        from houmao_cccc.client import ProviderError

        if (
            not isinstance(target, dict)
            or set(target) != {"method", "path", "query", "body_sha256"}
            or any(not isinstance(v, str) or len(v) > 4096 for v in target.values())
        ):
            raise ValueError()
        now = time.time()
        for nonce, (entry, _) in list(self.m_pending.items()):
            if entry["expires_at"] < now:
                del self.m_pending[nonce]
        if len(self.m_pending) >= 4096:
            raise ProviderError("service_unavailable", 429)
        value = {
            "purpose": purpose,
            "service_id": service_id,
            "incarnation": self.incarnation,
            "nonce": secrets.token_urlsafe(32),
            "expires_at": int(now) + 30,
            "target": target,
            **claims,
        }
        self.m_pending[value["nonce"]] = (value, key)
        return value

    def consume(self, headers: list[str], target: dict[str, str]) -> dict[str, Any]:
        """Reject invalid signatures, duplicates, retargeting and stale challenges."""
        import json
        from houmao_cccc.client import ProviderError

        try:
            if len(headers) != 1 or len(headers[0]) > 4096:
                raise ValueError()
            proof = json.loads(headers[0])
            if set(proof) != {"nonce", "signature"} or not isinstance(proof["signature"], str):
                raise ValueError()
            value, key = self.m_pending.pop(proof["nonce"])
            if (
                value["target"] != target
                or value["expires_at"] < time.time()
                or not verify(key, proof["signature"], value)
            ):
                raise ValueError()
            return value
        except (ValueError, KeyError, TypeError, RecursionError):
            raise ProviderError("unauthorized", 401) from None

    def retire(self, enrollment_id: str) -> None:
        """Forget only challenges captured for a superseded enrollment."""
        for nonce, (entry, _) in list(self.m_pending.items()):
            if entry.get("enrollment_id") == enrollment_id:
                del self.m_pending[nonce]
