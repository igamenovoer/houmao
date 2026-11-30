"""Correlate exact CCCC messages with confirmed harness observations."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import JsonValue

from houmao_cccc.client import ProviderError
from houmao_cccc.progress import record

if TYPE_CHECKING:
    from houmao_cccc.plugin import CcccPlugin

ObserveModelInput = Callable[[frozenset[str]], Awaitable[dict[str, str]]]
_PAGE_LIMIT = 512
_RETAIN_SECONDS = 86400
_LOOKUP_BATCH = 64


def _digest(data: str) -> str:
    """Keep private text and continuation tokens out of progress state."""

    return sha256(data.encode()).hexdigest()


@dataclass(frozen=True)
class SeenPage:
    """One authorized detail page and its correlated native inference result."""

    digest: str
    event_id: str
    starts_at: str
    continues_at: str
    size: int
    body_size: int
    inference: str


def _complete_event_paths(pages: list[SeenPage]) -> dict[str, list[str]]:
    """Choose a complete observed cursor chain for each event."""

    by_event: dict[str, dict[str, list[SeenPage]]] = {}
    for page in pages:
        by_event.setdefault(page.event_id, {}).setdefault(page.starts_at, []).append(page)
    completed: dict[str, list[str]] = {}
    for event_id, by_start in by_event.items():
        pending: list[tuple[SeenPage, int, tuple[str, ...]]] = [
            (page, 0, ()) for page in by_start.get("", ())
        ]
        visited: set[tuple[str, int]] = set()
        while pending:
            page, size, seen = pending.pop()
            marker = (page.digest, size)
            if marker in visited:
                continue
            visited.add(marker)
            size += page.size
            seen = (*seen, page.inference)
            if size > page.body_size:
                continue
            if not page.continues_at:
                if size == page.body_size:
                    completed[event_id] = list(seen)
                    break
            else:
                pending.extend(
                    (successor, size, seen)
                    for successor in by_start.get(page.continues_at, ())
                    if successor.body_size == page.body_size and successor.size > 0
                )
    return completed


class MessageEvidence:
    """Track durable intake associations and verified-self detail page fingerprints."""

    def __init__(self, path: Path, observe: ObserveModelInput) -> None:
        """Select a private binding store and a trusted backend observation port."""

        self.m_path: Path = path
        self.m_observe: ObserveModelInput = observe
        with self._transaction() as database:
            database.executescript(
                """
                CREATE TABLE IF NOT EXISTS pages (
                    digest TEXT PRIMARY KEY, event_id TEXT NOT NULL, starts_at TEXT NOT NULL,
                    continues_at TEXT NOT NULL, size INTEGER NOT NULL, body_size INTEGER NOT NULL,
                    inference TEXT, saved_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS completed (event_id TEXT PRIMARY KEY, saved_at INTEGER);
                CREATE TABLE IF NOT EXISTS queued (
                    event_id TEXT NOT NULL, source_id TEXT NOT NULL, saved_at INTEGER NOT NULL,
                    PRIMARY KEY (event_id, source_id));
                """
            )

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """Open and close one private bounded transaction."""

        with closing(sqlite3.connect(self.m_path)) as database:
            self.m_path.chmod(0o600)
            with database:
                yield database

    def remember(self, cursor: str | None, page: dict[str, JsonValue]) -> None:
        """Register a fully validated page before returning it to managed self."""

        event_id, text, size, next_cursor = (
            page.get("event_id"),
            page.get("text"),
            page.get("body_bytes"),
            page.get("cursor"),
        )
        if (
            not isinstance(event_id, str)
            or not isinstance(text, str)
            or type(size) is not int
            or (next_cursor is not None and not isinstance(next_cursor, str))
            or (next_cursor is None) != (page.get("complete") is True)
        ):
            return
        digest = _digest(
            json.dumps(page, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        )
        self._register(event_id, digest, len(text.encode()), size, cursor, next_cursor)

    def remember_full(self, event_id: str, digest: str, size: int) -> None:
        """Register a handle-bound complete result for later native inference verification."""
        self._register(event_id, digest, size, size, None, None)

    def _register(
        self,
        event_id: str,
        digest: str,
        served: int,
        size: int,
        cursor: str | None,
        next_cursor: str | None,
    ) -> None:
        """Store only opaque digests and sizes in the scoped private evidence ledger."""
        with self._transaction() as database:
            now = int(time.time())
            database.execute("DELETE FROM pages WHERE saved_at < ?", (now - _RETAIN_SECONDS,))
            database.execute("DELETE FROM completed WHERE saved_at < ?", (now - _RETAIN_SECONDS,))
            database.execute(
                "INSERT OR IGNORE INTO pages "
                "SELECT ?, ?, ?, ?, ?, ?, NULL, ? WHERE NOT EXISTS "
                "(SELECT 1 FROM completed WHERE event_id = ?)",
                (
                    digest,
                    event_id,
                    _digest(cursor) if cursor else "",
                    _digest(next_cursor) if next_cursor else "",
                    served,
                    size,
                    now,
                    event_id,
                ),
            )
            database.execute(
                "DELETE FROM pages WHERE digest IN (SELECT digest FROM pages "
                "ORDER BY saved_at DESC, rowid DESC LIMIT -1 OFFSET ?)",
                (_PAGE_LIMIT,),
            )

    def remember_queued(self, event_ids: set[str], admission_id: str) -> None:
        """Associate exact covered events with a confirmed durable gateway admission."""

        now = int(time.time())
        with self._transaction() as database:
            database.execute("DELETE FROM queued WHERE saved_at < ?", (now - _RETAIN_SECONDS,))
            database.executemany(
                "INSERT OR IGNORE INTO queued VALUES (?, ?, ?)",
                [(event_id, admission_id, now) for event_id in sorted(event_ids)],
            )
            database.execute(
                "DELETE FROM queued WHERE rowid IN (SELECT rowid FROM queued "
                "ORDER BY saved_at DESC, rowid DESC LIMIT -1 OFFSET ?)",
                (_PAGE_LIMIT,),
            )

    async def run(self, plugin: CcccPlugin) -> None:
        """Observe native evidence without admitting prompts or changing the inbox."""

        while True:
            try:
                await self._poll(plugin)
            except (OSError, sqlite3.Error, ProviderError):
                plugin._context().log("cccc_model_evidence_unavailable")
            await asyncio.sleep(3)

    async def _poll(self, plugin: CcccPlugin) -> None:
        """Match native input fingerprints and publish only a complete body chain."""

        with self._transaction() as database:
            queued = database.execute(
                "SELECT event_id, source_id FROM queued WHERE saved_at >= ? "
                "ORDER BY saved_at, event_id LIMIT 20",
                (int(time.time()) - _RETAIN_SECONDS,),
            ).fetchall()
        for event_id, source_id in queued:
            try:
                await record(plugin, None, event_id, "queued", "harness_observed", source_id)
            except ProviderError as exc:
                if exc.status_code not in {403, 404}:
                    raise
            with self._transaction() as database:
                database.execute(
                    "DELETE FROM queued WHERE event_id = ? AND source_id = ?", (event_id, source_id)
                )
        with self._transaction() as database:
            wanted = [
                digest
                for (digest,) in database.execute(
                    "SELECT digest FROM pages WHERE inference IS NULL AND saved_at >= ? "
                    "ORDER BY saved_at DESC",
                    (int(time.time()) - _RETAIN_SECONDS,),
                )
            ]
        for start in range(0, len(wanted), _LOOKUP_BATCH):
            requested = frozenset(wanted[start : start + _LOOKUP_BATCH])
            observed = await self.m_observe(requested)
            with self._transaction() as database:
                database.executemany(
                    "UPDATE pages SET inference = ? WHERE digest = ? AND inference IS NULL",
                    [
                        (value, digest)
                        for digest, value in observed.items()
                        if digest in requested and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)
                    ],
                )
        with self._transaction() as database:
            pages = [
                SeenPage(*row)
                for row in database.execute(
                    "SELECT digest, event_id, starts_at, continues_at, size, body_size, inference "
                    "FROM pages WHERE inference IS NOT NULL AND saved_at >= ?",
                    (int(time.time()) - _RETAIN_SECONDS,),
                )
            ]
        for event_id, evidences in _complete_event_paths(pages).items():
            try:
                await record(
                    plugin,
                    None,
                    event_id,
                    "presented",
                    "harness_observed",
                    _digest(json.dumps(evidences, separators=(",", ":"))),
                    source_ids=evidences,
                )
            except ProviderError as exc:
                if exc.status_code not in {403, 404}:
                    raise
            with self._transaction() as database:
                database.execute("DELETE FROM pages WHERE event_id = ?", (event_id,))
                database.execute(
                    "INSERT OR IGNORE INTO completed VALUES (?, ?)", (event_id, int(time.time()))
                )
