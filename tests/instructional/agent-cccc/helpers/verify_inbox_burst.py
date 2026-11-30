"""Verify bounded CCCC chat reads during a managed Web turn."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import re
import secrets
import shlex
import sys
import tempfile
import time
from typing import Any

import httpx

from cccc_lab import (
    LabError,
    command_delivery,
    gateway_get,
    live_observation,
    load_meta,
    manager_json,
    native_tool_calls,
    native_user_messages,
    provider_client,
    provider_result,
    read_json,
    role_run,
    run_env,
    session_files,
    write_json,
)

_ACTORS = 12
_READ_BYTES = 2048
_QUIET_SECONDS = 1
_MAX_WAIT_SECONDS = 4
_RPC = "/api/v1/external-receiver/v2/rpc"
_GRANTS = "/api/v1/external-receiver/v2/grants"
_GUIDE = (
    "\n\nList messages and get their handles:\n"
    "  houmao-cccc chat inbox\n"
    "Read a message:\n"
    "  houmao-cccc chat details --handle HANDLE\n"
    "Reply to that message:\n"
    '  houmao-cccc chat reply --handle HANDLE --operation-id REPLY_ID --text "your reply"\n\n'
    "Use a fresh REPLY_ID for each new reply. Reuse it if retrying that reply."
)

_AGENT_SCRIPT = r"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

directory, budget = Path(sys.argv[1]), int(sys.argv[2])

def await_marker(name):
    deadline = time.monotonic() + 95
    while not (directory / name).exists():
        if time.monotonic() >= deadline:
            raise TimeoutError(name)
        time.sleep(0.1)

def cccc(*args):
    raw = subprocess.check_output(["houmao-cccc", "chat", *args])
    if len(raw.rstrip(b"\n")) > budget:
        raise RuntimeError("CLI response exceeds the advertised read budget")
    return json.loads(raw)

def listing(limit, cursor=None):
    return cccc("inbox", "--limit", str(limit), "--max-bytes", str(budget),
                *(["--cursor", cursor] if cursor else []))

def details(handle):
    parts, cursor = [], None
    for pages in range(1, 129):
        page = cccc("details", "--handle", handle, "--max-bytes", str(budget),
                    *(["--cursor", cursor] if cursor else []))
        if "receipt" in page:
            raise RuntimeError("Detail exposed a private receipt")
        parts.append(page["text"])
        if page["complete"]:
            digest = hashlib.sha256("".join(parts).encode()).hexdigest()
            return page["event_id"], pages, digest
        cursor = page["cursor"]
        if not cursor:
            raise RuntimeError("Incomplete detail page without continuation")
    raise RuntimeError("Excessive detail pagination")

(directory / "ready").touch()
await_marker("sent")
headers = listing(12)
messages = headers["messages"]
for _ in range(12):
    if not headers["has_more"]:
        break
    headers = listing(12, headers["cursor"])
    messages.extend(headers["messages"])
if len(messages) != 12 or headers["unread_count"] != 12:
    raise RuntimeError("Burst inbox is incomplete")
urgent_handle = messages[-1]["handle"]
event, urgent_pages, urgent_sha = details(urgent_handle)
ack = cccc("ack", "--handle", urgent_handle)
oldest, oldest_pages, oldest_sha = details(messages[0]["handle"])
after = listing(2)
proof = {
    "message_ids": [message["event_id"] for message in messages],
    "urgent_id": event, "urgent_sha256": urgent_sha, "urgent_pages": urgent_pages,
    "oldest_id": oldest, "oldest_sha256": oldest_sha, "oldest_pages": oldest_pages,
    "after_ack_count": after["unread_count"],
    "oldest_pending": after["messages"][0]["event_id"] == oldest,
    "ack": ack,
}
(directory / "reader.json").write_text(json.dumps(proof))
print(json.dumps(proof), flush=True)
await_marker("release")
"""


def _wait(
    predicate: Callable[[], bool], explanation: str, *, timeout: float, turn: Future[Any] | None
) -> None:
    """Wait for an observed boundary and surface early fixture completion."""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if turn is not None and turn.done():
            turn.result()
            raise LabError("The receiver yielded before " + explanation)
        if predicate():
            return
        time.sleep(0.15)
    raise LabError("Timed out waiting for " + explanation)


def _revoke(provider: httpx.Client, grant_id: str) -> None:
    """Revoke this test's ephemeral sender grant."""

    if provider.delete(f"{_GRANTS}/{grant_id}").status_code not in {200, 204, 404}:
        raise LabError("Could not revoke an ephemeral sender grant")


def _senders(
    provider: httpx.Client, group: str, prefix: str, cleanup: ExitStack
) -> list[dict[str, Any]]:
    """Provision deterministic senders in the already run-owned Group."""

    grants = []
    for index in range(_ACTORS):
        actor = f"{prefix}-{index:02d}"
        provider_result(
            provider.post(
                f"/api/v1/groups/{group}/actors",
                json={"actor_id": actor, "runtime": "custom", "command": ["/bin/true"]},
            )
        )
        grant = provider_result(provider.post(_GRANTS, json={"group_id": group, "actor_id": actor}))
        if grant.get("actor_id") != actor or grant.get("group_id") != group:
            raise LabError("Test sender grant did not match its registration")
        cleanup.callback(_revoke, provider, grant["grant_id"])
        grants.append(grant)
    return grants


def _send(
    provider: httpx.Client, grants: list[dict[str, Any]], recipient: str, marker: str
) -> list[dict[str, Any]]:
    """Commit a reproducible ordered burst and keep only redacted event evidence."""

    sent = []
    for index, grant in enumerate(grants):
        body = f"{marker}-message-{index:02d}"
        if index == 0:
            body += "\n" + 'Kernel batch 界 "quoted" \\ newline\n' * 420
        result = provider_result(
            provider.post(
                _RPC,
                headers={"Authorization": "Bearer " + grant["token"]},
                json={
                    "operation": "chat.send",
                    "arguments": {
                        "operation_id": f"{marker}-{index:02d}",
                        "to": [recipient],
                        "mode": "request_reply",
                        "text": body,
                    },
                },
            )
        )
        if result.get("stored") is not True:
            raise LabError("A test sender did not store its event")
        sent.append(
            {
                "actor_id": grant["actor_id"],
                "event_id": result["event"]["id"],
                "sha256": hashlib.sha256(body.encode()).hexdigest(),
                "body_bytes": len(body.encode()),
            }
        )
    return sent


def _assert_reader(proof: dict[str, Any], sent: list[dict[str, Any]]) -> None:
    """Compare the agent-client results to exact CCCC event IDs and body hashes."""

    first, last = sent[0], sent[-1]
    if (
        proof["message_ids"] != [item["event_id"] for item in sent]
        or proof["urgent_id"] != last["event_id"]
        or proof["urgent_sha256"] != last["sha256"]
        or proof["urgent_pages"] != 1
        or proof["oldest_id"] != first["event_id"]
        or proof["oldest_sha256"] != first["sha256"]
        or proof["oldest_pages"] <= 1
        or proof["after_ack_count"] != _ACTORS - 1
        or proof["oldest_pending"] is not True
        or proof["ack"] != {"acknowledged": True, "event_id": last["event_id"]}
    ):
        raise LabError("The in-turn read or acknowledgment did not match the stored events")


def _reader_succeeded(journal: Path, script: Path) -> bool:
    """Match the selected foreground shell invocation to a successful native result."""

    return any(
        successful
        and name in {"bash", "shell", "exec_command", "terminal"}
        and str(script) in json.dumps(arguments)
        for _, name, arguments, successful in native_tool_calls(journal)
    )


def _drive(run_meta: Path, evidence: Path) -> None:
    """Verify explicit reads while busy and exactly one bounded wake-up after yielding."""

    meta = load_meta(run_meta)
    run_dir, agent_id = role_run(meta, "b")
    if not evidence.is_relative_to(Path(meta["evidence_root"]).resolve()):
        raise LabError("Select an evidence directory inside this test's evidence root")
    evidence.mkdir(parents=True, exist_ok=True)
    with redirect_stdout(StringIO()) as output:
        command_delivery(
            argparse.Namespace(
                run_meta=run_meta,
                role="b",
                policy="batch",
                quiet_interval=_QUIET_SECONDS,
                max_wait=_MAX_WAIT_SECONDS,
                timeout=20,
            )
        )
    write_json(evidence / "delivery.json", json.loads(output.getvalue()))
    inbox_path = "/v1/plugins/cccc/chat/inbox"
    if gateway_get(meta, "b", inbox_path)["unread_count"] != 0:
        raise LabError("Use a fresh Group with an empty recipient inbox")

    journal = session_files(run_dir, main_only=True)[-1]
    baseline = {message_id for message_id, _ in native_user_messages(journal)}
    marker = "burst-" + secrets.token_hex(6)
    directory = Path(tempfile.mkdtemp(prefix=f".{marker}-", dir=run_dir / "workdir"))
    script = directory / "read.py"
    script.write_text(_AGENT_SCRIPT, encoding="utf-8")
    shell = shlex.join([sys.executable, str(script), str(directory), str(_READ_BYTES)])
    prompt = (
        "Run this exact command once in a foreground shell tool now. Allow it up to "
        "240 seconds because the commands coordinate a timed test. Finish this turn when it exits. "
        "For the next CCCC count notice, finish that new turn without using tools so the "
        "tester can check the backlog.\n\n" + shell
    )

    def notices() -> list[tuple[str, str]]:
        """Select new native count notices after the observed baseline."""

        return [
            (identifier, content)
            for identifier, content in native_user_messages(journal)
            if identifier not in baseline
            and re.match(r"^You have [0-9]+ unread CCCC message", content)
        ]

    def submit() -> dict[str, Any]:
        """Wait for the selected operator prompt's native completion."""

        return manager_json(
            run_env(run_dir),
            ["agents", "single", "--agent-id", agent_id, "prompt", "--prompt", prompt],
            timeout=260,
        )

    with provider_client(meta) as provider, ExitStack() as cleanup:
        grants = _senders(provider, meta["group_id"], marker, cleanup)
        with ThreadPoolExecutor(max_workers=1) as executor:
            turn = executor.submit(submit)
            try:
                _wait(
                    lambda: (
                        (directory / "ready").exists()
                        and live_observation(meta, "b")["active_execution"] == "running"
                    ),
                    "the active shell tool",
                    timeout=60,
                    turn=turn,
                )
                sent = _send(provider, grants, meta["actors"]["b"], marker)
                write_json(evidence / "sent.json", {"messages": sent})
                (directory / "sent").touch()
                _wait(
                    lambda: (directory / "reader.json").exists(),
                    "the in-turn read results",
                    timeout=60,
                    turn=turn,
                )
                busy = live_observation(meta, "b")
                if busy["active_execution"] != "running" or notices():
                    raise LabError("The receiver was notified during its active turn")
                proof = read_json(directory / "reader.json", label="agent inbox proof")
                _assert_reader(proof, sent)
                write_json(evidence / "in-turn.json", {"state": busy, **proof})
            finally:
                (directory / "sent").touch()
                (directory / "release").touch()
            write_json(evidence / "managed-turn.json", turn.result(timeout=75))
    if not _reader_succeeded(journal, script):
        raise LabError("The native journal has no successful burst reader tool")
    _wait(lambda: bool(notices()), "the post-yield notice", timeout=60, turn=None)
    time.sleep(_MAX_WAIT_SECONDS * 2)
    outcome = notices()
    if len(outcome) != 1:
        raise LabError("The unchanged backlog generated another count notice")
    notice_id, notice = outcome[0]
    expected = f"You have {_ACTORS - 1} unread CCCC messages." + _GUIDE
    if notice != expected or len(notice.encode()) > 1024:
        raise LabError("The native prompt did not contain the bounded count and guide")
    write_json(evidence / "notice.json", {"prompt_id": notice_id, "text": notice})
    if gateway_get(meta, "b", inbox_path)["unread_count"] != _ACTORS - 1:
        raise LabError("The notice changed the authoritative unread count")
    write_json(evidence / "result.json", {"status": "passed", "notices": 1, "unread": _ACTORS - 1})


def main() -> int:
    """Run the instructional burst with the selected Group and evidence root."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-meta", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    try:
        _drive(args.run_meta.resolve(), args.evidence.resolve())
    except (LabError, httpx.HTTPError, OSError, ValueError) as exc:
        print(f"CCCC inbox burst failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
