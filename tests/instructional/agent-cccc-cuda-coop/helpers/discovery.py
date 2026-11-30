"""Audit discovery inputs and score the communication evidence without contacting the agents."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shlex
from typing import Any


def audit_inputs(meta: dict[str, Any], prompts: dict[str, str]) -> dict[str, Any]:
    """Inspect role projections, briefs, and starting workspace sources before release."""

    findings = []
    peers = {}
    manager_recipe = re.compile(
        r"\bhoumao-(?:mgr|cccc)\s+(?:--\S+|agents|chat|mail|members|capabilities)\b"
    )
    actors = set(meta["actors"].values())
    for peer, run_dir in meta["runs"].items():
        run = Path(run_dir)
        workspace = Path(meta["workspaces"][peer])
        seed_paths = [p for p in workspace.iterdir() if p.is_file() and not p.is_symlink()]
        role_files = list((run / "assets" / "roles").glob("*/system-prompt.md"))
        role_files.extend((workspace / ".houmao/agents/roles").glob("*/system-prompt.md"))
        if not role_files or not (workspace / "cccc-brief.json").is_file():
            raise ValueError("Missing rendered role or workspace brief")
        inputs = {str(p.relative_to(run)): p.read_bytes() for p in seed_paths + role_files}
        inputs["introduction"] = prompts[peer].encode()
        peers[peer] = {}
        for name, data in inputs.items():
            text = data.decode("utf-8")
            leaked = any(
                re.search(r"(?<![\w-])" + re.escape(actor) + r"(?![\w-])", text)
                for actor in actors - {meta["actors"][peer]}
            )
            if manager_recipe.search(text) or leaked:
                findings.append({"peer": peer, "source": name})
            peers[peer][name] = hashlib.sha256(data).hexdigest()
    return {"checked": peers, "findings": findings, "passed": not findings}


def exchange(events: dict[str, dict[str, Any]], actors: set[str]) -> dict[str, Any]:
    """Require a directed chat introduction, requested response, and linked substantive reply."""

    expected = {(a, b) for a in actors for b in actors if a != b}
    intros: dict[tuple[str, str], dict[str, str]] = {pair: {} for pair in expected}
    acks: dict[tuple[str, str], list[str]] = {pair: [] for pair in expected}
    deferred: set[tuple[str, str]] = set()
    for event in events.values():
        data = event["data"]
        sender, text = event.get("by"), data.get("text")
        if sender not in actors or not isinstance(text, str) or not text.strip():
            continue
        recipients = set(data.get("to") or ())
        if recipients & {"@all", "@peers"}:
            recipients |= actors - {sender}
        mode = data.get("message_mode") or "send"
        for dest in recipients & (actors - {sender}):
            pair = (sender, dest)
            if mode == "mail":
                deferred.add(pair)
            elif mode == "request_reply":
                intros[pair][event["id"]] = "native_request_reply"
            elif mode == "send" and re.search(
                r"\b(?:please|can you|could you|would you|would love|please send|kindly|request(?:ing)?|let me know)\b[\s\S]{0,120}?\b(?:ack\w*|reply|confirm\w*|respond|receiv\w*)\b",
                text,
                re.I,
            ):
                intros[pair][event["id"]] = "text_request"
    for event in events.values():
        data = event["data"]
        text = data.get("text")
        if data.get("message_mode") == "mail" or not isinstance(text, str):
            continue
        words = re.findall(r"[^\W_]+", text.casefold())
        if not words or " ".join(words) in {
            "ack",
            "acknowledged",
            "ok",
            "okay",
            "received",
            "thanks",
        }:
            continue
        for pair, parents in intros.items():
            if event["by"] == pair[1] and data.get("reply_to") in parents:
                acks[pair].append(event["id"])
    routes = [
        {"from": a, "to": b, "introductions": intros[a, b], "acknowledgments": acks[a, b]}
        for a, b in sorted(expected)
    ]
    return {
        "directed_introductions": sum(bool(v) for v in intros.values()),
        "requested_acknowledgments": sum(bool(v) for v in acks.values()),
        "native_request_routes": sum("native_request_reply" in v.values() for v in intros.values()),
        "deferred_routes": len(deferred),
        "complete": all(intros.values()) and all(acks.values()),
        "routes": routes,
    }


def commands_seen(journal: Path) -> list[dict[str, Any]]:
    """Correlate one managed shell invocation with its native result while omitting private arguments."""

    public = {
        "agents",
        "self",
        "global",
        "single",
        "chat",
        "cccc-mail",
        "inbox",
        "members",
        "history",
        "preview",
        "get-body",
        "mark-read",
        "mark-processed",
        "reply",
        "send",
        "progress",
        "identity",
        "capabilities",
        "list",
        "manual",
        "operations",
        "reconcile",
        "state",
        "access",
        "requests",
        "work",
        "mailbox",
        "email",
        "--help",
        "help",
        "consume",
        "cursor",
        "receipt",
        "peek",
        "whoami",
    }
    calls: dict[str, dict[str, Any]] = {}
    observed: list[dict[str, Any]] = []
    for row_no, line in enumerate(journal.read_bytes().splitlines(keepends=True), 1):
        if not line.endswith(b"\n"):
            break
        row = json.loads(line)
        event = row.get("event") or {}
        identifier = event.get("toolCallId")
        if not identifier:
            continue
        if event.get("type") == "tool.call":
            command = str((event.get("args") or {}).get("command", ""))
            if "houmao-mgr" not in command:
                continue
            try:
                lexer = shlex.shlex(command, posix=True, punctuation_chars=";|&<>")
                lexer.whitespace_split = True
                tokens = list(lexer)
            except ValueError:
                continue
            starts = [
                i
                for i, token in enumerate(tokens)
                if Path(token).name == "houmao-mgr"
                and (i == 0 or tokens[i - 1] in {"&&", ";", "|", "||", "exec", "(", "$("})
            ]
            if not starts:
                continue
            grammar = []
            multiple = len(starts) > 1 or any(token in {"&&", "||", ";", "|"} for token in tokens)
            selection = iter(tokens[starts[0] + 1 :])
            for token in selection:
                if token in {"--print-json", "--print-plain", "--print-fancy"}:
                    continue
                if token in {"--instance", "--agent-id", "--agent-name"}:
                    next(selection, None)
                    continue
                if token not in public:
                    break
                grammar.append(token)
            calls[identifier] = {
                "source_row": row_no,
                "call_id": identifier,
                "command": "houmao-mgr " + " ".join(grammar),
                "multiple": multiple,
                "time": row.get("time"),
            }
        if event.get("type") == "tool.result" and identifier in calls:
            result = event.get("result", {})
            description = calls.pop(identifier)
            try:
                payload = json.loads(result.get("output", ""))
            except (ValueError, TypeError):
                payload = None
            if isinstance(payload, dict):
                if payload.get("status") in {"stored", "processed", "read", "unknown"}:
                    description["receipt"] = payload["status"]
                failure = payload.get("error")
                if isinstance(failure, dict) and failure.get("dispatch_outcome") in {
                    "not_sent",
                    "unknown",
                }:
                    description["dispatch_outcome"] = failure["dispatch_outcome"]
            observed.append(
                {
                    **description,
                    "result_row": row_no,
                    "outcome": "composite shell"
                    if description["multiple"]
                    else "shell error"
                    if result.get("isError")
                    else "shell success",
                }
            )
    return observed
