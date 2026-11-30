"""Qualify CCCC chat with two real fixture-launched coding agents.

Run with an external environment containing independently installed Houmao and
houmao-cccc wheels. Model credentials and native output remain in private runs.
"""

from __future__ import annotations

import argparse
from hashlib import md5
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shlex
import sys
import time
import traceback
from typing import Any
import uuid

import httpx


class SmokeError(RuntimeError):
    """Report a safe qualification failure without native diagnostic contents."""


def _require(value: bool, message: str) -> None:
    """Reject a failed contract without echoing credentials or provider responses."""

    if not value:
        raise SmokeError(message)


def _result(response: httpx.Response) -> dict[str, Any]:
    """Extract a successful provider envelope without leaking response contents."""

    _require(response.status_code == 200, f"CCCC returned HTTP {response.status_code}")
    value = response.json()
    _require(value.get("ok") is True, "CCCC operation failed")
    return dict(value["result"])


def _wait(callback: Any, timeout: float, message: str) -> Any:
    """Poll an explicit bounded observation without issuing chat mutations."""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = callback()
        if value:
            return value
        time.sleep(0.5)
    raise SmokeError(message)


def _kimi_notice(run_path: Path, *, marker: str, event_id: str, handle: str) -> dict[str, Any]:
    """Read the exact native notice from the Kimi Web main journal."""

    run = json.loads((run_path / "run.json").read_text())
    manifest = json.loads(Path(run["identity"]["manifest_path"]).read_text())
    journal = Path(manifest["backend_state"]["evidence_path"]).resolve()
    _require(
        journal.is_relative_to(run_path.resolve())
        and journal.parts[-3:] == ("agents", "main", "wire.jsonl"),
        "Kimi Web did not select the fixture's main native journal",
    )
    notices = []
    with journal.open() as stream:
        for line in stream:
            if not line.endswith("\n"):
                break
            row = json.loads(line)
            if row.get("type") != "turn.prompt":
                continue
            for part in row.get("input", []):
                text = part.get("text", "") if isinstance(part, dict) else ""
                if re.match(r"^You have [1-9][0-9]* unread CCCC messages?\.", text):
                    notices.append((row["promptId"], text))
    _require(len(notices) == 1, "Expected exactly one native count notice for the exchange")
    prompt_id, text = notices[0]
    _require(
        len(text.encode()) <= 1024
        and all(private_value not in text for private_value in (marker, event_id, handle))
        and all(
            command in text
            for command in (
                "inbox",
                "get-body HANDLE",
                "reply HANDLE",
            )
        ),
        "The native count notice exposed message data or omitted its guide",
    )
    return {"native_notice_prompt_id": prompt_id, "native_notice_bytes": len(text.encode())}


def _exchange(
    mode: str,
    cli: Path,
    clients: list[Any],
    native_history: Any,
    run_paths: list[Path],
    marker: str,
    timeout: float,
    prompt_run: Any,
) -> dict[str, Any]:
    """Ask real agents to retrieve, acknowledge, and reply to an addressed message."""

    prefix = "/v1/plugins/cccc"
    family = "cccc-mail" if mode == "mail" else "chat"
    application = [str(cli), "--print-json", "agents", "self", family, "--instance", "cccc"]
    before = (
        clients[1].request_plugin_json("GET", prefix + "/mail/cursor") if mode == "mail" else None
    )
    command = [
        *application,
        "send",
        "--to",
        "receiver",
        "--text",
        f"Please reply with exactly this marker: {marker}.",
    ]
    if mode == "chat":
        command.append("--request-reply")
    prompt_run(
        run_paths[0],
        prompt="Run this command using a shell tool, then finish your turn immediately. "
        "Do not poll or wait for the peer.\n" + shlex.join(command),
        timeout=timeout,
    )
    if mode == "mail":
        assert before is not None
        peek = clients[1].request_plugin_json("GET", prefix + "/mail/peek?limit=1")
        _require(
            peek["consumed"] is False
            and len(peek["messages"]) == 1
            and peek["cursor_ref"] == before["cursor_ref"],
            "Deferred inspection changed the original cursor",
        )
        _wait(
            lambda: clients[1].status().active_execution != "running",
            timeout,
            "Real recipient did not become ready for Mail",
        )
        read_command = [*application, "consume", "--limit", "1", "--max-bytes", "262144"]
        reply_prefix = [*application, "reply"]
        prompt_run(
            run_paths[1],
            prompt="Explicitly read your next deferred CCCC Mail batch by executing "
            "the following CLI command with a shell tool. Save its JSON in cccc-consume.json in your starting workspace, inspect the result, then author "
            "a Mail reply using the returned messages[0].event_ref and the reply command prefix "
            "below. Add --event-ref with that returned handle and --text containing exactly the "
            f"marker {marker}. Do not use chat reply or read another batch.\nREAD: "
            + shlex.join(read_command)
            + "\nREPLY PREFIX: "
            + shlex.join(reply_prefix),
            timeout=timeout,
        )

    def observed_reply() -> dict[str, Any] | None:
        """Read native history without manufacturing either real agent's event."""

        messages = native_history()["messages"]
        sent = next(
            (
                e
                for e in messages
                if e.get("by") == "sender" and marker in e.get("data", {}).get("text", "")
            ),
            None,
        )
        if sent is None:
            return None
        reply = next(
            (
                e
                for e in messages
                if e.get("by") == "receiver"
                and e.get("data", {}).get("reply_to") == sent["id"]
                and marker in e.get("data", {}).get("text", "")
            ),
            None,
        )
        return {"sent": sent, "reply": reply} if reply else None

    observed = _wait(observed_reply, timeout, "No real agent-authored reply observed")
    result: dict[str, Any] = {
        "result": "passed",
        "native_event_id": observed["sent"]["id"],
        "native_reply_event_id": observed["reply"]["id"],
        "reply_to": observed["reply"]["data"]["reply_to"],
        "agent_authored_reply": True,
    }
    if mode == "chat":
        workdir = run_paths[1] / "workdir"
        inbox = json.loads((workdir / "cccc-inbox.json").read_text())
        opened = json.loads((workdir / "cccc-detail.json").read_text())
        acknowledgment = json.loads((workdir / "cccc-ack.json").read_text())
        event_id = observed["sent"]["id"]
        text = observed["sent"]["data"]["text"]
        checksum = md5(text.encode(), usedforsecurity=False).hexdigest()
        selected = next((row for row in inbox["messages"] if row.get("body_md5") == checksum), {})
        _require(
            selected.get("sender") == "sender"
            and selected.get("mode") == "request_reply"
            and selected.get("timestamp") == observed["sent"]["ts"]
            and "text" not in selected
            and isinstance(selected.get("handle"), str)
            and selected.get("handle") == opened.get("handle")
            and selected.get("preview") == text[:50]
            and opened.get("body") == text
            and opened.get("body_md5") == checksum
            and observed["reply"]["data"].get("message_mode") == "send",
            "Real-agent inbox and detail results do not identify the original event",
        )
        _require(
            acknowledgment.get("handle") == selected["handle"]
            and acknowledgment.get("status") == "read",
            "Real-agent acknowledgment did not target the exact message",
        )
        history = clients[0].request_plugin_json("GET", prefix + "/chat/history?limit=100")
        own = next(
            row["handle"]
            for row in history["messages"]
            if row["sender"] == "sender" and row["body_md5"] == checksum
        )
        receipts = clients[0].request_plugin_json(
            "GET", prefix + "/chat/messages/" + own + "/progress"
        )
        addressed = [r for r in receipts["deliveries"] if r.get("actor_id") == "receiver"]
        notice = next(
            (
                r
                for r in addressed
                if r.get("record_kind") == "notice"
                and r.get("notice", {}).get("outcome") == "accepted"
            ),
            None,
        )
        _require(notice is not None, "Real-agent count notice handoff was not confirmed")
        _require(
            any(
                r.get("inbox_state") == "available_read" and r.get("retrieved") is True
                for r in addressed
            ),
            "Provider did not confirm the exact body retrieval and acknowledgment",
        )
        result.update(
            ordinary_notice_handoff="accepted",
            agent_authored_detail=True,
            agent_authored_acknowledgment=True,
        )
        run = json.loads((run_paths[1] / "run.json").read_text())
        if (run["configuration"]["client"], run["configuration"]["mode"]) == ("kimi", "web"):
            result.update(
                _kimi_notice(
                    run_paths[1], marker=marker, event_id=event_id, handle=selected["handle"]
                )
            )
    else:
        assert before is not None
        read_operation = json.loads((run_paths[1] / "workdir/cccc-consume.json").read_text())[
            "operation_id"
        ]
        receipt = clients[1].request_plugin_json("GET", prefix + "/mail/reads/" + read_operation)[
            "receipt"
        ]
        _require(
            receipt.get("outcome") == "consumed"
            and receipt.get("event_ids") == [observed["sent"]["id"]],
            "Real agent did not explicitly consume the selected Mail batch",
        )
        _require(
            receipt["before_cursor"] == before["cursor"]["event_id"]
            and receipt["after_cursor"] == observed["sent"]["id"],
            "Real-agent Mail cursor did not advance through the consumed event",
        )
        _require(
            all(observed[key]["data"].get("message_mode") == "mail" for key in ("sent", "reply")),
            "Real agents did not preserve deferred Mail mode",
        )
        result.update(
            deferred_mode="mail",
            agent_authored_explicit_read=True,
            cursor_before=receipt["before_cursor"],
            cursor_after=receipt["after_cursor"],
            read_operation_id=read_operation,
            native_read_event_id=receipt["read_event_id"],
        )
    return result


def qualify(arguments: argparse.Namespace) -> dict[str, Any]:
    """Launch real bodies with installed plugins, and verify an authored reply."""

    import houmao
    import houmao_cccc

    source = arguments.source_root.resolve()
    work = arguments.work_root.expanduser().resolve()
    _require(not work.is_relative_to(source), "Real-agent state must be outside the checkout")
    prefix = Path(sys.prefix).resolve()
    for module in (houmao, houmao_cccc):
        origin = Path(module.__file__ or "").resolve()
        _require(origin.is_relative_to(prefix), "Require independently installed wheels")
        _require(not origin.is_relative_to(source), "Checkout imports are forbidden")
    _require(not work.exists(), "Select a fresh private real-agent work root")
    work.mkdir(parents=True, mode=0o700)
    sys.path.insert(0, str(source / "scripts/agents/test-fixtures"))
    from fixturelib.auth import write_json
    from fixturelib.config import resolve_config
    from fixturelib.launch import launch_run, manager_gateway, prompt_run, stop_run
    from fixturelib.prepare import load_run, prepare_run

    cli = prefix / "bin/houmao-mgr"
    _require(cli.is_file(), "Installed manager is missing")
    config = resolve_config(
        case=arguments.case,
        client=arguments.client,
        mode=arguments.agent_mode,
        model=arguments.model,
        env_file=arguments.env_file.resolve(),
    )
    role = work / "role.md"
    role.write_text(
        "You are a coding agent participating in a real CCCC integration smoke. "
        "Perform requested local tool commands. On a CCCC unread chat notice, follow its "
        "list, read, and reply guide using your verified managed CLI. Save the actual CLI inbox "
        "output to cccc-inbox.json. Use the selected request_reply header's handle to open "
        "the message and save the actual detail output to cccc-detail.json. Acknowledge its "
        "handle using mark-read and save its receipt to cccc-ack.json. "
        "Reply with the requested marker using the same handle. "
        "All three output files belong in your starting workspace. Do not look for provider "
        "credentials or use CCCC administrator/MCP interfaces. "
        "A content-free CCCC Mail notice does not ask you to read Mail yet. Acknowledge "
        "the notice and finish; consume Mail only when the operator explicitly asks. "
        f"The installed CLI is {cli}.\n"
    )
    marker = "cccc-real-" + uuid.uuid4().hex
    run_paths: list[Path] = []
    clients: list[Any] = []
    sender_grant: dict[str, Any] | None = None
    reports: list[dict[str, Any]] = []
    group_id: str | None = None
    report: dict[str, Any] = {
        "result": "failed",
        "kind": "two-real-coding-agent-" + arguments.mode,
        "profile": config.summary(),
        "houmao_version": importlib.metadata.version("houmao"),
        "plugin_version": importlib.metadata.version("houmao-cccc"),
        "protocol_version": 2,
    }
    endpoint = arguments.endpoint.rstrip("/")
    _require(endpoint.startswith("http://127.0.0.1:"), "Select the dedicated loopback service")
    with httpx.Client(
        base_url=endpoint,
        headers={"Origin": endpoint, "Referer": endpoint + "/"},
        trust_env=False,
        follow_redirects=False,
        timeout=30,
    ) as provider:
        try:
            group_id = _result(
                provider.post("/api/v1/groups", json={"title": "real-agent-smoke-" + marker})
            )["group_id"]
            for actor_id in ("sender", "receiver"):
                prepared = prepare_run(
                    config, run_root=work / "runs", prompt_file=role, tmux_server="new"
                )
                run_path = Path(prepared["run_dir"])
                run_paths.append(run_path)
                owner = "cccc-smoke-" + uuid.uuid4().hex
                _result(
                    provider.post(
                        f"/api/v1/groups/{group_id}/actors",
                        json={"actor_id": actor_id, "runtime": "custom", "command": ["/bin/true"]},
                    )
                )
                grant = _result(
                    provider.post(
                        "/api/v1/external-receiver/v2/grants",
                        json={"group_id": group_id, "actor_id": actor_id},
                    )
                )
                if actor_id == "sender":
                    sender_grant = grant
                credential = run_path / "cccc-actor.json"
                write_json(
                    credential,
                    {
                        "schema_version": 1,
                        "agent_id": owner,
                        "endpoint": endpoint,
                        "group_id": group_id,
                        "actor_id": actor_id,
                        "actor_generation": grant["actor_generation"],
                        "token": grant["token"],
                    },
                )
                selection = run_path / "plugins.json"
                write_json(
                    selection,
                    {
                        "schema_version": 1,
                        "gateway": {
                            "plugins": {
                                "cccc": {
                                    "implementation": "cccc",
                                    "credential_ref": {"file": str(credential)},
                                    "config": {
                                        "endpoint": endpoint,
                                        "group_id": group_id,
                                        "actor_id": actor_id,
                                        "actor_generation": grant["actor_generation"],
                                    },
                                }
                            }
                        },
                    },
                )
                launch_run(run_path, agent_id=owner, plugins_config=selection)
                run = load_run(run_path)
                client = manager_gateway(run)
                clients.append(client)

                def connected() -> bool:
                    """Wait for the launched receiver to acquire its current registration."""
                    return (
                        client.request_plugin_json("GET", "/v1/plugins/cccc/binding").get(
                            "connection"
                        )
                        == "connected"
                    )

                _wait(connected, 60, "Real-agent receiver did not connect")
                reports.append(
                    {
                        "agent_id": owner,
                        "actor_id": actor_id,
                        "client_version": run.get("client_version"),
                    }
                )
            _require(reports[0]["agent_id"] != reports[1]["agent_id"], "Owners must be distinct")
            assert sender_grant is not None

            def native_history() -> dict[str, Any]:
                """Observe the original grant's native history and parent event IDs."""
                assert sender_grant is not None
                return _result(
                    provider.post(
                        "/api/v1/external-receiver/v2/rpc",
                        headers={"Authorization": "Bearer " + sender_grant["token"]},
                        json={"operation": "chat.history", "arguments": {"limit": 100}},
                    )
                )

            report.update(
                _exchange(
                    arguments.mode,
                    cli,
                    clients,
                    native_history,
                    run_paths,
                    marker,
                    arguments.timeout,
                    prompt_run,
                ),
                agents=reports,
            )
        finally:
            cleanup = []
            for run_path in reversed(run_paths):
                try:
                    cleanup.append(stop_run(run_path).get("cleanup"))
                except Exception:
                    cleanup.append("failed_requires_scoped_follow_up")
            if group_id is not None:
                deleted = provider.delete(f"/api/v1/groups/{group_id}")
                report["group_cleanup"] = deleted.status_code == 200
            report["agent_cleanup"] = cleanup
            write_json(work / "qualification.json", report)
    _require(all(c == "stopped_owned_identity" for c in cleanup), "Real-agent cleanup failed")
    _require(report.get("group_cleanup") is True, "Owned CCCC Group cleanup failed")
    return report


def main() -> None:
    """Run explicit installed-wheel qualification with secret-safe diagnostics."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--work-root", required=True, type=Path)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--env-file", required=True, type=Path)
    parser.add_argument("--case", choices=("cloud-api", "self-hosted"), default="cloud-api")
    parser.add_argument("--client", choices=("claude", "codex", "kimi"), default="claude")
    parser.add_argument("--agent-mode", choices=("headless", "web"), default="headless")
    parser.add_argument("--model", required=True)
    parser.add_argument("--mode", choices=("chat", "mail"), default="chat")
    parser.add_argument("--timeout", type=float, default=300)
    arguments = parser.parse_args()
    if arguments.mode == "mail" and arguments.agent_mode != "headless":
        parser.error("The Mail smoke requires headless readiness checks.")
    os.umask(0o077)
    try:
        print(json.dumps(qualify(arguments), indent=2))
    except Exception as exc:
        # Native diagnostics may include provider input. Keep them in private run
        # artifacts; only the fixed error class is emitted by this driver.
        if arguments.work_root.is_dir():
            diagnostic = arguments.work_root / "driver-error.txt"
            diagnostic.write_text(traceback.format_exc())
            diagnostic.chmod(0o600)
        print(
            json.dumps(
                {
                    "result": "failed",
                    "error_type": type(exc).__name__,
                    "private_report": str(arguments.work_root / "qualification.json"),
                }
            ),
            file=sys.stderr,
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
