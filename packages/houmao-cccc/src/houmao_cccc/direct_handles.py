"""Retain private, single-message direct receiver claims across CLI invocations."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import os
from pathlib import Path
import re
import secrets
import stat
import time

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from houmao_cccc.client import ProviderError
from houmao_cccc.configuration import CcccConfiguration

_HANDLE = re.compile(r"msg_direct\.[A-Za-z0-9_-]{16}")
_RETENTION_SECONDS = 24 * 60 * 60
_MAX_RECORD_BYTES = 131072


class DirectClaim(BaseModel):
    """Bind a native singleton claim to the selected direct profile's registration."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    owner: str
    endpoint: str
    group_id: str
    actor_id: str
    actor_generation: str
    event_id: str = Field(min_length=1, max_length=512)
    event_ref: str = Field(min_length=1, max_length=16384)
    receipt: str = Field(min_length=1, max_length=16384)
    attempt_ids: list[str] = Field(min_length=1, max_length=1)

    def matches(self, owner: str, configuration: CcccConfiguration) -> bool:
        """Verify scope independently of the profile path and grant token."""

        return (
            self.owner,
            self.endpoint,
            self.group_id,
            self.actor_id,
            self.actor_generation,
        ) == (
            owner,
            configuration.endpoint,
            configuration.group_id,
            configuration.actor_id,
            configuration.actor_generation,
        )


class DirectHandles:
    """Store opaque aliases beside the explicitly selected private profile."""

    def __init__(self, profile: Path, owner: str) -> None:
        """Derive the private state directory from the already validated profile."""

        self.m_directory: Path = profile.with_name(f".{profile.name}.chat-handles")
        self.m_owner: str = owner

    @property
    def owner(self) -> str:
        """Return the verified Houmao owner of the selected profile."""

        return self.m_owner

    @contextmanager
    def _directory(self, *, create: bool = False) -> Iterator[int]:
        """Open a contained owner-only state directory without following its link."""

        if create:
            self.m_directory.mkdir(mode=0o700, exist_ok=True)
        directory = os.open(self.m_directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            metadata = os.fstat(directory)
            if metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) & 0o077:
                raise ValueError("Unsafe direct handle directory")
            yield directory
        finally:
            os.close(directory)

    def prepare(self) -> None:
        """Check private storage before claiming and remove expired aliases."""

        try:
            with self._directory(create=True) as directory, os.scandir(directory) as entries:
                cutoff = time.time() - _RETENTION_SECONDS
                for entry in entries:
                    if _HANDLE.fullmatch(entry.name):
                        try:
                            if entry.stat(follow_symlinks=False).st_mtime < cutoff:
                                os.unlink(entry.name, dir_fd=directory)
                        except FileNotFoundError:
                            pass
        except (OSError, ValueError):
            raise ProviderError("direct_handle_storage_unavailable", 503) from None

    def store(self, claim: DirectClaim) -> str:
        """Persist a private singleton claim before making its short alias visible."""

        try:
            payload = claim.model_dump_json().encode("utf-8")
            if len(payload) > _MAX_RECORD_BYTES:
                raise ValueError("Direct claim exceeds its storage limit")
            with self._directory() as directory:
                handle = f"msg_direct.{secrets.token_urlsafe(12)}"
                descriptor = os.open(
                    handle,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=directory,
                )
                try:
                    with os.fdopen(descriptor, "wb") as stream:
                        stream.write(payload)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.fsync(directory)
                except OSError:
                    os.unlink(handle, dir_fd=directory)
                    raise
                return handle
        except (OSError, ValueError):
            raise ProviderError(
                "direct_handle_storage_unavailable", 503, outcome="unknown"
            ) from None

    def resolve(self, handle: str, configuration: CcccConfiguration) -> DirectClaim:
        """Resolve only a retained claim for the current endpoint and Actor generation."""

        if _HANDLE.fullmatch(handle) is None:
            raise ProviderError("invalid_message_handle", 422)
        try:
            with self._directory() as directory:
                descriptor = os.open(
                    handle, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
                )
                with os.fdopen(descriptor, "rb") as stream:
                    metadata = os.fstat(stream.fileno())
                    if (
                        not stat.S_ISREG(metadata.st_mode)
                        or metadata.st_uid != os.geteuid()
                        or stat.S_IMODE(metadata.st_mode) & 0o077
                        or metadata.st_nlink != 1
                        or metadata.st_mtime < time.time() - _RETENTION_SECONDS
                        or metadata.st_size > _MAX_RECORD_BYTES
                    ):
                        raise ValueError("Unsafe or expired direct handle")
                    payload = stream.read(_MAX_RECORD_BYTES + 1)
            if len(payload) > _MAX_RECORD_BYTES:
                raise ValueError("Direct claim exceeds its storage limit")
            claim = DirectClaim.model_validate_json(payload)
            if not claim.matches(self.m_owner, configuration):
                raise ValueError("Foreign direct handle")
            return claim
        except (OSError, ValueError, ValidationError):
            raise ProviderError("message_handle_stale", 409) from None
