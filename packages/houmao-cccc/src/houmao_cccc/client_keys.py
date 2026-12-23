"""Client-owned signing keys and pinned public enrollment descriptors."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from houmao_cccc.configuration import normalize_endpoint
from houmao_cccc.service_auth import decode, encode, fingerprint, public_key, openssh
from houmao_cccc.service_config import Binding, check_private_file
from houmao_cccc.service_operator import write_private


def generate_key(path: Path) -> dict[str, str]:
    """Generate a signer locally and return only public enrollment material."""
    key = encode(Ed25519PrivateKey.generate().private_bytes_raw())
    write_private(path, {"private_key": key})
    return {"public_key": export_key(path), "key_id": fingerprint(public_key(key))}


def _read_signer(path: Path) -> str:
    """Read a selected private signer without ambient credential fallback."""
    check_private_file(path)
    key = json.loads(path.read_bytes())["private_key"]
    if not isinstance(key, str):
        raise ValueError("Invalid signer")
    public_key(key)
    return key


def export_key(path: Path) -> str:
    """Export the selected signer's public key in OpenSSH format."""
    return openssh(public_key(_read_signer(path)))


def prepare_credential(
    signer: Path,
    descriptor: dict[str, Any],
    *,
    endpoint: str,
    service_id: str,
    service_public_key: str,
    binding_id: str,
    output: Path,
    profile_output: Path | None = None,
) -> dict[str, str]:
    """Combine a public enrollment with a matching local key and explicit service pins."""
    key = _read_signer(signer)
    binding = Binding.model_validate(descriptor["binding"])
    if (
        descriptor.get("service_id") != service_id
        or descriptor.get("service_public_key") != service_public_key
        or binding.binding_id != binding_id
        or descriptor.get("key_id") != fingerprint(public_key(key))
        or len(decode(service_public_key)) != 32
        or not isinstance(descriptor.get("enrollment_id"), str)
        or not descriptor["enrollment_id"]
        or descriptor.get("client_type") not in {"managed", "standalone", "operator"}
    ):
        raise ValueError("Enrollment descriptor does not match selected identity")
    if profile_output is not None and descriptor["client_type"] not in {"standalone", "operator"}:
        raise ValueError("Profiles require a standalone or recovery operator enrollment")
    endpoint = normalize_endpoint(endpoint)
    document = {
        **binding.model_dump(),
        "endpoint": endpoint,
        "service_id": service_id,
        "enrollment_id": descriptor["enrollment_id"],
        "private_key": key,
        "server_public_key": service_public_key,
    }
    write_private(output, document)
    if profile_output is not None:
        write_private(
            profile_output,
            {
                **binding.model_dump(),
                "schema_version": 2,
                "endpoint": endpoint,
                "service_id": service_id,
                "credential_ref": str(output),
            },
        )
    return {
        "enrollment_id": descriptor["enrollment_id"],
        "binding_id": binding_id,
        "service_id": service_id,
    }


def add_key_commands(groups: Any) -> None:
    """Register local key and credential commands on the standalone parser."""
    keys = groups.add_parser("key").add_subparsers(dest="action", required=True)
    keys.add_parser("generate").add_argument("--output", type=Path, required=True)
    keys.add_parser("export").add_argument("--signer", type=Path, required=True)
    importer = (
        groups.add_parser("credential")
        .add_subparsers(dest="action", required=True)
        .add_parser("import")
    )
    for option in ("signer", "descriptor", "output"):
        importer.add_argument("--" + option, type=Path, required=True)
    for option in ("endpoint", "service-id", "service-public-key", "binding-id"):
        importer.add_argument("--" + option, required=True)
    importer.add_argument("--profile-output", type=Path)


def local_command(args: argparse.Namespace) -> dict[str, Any]:
    """Execute a local operation without loading a profile or contacting a service."""
    if args.command == "key":
        return (
            generate_key(args.output)
            if args.action == "generate"
            else {"public_key": export_key(args.signer)}
        )
    return prepare_credential(
        args.signer,
        json.loads(args.descriptor.read_bytes()),
        endpoint=args.endpoint,
        service_id=args.service_id,
        service_public_key=args.service_public_key,
        binding_id=args.binding_id,
        output=args.output,
        profile_output=args.profile_output,
    )
