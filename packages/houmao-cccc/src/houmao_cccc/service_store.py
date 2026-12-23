"""Durable metadata for a single stock CCCC installation."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
from typing import Any

from houmao_cccc.client import ProviderError
from houmao_cccc.service_config import AuthenticatedClient, Binding, ServiceConfig, canonical

_SCHEMA = """
CREATE TABLE identity (installation TEXT PRIMARY KEY, nonce TEXT NOT NULL);
CREATE TABLE enrollments (id TEXT PRIMARY KEY, identity TEXT NOT NULL);
CREATE TABLE registrations (
    scope TEXT PRIMARY KEY, owner TEXT NOT NULL, anchor TEXT NOT NULL,
    revision INTEGER DEFAULT 0, epoch INTEGER DEFAULT 0, covered INTEGER DEFAULT 0,
    retry INTEGER DEFAULT 0, mail_pending TEXT DEFAULT ''
);
CREATE TABLE inbox (
    seq INTEGER PRIMARY KEY, scope TEXT NOT NULL, event TEXT NOT NULL,
    acknowledged INTEGER DEFAULT 0, retrieved INTEGER DEFAULT 0, UNIQUE(scope,event)
);
CREATE INDEX unread ON inbox(scope,acknowledged,seq);
CREATE TABLE tokens (
    token TEXT PRIMARY KEY, caller TEXT NOT NULL, kind TEXT NOT NULL,
    payload TEXT NOT NULL, expires REAL NOT NULL
);
CREATE INDEX token_expiry ON tokens(expires);
CREATE TABLE operations (
    scope TEXT NOT NULL, caller TEXT NOT NULL, op_id TEXT NOT NULL,
    action TEXT NOT NULL, fingerprint TEXT NOT NULL, metadata TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'unknown', result TEXT, PRIMARY KEY(scope,caller,op_id)
);
CREATE UNIQUE INDEX pending_mail ON operations(scope)
    WHERE action = 'mail.read' AND status = 'unknown';
CREATE TABLE audience (
    group_scope TEXT NOT NULL, event TEXT NOT NULL, sender_scope TEXT NOT NULL,
    recipients TEXT NOT NULL, PRIMARY KEY(group_scope,event)
);
CREATE TABLE notices (
    seq INTEGER PRIMARY KEY, scope TEXT NOT NULL, epoch INTEGER NOT NULL,
    dispatch TEXT NOT NULL, watermark INTEGER NOT NULL, outcome TEXT NOT NULL,
    snapshot TEXT NOT NULL, settlement TEXT, UNIQUE(scope,dispatch)
);
CREATE TABLE coverage (
    notice INTEGER NOT NULL, inbox_seq INTEGER NOT NULL, PRIMARY KEY(inbox_seq,notice)
);
CREATE TABLE mail_notices (
    scope TEXT NOT NULL, event TEXT NOT NULL, epoch INTEGER NOT NULL,
    attempt TEXT NOT NULL, outcome TEXT NOT NULL, settlement TEXT, PRIMARY KEY(scope,event)
);
CREATE TABLE observations (
    scope TEXT NOT NULL, event TEXT NOT NULL, stage TEXT NOT NULL,
    kind TEXT NOT NULL, evidence TEXT NOT NULL, PRIMARY KEY(scope,event,stage,kind,evidence)
);
"""


def digest(value: Any) -> str:
    """Return a stable fingerprint for normalized identifiers and request facts."""
    return hashlib.sha256(canonical(value)).hexdigest()


def group_scope(binding: Binding) -> str:
    """Separate generations of a Group with the same name."""
    return digest([binding.group_id, binding.group_generation])


def registration(binding: Binding) -> str:
    """Scope an inbox independently of the client or its runtime."""
    return digest([group_scope(binding), binding.actor_id, binding.actor_generation])


def caller_scope(client: AuthenticatedClient) -> str:
    """Separate credentials for one Actor while allowing same-principal key rotation."""
    return digest(
        [
            registration(client.binding),
            client.binding.binding_id,
            client.client_type,
            client.enrollment_id,
            client.principal_id,
            client.caller_id,
        ]
    )


def _private(path: Path) -> None:
    """Reject insecure service metadata paths without modifying native permissions."""
    info = path.lstat()
    if (
        path.resolve() != path
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or (not path.is_dir() and (not path.is_file() or info.st_nlink != 1))
    ):
        raise ValueError("Unsafe CCCC gateway state")


class ServiceStore:
    """Hold the coordinator lock and durable metadata for one installation."""

    def __init__(self, config: ServiceConfig) -> None:
        """Lock the canonical installation directory without editing CCCC files."""
        home = config.cccc_home.resolve(strict=True)
        root = config.state_dir
        if not root.is_absolute() or root.resolve().is_relative_to(home):
            raise ValueError("Select a private directory outside CCCC home")
        self.m_lock: int = os.open(home, os.O_DIRECTORY | os.O_RDONLY)
        self.m_db: sqlite3.Connection
        try:
            fcntl.flock(self.m_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            _private(root)
            path = root / "coordination.sqlite3"
            marker = root / "installation"
            guard = root.with_name(f".{root.name}.installation")
            if marker.exists() != path.exists() or guard.exists() != path.exists():
                raise ValueError("Incomplete service state requires explicit recovery")
            install = digest([str(home), config.service_id])
            fresh = not path.exists()
            if fresh:
                with marker.open("xb") as stream:
                    os.fchmod(stream.fileno(), 0o600)
                    stream.write(secrets.token_hex(32).encode())
                    stream.flush()
                    os.fsync(stream.fileno())
                with guard.open("xb") as stream:
                    os.fchmod(stream.fileno(), 0o600)
                    stream.write(marker.read_bytes())
                    stream.flush()
                    os.fsync(stream.fileno())
                path.touch(mode=0o600, exist_ok=False)
            _private(path)
            _private(marker)
            _private(guard)
            if guard.read_bytes() != marker.read_bytes():
                raise ValueError("Wrong installation marker")
            self.m_db = sqlite3.connect(path)
            self.m_db.row_factory = sqlite3.Row
            self.m_db.execute("PRAGMA synchronous=FULL")
            nonce = marker.read_text()
            with self.m_db:
                if fresh:
                    self.m_db.executescript(_SCHEMA)
                    self.m_db.execute("INSERT INTO identity VALUES (?,?)", (install, nonce))
                if not self.one(
                    "SELECT 1 FROM identity WHERE installation=? AND nonce=?", install, nonce
                ):
                    raise ValueError("Wrong service state")
                if self.m_db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValueError("Corrupt service state")
                for enrollment in config.enrollments:
                    binding = next(
                        b for b in config.bindings if b.binding_id == enrollment.binding_id
                    )
                    self.pin(
                        AuthenticatedClient(
                            enrollment.enrollment_id,
                            enrollment.principal_id,
                            enrollment.client_type,
                            binding,
                            tuple(enrollment.actions),
                        )
                    )
                self.m_db.execute(
                    "UPDATE mail_notices SET outcome='uncertain' WHERE outcome='started'"
                )
                self.m_db.execute("UPDATE notices SET outcome='uncertain' WHERE outcome='started'")
        except BaseException:
            self.close()
            raise

    def pin(self, client: AuthenticatedClient) -> None:
        """Keep an existing enrollment from following a changed owner or generation."""
        identity = digest([client.principal_id, client.client_type, client.binding.model_dump()])
        old = self.one("SELECT identity FROM enrollments WHERE id=?", client.enrollment_id)
        if old is not None:
            if old[0] != identity:
                raise ProviderError("stale_binding", 409)
            return
        with self.db:
            self.db.execute(
                "INSERT INTO enrollments VALUES (?,?)", (client.enrollment_id, identity)
            )

    def close(self) -> None:
        """Release the database and installation lock."""
        if self.m_lock >= 0:
            if hasattr(self, "m_db"):
                self.m_db.close()
            os.close(self.m_lock)
            self.m_lock = -1

    @property
    def db(self) -> sqlite3.Connection:
        """Expose synchronous transactions to the owning event loop."""
        return self.m_db

    def one(self, sql: str, *params: Any) -> sqlite3.Row | None:
        """Select an optional row from private state."""
        row: sqlite3.Row | None = self.m_db.execute(sql, params).fetchone()
        return row

    def state(self, scope: str) -> sqlite3.Row:
        """Fail closed on an uninitialized or missing registration."""
        row = self.one("SELECT * FROM registrations WHERE scope=?", scope)
        if row is None:
            raise ProviderError("stale_binding", 409)
        return row

    def issue(self, client: AuthenticatedClient, kind: str, payload: Any) -> str:
        """Issue a random, enrollment-bound continuation without persisting content."""
        token = ("msg_profile." if kind.endswith(".handle") else "") + secrets.token_urlsafe(24)
        now = time.time()
        with self.m_db:
            self.m_db.execute("DELETE FROM tokens WHERE expires<?", (now,))
            self.m_db.execute(
                "INSERT INTO tokens VALUES (?,?,?,?,?)",
                (digest(token), caller_scope(client), kind, json.dumps(payload), now + 86400),
            )
        return token

    def resolve(self, client: AuthenticatedClient, kind: str, token: str) -> Any:
        """Resolve only unexpired tokens issued for this exact purpose."""
        row = self.one(
            "SELECT payload FROM tokens WHERE token=? AND caller=? AND kind=? AND expires>?",
            digest(token),
            caller_scope(client),
            kind,
            time.time(),
        )
        if row is None:
            raise ProviderError(
                "message_handle_stale" if kind.endswith(".handle") else "stale_reference", 409
            )
        return json.loads(row["payload"])

    def operation(self, client: AuthenticatedClient, op_id: str) -> sqlite3.Row | None:
        """Read an operation under the authenticated original caller only."""
        return self.one(
            "SELECT * FROM operations WHERE scope=? AND caller=? AND op_id=?",
            registration(client.binding),
            caller_scope(client),
            op_id,
        )

    def reserve(
        self,
        client: AuthenticatedClient,
        action: str,
        args: dict[str, Any],
        metadata: dict[str, Any],
    ) -> None:
        """Record a possible mutation before any native side effect."""
        with self.m_db:
            self.m_db.execute(
                "INSERT INTO operations(scope,caller,op_id,action,fingerprint,metadata) VALUES(?,?,?,?,?,?)",
                (
                    registration(client.binding),
                    caller_scope(client),
                    args["operation_id"],
                    action,
                    digest(args),
                    json.dumps(metadata),
                ),
            )

    def finish(self, client: AuthenticatedClient, op_id: str, result: dict[str, Any]) -> None:
        """Settle the reservation inside the caller's short transaction."""
        self.m_db.execute(
            "UPDATE operations SET status='confirmed',result=? WHERE scope=? AND caller=? AND op_id=?",
            (json.dumps(result), registration(client.binding), caller_scope(client), op_id),
        )
