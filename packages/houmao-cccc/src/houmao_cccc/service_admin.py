"""Authorize live administration and commit one revisioned resource change."""

from __future__ import annotations

import base64
import json
import re
import sqlite3
import time
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any

from fastapi import Request

from houmao_cccc.client import ProviderError
from houmao_cccc.coordinator import Coordinator
from houmao_cccc.service_auth import ADMIN_PURPOSE, FIRST_PURPOSE, fingerprint, parse_public_key
from houmao_cccc.service_config import AdminKey, Binding, Enrollment, canonical
from houmao_cccc.service_protocol import actions_for, invalid
from houmao_cccc.service_store import ServiceStore

Data = dict[str, Any]
_TABLES = {"keys": "admins", "bindings": "bindings", "clients": "enrollments"}


def conflict() -> ProviderError:
    """Return a conflict without exposing access records."""
    return ProviderError("access_conflict", 409)


def _mode(store: ServiceStore) -> str:
    """Read the roster only after verifying installation integrity."""
    return "keyed" if store.one("SELECT 1 FROM admins") else "open"


@dataclass(frozen=True)
class Admission:
    """Capture the authorization context before any asynchronous preparation."""

    epoch: int
    proof: Data | None

    def check(self, store: ServiceStore, adding_key: bool) -> sqlite3.Row:
        """Recheck the verified signer or open epoch against the current database."""
        state = store.authority()
        if self.proof is not None and self.proof["expires_at"] < time.time():
            raise ProviderError("unauthorized", 401)
        if self.proof is None:
            if self.epoch != state["open_epoch"]:
                raise conflict()
            if _mode(store) != "open" or adding_key:
                raise ProviderError("unauthorized", 401)
        elif self.proof["purpose"] == FIRST_PURPOSE:
            if not adding_key:
                raise ProviderError("unauthorized", 401)
            if self.proof["roster_revision"] != state["roster_revision"] or _mode(store) != "open":
                raise conflict()
        elif self.proof["purpose"] == ADMIN_PURPOSE:
            if self.proof["roster_revision"] != state["roster_revision"] or (
                adding_key and _mode(store) == "open"
            ):
                raise ProviderError("unauthorized", 401)
            if not store.one("SELECT 1 FROM admins WHERE id=?", self.proof["key_id"]):
                raise ProviderError("permission_denied", 403)
        else:
            raise ProviderError("unauthorized", 401)
        return state


def _read(store: ServiceStore, resource: str, state: sqlite3.Row, query: dict[str, str]) -> Data:
    """Project one authorized page without returning stored public key bytes."""
    revision = state["revision"]
    if resource == "status":
        if query:
            raise invalid()
        return {
            "service_id": store.service_id,
            "mode": _mode(store),
            "revision": revision,
            "roster_revision": state["roster_revision"],
            "counts": {
                name: store.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for name, table in _TABLES.items()
            },
        }
    if query.keys() - {"limit", "cursor"}:
        raise invalid()
    limit = int(query.get("limit", "50"))
    if not 1 <= limit <= 100:
        raise invalid()
    after = ""
    if "cursor" in query:
        if len(query["cursor"]) > 2048:
            raise invalid()
        cursor = json.loads(base64.b64decode(query["cursor"], altchars=b"-_", validate=True))
        if (
            not isinstance(cursor, list)
            or len(cursor) != 3
            or cursor[0] != resource
            or not isinstance(cursor[2], str)
        ):
            raise invalid()
        if cursor[1] != revision:
            raise conflict()
        after = cursor[2]
    rows = store.db.execute(
        f"SELECT * FROM {_TABLES[resource]} WHERE id>? ORDER BY id LIMIT ?", (after, limit + 1)
    ).fetchall()
    items = []
    for row in rows[:limit]:
        item: Data
        if resource == "keys":
            item = dict(key_id=row["id"], principal=row["principal"])
        elif resource == "bindings":
            item = dict(json.loads(row["data"]), retired=bool(row["retired"]))
        else:
            item = json.loads(row["data"])
            item.update(key_id=fingerprint(item.pop("public_key")), revoked=bool(row["revoked"]))
        item["revision"] = row["revision"]
        items.append(item)
    token = None
    if len(rows) > limit:
        token = base64.urlsafe_b64encode(
            canonical([resource, revision, rows[limit - 1]["id"]])
        ).decode()
    return dict(items=items, next_cursor=token, revision=revision)


def _key(store: ServiceStore, admission: Admission, key_id: str, data: Data, revision: int) -> str:
    """Add a proven first key or apply a keyed membership decision."""
    if key_id:
        if not store.db.execute("DELETE FROM admins WHERE id=?", (key_id,)).rowcount:
            raise conflict()
    else:
        key = AdminKey.model_validate(data)
        key_id = fingerprint(key.raw)
        if (
            admission.proof
            and admission.proof["purpose"] == FIRST_PURPOSE
            and key_id != admission.proof["key_id"]
        ):
            raise ProviderError("unauthorized", 401)
        store.db.execute(
            "INSERT INTO admins VALUES(?,?,?,?)", (key_id, key.principal, key.raw, revision)
        )
    store.db.execute(
        """UPDATE identity SET roster_revision=roster_revision+1,
        open_epoch=open_epoch+?, roster_digest=?""",
        (_mode(store) == "open", store.roster_digest()),
    )
    return key_id


def _binding(store: ServiceStore, binding_id: str) -> Binding:
    """Resolve an active binding before waiting for its registration lock."""
    row = store.one("SELECT data FROM bindings WHERE id=? AND retired=0", binding_id)
    if not row:
        raise conflict()
    return Binding.model_validate_json(row["data"])


def _enrollment(store: ServiceStore, enrollment_id: str) -> Enrollment:
    """Reject unknown and permanently revoked identities."""
    row = store.one("SELECT data FROM enrollments WHERE id=? AND revoked=0", enrollment_id)
    if not row:
        raise conflict()
    return Enrollment.model_validate_json(row["data"])


def _change_client(
    store: ServiceStore, binding: Binding, action: str, target: str, data: Data, revision: int
) -> Data:
    """Preserve immutable caller fields and every previously selected key identity."""
    if action == "enroll":
        if "revoked" in data:
            raise invalid()
        entry = Enrollment.model_validate(data)
        entry = entry.model_copy(update={"public_key": parse_public_key(entry.public_key)})
        if not entry.principal_id.strip() or not entry.principal_id.isprintable():
            raise invalid()
    else:
        old = _enrollment(store, target)
        if action == "revoke":
            store.db.execute(
                "UPDATE enrollments SET revoked=1,revision=? WHERE id=?", (revision, target)
            )
            return {}
        field = "actions" if action == "permissions" else "public_key"
        if set(data) != {field}:
            raise invalid()
        entry = Enrollment.model_validate({**old.model_dump(), **data})
        if action == "rotate":
            entry = entry.model_copy(update={"public_key": parse_public_key(entry.public_key)})
    if len(set(entry.actions)) != len(entry.actions) or not set(entry.actions) <= actions_for(
        entry.client_type
    ):
        raise invalid()
    if action == "enroll":
        store.db.execute(
            "INSERT INTO enrollments(id,binding_id,data,revision) VALUES(?,?,?,?)",
            (target, binding.binding_id, entry.model_dump_json(), revision),
        )
    else:
        store.db.execute(
            "UPDATE enrollments SET data=?,revision=? WHERE id=?",
            (entry.model_dump_json(), revision, target),
        )
    key_id = fingerprint(entry.public_key)
    if action in {"enroll", "rotate"}:
        store.db.execute("INSERT INTO client_keys VALUES(?,?)", (key_id, target))
    return {
        "descriptor": {
            "service_id": store.service_id,
            "service_public_key": store.service_public_key,
            "binding": binding.model_dump(),
            "key_id": key_id,
            **entry.model_dump(exclude={"public_key", "binding_id", "revoked"}),
        }
    }


def _identifier(value: Any) -> str:
    """Keep resource identifiers addressable as single URL segments."""
    if not isinstance(value, str) or not re.fullmatch(
        r"[a-zA-Z0-9_~-][a-zA-Z0-9_:.~-]{0,255}", value
    ):
        raise invalid()
    return value


async def administer(
    coordinator: Coordinator, request: Request, raw: bytes, admission: Admission
) -> tuple[Data, list[str]]:
    """Prepare native facts outside SQLite and linearize each mutation under its lock."""
    store = coordinator.store
    resource = request.scope["route"].path.rsplit("/admin/", 1)[1].split("/")[0]
    method = request.method
    adding = resource == "keys" and method == "POST"
    state = admission.check(store, adding)
    query = dict(request.query_params)
    if len(query) != len(request.query_params.multi_items()) or (
        raw and method in {"GET", "DELETE"}
    ):
        raise invalid()
    if method == "GET":
        return _read(store, resource, state, query), []
    if set(query) != {"expected_revision"} or not re.fullmatch(
        "[0-9]{1,19}", query["expected_revision"]
    ):
        raise invalid()
    expected = int(query["expected_revision"])
    if expected != state["revision"]:
        raise conflict()
    data = json.loads(raw) if raw else {}
    if not isinstance(data, dict):
        raise invalid()
    binding = None
    target = next(iter(request.path_params.values()), "")
    affected: list[str] = []
    result: Data = {}
    if resource == "bindings":
        if method == "POST":
            target = _identifier(data.get("binding_id"))
            binding = await coordinator.resolve_binding(data)
        else:
            binding = _binding(store, target)
    elif resource == "clients":
        if method == "POST":
            target = _identifier(data.get("enrollment_id"))
            binding = _binding(store, _identifier(data.get("binding_id")))
        else:
            binding = _binding(store, _enrollment(store, target).binding_id)
    async with coordinator.binding_lock(binding) if binding else nullcontext():
        if resource == "bindings" and method == "POST":
            assert binding is not None
            anchor = await coordinator.binding_boundary(binding)
        with store.db as db:
            db.execute("BEGIN IMMEDIATE")
            current = admission.check(store, adding)
            if current["revision"] != expected:
                raise conflict()
            revision = expected + 1
            operation = method.lower()
            if resource == "keys":
                target = _key(store, admission, target, data, revision)
                result["key_id"] = target
            elif resource == "bindings":
                assert binding is not None
                if method == "POST":
                    store.add_binding(binding, anchor, revision)
                    result["binding"] = binding.model_dump()
                else:
                    affected = [
                        row[0]
                        for row in db.execute(
                            "SELECT id FROM enrollments WHERE binding_id=? AND revoked=0", (target,)
                        )
                    ]
                    db.execute(
                        "UPDATE bindings SET retired=1,revision=? WHERE id=?", (revision, target)
                    )
                    db.execute(
                        "UPDATE enrollments SET revoked=1,revision=? WHERE binding_id=? AND revoked=0",
                        (revision, target),
                    )
            else:
                assert binding is not None
                operation = {
                    "DELETE": "revoke",
                    "POST": "enroll",
                    "PUT": "permissions" if request.url.path.endswith("/permissions") else "rotate",
                }[method]
                result = _change_client(store, binding, operation, target, data, revision)
                if method != "POST":
                    affected = [target]
            db.execute("UPDATE identity SET revision=?", (revision,))
            caller = admission.proof["key_id"] if admission.proof else "anonymous"
            db.execute(
                "INSERT INTO audit VALUES(?,?,?,?,?,?)",
                (revision, resource + "." + operation, target, caller, time.time(), "committed"),
            )
            result.update(revision=revision, mode=_mode(store))
        if binding and resource == "bindings" and method == "POST":
            coordinator.activate(binding)
        for enrollment_id in affected:
            await coordinator.revoke(enrollment_id)
    return result, affected
