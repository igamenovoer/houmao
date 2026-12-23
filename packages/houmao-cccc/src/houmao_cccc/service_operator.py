"""Owner-local enrollment changes for the trusted CCCC gateway."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from houmao_cccc.configuration import normalize_endpoint
from houmao_cccc.service_auth import encode, public_key
from houmao_cccc.service_config import Binding, Enrollment, ServiceConfig


def write_private(path: Path, value: Any, *, replace: bool = False) -> None:
    """Write one private JSON document without following an existing target."""

    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError("Unsafe private output")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    temporary = path.with_name(path.name + ".new") if replace else path
    with os.fdopen(os.open(temporary, flags, 0o600), "w") as stream:
        json.dump(value, stream, ensure_ascii=True, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    if replace:
        os.replace(temporary, path)


def enroll(
    config_path: Path,
    enrollment_id: str,
    binding_id: str,
    principal_id: str,
    client_type: str,
    actions: list[str],
    endpoint: str,
    output: Path,
) -> None:
    """Create a new enrollment and credential under local operator authority."""

    config = ServiceConfig.from_file(config_path)
    if any(e.enrollment_id == enrollment_id for e in config.enrollments):
        raise ValueError("Enrollment already exists")
    binding = next((b for b in config.bindings if b.binding_id == binding_id), None)
    if binding is None:
        raise ValueError("Unknown binding")
    key = encode(Ed25519PrivateKey.generate().private_bytes_raw())
    enrollment = Enrollment.model_validate(
        {
            "enrollment_id": enrollment_id,
            "principal_id": principal_id,
            "client_type": client_type,
            "binding_id": binding_id,
            "public_key": public_key(key),
            "actions": actions,
        }
    )
    _issue(config, binding, enrollment_id, key, endpoint, output)
    document = config.model_dump(mode="json")
    document["enrollments"].append(enrollment.model_dump())
    write_private(config_path, document, replace=True)


def revoke(config_path: Path, enrollment_id: str) -> None:
    """Retire one enrollment while preserving binding and receipt scope."""

    config = ServiceConfig.from_file(config_path)
    document = config.model_dump(mode="json")
    matching = [e for e in document["enrollments"] if e["enrollment_id"] == enrollment_id]
    if not matching:
        raise ValueError("Unknown enrollment")
    matching[0]["revoked"] = True
    write_private(config_path, document, replace=True)


def _issue(
    config: ServiceConfig,
    binding: Binding,
    enrollment_id: str,
    key: str,
    endpoint: str,
    output: Path,
) -> None:
    """Write a new private client credential with the selected service pin."""
    if not output.is_absolute():
        raise ValueError("Credential output requires an absolute path")
    credential = {
        **binding.model_dump(),
        "endpoint": normalize_endpoint(endpoint),
        "service_id": config.service_id,
        "enrollment_id": enrollment_id,
        "private_key": key,
        "server_public_key": public_key(config.private_key),
    }
    write_private(output, credential)


def rotate(config_path: Path, enrollment_id: str, endpoint: str, output: Path) -> None:
    """Replace a live key without replacing the principal, grants or registration."""
    config = ServiceConfig.from_file(config_path)
    document = config.model_dump(mode="json")
    current = next(
        (
            e
            for e in document["enrollments"]
            if e["enrollment_id"] == enrollment_id and not e["revoked"]
        ),
        None,
    )
    if current is None:
        raise ValueError("Unknown active enrollment")
    binding = next(b for b in config.bindings if b.binding_id == current["binding_id"])
    key = encode(Ed25519PrivateKey.generate().private_bytes_raw())
    _issue(config, binding, enrollment_id, key, endpoint, output)
    current["public_key"] = public_key(key)
    write_private(config_path, document, replace=True)
