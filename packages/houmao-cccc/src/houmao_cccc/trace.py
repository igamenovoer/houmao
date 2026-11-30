"""Retain private correlation and detached evidence for managed CCCC chat."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path

from houmao.gateway.plugins import (
    PLUGIN_ATTESTATION_NAMESPACE,
    PluginAttestationKey,
    PluginCaller,
    PluginContext,
    verify_plugin_attestation,
)
from pydantic import JsonValue

from houmao_cccc.client import ProviderError
from houmao_cccc.configuration import CcccConfiguration
from houmao_cccc.models import JSON_OBJECT

TRACE_KEY_LIFETIME_SECONDS = 90 * 24 * 60 * 60
TRACE_PAGE_LIMIT = 20


def _canonical(value: JsonValue) -> bytes:
    """Encode metadata with stable JSON key ordering, escaping, and encoding."""

    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    ).encode("ascii")


def _digest(value: JsonValue) -> str:
    """Fingerprint a canonical JSON value without retaining its raw data."""

    return sha256(_canonical(value)).hexdigest()


@dataclass(frozen=True)
class TraceIntent:
    """Identify one persisted logical operation and whether this call reserved it."""

    row_id: int
    created: bool


class MessageTrace:
    """Keep bounded, owner-only evidence scoped to one selected plugin binding."""

    def __init__(self) -> None:
        """Construct a resource-free trace service."""

        self.m_path: Path = Path()
        self.m_scope: dict[str, JsonValue] = {}
        self.m_retention_seconds: int = 0

    @classmethod
    def from_context(cls, context: PluginContext, config: CcccConfiguration) -> MessageTrace:
        """Bind private state to the host-selected owner, connection, and registration."""

        trace = cls()
        trace.m_path = context.state.path("message-trace/evidence.sqlite3")
        trace.m_retention_seconds = config.trace_retention_days * 24 * 60 * 60
        trace.m_scope = {
            "owner_id": context.owner.agent_id,
            "runtime_session_id": context.owner.runtime_session_id,
            "instance_id": context.instance_id,
            "binding_id": context.binding_id,
            "group_id": config.group_id,
            "actor_id": config.actor_id,
            "actor_generation": config.actor_generation,
        }
        return trace

    @contextmanager
    def _transaction(self, *, committed_effect: bool = False) -> Iterator[sqlite3.Connection]:
        """Use a private SQLite writer transaction and surface safe storage failures."""

        root = self.m_path.parent
        try:
            root.mkdir(mode=0o700, exist_ok=True)
            info = root.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_mode & 0o077
            ):
                raise OSError("private trace directory unavailable")
            descriptor = os.open(
                self.m_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600
            )
            try:
                info = os.fstat(descriptor)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or info.st_mode & 0o077
                    or info.st_nlink != 1
                ):
                    raise OSError("private trace database unavailable")
            finally:
                os.close(descriptor)
            with closing(sqlite3.connect(self.m_path, timeout=2.0)) as connection, connection:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA secure_delete = ON")
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS keys (
                        key_id TEXT PRIMARY KEY, public_key TEXT NOT NULL, private_key BLOB,
                        active_from INTEGER NOT NULL, retired_at INTEGER
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS one_active_key
                    ON keys (1) WHERE retired_at IS NULL
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS traces (
                        row_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        operation TEXT NOT NULL, operation_id TEXT NOT NULL, event_id TEXT,
                        metadata BLOB NOT NULL, input_digest TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        outcome_digest TEXT, observed_at INTEGER, key_id TEXT, signature TEXT,
                        UNIQUE (operation, operation_id)
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS traces_by_event ON traces (event_id, row_id)"
                )
                yield connection
        except (OSError, sqlite3.Error, ValueError):
            raise ProviderError(
                "message_trace_unavailable",
                503,
                True,
                outcome="unknown" if committed_effect else "not_sent",
            ) from None

    @staticmethod
    def _active_key(
        connection: sqlite3.Connection, now: int, *, rotate: bool = False
    ) -> PluginAttestationKey:
        """Provision or rotate an attestation key while retaining retired public keys."""

        row = connection.execute("SELECT * FROM keys WHERE retired_at IS NULL").fetchone()
        if row is not None:
            if not isinstance(row["private_key"], bytes):
                raise ValueError("Attestation key unavailable")
            key = PluginAttestationKey.from_private_bytes(row["private_key"])
            if key.key_id != row["key_id"] or key.public_key != row["public_key"]:
                raise ValueError("Attestation key unavailable")
            if not rotate and now - row["active_from"] < TRACE_KEY_LIFETIME_SECONDS:
                return key
            connection.execute(
                "UPDATE keys SET private_key = NULL, retired_at = ? WHERE key_id = ?",
                (now, row["key_id"]),
            )
        key = PluginAttestationKey.generate()
        connection.execute(
            "INSERT INTO keys VALUES (?, ?, ?, ?, NULL)",
            (key.key_id, key.public_key, key.private_bytes, now),
        )
        return key

    def begin(
        self,
        caller: PluginCaller | None,
        operation: str,
        operation_id: str,
        *,
        event_id: str | None = None,
        parent_event_id: str | None = None,
        evidence_kind: str | None = None,
        arguments: dict[str, JsonValue] | None = None,
    ) -> TraceIntent:
        """Record the exact intent and verify signing readiness before provider dispatch."""

        if caller is None and (operation != "progress" or evidence_kind != "harness_observed"):
            raise ProviderError("message_trace_authority_required", 403)
        normalized_input: dict[str, JsonValue] = {
            "arguments": arguments,
            "event_id": event_id,
            "parent_event_id": parent_event_id,
            "evidence_kind": evidence_kind,
        }
        fingerprint = _digest(normalized_input)
        metadata: dict[str, JsonValue] = {
            "version": 1,
            **self.m_scope,
            "operation": operation,
            "operation_id": operation_id,
            "caller": asdict(caller) if caller is not None else {"kind": "harness"},
            "parent_event_id": parent_event_id,
            "evidence_kind": evidence_kind,
            "arguments_sha256": fingerprint,
        }
        if operation in {"send", "reply"} and arguments is not None:
            # serde_json's default Map sorts keys and serializes literal UTF-8.
            native = json.dumps(
                arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode()
            metadata["receiver_fingerprint"] = sha256(native).hexdigest()
        if arguments is not None and isinstance(body := arguments.get("text"), str):
            try:
                metadata["content_sha256"] = sha256(body.encode("utf-8")).hexdigest()
            except UnicodeEncodeError:
                raise ProviderError("invalid_chat_text", 422) from None
        if operation == "progress" and arguments is not None:
            source_ids = arguments.get("source_ids")
            if isinstance(source_ids, list):
                metadata["source_ids"] = [
                    value
                    for value in source_ids[:64]
                    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value)
                ]
            metadata["source_count"] = arguments.get("source_count")
            metadata["correlation_id"] = arguments.get("correlation_id")
            metadata["stage"] = arguments.get("stage")
        now = int(time.time())
        with self._transaction() as connection:
            self._active_key(connection, now)
            connection.execute(
                "DELETE FROM traces WHERE created_at < ?", (now - self.m_retention_seconds,)
            )
            if operation in {"send", "reply"}:
                original = connection.execute(
                    "SELECT operation, metadata FROM traces WHERE operation_id = ? AND operation IN ('send', 'reply')",
                    (operation_id,),
                ).fetchone()
                if original is not None:
                    facts = JSON_OBJECT.validate_json(original["metadata"])
                    if facts.get("caller") != metadata["caller"] or any(
                        facts.get(k) != v for k, v in self.m_scope.items()
                    ):
                        raise ProviderError("operation_forbidden", 403)
                    if original["operation"] != operation:
                        raise ProviderError("operation_conflict", 409)
            result = connection.execute(
                """
                INSERT INTO traces (operation, operation_id, event_id, metadata, input_digest, created_at)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (operation, operation_id) DO NOTHING
                """,
                (operation, operation_id, event_id, _canonical(metadata), fingerprint, now),
            )
            row = connection.execute(
                "SELECT row_id, input_digest FROM traces WHERE operation = ? AND operation_id = ?",
                (operation, operation_id),
            ).fetchone()
            if row["input_digest"] != fingerprint:
                raise ProviderError("operation_conflict", 409)
            return TraceIntent(row["row_id"], result.rowcount == 1)

    def lookup(
        self, operation_id: str, caller: PluginCaller
    ) -> tuple[TraceIntent, dict[str, JsonValue], str | None] | None:
        """Look up a write only under its original caller, owner, and Actor generation."""

        with self._transaction() as connection:
            row = connection.execute(
                "SELECT row_id, metadata, event_id, observed_at FROM traces WHERE operation_id = ? AND operation IN ('send', 'reply')",
                (operation_id,),
            ).fetchone()
            if row is None:
                return None
            facts = JSON_OBJECT.validate_json(row["metadata"])
            if facts.get("caller") != asdict(caller) or any(
                facts.get(k) != v for k, v in self.m_scope.items()
            ):
                raise ProviderError("operation_forbidden", 403)
            return (
                TraceIntent(row["row_id"], False),
                facts,
                row["event_id"] if row["observed_at"] is not None else None,
            )

    def abandon_historical(self, intent: TraceIntent) -> None:
        """Remove an unconfirmed intent when the provider already had the operation."""

        with self._transaction(committed_effect=True) as connection:
            connection.execute(
                "DELETE FROM traces WHERE row_id = ? AND observed_at IS NULL", (intent.row_id,)
            )

    def committed_event(self, intent: TraceIntent) -> str | None:
        """Recover known provider correlation before considering another mutation call."""

        if intent.created:
            return None
        with self._transaction(committed_effect=True) as connection:
            row = connection.execute(
                "SELECT event_id FROM traces WHERE row_id = ? AND observed_at IS NOT NULL",
                (intent.row_id,),
            ).fetchone()
            event_id = row["event_id"] if row is not None else None
        return event_id if isinstance(event_id, str) else None

    def finish(self, intent: TraceIntent, event_id: str, outcome: dict[str, JsonValue]) -> None:
        """Persist validated outcome correlation before attempting detached signing."""

        now = int(time.time())
        with self._transaction(committed_effect=True) as connection:
            row = connection.execute(
                "SELECT event_id, outcome_digest, metadata FROM traces WHERE row_id = ?",
                (intent.row_id,),
            ).fetchone()
            fingerprint = _digest(outcome)
            if (
                row is None
                or row["event_id"] not in {None, event_id}
                or row["outcome_digest"] not in {None, fingerprint}
            ):
                raise ProviderError("message_trace_outcome_conflict", 503, outcome="unknown")
            metadata = JSON_OBJECT.validate_json(row["metadata"])
            evidence_id = outcome.get("evidence_id")
            if (
                metadata.get("operation") == "progress"
                and isinstance(evidence_id, str)
                and len(evidence_id) == 64
                and all(character in "0123456789abcdef" for character in evidence_id)
            ):
                metadata["evidence_id"] = evidence_id
            connection.execute(
                """
                UPDATE traces SET event_id = ?, outcome_digest = ?, observed_at = ?, metadata = ?
                WHERE row_id = ? AND outcome_digest IS NULL
                """,
                (event_id, fingerprint, now, _canonical(metadata), intent.row_id),
            )
        self._sign_pending(intent.row_id)

    def sign_committed(self, intent: TraceIntent) -> None:
        """Finalize a previously persisted native outcome without another provider write."""
        self._sign_pending(intent.row_id)

    def _sign_pending(self, row_id: int) -> None:
        """Finalize a known outcome without invoking its provider operation."""

        with self._transaction(committed_effect=True) as connection:
            row = connection.execute("SELECT * FROM traces WHERE row_id = ?", (row_id,)).fetchone()
            if row is None or row["outcome_digest"] is None or row["signature"] is not None:
                return
            now = int(time.time())
            key = self._active_key(connection, now)
            metadata = JSON_OBJECT.validate_json(row["metadata"])
            metadata.update(
                event_id=row["event_id"],
                outcome_sha256=row["outcome_digest"],
                observed_at=row["observed_at"],
                signed_at=now,
                signer_key_id=key.key_id,
            )
            payload = _canonical(metadata)
            connection.execute(
                "UPDATE traces SET metadata = ?, signature = ?, key_id = ? WHERE row_id = ?",
                (payload, key.sign(payload), key.key_id, row_id),
            )

    def rotate(self) -> str:
        """Rotate the active key while preserving verification of existing evidence."""

        with self._transaction() as connection:
            return self._active_key(connection, int(time.time()), rotate=True).key_id

    def inspect(
        self, event_id: str, *, after: int = 0, limit: int = TRACE_PAGE_LIMIT
    ) -> list[tuple[int, dict[str, JsonValue]]]:
        """Return one bounded page plus one row for caller-owned pagination."""

        rows = self._rows(event_id, after, limit)
        pending = [
            row["row_id"]
            for row in rows
            if row["outcome_digest"] is not None and row["signature"] is None
        ]
        if pending:
            for row_id in pending:
                try:
                    self._sign_pending(row_id)
                except ProviderError:
                    continue
            rows = self._rows(event_id, after, limit)
        return [(row["row_id"], self._project(row, event_id)) for row in rows]

    def _rows(self, event_id: str, after: int, limit: int) -> list[sqlite3.Row]:
        """Select bounded, retained evidence for the current event and binding."""

        now = int(time.time())
        with self._transaction() as connection:
            return list(
                connection.execute(
                    """
                    SELECT traces.*, keys.public_key, keys.active_from, keys.retired_at
                    FROM traces LEFT JOIN keys USING (key_id)
                    WHERE traces.event_id = ? AND row_id > ? AND created_at >= ?
                    ORDER BY row_id LIMIT ?
                    """,
                    (event_id, after, now - self.m_retention_seconds, limit + 1),
                )
            )

    def _project(self, row: sqlite3.Row, event_id: str) -> dict[str, JsonValue]:
        """Distinguish pending or invalid evidence from verified, scoped signatures."""

        if row["signature"] is None:
            return {"state": "pending", "operation": row["operation"]}
        try:
            metadata = JSON_OBJECT.validate_json(row["metadata"])
        except ValueError:
            return {"state": "failed_verification", "operation": row["operation"]}
        signed_at = metadata.get("signed_at")
        verified = (
            isinstance(row["public_key"], str)
            and isinstance(row["signature"], str)
            and type(signed_at) is int
            and row["active_from"] <= signed_at
            and (row["retired_at"] is None or signed_at <= row["retired_at"])
            and metadata.get("version") == 1
            and metadata.get("event_id") == event_id
            and metadata.get("operation") == row["operation"]
            and metadata.get("operation_id") == row["operation_id"]
            and metadata.get("signer_key_id") == row["key_id"]
            and metadata.get("outcome_sha256") == row["outcome_digest"]
            and all(metadata.get(key) == value for key, value in self.m_scope.items())
            and verify_plugin_attestation(row["public_key"], _canonical(metadata), row["signature"])
        )
        if not verified:
            return {"state": "failed_verification", "operation": row["operation"]}
        return {
            "state": "verified",
            "metadata": metadata,
            "signature": row["signature"],
            "namespace": PLUGIN_ATTESTATION_NAMESPACE,
            "verification_key": {
                "key_id": row["key_id"],
                "public_key": row["public_key"],
                "active_from": row["active_from"],
                "retired_at": row["retired_at"],
            },
        }
