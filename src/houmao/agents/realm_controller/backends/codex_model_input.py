"""Verify tool results in successful Codex provider requests from private native traces."""

from __future__ import annotations

from collections.abc import Iterator, Set
import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import re
from select import select
import shutil
import shlex
import stat
from struct import Struct
import subprocess
import time
from typing import Any, BinaryIO
from uuid import UUID


_TRACE_ENV = "CODEX_ROLLOUT_TRACE_ROOT"
_MAX_TRACE_BYTES = 4 * 1024 * 1024
_MAX_SHARD_BYTES = 16 * 1024 * 1024
_MAX_REQUEST_BYTES = 2 * 1024 * 1024
_MAX_OUTPUT_CHARS = 256 * 1024
_MAX_BUNDLES = 8
_MAX_REQUESTS = 64
_MAX_SHARDS = 4
_SCAN_SECONDS = 3.0
_SHARD_FRAME = Struct("<HQ")
_RAW_PAYLOAD_ID = re.compile(r"raw_payload:[1-9][0-9]{0,15}\Z")
_JSON_LINE = re.compile(r"(?m)^[ \t]*(?=\{)")


def codex_trace_root(environment: dict[str, str]) -> Path | None:
    """Accept only a pre-existing private directory selected in the launch environment."""

    value = environment.get(_TRACE_ENV)
    if not value:
        return None
    root = Path(value)
    if not root.is_absolute():
        return None
    try:
        info = root.stat()
        if (
            root.resolve(strict=True) == root
            and stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.geteuid()
            and not info.st_mode & 0o077
        ):
            return root
    except (OSError, RuntimeError):
        pass
    return None


def observe_codex_model_input(
    root: Path,
    *,
    thread_id: str,
    incarnation: str,
    started_at_ms: int,
    requested: frozenset[str],
) -> dict[str, str]:
    """Return opaque evidence for matching tool JSON in successful native inference."""

    if not requested or not _uuid(thread_id):
        return {}
    if codex_trace_root({_TRACE_ENV: str(root)}) is None:
        return {}
    found: dict[str, str] = {}
    deadline = time.monotonic() + _SCAN_SECONDS
    for bundle in _trace_bundles(root, thread_id):
        if time.monotonic() >= deadline:
            break
        try:
            _gather_bundle(
                bundle, thread_id, incarnation, started_at_ms, requested, found, deadline
            )
        except (OSError, RuntimeError, ValueError, RecursionError):
            continue
        if found.keys() == requested:
            break
    return found


def _uuid(value: object) -> bool:
    """Accept the native canonical form used for Codex threads and inference IDs."""

    if not isinstance(value, str):
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _trace_bundles(root: Path, thread_id: str) -> Iterator[Path]:
    """Select a finite number of native bundles with the exact root-thread suffix."""

    suffix = f"-{thread_id}"
    try:
        with os.scandir(root) as entries:
            matches = [
                (entry.stat(follow_symlinks=False).st_mtime_ns, Path(entry.path))
                for entry in islice(entries, 512)
                if entry.name.startswith("trace-")
                and entry.name.endswith(suffix)
                and _uuid(entry.name[6 : -len(suffix)])
                and entry.is_dir(follow_symlinks=False)
            ]
        yield from (path for _, path in sorted(matches, reverse=True)[:_MAX_BUNDLES])
    except OSError:
        return


def _open_trace_file(path: Path) -> BinaryIO:
    """Read an owner file confined to the selected private native trace tree."""

    if path.resolve(strict=True) != path:
        raise OSError("Trace path contains a symbolic link")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    stream = os.fdopen(descriptor, "rb")
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
        stream.close()
        raise OSError("Trace file has an unexpected owner or mode")
    return stream


def _read_bounded(path: Path, limit: int) -> bytes:
    """Read the complete bounded contents of one native record."""

    with _open_trace_file(path) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Trace file exceeds its read bound")
    return data


def _gather_bundle(
    bundle: Path,
    thread_id: str,
    incarnation: str,
    started_at_ms: int,
    requested: frozenset[str],
    found: dict[str, str],
    deadline: float,
) -> None:
    """Read only supported trace shapes written for this service incarnation."""

    manifest = json.loads(_read_bounded(bundle / "manifest.json", 8192))
    if not isinstance(manifest, dict):
        return
    version = manifest.get("schema_version")
    created = manifest.get("started_at_unix_ms")
    if (
        type(version) is not int
        or version not in {1, 3}
        or manifest.get("rollout_id") != thread_id
        or manifest.get("root_thread_id") != thread_id
        or manifest.get("trace_id") != bundle.name[6 : -(len(thread_id) + 1)]
        or type(created) is not int
        or created < started_at_ms
    ):
        return
    requests = _completed_requests(bundle / "trace.jsonl", thread_id, version)
    shards: dict[int, dict[str, bytes]] = {}
    for inference, reference in reversed(requests):
        if time.monotonic() >= deadline:
            return
        try:
            request = _inference_request(bundle, reference, version, shards, deadline)
        except (OSError, RuntimeError, ValueError, RecursionError):
            continue
        for digest in _tool_result_digests(request, requested - found.keys()):
            identity = f"{incarnation}\0{thread_id}\0{inference}\0{digest}"
            found[digest] = "codex_input_" + hashlib.sha256(identity.encode()).hexdigest()
        if found.keys() == requested:
            return


def _completed_requests(
    path: Path, thread_id: str, version: int
) -> list[tuple[str, dict[str, Any]]]:
    """Find matching execution records in a finite, complete native journal tail."""

    pending: dict[str, tuple[str, dict[str, Any]]] = {}
    completed: list[tuple[str, dict[str, Any]]] = []
    with _open_trace_file(path) as stream:
        size = os.fstat(stream.fileno()).st_size
        if size > _MAX_TRACE_BYTES:
            stream.seek(size - _MAX_TRACE_BYTES - 1)
            stream.readline(_MAX_TRACE_BYTES)
        data = stream.read(min(_MAX_TRACE_BYTES, size - stream.tell()))
    for raw in data.splitlines(keepends=True):
        if not raw.endswith(b"\n"):
            break
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            return []
        if (
            not isinstance(record, dict)
            or record.get("schema_version") != version
            or record.get("thread_id") != thread_id
            or record.get("rollout_id") != thread_id
        ):
            continue
        payload = record.get("payload")
        turn = record.get("codex_turn_id")
        if not isinstance(payload, dict) or not isinstance(turn, str):
            continue
        event = payload.get("type")
        inference = payload.get("inference_call_id")
        if not isinstance(inference, str) or not _uuid(inference):
            continue
        if event == "inference_started":
            reference = payload.get("request_payload")
            if (
                isinstance(reference, dict)
                and payload.get("thread_id") == thread_id
                and payload.get("codex_turn_id") == turn
                and inference not in pending
            ):
                pending[inference] = (turn, reference)
        elif event in {"inference_completed", "inference_failed", "inference_cancelled"}:
            start = pending.pop(inference, None)
            if (
                start is not None
                and event == "inference_completed"
                and start[0] == turn
                and isinstance(payload.get("response_id"), str)
                and payload["response_id"]
            ):
                completed.append((inference, start[1]))
    return completed[-_MAX_REQUESTS:]


def _inference_request(
    bundle: Path,
    reference: dict[str, Any],
    version: int,
    shards: dict[int, dict[str, bytes]],
    deadline: float,
) -> object:
    """Resolve only bundle-local payloads in the qualified native format."""

    if reference.get("kind") != {"type": "inference_request"}:
        return None
    if version == 1:
        value = reference.get("path")
        if not isinstance(value, str):
            return None
        path = Path(value)
        if len(path.parts) != 2 or path.parts[0] != "payloads" or path.suffix != ".json":
            return None
        return json.loads(_read_bounded(bundle / path, _MAX_REQUEST_BYTES))
    payload_id = reference.get("raw_payload_id")
    shard = reference.get("shard")
    if (
        not isinstance(payload_id, str)
        or _RAW_PAYLOAD_ID.fullmatch(payload_id) is None
        or type(shard) is not int
        or not 1 <= shard <= 999999
    ):
        return None
    if shard not in shards and len(shards) < _MAX_SHARDS:
        shards[shard] = _read_shard(bundle / "payloads" / f"{shard:06d}.zst", deadline)
    serialized = shards.get(shard, {}).get(payload_id)
    if serialized is None or len(serialized) > _MAX_REQUEST_BYTES:
        return None
    return json.loads(serialized)


def _read_shard(path: Path, deadline: float) -> dict[str, bytes]:
    """Use the optional local zstd decoder within finite compressed and output bounds."""

    zstd = shutil.which("zstd")
    if zstd is None:
        return {}
    with _open_trace_file(path) as source:
        if not 0 < os.fstat(source.fileno()).st_size <= _MAX_SHARD_BYTES:
            return {}
        with subprocess.Popen(
            [zstd, "-d", "-c", "--memory=64MB", "--no-progress"],
            stdin=source,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "LC_ALL": "C"},
        ) as decoder:
            try:
                data = _bounded_decode(decoder, deadline)
            finally:
                if decoder.poll() is None:
                    decoder.kill()
    values: dict[str, bytes] = {}
    cursor = 0
    while len(data) - cursor >= _SHARD_FRAME.size:
        identifier_size, payload_size = _SHARD_FRAME.unpack_from(data, cursor)
        identifier_start = cursor + _SHARD_FRAME.size
        payload_start = identifier_start + identifier_size
        end = payload_start + payload_size
        if not 1 <= identifier_size <= 64 or end > len(data):
            break
        identifier = data[identifier_start:payload_start].decode("ascii")
        if _RAW_PAYLOAD_ID.fullmatch(identifier) is None or identifier in values:
            return {}
        values[identifier] = data[payload_start:end]
        cursor = end
    return values


def _bounded_decode(decoder: subprocess.Popen[bytes], deadline: float) -> bytes:
    """Bound decoder wall time and memory before inspecting native frame contents."""

    assert decoder.stdout is not None and decoder.stderr is not None
    output = bytearray()
    errors = bytearray()
    pending = {
        decoder.stdout.fileno(): (output, _MAX_SHARD_BYTES),
        decoder.stderr.fileno(): (errors, 4096),
    }
    while pending:
        wait = deadline - time.monotonic()
        if wait <= 0:
            return b""
        readable, _, _ = select(pending, (), (), wait)
        if not readable:
            return b""
        for descriptor in readable:
            data, bound = pending[descriptor]
            chunk = os.read(descriptor, 65536)
            if not chunk:
                del pending[descriptor]
                continue
            data.extend(chunk)
            if len(data) > bound:
                return b""
    try:
        status = decoder.wait(timeout=max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return b""
    # Codex flushes native payload records before appending their trace events.
    # Its current shard stays open and zstd reports only the unfinished final
    # frame. The caller still requires a complete native payload record.
    if status == 0 or (
        status == 1
        and len(errors.splitlines()) == 1
        and errors.rstrip().endswith(b"Read error (39) : premature end")
    ):
        return bytes(output)
    return b""


def _body_command_handle(call: dict[str, Any]) -> str | None:
    """Accept a single foreground manager get-body command correlated by native call ID."""
    if (
        call.get("type") != "function_call"
        or str(call.get("name")).split(".")[-1] != "exec_command"
    ):
        return None
    try:
        args = json.loads(call["arguments"])
        command = args["cmd"]
        if not isinstance(command, str) or any(char in command for char in "|;&><`$\n"):
            return None
        words = [
            word
            for word in shlex.split(command)
            if word not in {"--print-json", "--print-plain", "--print-fancy"}
        ]
        if (
            not words
            or Path(words[0]).name != "houmao-mgr"
            or words[1:4] != ["agents", "self", "chat"]
        ):
            return None
        tail = words[4:]
        if tail[:1] == ["--instance"] and len(tail) >= 2:
            tail = tail[2:]
        if (
            len(tail) == 2
            and tail[0] == "get-body"
            and re.fullmatch(r"msg_[a-z][a-z0-9-]{0,62}\.[A-Za-z0-9_-]{1,128}", tail[1])
        ):
            return tail[1]
    except (KeyError, ValueError, TypeError):
        pass
    return None


def _tool_result_digests(request: object, requested: Set[str]) -> Iterator[str]:
    """Match complete JSON objects from successful command results in model input."""

    if not isinstance(request, dict) or not isinstance(request.get("input"), list):
        return
    decoder = json.JSONDecoder()
    selections = {
        call["call_id"]: _body_command_handle(call)
        for call in request["input"]
        if isinstance(call, dict)
        and call.get("type") == "function_call"
        and isinstance(call.get("call_id"), str)
    }
    for item in request["input"]:
        if not isinstance(item, dict) or item.get("type") != "function_call_output":
            continue
        output = item.get("output")
        if not isinstance(output, str) or len(output) > _MAX_OUTPUT_CHARS:
            continue
        header, marker, text = output.partition("\nOutput:\n")
        if not marker or "Process exited with code 0" not in header.splitlines():
            continue
        call_id = item.get("call_id")
        handle = selections.get(call_id) if isinstance(call_id, str) else None
        if handle is not None:
            candidates = [text]
            try:
                document = json.loads(text)
                if (
                    isinstance(document, dict)
                    and document.get("handle") == handle
                    and isinstance(document.get("body"), str)
                ):
                    candidates.append(document["body"])
            except (ValueError, RecursionError):
                pass
            for content in candidates:
                try:
                    data = ("managed-get-body\0" + handle + "\0" + content).encode()
                except UnicodeEncodeError:
                    continue
                match = hashlib.sha256(data).hexdigest()
                if match in requested:
                    yield match
        for start in islice(_JSON_LINE.finditer(text), 64):
            try:
                value, _ = decoder.raw_decode(text, start.end())
                canonical = json.dumps(
                    value,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                    allow_nan=False,
                )
                digest = hashlib.sha256(canonical.encode()).hexdigest()
            except (ValueError, RecursionError):
                continue
            if digest in requested:
                yield digest
