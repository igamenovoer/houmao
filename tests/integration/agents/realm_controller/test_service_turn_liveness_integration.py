"""End-to-end integration tests for service live activity streaming and cancel-first timeouts."""

from __future__ import annotations

from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from houmao.agents.realm_controller.backends import (
    kimi_acp_service,
    service_owner,
    service_runtime,
)
from houmao.agents.realm_controller.backends.dispatch_control import _dispatch_origin_birth_token
from houmao.agents.realm_controller.backends.kimi_acp_service import (
    KimiAcpServiceProvider,
    create_kimi_service_provider,
)
from houmao.agents.realm_controller.backends.service_owner import ServiceOwner
from houmao.agents.realm_controller.backends.service_runtime import (
    ManagedServiceSession,
    ManagedServiceSessionState,
    ServiceDescriptor,
    ServiceOwnerConfig,
    write_service_record,
)
from houmao.agents.realm_controller.gateway_service import GatewayServiceRuntime
from houmao.agents.realm_controller.gateway_storage import (
    GatewayCapabilityPublication,
    ensure_gateway_capability,
)
from houmao.agents.realm_controller.manifest import (
    SessionManifestRequest,
    build_session_manifest_payload,
    default_manifest_path,
    parse_session_manifest_payload,
    write_session_manifest,
)
from houmao.agents.realm_controller.models import LaunchPlan, RoleInjectionPlan
from houmao.execution.context import observed_local_binding
from houmao.hook_observation.kimi_journal import kimi_native_workspace_path
from tests.fixtures.gateway_access import (
    FixtureProofAuth,
    configure_fixture_gateway_access,
    enroll_fixture_admin,
    fixture_admin_key,
    gateway_fixture_client,
)


_E2E_KIMI_PEER = """
import json
import os
from pathlib import Path
import sys
import time

os.umask(0o077)
session = "e2e-session-1"
wire = Path(os.environ["HOUMAO_PEER_WIRE"])
ordinal = 0

def send(frame):
    print(json.dumps({"jsonrpc": "2.0", **frame}), flush=True)

def reply(request, result):
    send({"id": request["id"], "result": result})

def record(row):
    with wire.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"agentId": "main", **row}) + "\\n")

def update(payload):
    send({"method": "session/update", "params": {"sessionId": session, "update": payload}})

def config():
    return {"configOptions": [
        {"id": "model", "type": "select", "currentValue": "local-qwen", "options": [{"value": "local-qwen"}]},
        {"id": "mode", "type": "select", "currentValue": "auto", "options": [{"value": "auto"}]},
    ]}

def receive():
    line = sys.stdin.readline()
    return json.loads(line) if line else None

while (frame := receive()) is not None:
    method = frame["method"]
    params = frame.get("params", {})
    if method == "initialize":
        reply(frame, {
            "protocolVersion": 1,
            "agentInfo": {"version": "2.6.0"},
            "agentCapabilities": {"sessionCapabilities": {"close": {}, "resume": {}}},
        })
    elif method == "session/new":
        wire.parent.mkdir(parents=True, exist_ok=True)
        (wire.parents[2] / "state.json").write_text(json.dumps({"id": session, "cwd": os.getcwd()}))
        record({"type": "metadata"})
        reply(frame, {**config(), "sessionId": session})
    elif method == "session/prompt":
        [block] = params["prompt"]
        text = block["text"]
        prompt_id = f"prompt-{ordinal}"
        record({
            "type": "turn.prompt",
            "turnId": ordinal,
            "promptId": prompt_id,
            "origin": {"kind": "user"},
            "input": [block],
        })
        if "LONG_STREAM_TOOL" in text:
            update({"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "planning"}})
            time.sleep(0.08)
            update({"sessionUpdate": "tool_call", "toolCallId": "tc-1", "status": "in_progress"})
            time.sleep(0.55)
            update({"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "status": "completed"})
            update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "done"}})
            reason = "completed"
        elif "SILENT_TOOL" in text:
            update({"sessionUpdate": "tool_call", "toolCallId": "tc-silent", "status": "in_progress"})
            time.sleep(0.32)
            update({"sessionUpdate": "tool_call_update", "toolCallId": "tc-silent", "status": "completed"})
            reason = "completed"
        elif "CANCEL_ME" in text:
            cancel_msg = receive()
            assert cancel_msg == {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": session}}
            reason = "cancelled"
        elif "IGNORE_CANCEL" in text:
            cancel_msg = receive()
            assert cancel_msg == {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": session}}
            continue
        else:
            reason = "completed"
        record({
            "type": "context.append_loop_event",
            "event": {"type": "content.part", "turnId": str(ordinal), "part": {"type": "text", "text": f"e2e-answer-{ordinal}"}},
        })
        record({"type": "turn.ended", "turnId": ordinal, "reason": reason})
        record({
            "type": "prompt.aborted" if reason == "cancelled" else "prompt.completed",
            "promptId": prompt_id,
            "reason": reason,
        })
        ordinal += 1
        reply(frame, {"stopReason": "cancelled" if reason == "cancelled" else "end_turn"})
    elif method == "session/close":
        reply(frame, None)
    else:
        raise AssertionError(method)
"""


def _parse_sse_events(raw_body: str) -> list[dict[str, object]]:
    """Decode `data: {...}` SSE lines from an AG-UI run response body."""

    events: list[dict[str, object]] = []
    for line in raw_body.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line[len("data: ") :]))
    return events


def test_service_turn_liveness_end_to_end_streaming_and_cancel_first_timeouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise provider -> owner socket -> gateway -> AG-UI live streaming and timeout semantics."""

    configure_fixture_gateway_access(tmp_path, monkeypatch)
    generation = "e2e-generation"
    runtime_id = "e2e-kimi-service"
    incarnation = "e2e-incarnation"
    home = tmp_path / "home"
    workspace = tmp_path / "workspace"
    home.mkdir(mode=0o700)
    workspace.mkdir(mode=0o700)
    executable = tmp_path / "kimi"
    executable.write_text(f"#!{sys.executable}\n{_E2E_KIMI_PEER}", encoding="utf-8")
    executable.chmod(0o700)
    wire = kimi_native_workspace_path(home, workspace) / "e2e-session-1" / "agents/main/wire.jsonl"
    manifest_path = default_manifest_path(tmp_path, "kimi_acp", runtime_id)
    owner_root = manifest_path.parent / "service" / incarnation
    owner_root.mkdir(parents=True, mode=0o700)
    socket_path_tmux = str(tmp_path / "tmux.sock")

    monkeypatch.setattr(KimiAcpServiceProvider, "_begin_usage", lambda *_: None)
    monkeypatch.setattr(service_runtime, "_PROMPT_SOCKET_READ_TIMEOUT", 0.25)

    owner_config = ServiceOwnerConfig(
        backend="kimi_acp",
        executable=str(executable),
        arguments=["acp"],
        working_directory=workspace,
        home_path=home,
        environment={"KIMI_CODE_HOME": str(home), "HOUMAO_PEER_WIRE": str(wire)},
        metadata={"kimi_acp": {"detected_version": "2.6.0", "permission_mode": "auto"}},
        root=owner_root,
        manifest_path=manifest_path,
        agent_id="e2e-agent",
        runtime_session_id=runtime_id,
        generation_id=generation,
        service_incarnation=incarnation,
    )
    provider = create_kimi_service_provider(owner_config)
    owner = ServiceOwner(owner_config, provider, heartbeat_interval_seconds=0.05)

    backend_state = ManagedServiceSessionState(
        runtime_session_id=runtime_id,
        generation_id=generation,
        service_incarnation=incarnation,
        native_session_id=provider.native_session_id,
        working_directory=str(workspace),
        tmux_session_name="HOUMAO-e2e-svc",
        tmux_pane_id="%0",
        tmux_window_id="@0",
    ).to_payload()
    plan = LaunchPlan(
        backend="kimi_acp",
        tool="kimi",
        executable=str(executable),
        args=["acp"],
        working_directory=workspace,
        home_env_var="KIMI_CODE_HOME",
        home_path=home,
        env={},
        env_var_names=[],
        role_injection=RoleInjectionPlan(
            method="native_home_system_prompt", role_name="role", prompt="role prompt"
        ),
        metadata={
            "tmux_socket_path": socket_path_tmux,
            "managed_service_identity": {
                "agent_id": "e2e-agent",
                "runtime_session_id": runtime_id,
                "generation": generation,
            },
        },
        execution_binding=observed_local_binding(
            working_directory=workspace,
            runtime_root=tmp_path / "runtime",
            registry_root=tmp_path / "registry",
            tmux_socket=socket_path_tmux,
        ),
    )
    raw_manifest = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=plan,
            role_name="role",
            brain_manifest_path=tmp_path / "brain.yaml",
            backend_state=backend_state,
            agent_name="HOUMAO-e2e-svc",
            agent_id="e2e-agent",
            tmux_session_name="HOUMAO-e2e-svc",
            session_id=runtime_id,
            agent_def_dir=tmp_path / "agents",
            registry_generation_id=generation,
        )
    )
    write_session_manifest(manifest_path, raw_manifest)
    manifest = parse_session_manifest_payload(raw_manifest, source=str(manifest_path))
    paths = ensure_gateway_capability(
        GatewayCapabilityPublication(
            manifest_path=manifest_path,
            backend="kimi_acp",
            tool="kimi",
            session_id=runtime_id,
            tmux_session_name="HOUMAO-e2e-svc",
            working_directory=workspace,
            backend_state=backend_state,
            agent_def_dir=tmp_path / "agents",
        )
    )

    sock_dir = Path(f"/tmp/houmao-e2e-svc-{os.getpid()}-{time.monotonic_ns()}")
    sock_dir.mkdir(mode=0o700)
    sock_path = sock_dir / "owner.sock"
    birth = _dispatch_origin_birth_token(os.getpid())
    assert birth is not None
    assert provider.process_birth_token is not None
    server = service_owner._ServiceServer(sock_path, owner)
    sock_path.chmod(0o600)
    entry = sock_path.stat()
    descriptor = ServiceDescriptor(
        agent_id="e2e-agent",
        manifest_path=manifest_path,
        runtime_session_id=runtime_id,
        generation_id=generation,
        service_incarnation=incarnation,
        native_session_id=provider.native_session_id,
        owner_pid=os.getpid(),
        owner_birth_token=birth,
        native_pid=provider.process_id,
        native_birth_token=provider.process_birth_token,
        socket_path=sock_path,
        socket_device=entry.st_dev,
        socket_inode=entry.st_ino,
    )
    write_service_record(owner_root / "descriptor.json", descriptor)
    owner.observe(persist=True)
    server_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    server_thread.start()

    session = ManagedServiceSession.from_launch_plan(
        launch_plan=plan,
        session_manifest_path=manifest_path,
        state=ManagedServiceSessionState.from_payload(backend_state),
        provider_start=False,
    )
    controller = SimpleNamespace(
        registry_generation_id=generation,
        backend_session=session,
        require_managed_control_owner=lambda: manifest,
        execution_scope=nullcontext,
        observe_managed_service=session.observe_managed_service,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.require_active_managed_control_manifest",
        lambda *_a, **_k: manifest,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.owner_admission._owner_manifest",
        lambda *_a, **_k: manifest,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_: controller,
    )
    monkeypatch.setattr(
        GatewayServiceRuntime, "_verified_owner_manifest", lambda *_, **__: manifest
    )

    gw_runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=paths.gateway_root, host="127.0.0.1", port=43130
    )
    app_client = gateway_fixture_client(gw_runtime)
    admin, signer = fixture_admin_key(tmp_path, "e2e-service-admin")
    gw_runtime.start()

    def _wait_request(
        op_id: str, *, timeout: float = 5.0, require_idle: bool = True
    ) -> dict[str, object]:
        deadline = time.monotonic() + timeout
        settled: dict[str, object] | None = None
        while time.monotonic() < deadline:
            if settled is None:
                resp = app_client.get(f"/v1/control/service/requests/{op_id}")
                if resp.status_code == 200:
                    payload = resp.json()
                    if payload["state"] in {"completed", "interrupted", "failed", "uncertain"}:
                        settled = payload
            if settled is not None:
                if not require_idle:
                    return settled
                status = app_client.get("/v1/status").json()
                if status["active_execution"] == "idle":
                    return settled
            time.sleep(0.03)
        raise AssertionError(f"Request {op_id} did not settle within {timeout}s")

    try:
        with app_client:
            enroll_fixture_admin(app_client, admin, signer)
            app_client.auth = FixtureProofAuth(signer, purpose="caller")

            # 1. AG-UI run streams advancing live activity past 2.5x socket watchdog and finishes cleanly.
            run_resp = app_client.post(
                "/v1/ag-ui/runs",
                json={
                    "threadId": "e2e-thread",
                    "runId": "e2e-run-1",
                    "state": {},
                    "messages": [{"id": "m1", "role": "user", "content": "LONG_STREAM_TOOL"}],
                    "tools": [],
                    "context": [],
                    "forwardedProps": {},
                },
            )
            assert run_resp.status_code == 200, run_resp.text
            sse_events = _parse_sse_events(run_resp.text)
            assert sse_events[0]["type"] == "RUN_STARTED"
            assert sse_events[-1]["type"] == "RUN_FINISHED"
            activity_snapshots = [
                json.loads(str(evt["content"]))
                for evt in sse_events
                if evt.get("type") == "ACTIVITY_SNAPSHOT"
                and evt.get("activityType") == "houmao.service.request"
            ]
            seen_phases = {
                snap["activity"]["phase"]
                for snap in activity_snapshots
                if isinstance(snap.get("activity"), dict)
            }
            assert "tool_running" in seen_phases
            text_deltas = [
                evt["delta"] for evt in sse_events if evt.get("type") == "TEXT_MESSAGE_CONTENT"
            ]
            assert text_deltas == ["e2e-answer-0"]

            # 2. Silent active tool call pauses inactivity_timeout_seconds and completes cleanly.
            tool_resp = app_client.post(
                "/v1/control/prompt",
                json={"prompt": "SILENT_TOOL", "inactivity_timeout_seconds": 0.12},
            )
            assert tool_resp.status_code == 200, tool_resp.text
            settled_tool = _wait_request(tool_resp.json()["operation_id"])
            assert settled_tool["state"] == "completed"

            # 3. Configured wall-clock timeout cancels cleanly into interrupted without blocked_reconciliation.
            cancel_resp = app_client.post(
                "/v1/control/prompt",
                json={"prompt": "CANCEL_ME", "turn_timeout_seconds": 0.12},
            )
            assert cancel_resp.status_code == 200, cancel_resp.text
            settled_cancel = _wait_request(cancel_resp.json()["operation_id"])
            assert settled_cancel["state"] == "interrupted"
            assert any(
                isinstance(evt.get("payload"), dict)
                and evt["payload"].get("timeout_reason") == "turn_timeout"
                for evt in settled_cancel["events"]  # type: ignore[index]
            )
            status_after_cancel = app_client.get("/v1/status").json()
            assert status_after_cancel["request_admission"] == "open"
            assert status_after_cancel["service"]["can_accept_prompt_now"] is True

            # Follow-up prompt succeeds immediately on the same persistent service process.
            followup_resp = app_client.post("/v1/control/prompt", json={"prompt": "HELLO_AGAIN"})
            assert followup_resp.status_code == 200, followup_resp.text
            assert _wait_request(followup_resp.json()["operation_id"])["state"] == "completed"

            # 4. Ignored cancel degrades to uncertain and closes admission.
            monkeypatch.setattr(kimi_acp_service, "_CANCEL_TIMEOUT", 0.15)
            stuck_resp = app_client.post(
                "/v1/control/prompt",
                json={"prompt": "IGNORE_CANCEL", "turn_timeout_seconds": 0.1},
            )
            assert stuck_resp.status_code == 200, stuck_resp.text
            settled_stuck = _wait_request(stuck_resp.json()["operation_id"], require_idle=False)
            assert settled_stuck["state"] == "uncertain"
            status_after_stuck = app_client.get("/v1/status").json()
            assert status_after_stuck["request_admission"] != "open"
    finally:
        gw_runtime.shutdown()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2.0)
        provider.close()
        sock_path.unlink(missing_ok=True)
        sock_dir.rmdir()
