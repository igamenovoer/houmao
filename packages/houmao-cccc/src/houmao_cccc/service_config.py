"""Private service enrollment and authenticated registration models."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Binding(BaseModel):
    """Pin an owner to a native registration."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    binding_id: str = Field(min_length=1, max_length=256)
    agent_id: str = Field(min_length=1, max_length=256)
    group_id: str = Field(min_length=1, max_length=256)
    group_generation: str = Field(min_length=1, max_length=256)
    actor_id: str = Field(min_length=1, max_length=256)
    actor_generation: str = Field(min_length=1, max_length=256)


class Enrollment(BaseModel):
    """Grant one public key explicit operations on one binding."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    enrollment_id: str = Field(min_length=1, max_length=256)
    principal_id: str = Field(min_length=1, max_length=256)
    client_type: Literal["managed", "standalone", "operator"]
    binding_id: str
    public_key: str
    actions: list[str]
    revoked: bool = False


class ServiceConfig(BaseModel):
    """Select a private daemon and explicitly enrolled clients."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1] = 1
    service_id: str = Field(min_length=1, max_length=256)
    private_key: str
    cccc_home: Path
    state_dir: Path
    bindings: list[Binding]
    enrollments: list[Enrollment]
    base_path: str = ""
    host: str = "127.0.0.1"
    port: int = Field(default=8850, gt=0, lt=65536)
    max_request_bytes: int = Field(default=1048576, gt=0, le=4194304)

    @classmethod
    def from_file(cls, path: Path) -> ServiceConfig:
        """Read one explicitly selected private configuration."""

        check_private_file(path)
        result = cls.model_validate_json(path.read_bytes())
        from houmao_cccc.service_auth import decode, public_key

        public_key(result.private_key)
        if result.base_path and (
            not result.base_path.startswith("/")
            or result.base_path.endswith("/")
            or any(part in {"", ".", ".."} for part in result.base_path.split("/")[1:])
            or any(not (c.isascii() and (c.isalnum() or c in "/_-")) for c in result.base_path)
        ):
            raise ValueError("Invalid service base path")
        if any(len(decode(e.public_key)) != 32 for e in result.enrollments):
            raise ValueError("Invalid enrollment public key")
        if not result.cccc_home.is_absolute() or not result.state_dir.is_absolute():
            raise ValueError("Service paths must be absolute")
        ids = [item.binding_id for item in result.bindings]
        enrollment_ids = [item.enrollment_id for item in result.enrollments]
        registrations = [
            (b.group_id, b.group_generation, b.actor_id, b.actor_generation)
            for b in result.bindings
        ]
        active_keys = [item.public_key for item in result.enrollments if not item.revoked]
        if len(set(active_keys)) != len(active_keys):
            raise ValueError("Client enrollments require distinct keys")
        if len(set(ids)) != len(ids) or len(set(enrollment_ids)) != len(enrollment_ids):
            raise ValueError("Duplicate service binding or enrollment")
        if len(set(registrations)) != len(registrations):
            raise ValueError("Registration already bound")
        if any(e.binding_id not in ids for e in result.enrollments):
            raise ValueError("Unknown enrollment binding")
        return result


@dataclass(frozen=True)
class AuthenticatedClient:
    """Carry service-established caller authority into the coordinator."""

    enrollment_id: str
    principal_id: str
    client_type: Literal["managed", "standalone", "operator"]
    binding: Binding
    actions: tuple[str, ...]
    caller_id: str | None = None


def check_private_file(path: Path) -> None:
    """Require a regular owner-private file without symlink parents."""

    import os
    import stat

    if not path.is_absolute() or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("Unsafe private reference")
    metadata = path.stat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid():
        raise ValueError("Unsafe private reference")
    if metadata.st_mode & 0o077 or metadata.st_size > 1048576:
        raise ValueError("Unsafe private reference")


def canonical(value: Any) -> bytes:
    """Encode one deterministic UTF-8 protocol object."""

    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
