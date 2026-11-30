"""Target-scoped access to CCCC native status and the Houmao progress ledger."""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import hmac
import json
import os
import sqlite3
import stat
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, ValidationError

from houmao_cccc.configuration import PROGRESS_REGISTRATION_HEADER, progress_registration_digest
from houmao_cccc.models import JSON_OBJECT

KIND = "x.houmao.message_progress"
AUTHOR = "svc:houmao"
Stage = Literal["queued", "presented", "processed"]
Evidence = Literal["agent_reported", "harness_observed"]
_DELIVERY_STATES = frozenset({"", "claimed", "accepted", "failed", "ambiguous", "withdrawn"})
Descriptor = Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[^\s\x00-\x1f\x7f]+$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
DaemonCall = Callable[[str, dict[str, JsonValue]], Awaitable[dict[str, JsonValue]]]


class _StrictModel(BaseModel):
    """Validate adapter input without exposing submitted values."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class Registration(_StrictModel):
    """Scope one high-entropy adapter credential to one gateway binding."""

    group_id: Descriptor
    actor_id: Descriptor
    generation: Descriptor
    token: SecretStr = Field(min_length=32, max_length=128)
    may_inspect: bool = False


class StatusSelection(_StrictModel):
    """Select one original event visible under the registered Actor."""

    event_id: Descriptor
    inspect: bool = False


class Observation(_StrictModel):
    """Identify a bounded piece of gateway evidence for one event."""

    event_id: Descriptor
    stage: Stage
    evidence_kind: Evidence
    evidence_id: Digest


class _AdapterSettings(_StrictModel):
    """Select local daemon IPC, private state, and provisioned bindings."""

    daemon_socket: str
    state_dir: str
    registrations: list[Registration] = Field(min_length=1, max_length=2048)


class DaemonError(RuntimeError):
    """Report a bounded daemon operation failure."""

    def __init__(self, code: str = "daemon_unavailable") -> None:
        """Retain the code for internal classification without provider detail."""

        super().__init__(code)
        self.m_code: str = code


def unix_daemon(socket_path: Path) -> DaemonCall:
    """Select a finite native Unix-socket connection per call."""

    async def call(operation: str, arguments: dict[str, JsonValue]) -> dict[str, JsonValue]:
        """Exchange one newline-delimited CCCC IPC request."""

        try:
            async with asyncio.timeout(5):
                reader, writer = await asyncio.open_unix_connection(socket_path, limit=2097152)
                try:
                    raw = json.dumps({"v": 1, "op": operation, "args": arguments})
                    writer.write(raw.encode() + b"\n")
                    await writer.drain()
                    response = JSON_OBJECT.validate_json(await reader.readline(), strict=True)
                finally:
                    writer.close()
                    await writer.wait_closed()
        except (OSError, TimeoutError, ValueError) as exc:
            raise DaemonError() from exc
        if response.get("ok") is not True:
            error = response.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            raise DaemonError(code if code == "event_not_found" else "daemon_refused")
        result = response.get("result")
        if not isinstance(result, dict):
            raise DaemonError()
        return result

    return call


def _mapping(value: JsonValue) -> dict[str, JsonValue]:
    """Select object fields from a daemon response."""

    return value if isinstance(value, dict) else {}


def _native_row(value: JsonValue) -> dict[str, JsonValue]:
    """Project typed native states and reply facts without free-form diagnostics."""

    data = _mapping(value)
    row: dict[str, JsonValue] = {}
    state = data.get("delivery_state")
    if isinstance(state, str) and state in _DELIVERY_STATES:
        row["delivery_state"] = state
    for key in ("replied", "reply_requested", "cancelled"):
        flag = data.get(key)
        if isinstance(flag, bool):
            row[key] = flag
    return row


def _registrations(event: dict[str, JsonValue]) -> dict[str, str]:
    """Recover frozen addressed registrations from the deployed receiver ledger."""

    recipients = _mapping(_mapping(event.get("data")).get("_external_receiver_intents")).get(
        "recipients"
    )
    result: dict[str, str] = {}
    if isinstance(recipients, list):
        for item in recipients:
            row = _mapping(item)
            actor, generation = row.get("actor"), row.get("generation")
            if isinstance(actor, str) and isinstance(generation, str):
                result[actor] = generation
    return result


def _sender_is(event: dict[str, JsonValue], scope: Registration) -> bool:
    """Match the original receiver sender generation as recorded by CCCC."""

    client_id = _mapping(event.get("data")).get("client_id")
    return (
        event.get("by") == scope.actor_id
        and isinstance(client_id, str)
        and client_id.startswith(f"external:{scope.generation}:chat.")
    )


class ProgressAdapter:
    """Recover and verify ledger observations against durable, scoped publication intents."""

    def __init__(self, daemon: DaemonCall, database: sqlite3.Connection) -> None:
        """Initialize the owner-local index and its serialized publication lock."""

        self.m_daemon: DaemonCall = daemon
        self.m_db: sqlite3.Connection = database
        self.m_lock: asyncio.Lock = asyncio.Lock()
        self.m_db.executescript(
            """
            CREATE TABLE IF NOT EXISTS observations (
                group_id TEXT NOT NULL, source_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
                ledger_id TEXT NOT NULL UNIQUE, payload TEXT NOT NULL,
                published INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (group_id, source_id, evidence_id));
            CREATE TABLE IF NOT EXISTS cursors (group_id TEXT PRIMARY KEY, ledger_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS backfill (group_id TEXT PRIMARY KEY, ledger_id TEXT NOT NULL);
            """
        )

    async def _original(self, scope: Registration, event_id: str) -> dict[str, JsonValue]:
        """Read exactly one immutable event through the local native ledger."""

        result = await self.m_daemon(
            "ledger_window",
            {
                "group_id": scope.group_id,
                "kind": "chat",
                "center": event_id,
                "before": 0,
                "after": 0,
            },
        )
        events = result.get("events")
        if not isinstance(events, list) or len(events) != 1:
            raise DaemonError("event_not_found")
        event = _mapping(events[0])
        if (
            event.get("id") != event_id
            or event.get("group_id") != scope.group_id
            or event.get("kind") != "chat.message"
            or _mapping(event.get("data")).get("message_mode") == "mail"
        ):
            raise DaemonError("event_not_found")
        return event

    async def _current_registrations(self, scope: Registration) -> dict[str, str]:
        """Fence Adapter credentials and native facts against Actor replacement."""

        result = await self.m_daemon("actor_list", {"group_id": scope.group_id})
        actors = result.get("actors")
        if not isinstance(actors, list):
            raise DaemonError()
        current: dict[str, str] = {}
        for value in actors:
            actor = _mapping(value)
            actor_id, generation = actor.get("id"), actor.get("generation")
            if not generation and isinstance(actor.get("created_at"), str):
                generation = f"legacy:{actor['created_at']}"
            if isinstance(actor_id, str) and isinstance(generation, str) and generation:
                current[actor_id] = generation
        if current.get(scope.actor_id) != scope.generation:
            raise HTTPException(403, detail={"error_code": "permission_denied"})
        return current

    async def _recover(self, group_id: str) -> bool:
        """Advance a bounded page of service-authored events and verify them locally."""

        cursor = self.m_db.execute(
            "SELECT ledger_id FROM cursors WHERE group_id = ?", (group_id,)
        ).fetchone()
        backfill = self.m_db.execute(
            "SELECT ledger_id FROM backfill WHERE group_id = ?", (group_id,)
        ).fetchone()
        arguments: dict[str, JsonValue] = {
            "group_id": group_id,
            "kind": "all",
            "by": AUTHOR,
            "limit": 100,
        }
        if backfill:
            arguments["before"] = backfill[0]
        elif cursor:
            arguments["after"] = cursor[0]
        try:
            result = await self.m_daemon("ledger_search", arguments)
        except DaemonError as exc:
            if exc.m_code != "event_not_found" or cursor is None:
                raise
            # A compacted anchor no longer establishes coverage.
            with self.m_db:
                self.m_db.execute("DELETE FROM cursors WHERE group_id = ?", (group_id,))
                self.m_db.execute("DELETE FROM backfill WHERE group_id = ?", (group_id,))
                self.m_db.execute(
                    "UPDATE observations SET published = 0 WHERE group_id = ?", (group_id,)
                )
            return False
        events = result.get("events")
        more = result.get("has_more")
        if not isinstance(events, list) or not isinstance(more, bool) or (more and not events):
            raise DaemonError()
        ids: list[str] = []
        with self.m_db:
            for item in events:
                event = _mapping(item)
                ledger_id = event.get("id")
                if not isinstance(ledger_id, str):
                    raise DaemonError()
                ids.append(ledger_id)
                if (
                    event.get("kind") == KIND
                    and event.get("by") == AUTHOR
                    and event.get("group_id") == group_id
                ):
                    self.m_db.execute(
                        "UPDATE observations SET published = 1 WHERE group_id = ? "
                        "AND ledger_id = ? AND payload = ?",
                        (group_id, ledger_id, _canonical(_mapping(event.get("data")))),
                    )
            if ids and not backfill:
                self.m_db.execute(
                    "INSERT INTO cursors VALUES (?, ?) ON CONFLICT(group_id) "
                    "DO UPDATE SET ledger_id = excluded.ledger_id",
                    (group_id, ids[-1]),
                )
            if more and (backfill or not cursor):
                self.m_db.execute(
                    "INSERT INTO backfill VALUES (?, ?) ON CONFLICT(group_id) "
                    "DO UPDATE SET ledger_id = excluded.ledger_id",
                    (group_id, ids[0]),
                )
            elif backfill:
                self.m_db.execute("DELETE FROM backfill WHERE group_id = ?", (group_id,))
        return not more and not backfill

    async def publish(self, scope: Registration, observation: Observation) -> dict[str, JsonValue]:
        """Validate original membership, persist intent, and reconcile uncertain writes."""

        await self._current_registrations(scope)
        original = await self._original(scope, observation.event_id)
        if _registrations(original).get(scope.actor_id) != scope.generation:
            raise HTTPException(403, detail={"error_code": "permission_denied"})
        if observation.stage != "processed" and observation.evidence_kind != "harness_observed":
            raise HTTPException(422, detail={"error_code": "invalid_args"})
        record: dict[str, JsonValue] = {
            "schema_version": 1,
            "source_event_id": observation.event_id,
            "recipient_actor_id": scope.actor_id,
            "recipient_generation": scope.generation,
            "stage": observation.stage,
            "evidence_kind": observation.evidence_kind,
            "evidence_id": observation.evidence_id,
        }
        # Namespace caller-chosen evidence under the validated registration and stage.
        evidence_id = sha256(_canonical(record).encode()).hexdigest()
        record["evidence_id"] = evidence_id
        payload = _canonical(record)
        key = (scope.group_id, observation.event_id, evidence_id)
        async with self.m_lock:
            row = self.m_db.execute(
                "SELECT ledger_id, published FROM observations WHERE "
                "group_id = ? AND source_id = ? AND evidence_id = ?",
                key,
            ).fetchone()
            if row:
                ledger_id, published = row
                if not published:
                    # Resolve this exact intent in bounded native IPC before any retry.
                    try:
                        existing = await self.m_daemon(
                            "ledger_window",
                            {
                                "group_id": scope.group_id,
                                "kind": "all",
                                "center": ledger_id,
                                "before": 0,
                                "after": 0,
                            },
                        )
                    except DaemonError as exc:
                        if exc.m_code != "event_not_found":
                            raise
                    else:
                        entries = existing.get("events")
                        if not isinstance(entries, list) or len(entries) != 1:
                            raise DaemonError()
                        match = _mapping(entries[0])
                        if (
                            match.get("id") != ledger_id
                            or match.get("by") != AUTHOR
                            or match.get("kind") != KIND
                            or match.get("group_id") != scope.group_id
                            or _canonical(_mapping(match.get("data"))) != payload
                        ):
                            raise DaemonError("daemon_refused")
                        published = True
            else:
                ledger_id, published = uuid4().hex, False
                with self.m_db:
                    self.m_db.execute(
                        "INSERT INTO observations (group_id, source_id, evidence_id, ledger_id, payload) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (*key, ledger_id, payload),
                    )
            if not published:
                await self.m_daemon(
                    "event_append",
                    {
                        "event": {
                            "v": 1,
                            "id": ledger_id,
                            "ts": datetime.now(timezone.utc).isoformat(),
                            "group_id": scope.group_id,
                            "kind": KIND,
                            "by": AUTHOR,
                            "data": record,
                        }
                    },
                )
            with self.m_db:
                self.m_db.execute(
                    "UPDATE observations SET published = 1 WHERE ledger_id = ?", (ledger_id,)
                )
        return {"event_id": observation.event_id, "evidence_id": evidence_id, "recorded": True}

    async def status(self, scope: Registration, selection: StatusSelection) -> dict[str, JsonValue]:
        """Read native facts and matching verified observations within the selected scope."""

        if selection.inspect and not scope.may_inspect:
            raise HTTPException(403, detail={"error_code": "permission_denied"})
        event_id = selection.event_id
        current = await self._current_registrations(scope)
        original = await self._original(scope, event_id)
        registrations = _registrations(original)
        sender = _sender_is(original, scope)
        if not sender and not selection.inspect:
            if registrations.get(scope.actor_id) != scope.generation:
                raise HTTPException(404, detail={"error_code": "event_not_found"})
            registrations = {scope.actor_id: scope.generation}
        native: dict[str, JsonValue] | None = None
        try:
            status = await self.m_daemon(
                "ledger_statuses", {"group_id": scope.group_id, "event_ids": [event_id]}
            )
        except DaemonError:
            pass
        else:
            obligations = _mapping(_mapping(status.get("statuses")).get(event_id)).get(
                "obligation_status"
            )
            if isinstance(obligations, dict):
                native = obligations
        async with self.m_lock:
            try:
                complete = await self._recover(scope.group_id)
            except DaemonError:
                complete = False
            observations = self.m_db.execute(
                "SELECT payload FROM observations WHERE group_id = ? AND source_id = ? "
                "AND published = 1",
                (scope.group_id, event_id),
            ).fetchall()
        records: dict[str, dict[str, JsonValue]] = {}
        for (payload,) in observations:
            item = JSON_OBJECT.validate_json(payload)
            actor, generation, stage = (
                item.get("recipient_actor_id"),
                item.get("recipient_generation"),
                item.get("stage"),
            )
            if (
                isinstance(actor, str)
                and registrations.get(actor) == generation
                and stage in ("queued", "presented", "processed")
            ):
                milestones = records.setdefault(actor, {})
                key = str(stage)
                if key not in milestones or item.get("evidence_kind") == "harness_observed":
                    milestones[key] = {"evidence_kind": item.get("evidence_kind")}
        rows: list[JsonValue] = []
        for actor, generation in sorted(registrations.items()):
            observed = (
                _native_row(native.get(actor))
                if native is not None and current.get(actor) == generation
                else {}
            )
            rows.append(
                {
                    "actor_id": actor,
                    "actor_generation": generation,
                    "native": observed,
                    "milestones": records.get(actor, {}),
                }
            )
        return {
            "rows": rows,
            "native_available": native is not None,
            "vendor_complete": complete,
            "sender": sender,
        }


def _canonical(data: dict[str, JsonValue]) -> str:
    """Canonicalize bounded progress data for logical identity and reconciliation."""

    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


@contextmanager
def _adapter_state_lock(state_dir: Path) -> Iterator[None]:
    """Hold exclusive owner-private adapter state until the daemon connection is released."""

    descriptor = os.open(
        state_dir / "progress.lock",
        os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
        0o600,
    )
    try:
        metadata = os.fstat(descriptor)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or metadata.st_mode & 0o077
            or metadata.st_nlink != 1
        ):
            raise ValueError("Adapter state lock must be owner-private")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Adapter state is already in use") from None
        yield
    finally:
        os.close(descriptor)


def create_app(daemon: DaemonCall, state_dir: Path, registrations: list[Registration]) -> FastAPI:
    """Expose only selected status reads and recipient progress publication."""

    bindings = {item.token.get_secret_value(): item for item in registrations}
    if len(bindings) != len(registrations):
        raise ValueError("Adapter registration tokens must be unique")
    adapter: ProgressAdapter

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Open the index inside a private directory for the adapter lifetime."""

        nonlocal adapter
        state_dir.mkdir(mode=0o700, exist_ok=True)
        metadata = state_dir.lstat()
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_uid != os.getuid()
            or metadata.st_mode & 0o077
        ):
            raise ValueError("Adapter state directory must be owner-private")
        database = state_dir / "progress.sqlite3"
        with _adapter_state_lock(state_dir), closing(sqlite3.connect(database)) as connection:
            database.chmod(0o600)
            adapter = ProgressAdapter(daemon, connection)
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def selected(request: Request) -> Registration:
        """Require the private credential and its expected gateway registration."""

        bearer = request.headers.getlist("authorization")
        expected = request.headers.getlist(PROGRESS_REGISTRATION_HEADER)
        if len(bearer) == len(expected) == 1:
            header, digest = bearer[0], expected[0]
            if len(header) <= 135 and header.startswith("Bearer ") and len(digest) == 64:
                for key, registration in bindings.items():
                    if not hmac.compare_digest(key.encode(), header[7:].encode()):
                        continue
                    scope = progress_registration_digest(
                        registration.group_id, registration.actor_id, registration.generation
                    )
                    if hmac.compare_digest(scope.encode(), digest.encode()):
                        return registration
                    break
        raise HTTPException(403, detail={"error_code": "permission_denied"})

    async def body(request: Request) -> bytes:
        """Accept only a small JSON object on the authenticated endpoint."""

        result = bytearray()
        async for chunk in request.stream():
            result.extend(chunk)
            if len(result) > 4096:
                raise HTTPException(413, detail={"error_code": "payload_too_large"})
        return bytes(result)

    @app.post("/v1/status")
    async def status(request: Request) -> dict[str, JsonValue]:
        """Project native and vendor evidence for one authorized event."""

        scope = selected(request)
        try:
            return await adapter.status(
                scope, StatusSelection.model_validate_json(await body(request))
            )
        except ValidationError:
            raise HTTPException(422, detail={"error_code": "invalid_args"}) from None
        except DaemonError as exc:
            if exc.m_code == "event_not_found":
                raise HTTPException(404, detail={"error_code": "event_not_found"}) from None
            raise HTTPException(503, detail={"error_code": "progress_unavailable"}) from None

    @app.post("/v1/observations")
    async def observe(request: Request) -> dict[str, JsonValue]:
        """Publish an attested recipient observation without sending chat."""

        scope = selected(request)
        try:
            return await adapter.publish(
                scope, Observation.model_validate_json(await body(request))
            )
        except ValidationError:
            raise HTTPException(422, detail={"error_code": "invalid_args"}) from None
        except DaemonError as exc:
            if exc.m_code == "event_not_found":
                raise HTTPException(404, detail={"error_code": "event_not_found"}) from None
            raise HTTPException(503, detail={"error_code": "progress_unavailable"}) from None

    return app


def main() -> None:
    """Start the adapter with an explicit private config file."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--port", required=True, type=int)
    args = parser.parse_args()
    try:
        metadata = args.config.lstat()
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.getuid()
            or metadata.st_mode & 0o077
        ):
            raise ValueError()
        config = _AdapterSettings.model_validate_json(args.config.read_bytes())
        app = create_app(
            unix_daemon(Path(config.daemon_socket)), Path(config.state_dir), config.registrations
        )
    except (OSError, ValueError):
        parser.exit(2, "Select a valid owner-private adapter configuration.\n")
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
