"""Durable metadata for a single stock CCCC installation."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile
import time
from typing import Any

from houmao_cccc.client import ProviderError
from houmao_cccc.service_config import (
    AuthenticatedClient,
    Binding,
    Enrollment,
    ServiceConfig,
    canonical,
)
from houmao_cccc.service_auth import SERVER_PURPOSE, encode, fingerprint, public_key, sign

_SCHEMA = """
PRAGMA user_version=1;
CREATE TABLE identity (
    installation TEXT PRIMARY KEY, service_id TEXT NOT NULL, signer TEXT NOT NULL,
    initialized INTEGER NOT NULL, revision INTEGER NOT NULL, roster_revision INTEGER NOT NULL,
    open_epoch INTEGER NOT NULL, roster_digest TEXT NOT NULL
);
CREATE TABLE admins (
    id TEXT PRIMARY KEY, principal TEXT NOT NULL, public_key TEXT NOT NULL, revision INTEGER NOT NULL
);
CREATE TABLE bindings (
    id TEXT PRIMARY KEY, scope TEXT NOT NULL REFERENCES registrations(scope),
    data TEXT NOT NULL, revision INTEGER NOT NULL, retired INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX active_binding ON bindings(scope) WHERE retired=0;
CREATE TABLE enrollments (
    id TEXT PRIMARY KEY, binding_id TEXT NOT NULL REFERENCES bindings(id),
    data TEXT NOT NULL, revision INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE client_keys (key_id TEXT PRIMARY KEY, enrollment_id TEXT NOT NULL REFERENCES enrollments(id));
CREATE TABLE audit (
    revision INTEGER PRIMARY KEY, operation TEXT NOT NULL, target TEXT NOT NULL,
    caller TEXT NOT NULL, created REAL NOT NULL, outcome TEXT NOT NULL
);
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
        """Lock one installation and initialize a complete authority before publication."""
        home = config.cccc_home.resolve(strict=True)
        root = config.state_dir
        if not root.is_absolute() or root.resolve().is_relative_to(home):
            raise ValueError("Select a private directory outside CCCC home")
        self.m_home: Path = home
        self.m_path: Path = root / "coordination.sqlite3"
        self.m_marker: Path = root / "installation"
        self.m_guard: Path = root.with_name(f".{root.name}.installation")
        self.m_lock: int = os.open(home, os.O_DIRECTORY | os.O_RDONLY)
        self.m_db: sqlite3.Connection
        self.m_inode: os.stat_result
        self.m_service_id: str
        self.m_signer: str
        try:
            fcntl.flock(self.m_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            _private(root)
            fresh = not self.m_path.exists()
            if any(marker.exists() == fresh for marker in (self.m_marker, self.m_guard)):
                raise ValueError("Incomplete service state requires explicit recovery")
            if fresh:
                if any(p.exists() or p.is_symlink() for p in self._sidecars()):
                    raise ValueError("Incomplete service state requires explicit recovery")
                self.m_service_id = secrets.token_hex(16)
                self.m_signer = encode(secrets.token_bytes(32))
                for marker in (self.m_marker, self.m_guard):
                    with marker.open("xb") as stream:
                        os.fchmod(stream.fileno(), 0o600)
                        stream.write(self._installation().encode())
                        stream.flush()
                        os.fsync(stream.fileno())
                self.m_path.touch(mode=0o600, exist_ok=False)
            self.m_inode = self.m_path.lstat()
            self._check_files()
            self.m_db = sqlite3.connect(self.m_path)
            self.m_db.row_factory = sqlite3.Row
            self.m_db.execute("PRAGMA synchronous=FULL")
            self.m_db.execute("PRAGMA foreign_keys=ON")
            if fresh:
                with self.m_db as db:
                    db.executescript("BEGIN IMMEDIATE;" + _SCHEMA)
                    for key in config.admin_keys:
                        db.execute(
                            "INSERT INTO admins VALUES(?,?,?,0)",
                            (fingerprint(key.raw), key.principal, key.raw),
                        )
                    db.execute(
                        "INSERT INTO identity VALUES(?,?,?,1,0,0,0,?)",
                        (
                            self._installation(),
                            self.service_id,
                            self.m_signer,
                            self.roster_digest(),
                        ),
                    )
            elif self.m_db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise ValueError(
                    "Legacy or incompatible database. Back up state and select a fresh directory for cutover."
                )
            if self.m_db.execute("PRAGMA quick_check").fetchone()[0] != "ok" or self.one(
                "PRAGMA foreign_key_check"
            ):
                raise ValueError("Corrupt service state")
            row = self.one("SELECT * FROM identity")
            if not row:
                raise ValueError("Missing service identity")
            self.m_service_id, self.m_signer = row["service_id"], row["signer"]
            self._verify()
            if config.admin_keys and not self.one("SELECT 1 FROM admins"):
                raise ValueError(
                    "Retained roster is empty. Start without a seed and register the first key on a trusted network."
                )
            with self.m_db as db:
                db.execute("UPDATE mail_notices SET outcome='uncertain' WHERE outcome='started'")
                db.execute("UPDATE notices SET outcome='uncertain' WHERE outcome='started'")
            self._snapshot(config)
        except BaseException:
            self.close()
            raise

    def _installation(self) -> str:
        """Bind the private installation markers to this home and public identity."""
        return digest([str(self.m_home), self.service_id, self.service_public_key])

    def _sidecars(self) -> list[Path]:
        """Enumerate persistent and rollback metadata before SQLite opens it."""
        return [Path(str(self.m_path) + suffix) for suffix in ("-wal", "-shm", "-journal")]

    def _check_files(self) -> None:
        """Detect replaced databases, installation directories or exposed state."""
        for path in (self.m_path.parent, self.m_marker, self.m_guard, self.m_path):
            _private(path)
        for path in self._sidecars():
            if path.exists() or path.is_symlink():
                _private(path)
        if not os.path.samestat(self.m_inode, self.m_path.stat()) or not os.path.samestat(
            os.fstat(self.m_lock), self.m_home.stat()
        ):
            raise ValueError("Replaced installation")

    def _snapshot(self, config: ServiceConfig) -> None:
        """Atomically replace the private, output-only deployment summary."""
        path = self.m_path.parent / "service.json"
        value = dict(
            config.model_dump(mode="json"),
            schema_version=1,
            service_id=self.service_id,
            service_public_key=self.service_public_key,
        )
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            stream.write(canonical(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stream.name, path)

    @property
    def service_id(self) -> str:
        """Return the installation identity."""
        return self.m_service_id

    @property
    def service_public_key(self) -> str:
        """Return the public endpoint pin."""
        return public_key(self.m_signer)

    def sign_challenge(self, challenge: dict[str, Any]) -> str:
        """Keep the service signer confined to its private store."""
        return sign(self.m_signer, {"purpose": SERVER_PURPOSE, "challenge": challenge})

    def roster_digest(self) -> str:
        """Distinguish a verified empty roster from lost membership records."""
        return digest([tuple(r) for r in self.db.execute("SELECT * FROM admins ORDER BY id")])

    def _verify(self) -> sqlite3.Row:
        """Verify current authority against installation markers and durable revisions."""
        self._check_files()
        installation = self._installation()
        rows: list[sqlite3.Row] = self.db.execute("SELECT * FROM identity").fetchall()
        if (
            len(rows) != 1
            or rows[0]["initialized"] != 1
            or self.db.execute("PRAGMA user_version").fetchone()[0] != 1
            or rows[0]["installation"] != installation
            or rows[0]["service_id"] != self.service_id
            or rows[0]["signer"] != self.m_signer
            or any(
                path.read_bytes() != installation.encode() for path in (self.m_marker, self.m_guard)
            )
            or rows[0]["roster_digest"] != self.roster_digest()
            or rows[0]["revision"]
            != self.db.execute("SELECT COALESCE(MAX(revision),0) FROM audit").fetchone()[0]
        ):
            raise ValueError("Service authorization requires recovery")
        return rows[0]

    def authority(self) -> sqlite3.Row:
        """Fail closed on any loss of durable authorization during service use."""
        try:
            return self._verify()
        except (ValueError, OSError, sqlite3.Error, TypeError):
            raise ProviderError("recovery_required", 503) from None

    def bindings(self) -> list[Binding]:
        """Restore only live bindings."""
        return [
            Binding.model_validate_json(r["data"])
            for r in self.db.execute("SELECT data FROM bindings WHERE retired=0")
        ]

    def add_binding(self, binding: Binding, anchor: str, revision: int) -> None:
        """Insert a binding and its first boundary inside the caller's transaction."""
        scope = registration(binding)
        existing = self.one("SELECT owner FROM registrations WHERE scope=?", scope)
        if not existing:
            if self.one("SELECT 1 FROM bindings WHERE scope=?", scope):
                raise ProviderError("recovery_required", 503)
            self.db.execute(
                "INSERT INTO registrations(scope,owner,anchor) VALUES(?,?,?)",
                (scope, binding.agent_id, anchor),
            )
        elif existing["owner"] != binding.agent_id:
            raise ProviderError("stale_binding", 409)
        self.db.execute(
            "INSERT INTO bindings(id,scope,data,revision) VALUES(?,?,?,?)",
            (binding.binding_id, scope, binding.model_dump_json(), revision),
        )

    def client(self, enrollment_id: str) -> tuple[AuthenticatedClient, str]:
        """Load current enrollment and immutable binding together for a signed request."""
        self.authority()
        row = self.one(
            """SELECT e.data,e.revision,b.data AS binding,r.owner FROM enrollments e
            JOIN bindings b ON e.binding_id=b.id LEFT JOIN registrations r ON r.scope=b.scope
            WHERE e.id=? AND e.revoked=0 AND b.retired=0""",
            enrollment_id,
        )
        if row is None:
            raise ProviderError("unauthorized", 401)
        try:
            e = Enrollment.model_validate_json(row["data"])
            b = Binding.model_validate_json(row["binding"])
            if (
                e.enrollment_id != enrollment_id
                or e.binding_id != b.binding_id
                or row["owner"] != b.agent_id
                or row["revision"] <= 0
            ):
                raise ValueError()
            return AuthenticatedClient(
                e.enrollment_id,
                e.principal_id,
                e.client_type,
                b,
                tuple(e.actions),
                enrollment_revision=row["revision"],
            ), e.public_key
        except ValueError:
            raise ProviderError("recovery_required", 503) from None

    def check_client(self, client: AuthenticatedClient) -> None:
        """Recheck enrollment after waiting for the registration lock."""
        current, _ = self.client(client.enrollment_id)
        if (current.binding, current.principal_id, current.client_type) != (
            client.binding,
            client.principal_id,
            client.client_type,
        ):
            raise ProviderError("stale_binding", 409)
        if (
            current.enrollment_revision != client.enrollment_revision
            or client.actions != current.actions
        ):
            raise ProviderError("unauthorized", 401)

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
