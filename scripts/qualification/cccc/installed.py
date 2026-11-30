"""Qualify installed CCCC plugin wheels against an explicitly selected real service.

Preparation can download dependencies. Qualification installs from the selected
wheelhouse only and copies its utility runner outside the source checkout.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hashlib
import http.client
import importlib.metadata
import importlib.util
import json
import os
import re
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
import time
import traceback
from types import ModuleType
from typing import Any
from urllib.parse import urlencode
from urllib.parse import urlsplit
import uuid


class QualificationError(RuntimeError):
    """Describe a safe setup or observed-contract failure."""


def _support(path: Path) -> ModuleType:
    """Load an explicit qualification utility, never production source by import path."""

    spec = importlib.util.spec_from_file_location("cccc_installed_support", path)
    if spec is None or spec.loader is None:
        raise QualificationError("Qualification support utility is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _require(value: bool, message: str) -> None:
    """Fail without printing service responses, credentials, or message bodies."""

    if not value:
        raise QualificationError(message)


def _root(path: Path, source: Path) -> Path:
    """Require credential-bearing environments and runs outside the checkout."""

    resolved = path.resolve()
    _require(
        not resolved.is_relative_to(source), "Qualification state must be outside the checkout"
    )
    resolved.mkdir(parents=True, exist_ok=True, mode=0o700)
    return resolved


def _wheels(wheelhouse: Path) -> list[Path]:
    """Require one wheel for each independently installed artifact."""

    result = []
    for pattern in (
        "houmao-*.whl",
        "houmao_cccc-*.whl",
        "houmao_gateway_qualification_fixtures-*.whl",
    ):
        selected = sorted(wheelhouse.glob(pattern))
        _require(len(selected) == 1, "Setup requires exactly one wheel matching " + pattern)
        result.append(selected[0])
    return result


def prepare(source: Path, wheelhouse: Path) -> dict[str, object]:
    """Build independently installable artifacts and prepare their dependency wheelhouse."""

    support = _support(source / "scripts/qualification/gateway-plugins/qualify.py")
    environment = support._clean_environment()
    log = wheelhouse / "prepare.log"
    for project in (
        source,
        source / "packages/houmao-cccc",
        source / "tests/fixtures/gateway-plugins/fixture-package",
    ):
        support._run(
            [sys.executable, "-m", "build", "--wheel", "--outdir", str(wheelhouse), str(project)],
            cwd=wheelhouse,
            env=environment,
            log=log,
        )
    support._run(
        [
            sys.executable,
            "-m",
            "pip",
            "download",
            "--only-binary=:all:",
            "--dest",
            str(wheelhouse),
            *(str(wheel) for wheel in _wheels(wheelhouse)),
        ],
        cwd=wheelhouse,
        env=environment,
        log=log,
    )
    return {
        "result": "passed",
        "action": "prepare",
        "wheel_count": len(list(wheelhouse.glob("*.whl"))),
    }


def _offline_help(work: Path, *, optional: bool) -> None:
    """Run the installed manager from an empty directory with a fresh home and no agent."""

    cwd = work / "empty"
    home = work / "help-home"
    cwd.mkdir(exist_ok=True)
    home.mkdir(exist_ok=True)
    manager = work / "venv/bin/houmao-mgr"
    env = {"PATH": str(manager.parent), "HOME": str(home), "PYTHONNOUSERSITE": "1"}
    cases = {
        "agents single work submit": "--text",
        "agents self state": "state",
        "agents self": "chat" if optional else "Install houmao-cccc",
    }
    if optional:
        cases.update(
            {
                "agents self chat send": "--request-reply",
                "agents self chat reply": "HANDLE",
                "agents self chat get-body": "UTF-8",
                "agents self cccc-mail consume": "cursor",
                "agents self operations reconcile": "OPERATION_ID",
            }
        )
    for route, expected in cases.items():
        result = subprocess.run(
            [str(manager), *route.split(), "--help"],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        _require(
            result.returncode == 0 and expected in result.stdout and not result.stderr,
            "Offline installed help failed for " + route,
        )


def qualify(
    source: Path,
    wheelhouse: Path,
    work: Path,
    endpoint: str,
    *,
    mail_recovery: bool = False,
    interfaces: bool = False,
) -> dict[str, object]:
    """Install wheels offline and execute the copied runner with isolated import paths."""

    support_path = source / "scripts/qualification/gateway-plugins/qualify.py"
    support = _support(support_path)
    artifacts = [
        {"filename": wheel.name, "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest()}
        for wheel in _wheels(wheelhouse)
    ]
    _require(not (work / "venv").exists(), "Setup requires a fresh external work root")
    real_tmux = shutil.which("tmux")
    _require(real_tmux is not None, "Setup requires a real tmux executable")
    environment = support._clean_environment()
    log = work / "operations.log"
    support._run(
        [sys.executable, "-m", "venv", str(work / "venv")], cwd=work, env=environment, log=log
    )
    python = work / "venv/bin/python"
    install = [
        str(python),
        "-m",
        "pip",
        "--isolated",
        "install",
        "--no-index",
        "--find-links",
        str(wheelhouse),
    ]
    support._run([*install, "Houmao"], cwd=work, env=environment, log=log)
    _offline_help(work, optional=False)
    support._run(
        [*install, "houmao-cccc", "houmao-gateway-qualification-fixtures"],
        cwd=work,
        env=environment,
        log=log,
    )
    _offline_help(work, optional=True)
    runner = work / "installed_runner.py"
    shutil.copyfile(Path(__file__).resolve(), runner)
    shutil.copyfile(support_path, work / "gateway_support.py")
    environment["PATH"] = str(work / "venv/bin") + os.pathsep + environment.get("PATH", "")
    support._bind_fixture_tmux_executable(work, str(real_tmux))
    environment["HOUMAO_PLUGIN_FIXTURE_REAL_TMUX"] = str(real_tmux)
    environment["HOUMAO_GLOBAL_REGISTRY_DIR"] = str(work / "registry")
    environment["XDG_CONFIG_HOME"] = str(work / "config")
    with tempfile.TemporaryDirectory(prefix="hcc-", dir="/tmp") as socket_root:
        environment["TMUX_TMPDIR"] = socket_root
        support._prepare_isolated_socket(socket_root)
        try:
            support._run(
                [
                    str(python),
                    "-I",
                    str(runner),
                    "installed-mail-run" if mail_recovery else "installed-run",
                    *(["--interfaces"] if interfaces else []),
                    "--source-root",
                    str(source),
                    "--work-root",
                    str(work),
                    "--endpoint",
                    endpoint,
                ],
                cwd=work,
                env=environment,
                log=log,
            )
        finally:
            support._cleanup_isolated_tmux(python, cwd=work, environment=environment)
    result = json.loads((work / "qualification.json").read_text())
    result["artifacts"] = artifacts
    result["environment"] = {
        "python": str(python),
        "cli": str(work / "venv/bin/houmao-cccc"),
        "retained": True,
    }
    (work / "qualification.json").write_text(json.dumps(result, indent=2) + "\n")
    return dict(result)


def _provider_result(response: Any) -> dict[str, Any]:
    """Extract provider setup results without echoing private grant material."""

    _require(response.status_code == 200, "Provider setup request failed")
    document = response.json()
    _require(document.get("ok") is True, "Provider setup envelope failed")
    return dict(document["result"])


def _body_snapshot(support: ModuleType, controller: Any) -> tuple[str, object]:
    """Read the live owned pane PID and persisted native conversation identifier."""

    document = json.loads(controller.manifest_path.read_text())
    pane = document["agent_launch_authority"]["primary_pane_id"]
    process = support._tmux_server().checked_command(
        ["display-message", "-p", "-t", pane, "#{pane_pid}"],
    )
    return process.stdout.strip(), document["backend_state"]["session_id"]


def _invocations(root: Path) -> int:
    """Count native body launches without retaining the dispatched text."""

    path = root / "invocations"
    return int(path.read_text()) if path.exists() else 0


def _cleanup_runtime(support: ModuleType, controller: Any) -> None:
    """Clean only recorded owned test processes, including already-replaced bodies."""

    instance = controller.gateway_root / "run/current-instance.json"
    pid: int | None = None
    if instance.exists():
        document = json.loads(instance.read_text())
        if type(document.get("pid")) is int:
            pid = document["pid"]
    try:
        controller.stop(force_cleanup=True)
    except Exception:
        pass
    server = support._tmux_server()
    server.command(["kill-session", "-t", f"={controller.tmux_session_name}"])
    if pid is not None and support._process_alive(pid):
        try:
            command = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except FileNotFoundError:
            command = []
        _require(
            not support._process_alive(pid)
            or (
                b"houmao.agents.realm_controller.gateway_service" in command
                and os.fsencode(controller.gateway_root) in command
            ),
            "Cleanup refused a process outside the owned gateway identity",
        )
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + 5
        while support._process_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        if support._process_alive(pid):
            os.kill(pid, signal.SIGKILL)
        support._wait(lambda: not support._process_alive(pid), "Owned gateway survived cleanup")
    _require(
        controller.tmux_session_name not in server.list_sessions(allow_missing_server=True),
        "Owned body session survived cleanup",
    )


def _record_live_gateway(
    support: ModuleType,
    controller: Any,
    gateway: dict[str, Any],
) -> None:
    """Bind fresh clients to the live listener and its current owner generation."""

    state = controller.gateway_status()
    _require(
        state.gateway_host == ("0.0.0.0" if gateway.get("seeded_admin") else "127.0.0.1")
        and state.gateway_port is not None,
        "Gateway did not publish the expected resolved listener",
    )
    gateway["url"] = f"http://127.0.0.1:{state.gateway_port}"
    support._bind_self(gateway["url"], controller, save=gateway["root"] / "self-binding.json")
    if gateway.get("seeded_admin"):
        support._bind_admin(gateway["url"], controller)


def _recover_fixture_gateway(
    support: ModuleType,
    peer: dict[str, Any],
    controller: Any,
    *,
    while_dead: Callable[[], None] | None = None,
) -> None:
    """Terminate only this fixture's gateway and recover its original body and registration."""
    support._wait(
        lambda: support._ready(peer["url"]), "Original body was not idle before the crash"
    )
    from houmao.agents.realm_controller.gateway_access_runtime import gateway_access_for_manifest

    snapshot = _body_snapshot(support, controller)
    original_key = gateway_access_for_manifest(controller.manifest_path).require_self_registration()
    original_pane = json.loads(controller.manifest_path.read_text())["agent_launch_authority"][
        "primary_pane_id"
    ]
    pane_identity = [
        "display-message",
        "-p",
        "-t",
        original_pane,
        "#{session_id}:#{window_id}:#{pane_id}",
    ]
    original_surface = support._tmux_server().checked_command(pane_identity).stdout.strip()
    manifest = json.loads(controller.manifest_path.read_text())
    generation = manifest["registry_generation_id"]
    current = json.loads((controller.gateway_root / "run/current-instance.json").read_text())
    pid = current["pid"]
    command = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    _require(
        b"houmao.agents.realm_controller.gateway_service" in command
        and os.fsencode(controller.gateway_root) in command,
        "Gateway process identity differs from the fixture",
    )
    os.kill(pid, signal.SIGTERM)
    support._wait(lambda: not support._process_alive(pid), "Owned gateway remained live")
    if while_dead is not None:
        while_dead()
    os.environ["HOUMAO_PLUGIN_FIXTURE_CONTROL"] = str(peer["root"] / "control.json")
    recovered = controller.relaunch()
    _require(recovered.status == "ok", "Original fixture gateway failed to relaunch")
    _record_live_gateway(support, controller, peer)
    support._wait(
        lambda: (
            support._request(peer["url"], "/v1/plugins/cccc/binding")[1].get("connection")
            == "connected"
        ),
        "Original CCCC registration did not reconnect",
        seconds=70,
    )
    _require(
        json.loads(controller.manifest_path.read_text())["registry_generation_id"] == generation,
        "Gateway relaunch rotated generation after provider/body verification",
    )
    current = json.loads(controller.manifest_path.read_text())
    recovered_key = gateway_access_for_manifest(
        controller.manifest_path
    ).require_self_registration()
    binding = support._request(peer["url"], "/v1/plugins/cccc/binding")[1]
    _require(
        recovered_key == original_key
        and all(
            binding[field] == peer["binding"][field]
            for field in ("binding_id", "actor_id", "actor_generation", "group_id")
        )
        and current["agent_launch_authority"]["primary_pane_id"] == original_pane
        and support._tmux_server().checked_command(pane_identity).stdout.strip()
        == original_surface,
        "Gateway recovery changed the managed registration or original native pane",
    )
    recovered_body = _body_snapshot(support, controller)
    # A notice that arrived while the gateway was down may immediately respawn the owned headless pane for its next turn.
    _require(
        recovered_body[1] == snapshot[1]
        and (while_dead is not None or recovered_body[0] == snapshot[0]),
        "Gateway relaunch replaced the native body or conversation",
    )


def _manager_output(
    work: Path, peer: dict[str, Any], args: list[str], style: str = "--print-json"
) -> bytes:
    """Run one installed managed leaf with its peer's original owner and manifest."""
    env = dict(
        os.environ, HOUMAO_MANIFEST_PATH=str(peer["manifest"]), HOUMAO_AGENT_ID=peer["agent_id"]
    )
    result = subprocess.run(
        [str(work / "venv/bin/houmao-mgr"), style, "agents", "self", *args],
        cwd=peer["root"] / "workspace",
        env=env,
        capture_output=True,
        timeout=45,
    )
    if result.returncode:
        fields = {}
        try:
            response = json.loads(result.stderr)
            if isinstance(response, dict) and isinstance(response.get("error"), dict):
                fields = response["error"]
        except (ValueError, UnicodeDecodeError):
            pass
        code = fields.get("code")
        operation = fields.get("operation")
        safe_code = (
            code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,64}", code) else "unavailable"
        )
        safe_op = (
            operation
            if isinstance(operation, str)
            and re.fullmatch(r"(?:chat|cccc-mail|operations)\.[a-z-]{1,24}", operation)
            else args[0]
        )
        raise QualificationError(
            f"Managed {safe_op} exited with status {result.returncode} ({safe_code})"
        )
    return result.stdout


def _managed(work: Path, peer: dict[str, Any], family: str, *args: str) -> dict[str, Any]:
    """Select the independently installed CCCC instance and decode its public result."""
    return dict(json.loads(_manager_output(work, peer, [family, "--instance", "cccc", *args])))


def _native_read(peer: dict[str, Any], operation: str, args: dict[str, Any]) -> dict[str, Any]:
    """Inspect native retained facts with the same fixture Actor's explicit grant."""
    import httpx

    _require(
        operation in {"chat.history", "chat.deliveries", "binding"}, "Unknown investigative read"
    )
    profile = json.loads((peer["root"] / "actor-credential.json").read_text())
    with httpx.Client(base_url=profile["endpoint"], trust_env=False, timeout=25) as client:
        response = client.post(
            "/api/v1/external-receiver/v2/rpc",
            headers={"Authorization": "Bearer " + profile["token"]},
            json={"operation": operation, "arguments": args},
        )
        return _provider_result(response)


def _written(peer: dict[str, Any], receipt: dict[str, Any]) -> dict[str, Any]:
    """Resolve an attested local receipt against the corresponding native write metadata."""
    _require(receipt.get("status") == "stored", "Gateway did not confirm the write")
    rows = _native_read(peer, "chat.history", {"limit": 100})["messages"]
    binding = json.loads((peer["root"] / "actor-credential.json").read_text())
    keys = {
        f"external:{binding['actor_generation']}:{op}:{receipt['operation_id']}"
        for op in ("mail.send", "mail.reply", "chat.send", "chat.reply")
    }
    matches = [
        row
        for row in rows
        if row["by"] == binding["actor_id"] and row["data"].get("client_id") in keys
    ]
    _require(len(matches) == 1, "Native write lookup did not find exactly one original event")
    return matches[0]


def _send(
    work: Path, sender: dict[str, Any], text: str = "Synthetic admission qualification"
) -> dict[str, Any]:
    """Retain the managed write receipt and independently resolve its native event."""
    receipt = _managed(work, sender, "chat", "send", "--to", "receiver", "--text", text)
    native = _written(sender, receipt)
    return {**native, "handle": receipt["handle"], "operation_id": receipt["operation_id"]}


def _receipt(
    support: ModuleType,
    sender: dict[str, Any],
    event_ref: str,
    states: set[str],
    *,
    seconds: float = 25,
    notice: bool = False,
    inbox_state: str | None = None,
) -> dict[str, Any]:
    """Wait for one authoritative recipient attempt in an explicit terminal state."""

    result: dict[str, Any] = {}
    observed: list[str] = []

    def settled() -> bool:
        """Inspect receipts through the sender-scoped non-consuming route."""

        document = _native_read(sender, "chat.deliveries", {"event_id": event_ref, "limit": 100})
        observed.clear()
        for row in document["deliveries"]:
            if row.get("actor_id") != "receiver" or (row.get("record_kind") == "notice") != notice:
                continue
            state = row.get("notice", {}).get("outcome") if notice else row.get("state")
            observed.append(str(state)[:32])
            if state in states and (inbox_state is None or row.get("inbox_state") == inbox_state):
                result.update(row)
                return True
        return False

    try:
        support._wait(
            settled, "Authoritative recipient attempt did not settle as expected", seconds=seconds
        )
    except RuntimeError:
        safe_states = [
            state
            for state in observed
            if state
            in {
                "pending",
                "offered",
                "staged",
                "started",
                "deferred",
                "accepted",
                "refused",
                "failed",
                "uncertain",
                "direct_read",
                "gateway_tool_retrieved",
                "gateway_tool_read",
            }
        ]
        raise QualificationError(
            "Authoritative receipt outcome mismatch; expected="
            + ",".join(sorted(states))
            + "; observed="
            + ",".join(safe_states)
        ) from None
    return result


def _refuse_inbox_notice(profile: Path, binding_id: str) -> str:
    """Record one synthetic native refusal for a real provider notice decision."""

    import httpx

    credential = json.loads(profile.read_text())
    with httpx.Client(
        base_url=credential["endpoint"],
        headers={"Authorization": "Bearer " + credential["token"]},
        trust_env=False,
    ) as recipient:

        def rpc(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            """Use the recipient's existing grant on the v2 compatibility interface."""

            return _provider_result(
                recipient.post(
                    "/api/v1/external-receiver/v2/rpc",
                    json={"operation": operation, "arguments": arguments},
                )
            )

        tag = hashlib.sha256(binding_id.encode()).hexdigest()
        lease = rpc(
            "lease.acquire",
            {
                "transport": "pull",
                "receiver": "gateway",
                "chat_contract": "inbox_notices_v1",
                "binding_tag": tag,
            },
        )
        scope = {field: lease[field] for field in ("lease_id", "lease_generation")}
        try:
            bound = {**scope, "binding_tag": tag}
            snapshot = rpc("chat.inbox.status", bound)
            _require(
                snapshot["unread_count"] == 1,
                "Refusal fixture did not isolate the expected unread event",
            )
            dispatch_id = uuid.uuid4().hex
            started = rpc(
                "chat.notice.start",
                {**bound, "dispatch_id": dispatch_id, "watermark": snapshot["watermark"]},
            )
            _require(started["outcome"] == "started", "Refusal fixture did not start")
            rpc(
                "chat.notice.settle",
                {**bound, "dispatch_id": dispatch_id, "outcome": "refused", "retryable": True},
            )
            return dispatch_id
        finally:
            rpc("lease.release", scope)


def _qualify_receipt_discovery(
    support: ModuleType,
    work: Path,
    sender: dict[str, Any],
    receiver: dict[str, Any],
    direct: Callable[..., dict[str, Any]],
) -> int:
    """Exercise each installed receipt selector against the same two attempts."""

    root = receiver["root"]
    baseline = _invocations(root)
    print(json.dumps({"qualification_stage": "installed-receipt-discovery"}), flush=True)
    url = receiver["url"]
    admin = support._ADMIN_CLIENTS[url]
    selection = {"expected_binding_id": receiver["binding"]["binding_id"]}
    status, _ = support._request(
        url, "/v1/plugins/cccc/connection/disconnect", selection, client=admin
    )
    _require(status == 200, "Receipt setup did not release gateway intake")
    event = _send(work, sender, "Synthetic receipt retry")
    _receipt(support, sender, event["id"], {"pending"}, inbox_state="available_unread")
    refused_id = _refuse_inbox_notice(
        root / "actor-credential.json", receiver["binding"]["binding_id"]
    )
    retry_status, retry = support._request(
        sender["url"],
        "/v1/plugins/cccc/chat/retry",
        {
            "expected_binding_id": sender["binding"]["binding_id"],
            "handle": event["handle"],
            "actor_ids": ["receiver"],
        },
    )
    _require(
        retry_status == 200 and retry["event"]["id"] == event["id"],
        "Operator redelivery wrote a new event",
    )
    status, _ = support._request(
        url, "/v1/plugins/cccc/connection/connect", selection, client=admin
    )
    _require(status == 200, "Receipt setup did not reconnect gateway intake")
    accepted = _receipt(support, sender, event["id"], {"accepted"}, seconds=60, notice=True)
    via_handle = _managed(
        work,
        sender,
        "chat",
        "progress",
        event["handle"],
        "--recipient",
        "receiver",
        "--limit",
        "100",
    )
    via_id = _native_read(sender, "chat.deliveries", {"event_id": event["id"], "limit": 100})
    direct_evidence = direct("chat", "deliveries", "--event-id", event["id"])

    def attempts(document: dict[str, Any]) -> list[tuple[object, ...]]:
        """Compare native attempt IDs, recipients and lifecycle outcomes."""
        return [
            (
                row["attempt_id"],
                row.get("record_kind"),
                row["actor_id"],
                (row.get("notice") or {}).get("outcome"),
            )
            for row in document["deliveries"]
        ]

    _require(
        attempts(via_handle) == attempts(via_id) == attempts(direct_evidence),
        "Managed and native progress differed",
    )
    notice_ids = {
        (item.get("notice") or {}).get("dispatch_id") for item in via_handle["deliveries"]
    }
    _require(
        refused_id in notice_ids and accepted["notice"]["dispatch_id"] in notice_ids,
        "Original refused and accepted notices were not retained",
    )
    limited = _managed(work, sender, "chat", "progress", event["handle"], "--limit", "1")
    _require(
        attempts(limited) == attempts(via_handle)[:1] and limited["has_more"] is True,
        "Bounded progress changed native attempt order",
    )
    group_id = receiver["binding"]["group_id"]
    roster = _managed(work, sender, "chat", "members")
    _require(
        {row["id"] for row in roster["members"]} == {"sender", "receiver"},
        "Managed roster exposed another Group",
    )
    direct("members", "--group", group_id)
    conflict = direct("members", "--group", "different-group", expected_error="group_conflict")
    _require(conflict.get("status") == 409, "Explicit native Group conflict lost its status")
    support._wait(lambda: support._ready(receiver["url"]), "Receipt retry did not finish")
    _require(_invocations(root) == baseline + 1, "Receipt retry did not hand off exactly once")
    _ack_inbox_event(work, receiver, event["id"])
    return baseline + 1


def _message_view(
    work: Path, receiver: dict[str, Any], event_id: str, *, section: str = "inbox"
) -> dict[str, Any]:
    """Match the original native event with its scoped projection and body digest."""
    (event,) = _native_read(receiver, "chat.history", {"event_id": event_id})["messages"]
    digest = hashlib.md5(event["data"]["text"].encode(), usedforsecurity=False).hexdigest()
    page = _managed(work, receiver, "chat", section, "--limit", "100")
    matches = [
        row
        for row in page["messages"]
        if row["timestamp"] == event["ts"]
        and row["sender"] == event["by"]
        and row["body_md5"] == digest
    ]
    _require(
        len(matches) == 1 and "text" not in matches[0], "Original preview was absent or ambiguous"
    )
    return matches[0]


def _inbox_handle(work: Path, receiver: dict[str, Any], event_id: str) -> str:
    """Read the scoped handle from an addressed preview."""
    return str(_message_view(work, receiver, event_id)["handle"])


def _open_inbox_event(work: Path, receiver: dict[str, Any], event_id: str) -> tuple[str, str]:
    """Export the complete original text through the installed manager."""
    handle = _inbox_handle(work, receiver, event_id)
    page = _managed(work, receiver, "chat", "get-body", handle)
    _require(
        page["handle"] == handle
        and hashlib.md5(page["body"].encode(), usedforsecurity=False).hexdigest()
        == page["body_md5"],
        "Full-body export changed identity or digest",
    )
    return handle, page["body"]


def _ack_inbox_event(work: Path, receiver: dict[str, Any], event_id: str) -> None:
    """Mark the exact inbox copy read and check its content-free receipt."""
    handle = _inbox_handle(work, receiver, event_id)
    _require(
        _managed(work, receiver, "chat", "mark-read", handle)
        == {"handle": handle, "status": "read"},
        "Read marker changed the target",
    )


@contextmanager
def _hold_fixture_turn(root: Path, stage: str) -> Iterator[None]:
    """Hold the next native fixture turn open until its observations finish."""

    control_path = root / "control.json"
    original = control_path.read_text()
    release = root / f"release-{stage}-turn"
    release.unlink(missing_ok=True)
    control = json.loads(original)
    control_path.write_text(json.dumps({**control, "turn_release_file": str(release)}))
    try:
        yield
    finally:
        control_path.write_text(original)
        release.touch()


def _qualify_gateway_inbox(
    support: ModuleType,
    work: Path,
    sender: dict[str, Any],
    receiver: dict[str, Any],
    policy: str,
    *,
    restart: Any = None,
) -> int:
    """Verify separate preview, body and read operations during a native turn and recovery."""

    stage = "inbox-restart" if restart is not None else f"inbox-{policy}"
    print(json.dumps({"qualification_stage": stage}), flush=True)
    root = receiver["root"]
    baseline = _invocations(root)
    with _hold_fixture_turn(root, stage):
        busy = _send(work, sender, f"Synthetic active turn for {stage}")
        _receipt(support, sender, busy["id"], {"accepted"}, notice=True)
        support._wait(
            lambda: _invocations(root) == baseline + 1, "Native fixture never became busy"
        )
        _ack_inbox_event(work, receiver, busy["id"])
        texts = ["Mixed UTF-8 bytes 🐈 and spaces  \r\n" * 180, f"Later question for {stage}"]
        events = [_send(work, sender, body) for body in texts]
        listing = _managed(work, receiver, "chat", "inbox")
        handles = [row["handle"] for row in listing["messages"]]
        stamps = [row["timestamp"] for row in listing["messages"]]
        digests = [hashlib.md5(text.encode(), usedforsecurity=False).hexdigest() for text in texts]
        _require(
            stamps == [event["ts"] for event in events]
            and [row["body_md5"] for row in listing["messages"]] == digests
            and len(set(handles)) == 2,
            "Busy inbox changed original message order or content",
        )
        late = events[-1]
        _receipt(support, sender, late["id"], {"pending"}, inbox_state="available_unread")
        if restart is None:
            marker = _managed(work, receiver, "chat", "mark-read", handles[1])
            _require(
                marker == _managed(work, receiver, "chat", "mark-read", handles[1])
                and marker["status"] == "read",
                "Repeated marker changed its effect",
            )
        else:
            endpoint = urlsplit(receiver["url"])
            route = "/v1/plugins/cccc/chat/messages/" + handles[1] + "/read"
            prepared = support._SELF_CLIENTS[receiver["url"]]._prepare_request(
                "PUT", route, None, {}
            )
            connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=25)
            try:
                connection.request("PUT", route, headers=dict(prepared.header_items()))
                _receipt(support, sender, late["id"], {"pending"}, inbox_state="available_read")
            finally:
                # Drop the response after independent native evidence confirms the marker committed.
                connection.close()
        _receipt(support, sender, late["id"], {"pending"}, inbox_state="available_read")
        remaining = _managed(work, receiver, "chat", "inbox")["messages"]
        _require(
            [h["body_md5"] for h in remaining] == digests[:1], "Read marker changed another event"
        )
        handle, text = _open_inbox_event(work, receiver, events[0]["id"])
        _require(
            text == texts[0]
            and _manager_output(
                work, receiver, ["chat", "--instance", "cccc", "get-body", handle], "--print-plain"
            )
            == text.encode(),
            "Installed exact body export changed bytes",
        )
        _ack_inbox_event(work, receiver, events[0]["id"])
        _require(
            not _managed(work, receiver, "chat", "inbox")["messages"]
            and not support._ready(receiver["url"])
            and _invocations(root) == baseline + 1,
            "Busy inbox started another native turn",
        )
    support._wait(lambda: support._ready(receiver["url"]), "Native fixture remained busy")
    if restart is not None:
        _recover_fixture_gateway(support, receiver, restart)
        stale = "/v1/plugins/cccc/chat/messages/" + handles[1] + "/body"
        code, error = support._request(receiver["url"], stale)
        _require(
            code == 409 and error["error"]["code"] == "message_handle_stale",
            "Retired listener handle remained usable",
        )
        refreshed = _message_view(work, receiver, late["id"], section="history")["handle"]
        _require(refreshed != handles[1], "Discovery reused a stale handle")
        _require(
            _managed(work, receiver, "chat", "mark-read", refreshed)
            == {"handle": refreshed, "status": "read"},
            "A dropped marker response could not be reconciled after recovery",
        )
        reply = _managed(
            work,
            receiver,
            "chat",
            "reply",
            refreshed,
            "--text",
            "Checked original addressed question",
        )
        _require(
            _written(receiver, reply)["data"]["reply_to"] == late["id"],
            "Refreshed reply lost native ancestry",
        )
        repeated = json.loads(
            _manager_output(work, receiver, ["operations", "reconcile", reply["operation_id"]])
        )
        _require(
            repeated["status"] == "stored"
            and repeated["operation_id"] == reply["operation_id"]
            and _managed(work, receiver, "chat", "get-body", repeated["handle"])["body"]
            == "Checked original addressed question",
            "Original reply was not reconciled",
        )
    return _invocations(root)


def _failure_cases(
    support: ModuleType,
    work: Path,
    sender: dict[str, Any],
    receiver: dict[str, Any],
    controller: Any,
) -> dict[str, bool | str]:
    """Qualify scheduled pull, live push policies, direct intake, and recovery."""

    from houmao.agents.realm_controller.errors import GatewayHttpError
    from houmao.agents.realm_controller.gateway_client import GatewayClient

    prefix = "/v1/plugins/cccc"
    root = receiver["root"]
    control_path = root / "control.json"
    control = json.loads(control_path.read_text())
    support._wait(lambda: support._ready(receiver["url"]), "Recipient did not become ready")
    print(json.dumps({"qualification_stage": "busy-inbox"}), flush=True)
    baseline = _invocations(root)
    with _hold_fixture_turn(root, "busy-inbox"):
        first = _send(work, sender)
        _receipt(support, sender, first["id"], {"accepted"}, notice=True)
        support._wait(lambda: _invocations(root) == baseline + 1, "Busy fixture never started")
        waiting = _send(work, sender)
        _receipt(
            support,
            sender,
            waiting["id"],
            {"pending"},
            inbox_state="available_unread",
        )
        _inbox_handle(work, receiver, waiting["id"])
        _require(_invocations(root) == baseline + 1, "Busy body received competing work")
    _receipt(support, sender, waiting["id"], {"accepted"}, notice=True)
    support._wait(lambda: support._ready(receiver["url"]), "Waiting notice did not finish")
    _require(_invocations(root) == baseline + 2, "Waiting chat notice count differs")
    for stored in (first, waiting):
        _ack_inbox_event(work, receiver, stored["id"])
    _, capabilities = support._request(receiver["url"], prefix + "/capabilities")
    _require(capabilities.get("chat_inbox") is True, "Managed inbox was not qualified")
    _qualify_gateway_inbox(support, work, sender, receiver, "pull")

    print(json.dumps({"qualification_stage": "live-push"}), flush=True)
    url = receiver["url"]
    route = prefix + "/delivery"
    admin = support._ADMIN_CLIENTS[url]
    _, initial = support._request(url, route)
    _require(initial["effective"]["transport"] == "pull", "Receiver did not default to pull")
    try:
        GatewayClient(base_url=url).request_plugin_json(
            "PUT", route, body={"revision": initial["revision"], "settings": initial["desired"]}
        )
    except GatewayHttpError as error:
        _require(error.status_code == 401, "Delivery update authorization changed")
    else:
        raise QualificationError("Unauthorized delivery update passed")

    def update(settings: dict[str, object], revision: int) -> None:
        """Change transport or policy through the exact signed management action."""

        result = admin.request_plugin_json(
            "PUT", route, body={"revision": revision, "settings": settings}
        )
        _require(result["revision"] == revision + 1, "Delivery revision did not advance")
        support._wait(
            lambda: (
                (state := support._request(url, route)[1]).get("transition") == "active"
                and state["effective"]["transport"] == settings["transport"]
                and state["effective"]["push_policy"] == settings.get("push_policy")
            ),
            "Delivery settings did not become effective",
        )

    update({"transport": "push", "push_policy": "asap"}, initial["revision"])
    asap_baseline = _invocations(root)
    for index in range(2):
        stored = _send(work, sender, f"ASAP delivery {index}")
        _receipt(support, sender, stored["id"], {"accepted"}, notice=True)
        support._wait(lambda: support._ready(url), "ASAP notice did not finish")
        _ack_inbox_event(work, receiver, stored["id"])
    _require(_invocations(root) == asap_baseline + 2, "ASAP missed a ready receipt")
    _qualify_gateway_inbox(support, work, sender, receiver, "asap")

    update(
        {"transport": "push", "push_policy": "batch", "quiet_interval": 2.0, "max_wait": 6.0},
        initial["revision"] + 1,
    )
    batch_baseline = _invocations(root)
    batch = [_send(work, sender, f"Timed push delivery {index}") for index in range(2)]
    for stored in batch:
        _receipt(support, sender, stored["id"], {"accepted"}, notice=True)
    support._wait(lambda: support._ready(url), "Timed push notice did not finish")
    _require(_invocations(root) == batch_baseline + 1, "Timed push did not group the burst")
    for stored in batch:
        _ack_inbox_event(work, receiver, stored["id"])
    _qualify_gateway_inbox(support, work, sender, receiver, "batch")

    print(json.dumps({"qualification_stage": "direct-and-reconnect"}), flush=True)
    before_absence = _invocations(root)
    profile = root / "actor-credential.json"

    def direct(*arguments: str, expected_error: str | None = None) -> dict[str, Any]:
        """Use an independent CLI invocation and the explicit selected Actor profile."""

        deadline = time.monotonic() + 50.0
        while True:
            result = subprocess.run(
                [
                    str(work / "venv/bin/houmao-cccc"),
                    "--direct-profile",
                    str(profile),
                    "--agent-id",
                    receiver["binding"]["agent_id"],
                    *arguments,
                ],
                cwd=work,
                capture_output=True,
                text=True,
                timeout=40,
                check=False,
            )
            if result.returncode == 0:
                _require(expected_error is None, "Expected direct CCCC operation to fail")
                return dict(json.loads(result.stdout))
            try:
                failure = json.loads(result.stderr)
                code = failure.get("error_code", "unexpected_result")
            except (ValueError, AttributeError):
                failure = {}
                code = "unexpected_result"
            if expected_error is not None and code == expected_error:
                return dict(failure)
            if (
                arguments[:2] == ("chat", "pull")
                and code == "receiver_lease_conflict"
                and time.monotonic() < deadline
            ):
                time.sleep(0.5)
                continue
            if not isinstance(code, str) or not code.replace("_", "").isalnum():
                code = "unexpected_result"
            raise QualificationError(
                f"Installed direct CCCC {' '.join(arguments[:2])} failed: {code[:128]}"
            )

    recovering: dict[str, Any] = {}

    def check_absent() -> None:
        """Use an explicitly configured native profile while the managed listener is down."""
        absent = [_send(work, sender, f"Direct pull order {index}") for index in range(2)]
        pulled = direct("chat", "pull")
        _require(
            [row["text"] for row in pulled["messages"]]
            == ["Direct pull order 0", "Direct pull order 1"],
            "Direct CLI pull did not preserve the ordered snapshot",
        )
        for stored, row in zip(absent, pulled["messages"], strict=True):
            acknowledged = direct("chat", "ack", "--handle", row["handle"])
            _require(
                acknowledged == {"event_id": stored["id"], "acknowledged": True},
                "Direct handle did not acknowledge the exact claim",
            )
            _receipt(
                support,
                sender,
                stored["id"],
                {"direct_read"},
                inbox_state="available_read",
            )
        reply = direct(
            "chat",
            "reply",
            "--handle",
            pulled["messages"][0]["handle"],
            "--operation-id",
            uuid.uuid4().hex,
            "--text",
            "Direct exact reply",
        )
        _require(
            reply["event"]["data"]["reply_to"] == absent[0]["id"],
            "Direct reply parent changed",
        )
        sent_mail = _managed(
            work, sender, "cccc-mail", "send", "--to", "receiver", "--text", "Direct deferred Mail"
        )
        cursor = direct("mail", "cursor")["cursor"]["event_id"]
        read_id = uuid.uuid4().hex
        read_arguments = (
            "mail",
            "read",
            "--expected-cursor",
            cursor,
            "--operation-id",
            read_id,
            "--limit",
            "1",
        )
        mail = direct(*read_arguments)
        repeated = direct(*read_arguments)
        receipt = direct("mail", "reads", "--operation-id", read_id)
        _require(
            mail["messages"][0]["id"] == _written(sender, sent_mail)["id"]
            and receipt["receipt"] == repeated["receipt"] == mail["receipt"]
            and not repeated["messages"],
            "Direct Mail receipt did not reconcile the exact read",
        )

        recovering.update(_send(work, sender, "Pending while gateway absent"))
        _receipt(
            support,
            sender,
            recovering["id"],
            {"pending"},
            inbox_state="available_unread",
        )

    _recover_fixture_gateway(support, receiver, controller, while_dead=check_absent)
    support._wait(
        lambda: (
            support._request(receiver["url"], prefix + "/binding")[1].get("connection")
            == "connected"
        ),
        "Absent gateway did not reacquire its lease",
        seconds=60,
    )
    _receipt(support, sender, recovering["id"], {"accepted"}, notice=True)
    support._wait(lambda: support._ready(receiver["url"]), "Recovered notice did not finish")
    baseline = _invocations(root)
    _require(baseline == before_absence + 1, "Recovery did not announce exactly the pending chat")
    _ack_inbox_event(work, receiver, recovering["id"])

    baseline = _qualify_receipt_discovery(support, work, sender, receiver, direct)
    baseline = _qualify_gateway_inbox(support, work, sender, receiver, "batch", restart=controller)

    replaced = root.parent.name == "detached_process"
    scenario = "generation_replaced" if replaced else "body_window_died"
    print(json.dumps({"qualification_stage": scenario}), flush=True)
    support._arm_handoff_barrier(root, control, control_path)
    blocked = _send(work, sender)
    support._wait(lambda: (root / "paused").exists(), "Actual receiver missed the native barrier")
    original = controller.manifest_path.read_text()
    if replaced:
        manifest = json.loads(original)
        manifest["registry_generation_id"] = uuid.uuid4().hex
        controller.manifest_path.write_text(json.dumps(manifest))
    else:
        support._tmux_server().checked_command(
            ["kill-window", "-t", f"={controller.tmux_session_name}:0"]
        )
    try:
        (root / "released").touch()
        _receipt(
            support,
            sender,
            blocked["id"],
            {"failed", "refused", "uncertain"},
            seconds=65,
            notice=True,
            inbox_state="available_unread",
        )
    finally:
        if replaced:
            controller.manifest_path.write_text(original)
    time.sleep(0.4)
    _require(_invocations(root) == baseline, "Retired native handoff reached a body later")
    return {
        "busy_chat_waits": True,
        "live_push_asap": True,
        "live_push_batch": True,
        "gateway_absence_pending_recovery": True,
        "direct_cli_with_mail": True,
        "installed_receipt_targets": True,
        "limited_receipt_history": True,
        "group_assertions": True,
        "gateway_chat_inbox": "qualified",
        "lost_read_marker_recovered": True,
        "retired_listener_handle_refused": True,
        "redelivery_uses_original_handle": True,
        ("body_replacement_fenced" if replaced else "body_death_fenced"): True,
    }


def _verify_message_traces(
    support: ModuleType,
    work: Path,
    receiver: dict[str, Any],
    *,
    original: dict[str, Any],
    reply_event_id: str,
) -> None:
    """Verify signed trace metadata after original-generation gateway recovery."""

    from houmao.gateway.plugins import PLUGIN_ATTESTATION_NAMESPACE, verify_plugin_attestation

    base = receiver["url"]
    source_event_id = original["id"]
    (reply,) = _native_read(receiver, "chat.history", {"event_id": reply_event_id})["messages"]
    for event, operation in ((original, "ack"), (reply, "reply")):
        handle = _message_view(work, receiver, event["id"], section="history")["handle"]
        path = f"/v1/plugins/cccc/messages/{handle}/trace"
        _require(
            support._request(base, path, signed=False)[0] == 401,
            "Keyed gateway gave unsigned access to private trace evidence",
        )
        trace = support._ADMIN_CLIENTS[base].request_json("GET", path)
        _require(trace["event_id"] == event["id"], "Trace returned a different native event")
        records = [
            record
            for record in trace["records"]
            if record.get("metadata", {}).get("operation") == operation
        ]
        _require(len(records) == 1, "Trace failed to resolve one retained logical operation")
        record = records[0]
        metadata = record["metadata"]
        _require(
            record["state"] == "verified"
            and record["namespace"] == PLUGIN_ATTESTATION_NAMESPACE
            and metadata["event_id"] == event["id"]
            and metadata["caller"]["kind"] == "self"
            and (
                metadata["evidence_kind"] == "provider_inbox_ack"
                if operation == "ack"
                else metadata["parent_event_id"] == source_event_id
            ),
            "Trace failed to correlate the verified caller, operation, and native event",
        )
        canonical = json.dumps(
            metadata, sort_keys=True, ensure_ascii=True, separators=(",", ":")
        ).encode("ascii")
        _require(
            verify_plugin_attestation(
                record["verification_key"]["public_key"], canonical, record["signature"]
            ),
            "Installed core failed to verify the retained detached signature",
        )


def _qualify_current_mail(
    support: ModuleType,
    work: Path,
    sender: dict[str, Any],
    receiver: dict[str, Any],
) -> None:
    """Use the installed signed CLI for actual deferred Mail and scoped inspection."""

    stored = _managed(
        work,
        sender,
        "cccc-mail",
        "send",
        "--to",
        "receiver",
        "--text",
        "Synthetic signed deferred Mail",
    )
    event_id = _written(sender, stored)["id"]
    _require(
        support._request(receiver["url"], "/v1/plugins/cccc/mail/peek?limit=1", signed=False)[0]
        == 401,
        "Unsigned Mail inspection passed",
    )
    before = _managed(work, receiver, "cccc-mail", "cursor")["cursor_ref"]

    def pending() -> bool:
        """Confirm the recipient sees the deferred event without consuming it."""

        result = _managed(work, receiver, "cccc-mail", "peek", "--limit", "1")
        return result["cursor_ref"] == before and any(
            row["id"] == event_id for row in result["messages"]
        )

    support._wait(pending, "Signed recipient did not see the CCCC Mail")
    consumed = _managed(work, receiver, "cccc-mail", "consume", "--limit", "1")
    receipt = _managed(work, receiver, "cccc-mail", "receipt", consumed["operation_id"])
    _require(
        consumed["consumed"] is True
        and [row["id"] for row in consumed["messages"]] == [event_id]
        and receipt["found"]
        and receipt["receipt"]["event_ids"] == [event_id]
        and receipt["receipt"]["before_cursor_ref"] == before
        and receipt["receipt"]["after_cursor_ref"]
        == _managed(work, receiver, "cccc-mail", "cursor")["cursor_ref"],
        "Signed bounded Mail consumption did not preserve the provider's event and cursor",
    )


def _reconnect_mail_gateway(
    support: ModuleType,
    gateway: dict[str, Any],
    controller: Any,
    snapshot: tuple[str, object],
) -> None:
    """Restart the same installed gateway while preserving its body and Actor binding."""

    _recover_fixture_gateway(support, gateway, controller)
    current = support._request(gateway["url"], "/v1/plugins/cccc/binding")[1]
    _require(
        current["binding_id"] == gateway["binding"]["binding_id"],
        "Gateway reconnect changed the owner binding",
    )
    _require(
        _body_snapshot(support, controller) == snapshot,
        "Gateway reconnect changed body PID or conversation",
    )


def _mail_recovery_cases(
    support: ModuleType,
    work: Path,
    gateways: list[dict[str, Any]],
    controllers: list[Any],
) -> dict[str, bool]:
    """Exercise bounded Mail decisions across same-wheel gateway restarts."""

    def body_ready(gateway: dict[str, Any]) -> bool:
        """Use the explicit open-admin fixture for this runtime control read."""

        code, state = support._request(gateway["url"], "/v1/control/headless/state", signed=False)
        _require(code == 200, f"Mail fixture readiness inspection failed with HTTP {code}")
        return state.get("can_accept_prompt_now") is True

    sender, receiver = gateways
    initial_count = _invocations(receiver["root"])
    original_text = "Synthetic gateway-authored conversation"
    prepared = _managed(
        work,
        sender,
        "chat",
        "send",
        "--to",
        "receiver",
        "--text",
        original_text,
    )
    _require(prepared["status"] == "stored", "Original chat was not stored")
    original_event = _written(sender, prepared)["id"]
    support._wait(
        lambda: _invocations(receiver["root"]) == initial_count + 1 and body_ready(receiver),
        "Gateway-authored notice did not finish before reconnect",
        seconds=45,
    )
    (original,) = _managed(work, receiver, "chat", "inbox")["messages"]
    _require(
        _managed(work, receiver, "chat", "mark-read", original["handle"])["status"] == "read",
        "Initial chat could not be acknowledged",
    )
    print(json.dumps({"qualification_stage": "mail-gateway-reconnect"}), flush=True)
    for gateway in gateways:
        support._wait(lambda: body_ready(gateway), "Body was not ready before gateway reconnect")
    snapshots = [_body_snapshot(support, controller) for controller in controllers]
    _require(
        any(
            getattr(controller.backend_session.state, "session_id", None) != snapshot[1]
            for controller, snapshot in zip(controllers, snapshots, strict=True)
        ),
        "Reconnect fixture did not retain a controller older than its gateway-authored conversation",
    )
    counts = [_invocations(item["root"]) for item in gateways]
    for controller, gateway, snapshot in zip(controllers, gateways, snapshots, strict=True):
        _reconnect_mail_gateway(support, gateway, controller, snapshot)
        code, _ = support._request(
            gateway["url"],
            "/v1/plugins/cccc/connection/refresh-credentials",
            {"expected_binding_id": gateway["binding"]["binding_id"]},
            signed=False,
        )
        _require(code == 200, "Installed credential refresh failed")
        support._wait(
            lambda: (
                support._request(gateway["url"], "/v1/plugins/cccc/binding")[1].get("connection")
                == "connected"
            ),
            "Credential refresh lost the existing binding",
            seconds=65,
        )
        _require(
            _body_snapshot(support, controller) == snapshot,
            "Credential refresh changed the body or conversation",
        )
    stale_status, stale_handle = support._request(
        sender["url"], f"/v1/plugins/cccc/chat/messages/{prepared['handle']}/body"
    )
    _require(
        stale_status == 409 and stale_handle["error"]["code"] == "message_handle_stale",
        "Gateway reconnect accepted a handle from a retired listener",
    )
    retained = json.loads(
        _manager_output(work, sender, ["operations", "reconcile", prepared["operation_id"]])
    )
    _require(
        _written(sender, retained)["id"] == original_event
        and _manager_output(
            work,
            sender,
            ["chat", "--instance", "cccc", "get-body", retained["handle"]],
            "--print-plain",
        )
        == original_text.encode(),
        "Gateway reconnect lost the original chat event",
    )
    print(json.dumps({"qualification_stage": "mail-inspection-and-send"}), flush=True)

    def mail(peer: dict[str, Any], *args: str) -> dict[str, Any]:
        """Run an ordinary deferred command through the installed manager."""
        return _managed(work, peer, "cccc-mail", *args)

    def send_mail(text: str = "Synthetic deferred Mail") -> dict[str, Any]:
        """Match the manager receipt to an actual native deferred event."""
        stored = mail(sender, "send", "--to", "receiver", "--text", text)
        return _written(sender, stored)

    def read_mail(
        operation_id: str,
        cursor: str,
        *,
        limit: int = 1,
        max_bytes: int = 262144,
        success: bool = True,
        peer: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Use authenticated integration-level preconditions for fault injection/idempotence."""
        target = peer or receiver
        status, result = support._request(
            target["url"],
            "/v1/plugins/cccc/mail/consume",
            {
                "operation_id": operation_id,
                "expected_binding_id": target["binding"]["binding_id"],
                "expected_cursor": cursor,
                "limit": limit,
                "max_bytes": max_bytes,
            },
        )
        _require((status == 200) == success, f"Explicit consuming read returned HTTP {status}")
        return result if success else result["error"]

    def current_content(peer: dict[str, Any], ref: str) -> dict[str, Any]:
        """Find the exact signed reference independently in non-consuming deferred history."""
        rows = mail(peer, "history", "--limit", "100")["messages"]
        selected = [row for row in rows if row["event_ref"] == ref]
        _require(len(selected) == 1, "Deferred history did not resolve the recorded reference")
        return selected[0]

    caps = support._request(receiver["url"], "/v1/plugins/cccc/capabilities")[1]
    _require(caps["mail"]["qualified"] is True, "Recovered gateway did not negotiate deferred Mail")
    first = send_mail()
    second = send_mail("Synthetic following Mail")
    _require(
        first["data"]["message_mode"] == "mail",
        "Mail send did not remain deferred",
    )
    cursor = mail(receiver, "cursor")
    before = cursor["cursor_ref"]
    peek = mail(receiver, "peek", "--limit", "1", "--max-bytes", "1048576")
    repeated_peek = mail(receiver, "peek", "--limit", "1")
    _require(
        peek["messages"][0]["id"] == repeated_peek["messages"][0]["id"] == first["id"],
        "Mail peek changed the ordered pending batch",
    )
    _require(
        mail(receiver, "cursor")["cursor_ref"] == before,
        "Non-consuming Mail inspection advanced the cursor",
    )
    reply = _written(
        receiver,
        mail(
            receiver,
            "reply",
            "--event-ref",
            peek["messages"][0]["event_ref"],
            "--text",
            "Synthetic deferred reply",
        ),
    )
    _require(
        reply["data"]["reply_to"] == first["id"] and reply["data"]["message_mode"] == "mail",
        "Mail reply lost deferred ancestry",
    )
    _require(
        mail(receiver, "cursor")["cursor_ref"] == before,
        "Reply without read consumed the incoming batch",
    )
    print(json.dumps({"qualification_stage": "mail-ordered-consumption"}), flush=True)
    consumed = mail(receiver, "consume", "--limit", "1", "--max-bytes", "262144")
    operation_id = consumed["operation_id"]
    _require(
        consumed["outcome"] == "consumed"
        and len(consumed["messages"]) == 1
        and consumed["messages"][0]["id"] == first["id"],
        "Bounded Mail read lost append order",
    )
    receipt = mail(receiver, "receipt", operation_id)
    _require(
        receipt.get("found") is True and receipt["receipt"]["event_ids"] == [first["id"]],
        "Read receipt did not preserve the exact consumed prefix",
    )
    wrong_status, wrong_receipt = support._request(
        sender["url"],
        "/v1/plugins/cccc/mail/reads/"
        + operation_id
        + "?"
        + urlencode({"read_ref": receipt["read_ref"]}),
    )
    _require(
        wrong_status == 422 and wrong_receipt["error"]["code"] == "reference_scope_error",
        "Another owner reused a read receipt",
    )
    repeated = read_mail(operation_id, before)
    _require(
        repeated["outcome"] == "already_completed" and repeated["messages"] == [],
        "Matching Mail read repeated consumption",
    )
    following = mail(receiver, "peek", "--limit", "1")
    _require(
        following["messages"][0]["id"] == second["id"],
        "Receipt reconciliation consumed the following batch",
    )
    stale = read_mail(uuid.uuid4().hex, before, success=False)
    _require(stale.get("code") == "cursor_conflict", "Stale Mail cursor did not conflict")
    wrong_owner = read_mail(uuid.uuid4().hex, before, peer=sender, success=False)
    _require(
        wrong_owner.get("code") == "reference_scope_error",
        "Another owner reused a Mail cursor",
    )
    _require(
        current_content(receiver, consumed["messages"][0]["event_ref"])["text"]
        == first["data"]["text"],
        "Deferred history did not recover consumed mail",
    )
    after_lost_batch = send_mail("Synthetic following a lost read response")

    # The sender application deliberately discards a successfully committed read reply.
    lost_operation = uuid.uuid4().hex
    print(json.dumps({"qualification_stage": "mail-lost-read-response"}), flush=True)
    listener = urlsplit(receiver["url"])
    connection = http.client.HTTPConnection(listener.hostname, listener.port, timeout=25)
    try:
        request = support._prepare_request(
            receiver["url"],
            "/v1/plugins/cccc/mail/consume",
            {
                "expected_binding_id": receiver["binding"]["binding_id"],
                "operation_id": lost_operation,
                "expected_cursor": following["cursor_ref"],
                "limit": 1,
                "max_bytes": 262144,
            },
        )
        connection.request(
            request.get_method(),
            urlsplit(request.full_url).path,
            body=request.data,
            headers=dict(request.header_items()),
        )
        saved: dict[str, Any] = {}

        def read_committed() -> bool:
            """Reconcile only the known operation without accepting its lost response."""

            result = mail(receiver, "receipt", lost_operation)
            saved.update(result)
            return result.get("found") is True

        support._wait(read_committed, "Discarded read response had no authoritative receipt")
    finally:
        connection.close()
    print(json.dumps({"qualification_stage": "mail-receipt-after-reconnect"}), flush=True)
    _reconnect_mail_gateway(support, receiver, controllers[1], snapshots[1])
    recovered_receipt = mail(receiver, "receipt", lost_operation)
    _require(
        recovered_receipt.get("found") is True and recovered_receipt["receipt"] == saved["receipt"],
        "Gateway reconnect changed the authoritative read receipt",
    )
    _require(
        saved["receipt"]["event_ids"] == [second["id"]],
        "Lost response reconciliation changed the consumed batch",
    )
    _require(len(saved["receipt"]["event_refs"]) == 1, "Receipt omitted scoped recovery references")
    lost_content = current_content(receiver, saved["receipt"]["event_refs"][0])
    _require(
        lost_content["text"] == second["data"]["text"],
        "Receipt reference did not recover lost content",
    )
    after_loss = mail(receiver, "peek", "--limit", "1")
    _require(
        after_loss["messages"][0]["id"] == after_lost_batch["id"],
        "Lost-response recovery consumed the following batch",
    )
    mail(receiver, "consume", "--limit", "1")
    empty_cursor = mail(receiver, "cursor")["cursor_ref"]
    empty = mail(receiver, "consume", "--limit", "1", "--max-bytes", "262144")
    empty_id = empty["operation_id"]
    _require(empty["outcome"] == "empty", "Empty Mail read was not recorded")
    third = send_mail("Synthetic post-empty Mail")
    _require(
        read_mail(empty_id, empty_cursor)["outcome"] == "already_completed",
        "Empty read identity was reused as new consumption",
    )
    pending = mail(receiver, "peek", "--limit", "200")
    _require(
        pending["messages"][0]["id"] == third["id"],
        "Repeating an empty read consumed later Mail",
    )
    mail(receiver, "consume", "--limit", "1")
    send_mail("Synthetic oversized first Mail " + "x" * 5000)
    print(json.dumps({"qualification_stage": "mail-precommit-byte-bound"}), flush=True)
    large_cursor = mail(receiver, "cursor")["cursor_ref"]
    too_large = read_mail(uuid.uuid4().hex, large_cursor, max_bytes=4096, success=False)
    _require(
        too_large.get("code") == "content_limit",
        "Oversized head Mail did not fail before commit",
    )
    _require(
        mail(receiver, "cursor")["cursor_ref"] == large_cursor,
        "Oversized read advanced the cursor",
    )
    unknown = mail(receiver, "receipt", uuid.uuid4().hex)
    _require(
        unknown.get("found") is False and unknown.get("outcome") == "unknown",
        "Missing receipt was misreported as a failed read",
    )
    _require(
        [_invocations(item["root"]) for item in gateways] == counts,
        "Explicit Mail operations directly launched a body",
    )
    maintained = _managed(
        work, sender, "chat", "send", "--to", "receiver", "--text", "Recovered ordinary chat"
    )
    _require(maintained["status"] == "stored", "Recovered chat was not stored")
    support._wait(
        lambda: _invocations(receiver["root"]) == counts[1] + 1 and body_ready(receiver),
        "Recovered chat notice failed to run",
    )
    (row,) = _managed(work, receiver, "chat", "inbox")["messages"]
    _require(
        _managed(work, receiver, "chat", "mark-read", row["handle"])["status"] == "read",
        "Recovered chat could not be acknowledged",
    )
    _require(
        _invocations(receiver["root"]) == counts[1] + 1,
        "Mail recovery broke ordinary chat admission",
    )
    return {
        "mail_reconnect_preserved_body": True,
        "mail_reconnect_preserved_chat_event": True,
        "stale_controller_reconnect_preserved": True,
        "mail_cli": True,
        "mail_deferred": True,
        "mail_non_consuming_inspection": True,
        "mail_ordered_read": True,
        "mail_receipt_recovery": True,
        "mail_lost_response": True,
        "mail_receipt_gateway_restart": True,
        "mail_empty_reuse": True,
        "mail_precommit_size": True,
        "mail_reference_isolation": True,
        "mail_credential_refresh": True,
        "maintained_chat": True,
    }


def _qualify_http_errors(support: ModuleType, peer: dict[str, Any]) -> None:
    """Replay recorded private mistakes against the installed, signed FastAPI listener."""
    marker = "private-invalid-input-" + uuid.uuid4().hex
    ordinary = {"to": ["receiver"], "text": marker, "operation_id": uuid.uuid4().hex}
    prefix = "/v1/plugins/cccc/chat/messages"
    cases = [
        (prefix, {**ordinary, "mode": marker}, "request_reply"),
        (prefix, {**ordinary, "group": marker}, "--instance"),
        (prefix, {**ordinary, "connection_token": marker}, "--instance"),
        (prefix, {**ordinary, "to": [marker]}, "chat members"),
        (
            prefix + "/msg_cccc.missing/replies",
            {"text": marker, "operation_id": uuid.uuid4().hex},
            "chat history",
        ),
    ]
    before = _native_read(peer, "chat.history", {"limit": 100})["messages"]
    for path, arguments, action in cases:
        status, value = support._request(peer["url"], path, arguments)
        error = value.get("error", {})
        _require(
            status in {403, 404, 409, 422}
            and error.get("dispatch_outcome") == "not_sent"
            and action in error.get("message", "")
            and error.get("help_command", "").endswith(" --help")
            and (action != "request_reply" or error.get("parameter") == "mode")
            and marker not in json.dumps(value),
            f"Safe HTTP correction missing for {action}; status {status}, code {error.get('code')}",
        )
    _require(
        _native_read(peer, "chat.history", {"limit": 100})["messages"] == before,
        "An invalid HTTP request changed native history",
    )


def _qualify_interfaces(
    work: Path,
    mode: str,
    support: ModuleType,
    sender: dict[str, Any],
    receiver: dict[str, Any],
    sender_controller: Any,
) -> dict[str, object]:
    """Verify installed commands, exact bytes, and native linked replies against the retained service."""

    def command(peer: dict[str, Any], args: list[str], style: str = "--print-json") -> bytes:
        """Select output representation for the installed manager."""
        return _manager_output(work, peer, args, style)

    def managed(peer: dict[str, Any], args: list[str]) -> dict[str, Any]:
        """Decode the manager's projected JSON response."""
        return dict(json.loads(command(peer, args)))

    chat = ["chat", "--instance", "cccc"]
    members = managed(sender, [*chat, "members"])
    _require(
        {"sender", "receiver"}.issubset({row["id"] for row in members["members"]}),
        "Installed roster missed original peers",
    )
    body = ("雪🪷\u0301" * 17 + "  \r\n" + "symbolic-private-marker-" + uuid.uuid4().hex + "\n") * 4
    sent = managed(sender, [*chat, "send", "--request-reply", "--to", "receiver", "--text", body])
    _require(
        set(sent) == {"status", "handle", "operation_id"} and sent["status"] == "stored",
        "Managed send receipt leaked content or lacked storage evidence",
    )
    inbox = managed(receiver, [*chat, "inbox"])
    (row,) = inbox["messages"]
    handle = row["handle"]
    checksum = hashlib.md5(body.encode(), usedforsecurity=False).hexdigest()
    _require(
        row["preview"] == body[:50] and row["body_md5"] == checksum and row["preview_truncated"],
        "Retained preview or checksum differs",
    )
    for style in ("--print-plain", "--print-fancy"):
        _require(
            command(receiver, [*chat, "get-body", handle], style) == body.encode(),
            "Full-body output bytes differ",
        )
    document = managed(receiver, [*chat, "get-body", handle])
    _require(
        document == {"body": body, "body_md5": checksum, "handle": handle}, "Full-body JSON differs"
    )
    # Use an actual shell redirection with the handle passed as one quoted argv value.
    export = receiver["root"] / "exported.txt"
    env = dict(
        os.environ,
        HOUMAO_MANIFEST_PATH=str(receiver["manifest"]),
        HOUMAO_AGENT_ID=receiver["agent_id"],
    )
    redirected = subprocess.run(
        [
            "/bin/sh",
            "-c",
            '"$1" --print-plain agents self chat get-body "$2" > "$3"',
            "export",
            str(work / "venv/bin/houmao-mgr"),
            handle,
            str(export),
        ],
        env=env,
        capture_output=True,
        timeout=45,
    )
    try:
        _require(
            redirected.returncode == 0
            and not redirected.stdout
            and hashlib.md5(export.read_bytes(), usedforsecurity=False).hexdigest() == checksum,
            "Redirected output differs from the declared checksum",
        )
    finally:
        export.unlink(missing_ok=True)
    reply = managed(receiver, [*chat, "reply", handle, "--text", "Checked the retained bytes."])
    _require(reply["status"] == "stored", "Linked reply was not stored")
    _require(
        managed(receiver, [*chat, "mark-read", handle])["status"] == "read", "Read marker failed"
    )
    # Recreate the durable state immediately after provider commit and before trace finalization.
    (database,) = sender["root"].glob("runtime/**/message-trace/evidence.sqlite3")
    with sqlite3.connect(database) as trace:
        (previous,) = trace.execute(
            "SELECT metadata FROM traces WHERE operation_id=?", (sent["operation_id"],)
        ).fetchone()
        facts = json.loads(previous)
        for key in ("event_id", "outcome_sha256", "observed_at", "signed_at", "signer_key_id"):
            facts.pop(key, None)
        trace.execute(
            "UPDATE traces SET metadata=?, event_id=NULL,outcome_digest=NULL,observed_at=NULL,key_id=NULL,signature=NULL WHERE operation_id=?",
            (json.dumps(facts).encode(), sent["operation_id"]),
        )
    count_before = len(_native_read(sender, "chat.history", {"limit": 100})["messages"])
    status, disputed = support._request(
        sender["url"],
        "/v1/plugins/cccc/chat/messages",
        {
            "to": ["receiver"],
            "text": body,
            "request_reply": True,
            "operation_id": sent["operation_id"],
        },
    )
    error = disputed.get("error", {})
    _require(
        len(_native_read(sender, "chat.history", {"limit": 100})["messages"]) == count_before,
        "Disputed write added a native event",
    )
    _recover_fixture_gateway(support, sender, sender_controller)
    _require(
        managed(sender, ["operations", "reconcile", sent["operation_id"]])["status"] == "stored",
        "Original write could not be reconciled",
    )
    _require(
        len(managed(sender, [*chat, "history"])["messages"]) == 2,
        "Reconciliation changed native event count",
    )
    direct = subprocess.run(
        [
            str(work / "venv/bin/houmao-cccc"),
            "--direct-profile",
            str(sender["root"] / "actor-credential.json"),
            "--agent-id",
            sender["agent_id"],
            "chat",
            "history",
        ],
        capture_output=True,
        timeout=25,
    )
    _require(direct.returncode == 0, "Explicit direct history failed")
    native = json.loads(direct.stdout)["messages"]
    _require(
        len(native) == 2 and native[0]["data"]["reply_to"] == native[1]["id"],
        "Native reply linkage differs",
    )
    mail = ["cccc-mail", "--instance", "cccc"]
    queued = managed(
        sender, [*mail, "send", "--to", "receiver", "--text", "Ordered deferred correspondence"]
    )
    before = managed(receiver, [*mail, "cursor"])["cursor_ref"]
    _require(
        queued["status"] == "stored"
        and len(managed(receiver, [*mail, "history"])["messages"]) == 1,
        "Deferred history crossed communication channels",
    )
    batch = managed(receiver, [*mail, "consume", "--limit", "1"])
    _require(
        batch["consumed"] and before != batch["cursor_ref"], "Deferred cursor failed to advance"
    )
    receipt = managed(receiver, [*mail, "receipt", batch["operation_id"]])
    _require(receipt["found"], "Original deferred receipt unavailable")
    # Advance a retained inbox and history snapshot across both an ACK and a new send.
    for word in ("first", "second", "third"):
        managed(sender, [*chat, "send", "--to", "receiver", "--text", word])
    initial = managed(receiver, [*chat, "inbox", "--limit", "1"])
    _require(
        [row["preview"] for row in initial["messages"]] == ["first"], "Initial inbox order differs"
    )
    history_start = managed(receiver, [*chat, "history", "--limit", "1"])
    _require(history_start["messages"][0]["preview"] == "third", "Initial history order differs")
    existing = managed(receiver, [*chat, "inbox"])
    middle = next(row["handle"] for row in existing["messages"] if row["preview"] == "second")
    managed(receiver, [*chat, "mark-read", middle])
    managed(sender, [*chat, "send", "--to", "receiver", "--text", "after snapshot"])
    continued = managed(
        receiver, [*chat, "inbox", "--limit", "1", "--cursor", initial["next_cursor"]]
    )
    _require(
        [row["preview"] for row in continued["messages"]] == ["third"]
        and continued["next_cursor"] is None,
        "Inbox continuation crossed its original watermark or returned a read copy",
    )
    continued_history = managed(
        receiver, [*chat, "history", "--limit", "1", "--cursor", history_start["next_cursor"]]
    )
    _require(
        [row["preview"] for row in continued_history["messages"]] == ["second"],
        "History continuation skipped an acknowledged event or crossed a fresh send",
    )
    _require(
        all(
            row["preview"] != "Ordered deferred correspondence"
            for row in managed(receiver, [*chat, "history"])["messages"]
        ),
        "Deferred mail entered ordinary conversation",
    )
    _qualify_http_errors(support, sender)
    _require(
        status == 409
        and error.get("dispatch_outcome") == "unknown"
        and error.get("operation_id") == sent["operation_id"]
        and "operations reconcile " + sent["operation_id"] in error.get("message", "")
        and "private-marker" not in json.dumps(disputed),
        "Uncertain HTTP write lacked its original reconciliation action",
    )
    return {
        "execution_mode": mode,
        "result": "passed",
        "stored_chat_events": len(native),
        "checksum_matches": True,
        "full_body_bytes": len(body.encode()),
        "reply_ancestry": True,
        "deferred_receipt": True,
        "direct_profile": True,
        "snapshot_across_ack_and_send": True,
        "original_generation_native_reconcile": True,
    }


def _installed(
    source: Path,
    work: Path,
    endpoint: str,
    *,
    mail_recovery: bool = False,
    interfaces: bool = False,
) -> dict[str, object]:
    """Run real installed gateways with synthetic body executables and actual CCCC."""

    import httpx
    import houmao
    import houmao_cccc
    import houmao_gateway_fixtures
    from houmao.agents.realm_controller.runtime import start_runtime_session
    from houmao.gateway.access import GatewayLaunchSeed
    from houmao.gateway.deployment import GatewayDeployment
    from houmao.gateway.plugins import GatewayPluginConfiguration

    support = _support(work / "gateway_support.py")
    for module in (houmao, houmao_cccc, houmao_gateway_fixtures):
        origin = Path(module.__file__ or "").resolve()
        _require(
            origin.is_relative_to(work / "venv"), "Installed module escaped the fresh environment"
        )
        _require(not origin.is_relative_to(source), "Qualification imported product checkout code")
    stdlib = Path(sysconfig.get_path("stdlib")).resolve()
    allowed = {
        stdlib,
        stdlib / "lib-dynload",
        (
            Path(sys.base_prefix)
            / "lib"
            / f"python{sys.version_info.major}{sys.version_info.minor}.zip"
        ).resolve(),
    }
    for item in sys.path:
        if item:
            resolved = Path(item).resolve()
            _require(
                not resolved.is_relative_to(source) or resolved in allowed,
                "Checkout path entered the installed import search path",
            )
    versions = {
        name: importlib.metadata.version(name)
        for name in ("Houmao", "houmao-cccc", "houmao-gateway-qualification-fixtures")
    }
    if not mail_recovery:
        cli_version = subprocess.run(
            [str(work / "venv/bin/houmao-cccc"), "--version"],
            cwd=work,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        _require(
            cli_version.returncode == 0
            and cli_version.stdout.strip() == f"houmao-cccc {versions['houmao-cccc']}"
            and not cli_version.stderr,
            "Installed CLI version did not match wheel distribution metadata",
        )
    results: list[dict[str, object]] = []
    with httpx.Client(
        base_url=endpoint,
        headers={"Origin": endpoint, "Referer": endpoint + "/"},
        trust_env=False,
        follow_redirects=False,
        timeout=25,
    ) as administrator:
        for mode in ("detached_process", "tmux_auxiliary_window"):
            if mail_recovery:
                print(
                    json.dumps({"qualification_stage": "mail-mode", "execution_mode": mode}),
                    flush=True,
                )
            group = _provider_result(
                administrator.post(
                    "/api/v1/groups", json={"title": "installed-" + uuid.uuid4().hex}
                )
            )
            group_id = group["group_id"]
            controllers: list[Any] = []
            gateways: list[dict[str, Any]] = []
            try:
                for actor_id in ("sender", "receiver"):
                    root = work / mode / actor_id
                    root.mkdir(parents=True, mode=0o700)
                    workspace = root / "workspace"
                    workspace.mkdir(mode=0o700)
                    _provider_result(
                        administrator.post(
                            f"/api/v1/groups/{group_id}/actors",
                            json={
                                "actor_id": actor_id,
                                "runtime": "custom",
                                "command": ["/bin/true"],
                            },
                        )
                    )
                    grant = _provider_result(
                        administrator.post(
                            "/api/v1/external-receiver/v2/grants",
                            json={"group_id": group_id, "actor_id": actor_id},
                        )
                    )
                    _require(
                        grant.get("protocol_version") == 2, "Provider did not issue a v2 grant"
                    )
                    owner = uuid.uuid4().hex
                    credentials = root / "actor-credential.json"
                    descriptor = os.open(credentials, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(descriptor, "w", encoding="utf-8") as credential_file:
                        json.dump(
                            {
                                "schema_version": 1,
                                "agent_id": owner,
                                "endpoint": endpoint,
                                "group_id": group_id,
                                "actor_id": actor_id,
                                "actor_generation": grant["actor_generation"],
                                "token": grant["token"],
                            },
                            credential_file,
                        )
                    control = root / "control.json"
                    control.write_text(
                        json.dumps(
                            {
                                "count_file": str(root / "invocations"),
                                "turn_seconds": 0.25,
                                "paused_file": str(root / "paused"),
                                "release_file": str(root / "released"),
                            }
                        )
                    )
                    os.environ["HOUMAO_PLUGIN_FIXTURE_CONTROL"] = str(control)
                    brain = support._seed_brain(root, work / "venv/bin/houmao-fixture-codex")
                    broader_receiver = actor_id == "receiver" and not mail_recovery
                    signer = root / "broad-fixture-admin.key"
                    seed = (
                        GatewayLaunchSeed(admin_keys=(support._fixture_admin(signer),))
                        if broader_receiver
                        else GatewayLaunchSeed()
                    )
                    selection = GatewayPluginConfiguration.model_validate(
                        {
                            "plugins": {
                                "cccc": {
                                    "implementation": "cccc",
                                    "credential_ref": {"file": str(credentials)},
                                    "config": {
                                        "endpoint": endpoint,
                                        "group_id": group_id,
                                        "actor_id": actor_id,
                                        "actor_generation": grant["actor_generation"],
                                        "delivery": {"transport": "pull"},
                                        **({"mail_max_bytes": 1048576} if mail_recovery else {}),
                                    },
                                }
                            }
                        }
                    )
                    controller = start_runtime_session(
                        agent_def_dir=root / "agent-def",
                        brain_manifest_path=brain,
                        role_name="qualification",
                        runtime_root=root / "runtime",
                        backend="codex_headless",
                        working_directory=workspace,
                        agent_name="cccc-installed-" + uuid.uuid4().hex[:10],
                        agent_id=owner,
                        gateway_admin_seed=seed,
                        gateway_plugins=selection,
                        gateway_execution_mode_override=mode,
                        gateway_access_config=GatewayDeployment(
                            bind_host="0.0.0.0", admin_signer_path=str(signer)
                        )
                        if broader_receiver
                        else None,
                    )
                    controllers.append(controller)
                    controller.send_prompt("Synthetic original conversation")
                    before_attach = _body_snapshot(support, controller)
                    _require(bool(before_attach[1]), "Fixture did not seed its native conversation")
                    observation = {
                        "manifest": controller.manifest_path,
                        "agent_id": owner,
                        "root": root,
                        "selection": selection,
                        "seeded_admin": broader_receiver,
                    }
                    _record_live_gateway(support, controller, observation)
                    url = observation["url"]
                    support._wait(
                        lambda: (
                            support._request(url, "/v1/plugins/cccc/binding")[1].get("connection")
                            == "connected"
                        ),
                        "Installed CCCC plugin did not establish its Actor lease",
                        seconds=60,
                    )
                    binding = support._request(url, "/v1/plugins/cccc/binding")[1]
                    _require(
                        _body_snapshot(support, controller) == before_attach,
                        "Plugin attachment changed the live body PID or native conversation",
                    )
                    observation["binding"] = binding
                    gateways.append(observation)
                sender, receiver = gateways
                prefix = "/v1/plugins/cccc"
                if mail_recovery:
                    checks = _mail_recovery_cases(support, work, gateways, controllers)
                    results.append({"execution_mode": mode, "result": "passed", **checks})
                    continue
                if interfaces:
                    results.append(
                        _qualify_interfaces(work, mode, support, sender, receiver, controllers[0])
                    )
                    continue
                print(
                    json.dumps({"qualification_stage": "authenticated-chat-and-mail"}), flush=True
                )
                support._verify_plugin_access(
                    sender["url"],
                    root=sender["root"],
                    private_paths=(
                        prefix + "/binding",
                        prefix + "/chat/history?limit=1",
                        prefix + "/mail/peek?limit=1",
                    ),
                    admin_path=prefix + "/connection/connect",
                    admin_payload={"expected_binding_id": sender["binding"]["binding_id"]},
                )
                _qualify_current_mail(support, work, sender, receiver)
                stored = _send(work, sender, "Synthetic installed chat")
                event_id = stored["id"]
                _receipt(support, sender, event_id, {"accepted"}, notice=True)
                handle, text = _open_inbox_event(work, receiver, event_id)
                _require(text == "Synthetic installed chat", "Managed CLI exported the wrong body")
                _ack_inbox_event(work, receiver, event_id)
                code, _ = support._request(
                    receiver["url"],
                    prefix + "/chat/messages/" + stored["handle"] + "/replies",
                    {"operation_id": uuid.uuid4().hex, "text": "Synthetic mismatched owner"},
                )
                _require(code == 409, "Another owner reused a targeting handle")
                reply = _managed(
                    work, receiver, "chat", "reply", handle, "--text", "Synthetic installed reply"
                )
                native_reply = _written(receiver, reply)
                _require(
                    native_reply["data"]["reply_to"] == event_id, "Installed reply ancestry changed"
                )
                support._wait(
                    lambda: support._ready(receiver["url"]) and support._ready(sender["url"]),
                    "Fixture bodies did not settle before recovery",
                    seconds=45,
                )
                count = _invocations(receiver["root"])
                _recover_fixture_gateway(support, receiver, controllers[1])
                new_binding = support._request(receiver["url"], prefix + "/binding")[1]
                _require(
                    new_binding["binding_id"] == receiver["binding"]["binding_id"],
                    "Gateway restart changed Actor binding",
                )
                (original,) = _native_read(receiver, "chat.history", {"event_id": event_id})[
                    "messages"
                ]
                fresh = _message_view(work, receiver, event_id, section="history")
                _require(
                    fresh["handle"] != handle and original["id"] == event_id,
                    "Fresh gateway lost the original native identity",
                )
                _require(_invocations(receiver["root"]) == count, "Restart replayed delivered chat")
                _verify_message_traces(
                    support, work, receiver, original=original, reply_event_id=native_reply["id"]
                )
                failures = _failure_cases(support, work, sender, receiver, controllers[1])
                results.append(
                    {
                        "execution_mode": mode,
                        "result": "passed",
                        "owner_isolation": True,
                        "chat_notice_handoff": True,
                        "chat_explicit_read_and_ack": True,
                        "reply_ancestry": True,
                        "reference_continuity": True,
                        "restart_no_replay": True,
                        "attach_preserved_body": True,
                        "validated_broad_listener": not mail_recovery,
                        "open_and_key_required_controls": not mail_recovery,
                        "verified_private_callers": not mail_recovery,
                        "signed_message_trace": not mail_recovery,
                        "signed_deferred_mail": not mail_recovery,
                        **failures,
                    }
                )
            finally:
                cleanup_failed = False
                try:
                    for controller in reversed(controllers):
                        try:
                            _cleanup_runtime(support, controller)
                        except Exception:
                            cleanup_failed = True
                finally:
                    _provider_result(administrator.delete(f"/api/v1/groups/{group_id}"))
                _require(not cleanup_failed, "Installed runtime cleanup failed")
    report: dict[str, object] = {
        "result": "passed",
        "action": "run-mail" if mail_recovery else "run",
        "checkout_imports": False,
        "offline_install": True,
        "actual_cccc": True,
        "receiver_protocol_version": 2,
        "stand_in_bodies": True,
        "real_agent_smoke": "separate_required_qualification",
        "cleanup": "completed",
        "versions": versions,
        **({"cli_version_matches_metadata": True} if not mail_recovery else {}),
        "modes": results,
    }
    (work / "qualification.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main() -> None:
    """Expose preparation, offline installation, and copied-runner actions."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("prepare", "run", "run-mail", "installed-run", "installed-mail-run")
    )
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--work-root", type=Path)
    parser.add_argument("--source-root", type=Path)
    parser.add_argument(
        "--interfaces",
        action="store_true",
        help="Qualify managed agent commands and exact body output in both gateway modes.",
    )
    parser.add_argument("--endpoint")
    arguments = parser.parse_args()
    source = (arguments.source_root or Path(__file__).resolve().parents[3]).resolve()
    try:
        if arguments.action in {"installed-run", "installed-mail-run"}:
            _require(arguments.work_root is not None, "Setup requires an external work root")
            _require(
                arguments.endpoint is not None,
                "Setup requires an explicit compatible CCCC endpoint",
            )
            report = _installed(
                source,
                arguments.work_root.resolve(),
                arguments.endpoint,
                mail_recovery=arguments.action == "installed-mail-run",
                interfaces=arguments.interfaces,
            )
        else:
            _require(arguments.wheelhouse is not None, "Setup requires an explicit wheelhouse")
            wheelhouse = _root(arguments.wheelhouse, source)
            if arguments.action == "prepare":
                report = prepare(source, wheelhouse)
            else:
                _wheels(wheelhouse)
                _require(
                    arguments.endpoint is not None
                    and arguments.endpoint.startswith("http://127.0.0.1:"),
                    "Setup requires an explicitly selected dedicated loopback CCCC endpoint",
                )
                _require(arguments.work_root is not None, "Setup requires an external work root")
                report = qualify(
                    source,
                    wheelhouse,
                    _root(arguments.work_root, source),
                    arguments.endpoint,
                    mail_recovery=arguments.action == "run-mail",
                    interfaces=arguments.interfaces,
                )
    except (QualificationError, OSError, ValueError) as exc:
        print(json.dumps({"result": "failed", "error": str(exc)}), file=sys.stderr)
        raise SystemExit(1) from None
    except RuntimeError as exc:
        if arguments.action in {"installed-run", "installed-mail-run"}:
            print(
                json.dumps(
                    {
                        "exception_type": type(exc).__name__,
                        "frames": [
                            {"file": frame.filename, "line": frame.lineno, "function": frame.name}
                            for frame in traceback.extract_tb(exc.__traceback__)
                        ],
                    }
                ),
                file=sys.stderr,
            )
        reason = (
            str(exc)
            if type(exc).__module__ == "cccc_installed_support"
            else "Qualification failed; inspect the operation log"
        )
        print(
            json.dumps({"result": "failed", "error": reason}),
            file=sys.stderr,
        )
        raise SystemExit(1) from None
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
