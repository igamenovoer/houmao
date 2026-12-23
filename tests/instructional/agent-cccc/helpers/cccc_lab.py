"""Read explicit fixture journals for stock CCCC qualification."""

from __future__ import annotations
from collections.abc import Iterator
import json
from pathlib import Path
from typing import Any


class LabError(RuntimeError):
    """Report one actionable harness failure."""


def read_json(path: Path, *, label: str) -> dict[str, Any]:
    """Read one JSON object without exposing its contents on failure."""
    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise LabError(f"Cannot read {label}: {path}") from exc
    if not isinstance(payload, dict):
        raise LabError(f"{label} is not a JSON object: {path}")
    return payload


def load_run(run_dir: Path) -> dict[str, Any]:
    """Require one launched managed fixture."""
    payload = read_json(run_dir / "run.json", label="fixture run")
    identity = payload.get("identity")
    if payload.get("status") != "launched" or not isinstance(identity, dict):
        raise LabError(f"Fixture is not launched: {run_dir}")
    if not identity.get("agent_id"):
        raise LabError(f"Fixture has no managed agent identity: {run_dir}")
    return payload


def session_files(run_dir: Path, *, main_only: bool = False) -> list[Path]:
    """Return the selected Web client's native transcripts from its fixture home."""

    run = load_run(run_dir)
    client = run["configuration"]["client"]
    filename = {"dsh": "session.v4.jsonl", "kimi": "wire.jsonl"}.get(client)
    if filename is None:
        raise LabError(f"No native transcript reader for Web client {client}")
    homes = (run_dir / "runtime" / "homes").resolve()
    files = sorted(
        (path for path in homes.rglob(filename) if path.is_file() and path.resolve() == path),
        key=lambda path: path.stat().st_mtime,
    )
    if client == "kimi":
        manifest = read_json(
            Path(run["identity"]["manifest_path"]), label="managed session manifest"
        )
        evidence = (manifest.get("backend_state") or {}).get("evidence_path")
        main = Path(evidence) if isinstance(evidence, str) else None
        if main is None and run["configuration"].get("mode") == "headless":
            primary = [p for p in files if p.parts[-3:] == ("agents", "main", "wire.jsonl")]
            if len(primary) == 1:
                main = primary[0]
        if main is None or main not in files or main.parts[-3:] != ("agents", "main", "wire.jsonl"):
            raise LabError("Kimi Web manifest does not select a main journal in the fixture home")
        if main_only:
            return [main]
        files.remove(main)
        files.append(main)
    return files


def _native_rows(path: Path) -> Iterator[dict[str, Any]]:
    """Read complete native journal records while a Web process may still append."""

    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                if not line.endswith("\n"):
                    break
                raise LabError(f"Invalid native transcript record: {path}") from None
            if isinstance(row, dict):
                yield row


def native_user_messages(path: Path) -> Iterator[tuple[str, str]]:
    """Read user-input text and message or prompt IDs from either native journal."""

    for row in _native_rows(path):
        kind = row.get("type")
        if kind == "user/message":
            data = row["data"]
            origin, message_id, content = data.get("source"), data.get("id"), data.get("content")
        elif kind == "turn.prompt":
            origin, message_id, content = row.get("origin"), row.get("promptId"), row.get("input")
        else:
            continue
        if not isinstance(origin, dict) or origin.get("kind") != "user" or message_id is None:
            continue
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    yield str(message_id), part["text"]


def native_tool_calls(
    path: Path,
) -> Iterator[tuple[int | str | None, str, dict[str, Any], bool]]:
    """Read each native call and correlate completed results within its journal."""

    calls: list[tuple[str, int | str | None, str, dict[str, Any]]] = []
    successes: set[str] = set()
    for row in _native_rows(path):
        kind = row.get("type")
        data = row.get("data") or {}
        if kind == "tool/call":
            call_id, turn, name = data.get("callId"), data.get("turn"), data.get("name")
            try:
                arguments = json.loads(data.get("arguments") or "{}")
            except (TypeError, json.JSONDecodeError):
                continue
        elif kind == "tool/result":
            result = data.get("message") or {}
            if result.get("isError") is False and isinstance(result.get("toolCallId"), str):
                successes.add(result["toolCallId"])
            continue
        elif kind == "context.append_loop_event":
            event = row.get("event") or {}
            call_id = event.get("toolCallId")
            if event.get("type") == "tool.result":
                result = event.get("result")
                if (
                    isinstance(result, dict)
                    and result.get("isError", False) is False
                    and isinstance(call_id, str)
                ):
                    successes.add(call_id)
                continue
            if event.get("type") != "tool.call":
                continue
            turn, name, arguments = event.get("turnId"), event.get("name"), event.get("args")
        else:
            continue
        if isinstance(call_id, str) and isinstance(name, str) and isinstance(arguments, dict):
            calls.append((call_id, turn, name.lower(), arguments))
    for call_id, turn, name, arguments in calls:
        yield turn, name, arguments, call_id in successes
