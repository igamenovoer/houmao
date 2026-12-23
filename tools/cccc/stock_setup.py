"""Bind existing passive stock CCCC Actors through the running admin API."""

from __future__ import annotations

import argparse
from pathlib import Path
from uuid import uuid4

from houmao_cccc.service_operator import AdminClient


def prepare(args: argparse.Namespace) -> None:
    """Enroll verified registrations without opening native or service storage."""
    client = AdminClient(
        args.endpoint,
        args.service_id,
        args.service_public_key,
        signer=args.signer,
        ca_bundle=args.ca_bundle,
    )
    try:
        for selected in args.actor:
            owner, actor_id = selected.split("=", 1)
            status = client.request("GET", "/status")
            client.request(
                "POST",
                "/bindings",
                {
                    "binding_id": uuid4().hex,
                    "agent_id": owner,
                    "group_id": args.group,
                    "actor_id": actor_id,
                },
                expected_revision=status["revision"],
            )
    finally:
        client.close()


def main() -> None:
    """Select an explicit pinned service and existing owner-to-Actor assignments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--service-id", required=True)
    parser.add_argument("--service-public-key", required=True)
    parser.add_argument("--signer", type=Path)
    parser.add_argument("--ca-bundle", type=Path)
    parser.add_argument("--group", required=True)
    parser.add_argument("--actor", action="append", required=True, metavar="OWNER=ACTOR")
    args = parser.parse_args()
    if any(v.count("=") != 1 or not all(v.split("=")) for v in args.actor):
        parser.error("Each actor selection must be OWNER=ACTOR")
    try:
        prepare(args)
    except Exception:
        parser.exit(
            1, "Stock binding failed; inspect service availability, authority and revision\n"
        )


if __name__ == "__main__":
    main()
