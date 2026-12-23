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


def new_challenge(
    service_id: str, incarnation: str, enrollment_id: str, target: dict[str, str]
) -> dict[str, Any]:
    """Create a short-lived request-bound random challenge."""

    return {
        "purpose": PROOF_PURPOSE,
        "service_id": service_id,
        "incarnation": incarnation,
        "enrollment_id": enrollment_id,
        "nonce": secrets.token_urlsafe(32),
        "expires_at": int(time.time()) + 30,
        "target": target,
    }
