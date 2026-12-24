"""Private service enrollment and authenticated registration models."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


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


class AdminKey(BaseModel):
    """Validate a public startup or enrollment key without retaining comments."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    principal: str = Field(min_length=1, max_length=256)
    public_key: str

    @model_validator(mode="after")
    def validate_key(self) -> AdminKey:
        """Require a printable principal and a usable Ed25519 key."""
        if not self.principal.strip() or not self.principal.isprintable():
            raise ValueError("Invalid principal")
        self.raw
        return self

    @property
    def raw(self) -> str:
        """Return the normalized public key."""
        from houmao_cccc.service_auth import parse_public_key

        return parse_public_key(self.public_key)


class _SettingsLoader(yaml.SafeLoader):
    """Reject duplicate keys, including nested mappings."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        """Avoid silent overwrites when reading operator settings."""
        data = super().construct_mapping(node, deep)
        if len(data) != len(node.value):
            raise ValueError("Duplicate field")
        return data


class _Once(argparse.Action):
    """Disallow ambiguous repeated scalar flags."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        """Preserve only an explicitly supplied value."""
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"Duplicate option {option_string}")
        setattr(namespace, self.dest, values)


class ServiceConfig(BaseModel):
    """Resolve startup settings independently of live authorization."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    cccc_home: Path
    state_dir: Path
    base_path: str = ""
    host: str = Field(
        default="127.0.0.1", min_length=1, max_length=253, pattern=r"^[a-zA-Z0-9_.:-]+$"
    )
    port: int = Field(default=8850, gt=0, lt=65536, strict=True)
    max_request_bytes: int = Field(default=1048576, gt=0, le=4194304, strict=True)
    admin_keys: tuple[AdminKey, ...] = Field(default=(), exclude=True)

    @model_validator(mode="after")
    def validate_settings(self) -> ServiceConfig:
        """Validate all effective values before touching installation state."""
        if self.base_path and (
            not self.base_path.startswith("/")
            or self.base_path.endswith("/")
            or any(part in {"", ".", ".."} for part in self.base_path.split("/")[1:])
            or any(not (c.isascii() and (c.isalnum() or c in "/_-")) for c in self.base_path)
        ):
            raise ValueError("Invalid service base path")
        if not self.cccc_home.is_absolute() or not self.state_dir.is_absolute():
            raise ValueError("Service paths must be absolute")
        if len({key.raw for key in self.admin_keys}) != len(self.admin_keys):
            raise ValueError("Duplicate administrator key")
        return self

    @staticmethod
    def add_arguments(parser: argparse.ArgumentParser) -> None:
        """Declare the startup surface shared by tests and the executable."""
        for name, kind in (
            ("config", Path),
            ("cccc-home", Path),
            ("state-dir", Path),
            ("host", str),
            ("port", int),
            ("base-path", str),
            ("max-request-bytes", int),
        ):
            parser.add_argument("--" + name, type=kind, action=_Once)
        parser.add_argument(
            "--admin-key",
            action="append",
            metavar="NAME=PUBLIC_KEY",
            help="Repeat for initial administrators. An empty roster allows anyone to enroll clients or claim administration.",
        )

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> ServiceConfig:
        """Replace YAML fields with explicit CLI values, including the entire seed."""
        values: dict[str, Any] = {}
        if args.config is not None:
            with args.config.open("rb") as stream:
                content = stream.read(1048577)
            if len(content) > 1048576:
                raise ValueError("Oversized configuration")
            try:
                values = yaml.load(content, Loader=_SettingsLoader)
            except (yaml.YAMLError, RecursionError):
                raise ValueError("Invalid startup YAML") from None
            if not isinstance(values, dict):
                raise ValueError("Expected deployment settings")
        for name in cls.model_fields:
            value = getattr(args, name, None)
            if value is not None:
                values[name] = value
        if args.admin_key:
            values["admin_keys"] = [
                dict(principal=s.partition("=")[0], public_key=s.partition("=")[2])
                for s in args.admin_key
            ]
        return cls.model_validate(values)


@dataclass(frozen=True)
class AuthenticatedClient:
    """Carry service-established caller authority into the coordinator."""

    enrollment_id: str
    principal_id: str
    client_type: Literal["managed", "standalone", "operator"]
    binding: Binding
    actions: tuple[str, ...]
    caller_id: str | None = None
    enrollment_revision: int = 0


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
