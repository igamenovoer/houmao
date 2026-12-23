"""Prepare private gateway configuration for existing passive stock CCCC Actors."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from houmao_cccc.native import NativeDaemon
from houmao_cccc.service_auth import encode
from houmao_cccc.service_operator import write_private


async def prepare(args: argparse.Namespace) -> None:
    """Verify existing registrations and write a new unenrolled service config."""
    daemon = NativeDaemon(args.cccc_home)
    group = (await daemon.call("group_show", {"group_id": args.group}))["group"]
    actors = (await daemon.call("actor_list", {"group_id": args.group}))["actors"]
    bindings = []
    for selected in args.actor:
        owner, actor_id = selected.split("=", 1)
        actor = next(a for a in actors if a["id"] == actor_id)
        generation = actor.get("generation") or "legacy:" + actor["created_at"]
        await daemon.verify(args.group, group["generation"], actor_id, generation)
        bindings.append(
            {
                "binding_id": uuid4().hex,
                "agent_id": owner,
                "group_id": args.group,
                "group_generation": group["generation"],
                "actor_id": actor_id,
                "actor_generation": generation,
            }
        )
    write_private(
        args.output,
        {
            "schema_version": 1,
            "service_id": uuid4().hex,
            "private_key": encode(Ed25519PrivateKey.generate().private_bytes_raw()),
            "cccc_home": str(args.cccc_home),
            "state_dir": str(args.state_dir),
            "bindings": bindings,
            "enrollments": [],
            "host": args.host,
            "port": args.port,
        },
    )


def main() -> None:
    """Select explicit paths and existing owner-to-Actor assignments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cccc-home", type=Path, required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--group", required=True)
    parser.add_argument("--actor", action="append", required=True, metavar="OWNER=ACTOR")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8850)
    args = parser.parse_args()
    if not all(p.is_absolute() for p in (args.cccc_home, args.state_dir, args.output)):
        parser.error("Select explicit absolute paths")
    if any(v.count("=") != 1 or not all(v.split("=")) for v in args.actor):
        parser.error("Each actor selection must be OWNER=ACTOR")
    try:
        asyncio.run(prepare(args))
    except Exception:
        parser.exit(
            1, "Stock binding preparation failed; check the selected daemon and passive Actors\n"
        )


if __name__ == "__main__":
    main()
