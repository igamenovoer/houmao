"""Qualify CCCC chat with two real fixture-launched coding agents.

Use the installed Houmao and houmao-cccc entry points. Model credentials and native output remain in private runs.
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
import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import shutil
import socket
import subprocess
from typing import Any
import uuid


class SmokeError(RuntimeError):
    """Report a safe qualification failure without native diagnostic contents."""


def _require(value: bool, message: str) -> None:
    """Reject a failed contract without echoing credentials or provider responses."""

    if not value:
        raise SmokeError(message)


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
    """Read the exact native notice from the selected Kimi main journal."""

    run = json.loads((run_path / "run.json").read_text())
    manifest = json.loads(Path(run["identity"]["manifest_path"]).read_text())
    if run["configuration"]["mode"] == "headless":
        matches = list((run_path / "runtime/homes").rglob("agents/main/wire.jsonl"))
        _require(len(matches) == 1, "Expected one main fixture journal")
        journal = matches[0].resolve()
    else:
        journal = Path(manifest["backend_state"]["evidence_path"]).resolve()
    _require(
        journal.is_relative_to(run_path.resolve())
        and journal.parts[-3:] == ("agents", "main", "wire.jsonl"),
        "Kimi did not select the fixture's main native journal",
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
            "the following CLI command with a shell tool. Redirect its JSON to cccc-consume.json in your starting workspace. Inspect only messages[0].event_ref with jq, then author "
            "a Mail reply using the returned messages[0].event_ref and the reply command prefix "
            "below. Add --event-ref with that returned handle and --text containing exactly the "
            f"marker {marker}. Redirect the reply output to cccc-mail-reply.json. Do not use chat reply or read another batch.\nREAD: "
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
        detail = (workdir / "cccc-detail.json").read_text()
        ack = (workdir / "cccc-ack.json").read_text()
        event_id = observed["sent"]["id"]
        text = observed["sent"]["data"]["text"]
        checksum = md5(text.encode(), usedforsecurity=False).hexdigest()
        selected = next((row for row in inbox["messages"] if row.get("body_md5") == checksum), {})
        opened = (
            json.loads(detail)
            if detail.lstrip().startswith("{")
            else {
                "handle": selected.get("handle"),
                "body": detail.removesuffix("\n"),
                "body_md5": md5(
                    detail.removesuffix("\n").encode(), usedforsecurity=False
                ).hexdigest(),
            }
        )
        acknowledgment = (
            json.loads(ack)
            if ack.lstrip().startswith("{")
            else dict(row.strip().split(None, 1) for row in ack.splitlines() if row.strip())
        )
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
        if run["configuration"]["client"] == "kimi":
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


@dataclass
class Team:
    """Keep test-only handles for independently launched manager fixtures."""

    paths: list[Path]
    clients: list[Any]
    stock: Any
    group: dict[str, Any]
    cli: Path
    timeout: float

    def prompt(self, i: int, prompt: str) -> None:
        """Ask a real managed agent for one turn with a finite timeout."""
        from fixturelib.launch import prompt_run

        prompt_run(self.paths[i], prompt=prompt, timeout=self.timeout)

    def history(self) -> dict[str, Any]:
        """Inspect native ancestry outside the clients."""
        actor = self.group["actors"][0]["id"]
        return asyncio.run(
            self.stock.native.call(
                "message_history",
                dict(group_id=self.group["group_id"], actor_id=actor, by=actor, limit=100),
            )
        )


def _gateway_ready(endpoint: str) -> bool:
    """Wait for the isolated listener without forwarding credentials."""
    import httpx

    try:
        return httpx.get(endpoint + "/v1/cccc/identity", trust_env=False).status_code == 200
    except httpx.HTTPError:
        return False


@contextmanager
def live_team(arguments: argparse.Namespace, actor_ids: list[str], role: str) -> Iterator[Team]:
    """Provision private stock CCCC and managed agents on fresh tmux servers."""
    from houmao_cccc.service_operator import write_private, AdminClient
    from houmao_cccc.client_keys import generate_key, prepare_credential
    from houmao_cccc.service_protocol import actions_for

    os.umask(0o077)
    for key in ("TMUX", "TMUX_PANE", "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL_OPENAI"):
        os.environ.pop(key, None)
    source = Path(__file__).resolve().parents[3]
    work = arguments.run_root.expanduser().resolve()
    _require(
        not work.is_relative_to(source) or work.is_relative_to(source / "tmp"),
        "Use private test state",
    )
    work.mkdir(parents=True, mode=0o700)
    sys.path[:0] = [
        str(source / "scripts/agents/test-fixtures"),
        str(source / "tests/integration/cccc"),
    ]
    from fixturelib.config import resolve_config
    from fixturelib.launch import launch_run, manager_gateway, stop_run, run_environment
    from fixturelib.prepare import load_run, prepare_run, manager_call
    from stock_fixture import StockProvider

    cli = Path(sys.prefix) / "bin/houmao-mgr"
    _require(cli.is_file(), "Installed manager is missing")
    options: dict[str, Any] = {}
    if arguments.client == "kimi" and arguments.model == "deepseek-flash":
        options.update(
            context_window=1048576,
            max_output_tokens=393216,
            capabilities=["image_in", "thinking", "tool_use"],
            reasoning_key="reasoning_content",
            reasoning_effort="low",
            support_efforts=["low", "high", "max"],
        )
    config = resolve_config(
        case=arguments.case,
        client=arguments.client,
        mode=arguments.agent_mode,
        model=arguments.model,
        env_file=arguments.env_file.resolve(),
        process_env={},
        **options,
    )
    root = source / "tmp/cccc-stock"
    root.mkdir(exist_ok=True, parents=True)
    stock = StockProvider(arguments.binary, root)
    service = None
    sockets: list[Path] = []
    paths: list[Path] = []
    clients: list[Any] = []
    cleanup = []
    role_path = work / "role.md"
    role_path.write_text(role + f"\nThe installed CLI is {cli}.\n")
    try:
        stock.start()
        native = stock.native
        group_id = asyncio.run(native.call("group_create", {"title": "Live Houmao qualification"}))[
            "group"
        ]["group_id"]
        for actor in actor_ids:
            asyncio.run(
                native.call(
                    "actor_add",
                    dict(
                        group_id=group_id,
                        actor_id=actor,
                        runtime="custom",
                        enabled=False,
                        command=[],
                        by="user",
                    ),
                )
            )
        group = asyncio.run(native.call("group_show", {"group_id": group_id}))["group"]
        generations = {a["id"]: a["generation"] for a in group["actors"]}
        bindings = [
            dict(
                binding_id=a,
                agent_id="cccc-smoke-" + uuid.uuid4().hex,
                group_id=group_id,
                actor_id=a,
                actor_generation=generations[a],
                group_generation=group["generation"],
            )
            for a in actor_ids
        ]
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        endpoint = f"http://127.0.0.1:{port}"
        service_path = work / "gateway.yaml"
        import yaml

        service_path.write_text(
            yaml.safe_dump(
                dict(port=port, cccc_home=str(stock.home), state_dir=str(work / "state"))
            )
        )
        service_path.chmod(0o600)
        with (work / "service.log").open("w") as output:
            service = subprocess.Popen(
                [str(cli.with_name("houmao-cccc-gateway")), "--config", str(service_path)],
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        snapshot_path = work / "state/service.json"
        _wait(
            lambda: snapshot_path.exists() or service.poll() is not None,
            30,
            "Gateway startup timed out",
        )
        _require(service.poll() is None, "Private gateway exited")
        snapshot = json.loads(snapshot_path.read_text())
        service_id = snapshot["service_id"]
        service_pin = snapshot["service_public_key"]
        admin = AdminClient(endpoint, service_id, service_pin)
        try:
            _wait(lambda: _gateway_ready(endpoint), 30, "Gateway listener timed out")
            for binding in bindings:
                revision = admin.request("GET", "/status")["revision"]
                admin.request("POST", "/bindings", binding, expected_revision=revision)
                actor = binding["actor_id"]
                signer = work / (actor + "-signer.json")
                generated = generate_key(signer)
                revision = admin.request("GET", "/status")["revision"]
                result = admin.request(
                    "POST",
                    "/clients",
                    dict(
                        enrollment_id=actor,
                        principal_id=actor,
                        client_type="managed",
                        binding_id=binding["binding_id"],
                        public_key=generated["public_key"],
                        actions=sorted(actions_for("managed")),
                    ),
                    expected_revision=revision,
                )
                prepare_credential(
                    signer,
                    result["descriptor"],
                    endpoint=endpoint,
                    service_id=service_id,
                    service_public_key=service_pin,
                    binding_id=binding["binding_id"],
                    output=work / (actor + ".json"),
                )
        finally:
            admin.close()
        for binding in bindings:
            _require(service.poll() is None, "Private gateway exited")
            prepared = prepare_run(
                config,
                run_root=work / "runs",
                prompt_file=role_path,
                tmux_server="new",
                executable=shutil.which(arguments.client),
            )
            run = Path(prepared["run_dir"])
            # Keep even transient tmux sockets inside the selected private run.
            address = work / ("tmux-" + uuid.uuid4().hex[:10])
            if len(os.fsencode(address)) >= 104 or address.exists():
                raise SmokeError("Select a shorter, fresh run root for private tmux sockets")
            subprocess.run(
                [
                    "tmux",
                    "-f",
                    "/dev/null",
                    "-S",
                    str(address),
                    "new-session",
                    "-d",
                    "-s",
                    "fixture-anchor",
                    "sleep 86400",
                ],
                check=True,
            )
            sockets.append(address)
            metadata = load_run(run)
            manager_call(
                Path(metadata["project_dir"]),
                [
                    "profile",
                    "set",
                    "--name",
                    "fixture-agent",
                    "--tmux-server",
                    "socket",
                    "--tmux-socket-path",
                    str(address),
                ],
                env=run_environment(metadata),
            )
            paths.append(run)
            selection = run / "plugins.json"
            write_private(
                selection,
                {
                    "schema_version": 1,
                    "gateway": {
                        "plugins": {
                            "cccc": {
                                "implementation": "cccc",
                                "credential_ref": {
                                    "file": str(work / (binding["actor_id"] + ".json"))
                                },
                                "config": {
                                    **{k: v for k, v in binding.items() if k != "agent_id"},
                                    "endpoint": endpoint,
                                    "service_id": service_id,
                                    "delivery": {"transport": "push", "push_policy": "asap"},
                                },
                            }
                        }
                    },
                },
            )
            launch_run(
                run,
                agent_id=binding["agent_id"],
                plugins_config=selection,
                timeout=arguments.timeout,
            )
            client = manager_gateway(load_run(run))
            clients.append(client)
            _wait(
                lambda: (
                    client.request_plugin_json("GET", "/v1/plugins/cccc/binding").get("connection")
                    == "connected"
                ),
                60,
                "Plugin did not acquire its lease",
            )
            print("Connected " + binding["actor_id"], flush=True)
        yield Team(paths, clients, stock, group, cli, arguments.timeout)
    finally:
        for run in reversed(paths):
            try:
                cleanup.append(stop_run(run).get("cleanup"))
            except Exception:
                cleanup.append("failed_requires_scoped_follow_up")
        for address in sockets:
            subprocess.run(
                ["tmux", "-S", str(address), "kill-session", "-t", "=fixture-anchor"],
                capture_output=True,
                check=False,
            )
        if service is not None:
            service.terminate()
            try:
                service.wait(timeout=15)
            except subprocess.TimeoutExpired:
                service.kill()
                service.wait(timeout=5)
        stock.stop()
        write_private(
            work / "cleanup.json",
            {"agents": cleanup, "daemon_stopped": True, "service_stopped": True},
        )
        if sys.exc_info()[0] is None:
            _require(
                all(c == "stopped_owned_identity" for c in cleanup), "Check owned agent cleanup"
            )


def qualify(arguments: argparse.Namespace) -> dict[str, Any]:
    """Exercise real managed clients using their own command tools."""
    role = (
        "You are a coding agent in a local CCCC test. Perform requested local commands. "
        "On each unread CCCC chat notice, use houmao-mgr --print-json agents self chat --instance cccc "
        "with a shell tool. Pass --print-json before agents in EVERY invocation. Redirect the actual inbox output to cccc-inbox.json, inspect it, then "
        "run get-body HANDLE > cccc-detail.json and inspect it. Use mark-read HANDLE > cccc-ack.json "
        "and reply HANDLE --text MARKER if the message requests the marker. Use the actual handle "
        "and exact requested marker. Save these files in your starting directory. "
        "For ordinary send messages only acknowledge them, never reply. "
        "A CCCC Mail notice does not ask you to read Mail yet. Finish without calling tools "
        "until explicitly asked to consume Mail. Never inspect credentials or use native CCCC."
    )
    report: dict[str, Any] = {
        "model": arguments.model,
        "client": arguments.client,
        "plugin_version": importlib.metadata.version("houmao-cccc"),
    }
    with live_team(arguments, ["sender", "receiver"], role) as team:
        from fixturelib.launch import prompt_run

        for mode in ("chat", "mail"):
            if mode == "mail":
                _wait(
                    lambda: all(c.status().active_execution != "running" for c in team.clients),
                    arguments.timeout,
                    "Agents still busy",
                )
            report[mode] = _exchange(
                mode,
                team.cli,
                team.clients,
                team.history,
                team.paths,
                "cccc-real-" + uuid.uuid4().hex,
                arguments.timeout,
                prompt_run,
            )
            print("Passed " + mode, flush=True)
            (arguments.run_root / "qualification.json").write_text(json.dumps(report, indent=2))
    return report


def parser() -> argparse.ArgumentParser:
    """Require explicit fixture, stock executable and credential inputs."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-root", required=True, type=Path)
    p.add_argument("--binary", required=True, type=Path)
    p.add_argument("--env-file", required=True, type=Path)
    p.add_argument("--case", choices=("cloud-api", "self-hosted"), default="cloud-api")
    p.add_argument("--client", choices=("claude", "codex", "kimi"), default="kimi")
    p.add_argument("--agent-mode", choices=("headless", "web"), default="headless")
    p.add_argument("--model", required=True)
    p.add_argument("--timeout", type=float, default=300)
    return p


def main() -> None:
    """Report safe qualification outcomes without credentials or native output."""
    arguments = parser().parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/agents/test-fixtures"))
    try:
        print(json.dumps(qualify(arguments), indent=2))
    except Exception as exc:
        if arguments.run_root.is_dir() and (arguments.run_root / "cleanup.json").is_file():
            (arguments.run_root / "driver-error.txt").write_text(traceback.format_exc())
        print(type(exc).__name__, file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
