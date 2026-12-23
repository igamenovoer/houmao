"""Exercise persistent Kimi ACP against a real subprocess and controlled native journal."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import sys
import threading

import pytest

from houmao.agents.realm_controller.backends.kimi_acp_service import (
    KimiAcpServiceProvider,
    create_kimi_service_provider,
)
from houmao.agents.realm_controller.backends.service_runtime import (
    ServiceOperationContext,
    ServiceOwnerConfig,
)
from houmao.agents.realm_controller.backends.tmux_runtime import create_tmux_session
from houmao.agents.realm_controller.errors import (
    BackendExecutionError,
    ServiceStartupCheck,
    ServiceStartupCompatibilityError,
)
from houmao.hook_observation.kimi_journal import kimi_native_workspace_path
from houmao.agents.realm_controller.registry_storage import load_managed_agent_record_by_agent_id
from houmao.agents.realm_controller.runtime import start_runtime_session
from houmao.execution.tmux import TmuxServer, tmux_server_scope
from houmao.execution.tmux_selection import ResolvedTmuxServer


_PEER = """
import json
import os
from pathlib import Path
import sys

if sys.argv[1:] == ["--version"]:
    print(os.environ.get("HOUMAO_PEER_VERSION", "2.6.0"))
    sys.exit(0)
os.umask(0o077)
root = Path(os.environ["HOUMAO_PEER_ROOT"])
(root / "peer.pid").write_text(str(os.getpid()))
session = "session-1"
wire = Path(os.environ["HOUMAO_PEER_WIRE"])
ordinal = 0

def send(frame):
    print(json.dumps({"jsonrpc": "2.0", **frame}), flush=True)

def reply(request, result):
    send({"id": request["id"], "result": result})

def record(row):
    with wire.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"agentId": "main", **row}) + "\\n")

def updates(text):
    send({"method": "session/update", "params": {"sessionId": session, "update": {
        "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}}})

def config(mode="default"):
    def option(name, value):
        return {"id": name, "type": "select", "currentValue": value, "options": [{"value": value}]}
    return {"configOptions": [option("model", "local-qwen"), option("mode", mode)]}

def receive():
    line = sys.stdin.readline()
    return json.loads(line) if line else None

def reverse(method, params, request_id):
    send({"id": request_id, "method": method, "params": params})
    answer = receive()
    assert answer["id"] == request_id
    return answer

while (frame := receive()) is not None:
    method = frame["method"]
    with (root / "request-methods.jsonl").open("a") as log:
        log.write(json.dumps(method) + "\\n")
    params = frame.get("params", {})
    if method == "initialize":
        assert sys.argv[1:] == ["acp"] and params["clientCapabilities"] == {}
        version = os.environ.get("HOUMAO_PEER_VERSION", "2.6.0")
        capabilities = {"close": {}}
        if os.environ.get("HOUMAO_PEER_CONTINUATION", "resume") == "resume":
            capabilities["resume"] = {}
        protocol = json.loads(os.environ.get("HOUMAO_PEER_PROTOCOL", "1"))
        sessions = json.loads(os.environ.get("HOUMAO_PEER_SESSION_CAPABILITIES", json.dumps(capabilities)))
        reply(frame, {"protocolVersion": protocol, "agentInfo": {"version": version},
                      "agentCapabilities": {"sessionCapabilities": sessions,
                          "loadSession": os.environ.get("HOUMAO_PEER_CONTINUATION") == "load"}})
    elif method in ("session/new", "session/resume", "session/load"):
        assert params["cwd"] == os.getcwd() and params["mcpServers"] == []
        if method == "session/new":
            wire.parent.mkdir(parents=True)
            (wire.parents[2] / "state.json").write_text(json.dumps({"id": session, "cwd": os.getcwd()}))
            record({"type": "metadata"})
            reply(frame, {**config(os.environ.get("HOUMAO_PEER_START_MODE", "default")), "sessionId": session})
        else:
            assert params["sessionId"] == session
            if method == "session/load":
                updates("HISTORICAL ACP TEXT")
            reply(frame, config(os.environ.get("HOUMAO_PEER_START_MODE", "default")))
    elif method == "session/set_config_option":
        expected_mode = os.environ.get("HOUMAO_PEER_EXPECT_MODE", "auto")
        assert params == {"sessionId": session, "configId": "mode", "value": expected_mode}
        reply(frame, config(os.environ.get("HOUMAO_PEER_ECHO_MODE", expected_mode)))
    elif method == "session/prompt":
        assert params["sessionId"] == session
        [block] = params["prompt"]
        text = block["text"]
        if text == "disconnect":
            sys.exit(0)
        if text == "no native turn":
            reply(frame, {"stopReason": "end_turn"})
            continue
        prompt_id = f"prompt-{ordinal}"
        input_block = {**block, "text": "wrong request input"} if text == "foreign input" else block
        record({"type": "turn.prompt", "turnId": ordinal, "promptId": prompt_id,
                "origin": {"kind": "user"}, "input": [input_block]})
        updates("UNCORRELATED ACP TEXT")
        if text == "permissions":
            permission = {"sessionId": session, "options": [
                {"optionId": "approve_once", "kind": "allow_once"},
                {"optionId": "reject", "kind": "reject_once"}]}
            assert reverse("session/request_permission", permission, "approval")["result"] == {
                "outcome": {"outcome": "selected", "optionId": "reject"}}
            question = {"sessionId": session, "options": [{"optionId": "q0_a", "kind": "allow_once"}]}
            assert reverse("session/request_permission", question, "question")["result"] == {
                "outcome": {"outcome": "cancelled"}}
            assert reverse("fs/read_text_file", {"sessionId": session}, "unsupported")["error"]["code"] == -32601
        if text == "hold":
            assert receive() == {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": session}}
        if text == "stream_activity":
            send({"method": "session/update", "params": {"sessionId": session, "update": {
                "sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "thinking step"}}}})
            send({"method": "session/update", "params": {"sessionId": session, "update": {
                "sessionUpdate": "tool_call", "toolCallId": "tc-1", "status": "in_progress"}}})
            send({"method": "session/update", "params": {"sessionId": session, "update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "status": "completed"}}})
            updates("STREAMED ACP MESSAGE")
        if text == "silent_tool":
            import time as _time
            send({"method": "session/update", "params": {"sessionId": session, "update": {
                "sessionUpdate": "tool_call", "toolCallId": "tc-slow", "status": "in_progress"}}})
            _time.sleep(0.25)
            send({"method": "session/update", "params": {"sessionId": session, "update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "tc-slow", "status": "completed"}}})
        if text == "idle_stall":
            assert receive() == {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": session}}
        if text == "ignore_cancel":
            assert receive() == {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": session}}
            continue
        reason = "cancelled" if text in ("hold", "idle_stall") else "failed" if text == "fail" else "completed"
        record({"type": "context.append_loop_event", "event": {"type": "content.part",
            "turnId": str(ordinal), "part": {"type": "text", "text": f"journal {ordinal}"}}})
        record({"type": "turn.ended", "turnId": ordinal, "reason": reason})
        record({"type": "prompt.aborted" if reason == "cancelled" else "prompt.completed",
                "promptId": prompt_id, "reason": reason})
        ordinal += 1
        reply(frame, {"stopReason": "cancelled" if reason == "cancelled" else "end_turn"})
        updates("LATE ACP TEXT")
    elif method == "session/close":
        reply(frame, None)
    else:
        raise AssertionError(method)
"""


@pytest.fixture
def peer_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ServiceOwnerConfig:
    """Create one explicitly selected local subprocess with no ambient credentials."""

    executable = tmp_path / "kimi"
    executable.write_text(f"#!{sys.executable}\n{_PEER}")
    executable.chmod(0o700)
    home, workspace, owner = (tmp_path / name for name in ("home", "workspace", "owner"))
    for directory in (home, workspace, owner):
        directory.mkdir(mode=0o700)
    wire = kimi_native_workspace_path(home, workspace) / "session-1" / "agents/main/wire.jsonl"
    monkeypatch.setattr(KimiAcpServiceProvider, "_begin_usage", lambda *_: None)
    return ServiceOwnerConfig(
        backend="kimi_acp",
        executable=str(executable),
        arguments=["acp"],
        working_directory=workspace,
        home_path=home,
        environment={
            "KIMI_CODE_HOME": str(home),
            "HOUMAO_PEER_ROOT": str(owner),
            "HOUMAO_PEER_WIRE": str(wire),
        },
        metadata={"kimi_acp": {"detected_version": "2.6.0", "permission_mode": "auto"}},
        root=owner,
        manifest_path=tmp_path / "manifest.json",
        agent_id="managed-agent",
        runtime_session_id="runtime-session",
        generation_id="generation",
        service_incarnation="incarnation",
    )


def _operation(
    config: ServiceOwnerConfig, name: str
) -> tuple[ServiceOperationContext, list[str | None], threading.Event]:
    """Capture owner callback order without depending on wall-clock events."""

    directory = config.root / name
    directory.mkdir()
    events: list[str | None] = []
    handed_off = threading.Event()

    def record(native: str | None) -> None:
        events.append(native)
        handed_off.set()

    return (
        ServiceOperationContext(
            name, directory, lambda: events.append("authorized"), record, lambda _: None
        ),
        events,
        handed_off,
    )


def test_kimi_service_permits_one_pending_operation_and_only_exact_cancel(
    peer_config: ServiceOwnerConfig,
) -> None:
    provider = create_kimi_service_provider(peer_config)
    try:
        pid, birth = provider.process_id, provider.process_birth_token
        first, callbacks, _ = _operation(peer_config, "first")
        result = provider.prompt("permissions", execution_model=None, operation=first)
        assert result.outcome == "completed" and result.native_turn_id == "0"
        assert [event.message for event in result.events if event.kind == "assistant"] == [
            "journal 0"
        ]
        assert callbacks == ["authorized", None, "0"]
        receipt = json.loads((first.turn_dir / "kimi-native-turn.json").read_text())
        assert receipt["process_id"] == pid and receipt["process_birth_token"] == birth
        assert receipt["terminal"] == "completed" and receipt["native_turn_id"] == "0"
        interval = Path(receipt["journal_path"]).read_bytes()[
            receipt["journal_baseline_offset"] : receipt["journal_settled_offset"]
        ]
        assert interval.endswith(b"\n") and b"prompt.completed" in interval
        assert b"metadata" not in interval
        second, _, handed_off = _operation(peer_config, "second")
        with ThreadPoolExecutor() as executor:
            pending = executor.submit(
                provider.prompt, "hold", execution_model=None, operation=second
            )
            assert handed_off.wait(3)
            assert not provider.cancel(first.request_id)
            assert provider.cancel(second.request_id)
            assert not provider.cancel(second.request_id)
            result = pending.result(timeout=3)
        assert result.outcome == "interrupted" and result.native_turn_id == "1"
        assert provider.connection_ready and provider.process_id == pid
        stopped = json.loads((second.turn_dir / "kimi-native-turn.json").read_text())
        assert stopped["terminal"] == "interrupted"
    finally:
        provider.close()


@pytest.mark.parametrize(
    ("text", "outcome"),
    [
        ("fail", "failed"),
        ("no native turn", "uncertain"),
        ("foreign input", "uncertain"),
        ("disconnect", "uncertain"),
    ],
)
def test_kimi_does_not_accept_bare_end_turn_or_disconnection_as_success(
    peer_config: ServiceOwnerConfig, monkeypatch: pytest.MonkeyPatch, text: str, outcome: str
) -> None:
    monkeypatch.setattr(
        "houmao.agents.realm_controller.backends.kimi_acp_service._JOURNAL_TIMEOUT", 0.2
    )
    provider = create_kimi_service_provider(peer_config)
    operation, _, _ = _operation(peer_config, "operation")
    try:
        result = provider.prompt(text, execution_model=None, operation=operation)
        assert result.outcome == outcome
        assert provider.connection_ready == (outcome == "failed")
        assert (operation.turn_dir / "kimi-native-turn.json").exists() == (outcome == "failed")
    finally:
        provider.close()
    assert (peer_config.root / "request-methods.jsonl").read_text().count("session/prompt") == 1


def test_unapproved_or_slash_prompt_cannot_write_a_native_frame(
    peer_config: ServiceOwnerConfig,
) -> None:
    provider = create_kimi_service_provider(peer_config)
    operation, callbacks, _ = _operation(peer_config, "operation")

    def revoked() -> None:
        raise BackendExecutionError("Revoked dispatch")

    try:
        with pytest.raises(BackendExecutionError, match="slash command"):
            provider.prompt("/clear", execution_model=None, operation=operation)
        fenced = ServiceOperationContext(
            operation.request_id,
            operation.turn_dir,
            revoked,
            operation.record_handoff,
            operation.publish_event,
        )
        with pytest.raises(BackendExecutionError, match="Revoked dispatch"):
            provider.prompt("text", execution_model=None, operation=fenced)
        assert provider.connection_ready and not callbacks
        assert "session/prompt" not in (peer_config.root / "request-methods.jsonl").read_text()
    finally:
        provider.close()


def test_exact_load_requires_the_workspace_and_replay_cannot_create_output(
    peer_config: ServiceOwnerConfig,
) -> None:
    exact = peer_config.model_copy(update={"session_id": "session-1"})
    with pytest.raises(BackendExecutionError, match="selected private workspace"):
        create_kimi_service_provider(exact)
    assert not (exact.root / "request-methods.jsonl").exists()
    wire = Path(exact.environment["HOUMAO_PEER_WIRE"])
    wire.parent.mkdir(parents=True)
    state = wire.parents[2] / "state.json"
    state.write_text(json.dumps({"id": "session-1", "cwd": str(exact.home_path)}))
    state.chmod(0o600)
    with pytest.raises(BackendExecutionError, match="selected private workspace"):
        create_kimi_service_provider(exact)
    state.write_text(json.dumps({"id": "session-1", "cwd": str(exact.working_directory)}))
    wire.write_text(json.dumps({"type": "turn.prompt", "agentId": "main", "turnId": 99}) + "\n")
    wire.chmod(0o600)
    exact = exact.model_copy(
        update={"environment": {**exact.environment, "HOUMAO_PEER_CONTINUATION": "load"}}
    )
    provider = create_kimi_service_provider(exact)
    try:
        operation, _, _ = _operation(exact, "post-load")
        result = provider.prompt("plain prompt", execution_model=None, operation=operation)
        assert result.outcome == "completed"
        assert [event.message for event in result.events if event.kind == "assistant"] == [
            "journal 0"
        ]
        assert "session/load" in (exact.root / "request-methods.jsonl").read_text()
    finally:
        provider.close()


@pytest.mark.parametrize(
    ("mode", "expected"), [("auto", "auto"), ("manual", "default"), ("yolo", "yolo")]
)
def test_permission_mode_binds_on_fresh_and_exact_start(
    peer_config: ServiceOwnerConfig, mode: str, expected: str
) -> None:
    """Project the selected mode on the original conversation and its exact continuation."""

    config = peer_config.model_copy(
        update={
            "metadata": {"kimi_acp": {**peer_config.metadata["kimi_acp"], "permission_mode": mode}},
            "environment": {
                **peer_config.environment,
                "HOUMAO_PEER_START_MODE": "plan",
                "HOUMAO_PEER_EXPECT_MODE": expected,
            },
        }
    )
    provider = create_kimi_service_provider(config)
    try:
        session_id = provider.native_session_id
        assert provider.connection_ready
        assert json.loads((config.root / "kimi-acp-binding.json").read_text())["native_mode"] == (
            expected
        )
    finally:
        provider.close()

    resumed_root = config.root / "resume"
    resumed_root.mkdir()
    exact = config.model_copy(
        update={
            "root": resumed_root,
            "session_id": session_id,
            "environment": {**config.environment, "HOUMAO_PEER_ROOT": str(resumed_root)},
        }
    )
    provider = create_kimi_service_provider(exact)
    try:
        assert provider.native_session_id == session_id
        assert provider.connection_ready
        binding = json.loads((resumed_root / "kimi-acp-binding.json").read_text())
        assert binding["binding_method"] == "session/resume"
        assert binding["native_mode"] == expected
    finally:
        provider.close()


def test_permission_mismatch_blocks_readiness(peer_config: ServiceOwnerConfig) -> None:
    """Require the native binding to confirm the requested launch policy."""

    config = peer_config.model_copy(
        update={"environment": {**peer_config.environment, "HOUMAO_PEER_ECHO_MODE": "yolo"}}
    )
    with pytest.raises(ServiceStartupCompatibilityError) as exc_info:
        create_kimi_service_provider(config)
    assert exc_info.value.check is ServiceStartupCheck.KIMI_PERMISSION_MODE
    assert not (config.root / "kimi-acp-binding.json").exists()


def test_kimi_native_permission_failure_rolls_back_runtime(
    peer_config: ServiceOwnerConfig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Reject the exact provider's mismatched posture and withdraw only the failed birth."""

    if shutil.which("tmux") is None:
        pytest.skip("tmux is unavailable")
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(tmp_path / "registry"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    Path(peer_config.executable).write_text(
        f"#!{sys.executable}\n{_PEER.replace('HOUMAO_PEER_', 'TEST_KIMI_PEER_')}"
    )
    definitions = tmp_path / "definitions"
    role = definitions / "roles/r/system-prompt.md"
    role.parent.mkdir(parents=True)
    role.write_text("Synthetic permission verification")
    (peer_config.home_path / "config.toml").write_text(
        'default_model = "local-qwen"\n'
        '[providers.test]\ntype = "moonshot"\n'
        '[models.local-qwen]\nprovider = "test"\nmodel = "local-qwen"\n'
    )
    credentials = tmp_path / "vars.env"
    credentials.touch()
    manifest = tmp_path / "brain.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 3,
                "inputs": {"tool": "kimi"},
                "runtime": {
                    "launch_executable": peer_config.executable,
                    "launch_home_selector": {
                        "env_var": "KIMI_CODE_HOME",
                        "value": str(peer_config.home_path),
                    },
                    "launch_contract": {
                        "adapter_defaults": {"args": []},
                        "requested_overrides": {"preset": None, "direct": None},
                        "env_records": {
                            **{
                                name.replace("HOUMAO_PEER_", "TEST_KIMI_PEER_"): value
                                for name, value in peer_config.environment.items()
                                if name.startswith("HOUMAO_PEER_")
                            },
                            "TEST_KIMI_PEER_ECHO_MODE": "yolo",
                        },
                    },
                },
                "credentials": {
                    "env_contract": {"source_file": str(credentials), "allowlisted_env_vars": []}
                },
            }
        )
    )
    socket = str(tmp_path / "t.sock")
    runtime_root = tmp_path / "runtime"
    with tmux_server_scope(socket):
        server = TmuxServer()
        create_tmux_session(
            session_name="sentinel", working_directory=peer_config.working_directory
        )
        try:
            with pytest.raises(ServiceStartupCompatibilityError) as error:
                start_runtime_session(
                    agent_def_dir=definitions,
                    brain_manifest_path=manifest,
                    role_name="r",
                    runtime_root=runtime_root,
                    mode="service",
                    working_directory=peer_config.working_directory,
                    agent_name="policy-check",
                    agent_id="policy-check",
                    tmux_session_name="policy-check",
                    resolved_tmux_server=ResolvedTmuxServer(socket, True),
                )
            assert error.value.check is ServiceStartupCheck.KIMI_PERMISSION_MODE
            assert server.list_sessions() == {"sentinel"}
        finally:
            server.command(["kill-server"], no_start=True)

    native_pid = int((peer_config.root / "peer.pid").read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(native_pid, 0)
    assert load_managed_agent_record_by_agent_id("policy-check") is None
    assert not list(runtime_root.rglob("manifest.json"))


@pytest.mark.parametrize(
    ("metadata_version", "peer_version"),
    [("2.6.0", "2.6.0"), ("2.7.2", "2.7.2"), ("2.7.2-rc.1", "2.7.2rc1")],
)
def test_verified_peer_binding_records_the_actual_tool_version(
    peer_config: ServiceOwnerConfig, metadata_version: str, peer_version: str
) -> None:
    """Allow later builds and compare equivalent version spellings by normalized values."""

    config = peer_config.model_copy(
        update={
            "metadata": {"kimi_acp": {"detected_version": metadata_version}},
            "environment": {**peer_config.environment, "HOUMAO_PEER_VERSION": peer_version},
        }
    )
    provider = create_kimi_service_provider(config)
    try:
        assert provider.connection_ready and provider.native_session_id == "session-1"
        binding = json.loads((config.root / "kimi-acp-binding.json").read_text())
        assert binding["tool_version"] == peer_version
        assert binding["agent_capabilities"]["sessionCapabilities"]["resume"] == {}
    finally:
        provider.close()


@pytest.mark.parametrize(
    ("environment", "check"),
    [
        ({"HOUMAO_PEER_VERSION": "2.7.2"}, ServiceStartupCheck.KIMI_VERSION),
        ({"HOUMAO_PEER_VERSION": "invalid"}, ServiceStartupCheck.KIMI_VERSION),
        ({"HOUMAO_PEER_PROTOCOL": "2"}, ServiceStartupCheck.KIMI_PROTOCOL),
        ({"HOUMAO_PEER_PROTOCOL": "true"}, ServiceStartupCheck.KIMI_PROTOCOL),
        ({"HOUMAO_PEER_SESSION_CAPABILITIES": "[]"}, ServiceStartupCheck.KIMI_CAPABILITIES),
    ],
)
def test_incompatible_handshake_fails_before_session_creation(
    peer_config: ServiceOwnerConfig, environment: dict[str, str], check: ServiceStartupCheck
) -> None:
    """Check executable identity independently of protocol and capability verification."""

    config = peer_config.model_copy(
        update={"environment": {**peer_config.environment, **environment}}
    )
    with pytest.raises(ServiceStartupCompatibilityError) as exc_info:
        create_kimi_service_provider(config)
    assert exc_info.value.check is check
    assert (config.root / "request-methods.jsonl").read_text().splitlines() == ['"initialize"']
    assert not (config.root / "kimi-acp-binding.json").exists()


def test_below_floor_executable_is_refused_before_spawning_acp_peer(
    peer_config: ServiceOwnerConfig,
) -> None:
    """Reject a launch plan below the configured minimum before ACP can run."""

    config = peer_config.model_copy(
        update={"metadata": {"kimi_acp": {"detected_version": "2.5.9"}}}
    )
    with pytest.raises(ServiceStartupCompatibilityError) as exc_info:
        create_kimi_service_provider(config)
    assert exc_info.value.check is ServiceStartupCheck.KIMI_EXECUTABLE_VERSION
    assert not (config.root / "request-methods.jsonl").exists()


def test_advertised_model_must_match_explicit_launch_selection(
    peer_config: ServiceOwnerConfig,
) -> None:
    config = peer_config.model_copy(
        update={
            "metadata": {
                "kimi_acp": {
                    **peer_config.metadata["kimi_acp"],
                    "configured_model": "different-model",
                }
            }
        }
    )
    with pytest.raises(BackendExecutionError, match="configured native model"):
        create_kimi_service_provider(config)
    assert not (config.root / "kimi-acp-binding.json").exists()


def test_kimi_streams_live_thinking_and_tool_activity_while_journal_stays_authoritative(
    peer_config: ServiceOwnerConfig,
) -> None:
    """Project live ACP thought/tool/message chunks while keeping journal output authoritative."""

    from houmao.agents.realm_controller.managed_control import ServiceTurnActivityV1

    provider = create_kimi_service_provider(peer_config)
    observed: list[ServiceTurnActivityV1] = []
    try:
        directory = peer_config.root / "req-stream"
        directory.mkdir()
        op = ServiceOperationContext(
            request_id="req-stream",
            turn_dir=directory,
            authorize_native_write=lambda: None,
            record_handoff=lambda _: None,
            publish_event=lambda _: None,
            report_activity=observed.append,
        )
        result = provider.prompt("stream_activity", execution_model=None, operation=op)
        assert result.outcome == "completed"
        assistant_texts = [event.message for event in result.events if event.kind == "assistant"]
        assert assistant_texts == ["journal 0"]
        phases = [item.phase for item in observed]
        assert "starting" in phases
        assert "thinking" in phases
        assert "tool_running" in phases
        assert "responding" in phases
        assert max(item.thought_chunks_seen for item in observed) >= 1
        assert max(item.active_tool_count for item in observed) == 1
        assert observed[-1].active_tool_count == 0
    finally:
        provider.close()


def test_kimi_configured_timeout_cancels_cleanly_and_keeps_service_open(
    peer_config: ServiceOwnerConfig,
) -> None:
    """Cancel on configured turn timeout, settle as interrupted, and keep session reusable."""

    provider = create_kimi_service_provider(peer_config)
    try:
        dir1 = peer_config.root / "req-timeout"
        dir1.mkdir()
        op1 = ServiceOperationContext(
            request_id="req-timeout",
            turn_dir=dir1,
            authorize_native_write=lambda: None,
            record_handoff=lambda _: None,
            publish_event=lambda _: None,
            turn_timeout_seconds=0.12,
        )
        first = provider.prompt("hold", execution_model=None, operation=op1)
        assert first.outcome == "interrupted"
        timeout_events = [
            e
            for e in first.events
            if e.payload and e.payload.get("timeout_reason") == "turn_timeout"
        ]
        assert len(timeout_events) == 1
        assert provider.connection_ready is True

        # Follow-up prompt still succeeds on the same live Kimi process without relaunch.
        dir2 = peer_config.root / "req-next"
        dir2.mkdir()
        op2 = ServiceOperationContext(
            request_id="req-next",
            turn_dir=dir2,
            authorize_native_write=lambda: None,
            record_handoff=lambda _: None,
            publish_event=lambda _: None,
        )
        second = provider.prompt("hello", execution_model=None, operation=op2)
        assert second.outcome == "completed"
    finally:
        provider.close()


def test_kimi_inactivity_timeout_pauses_for_active_tools_and_cancels_when_idle(
    peer_config: ServiceOwnerConfig,
) -> None:
    """Pause inactivity timer while a tool runs and cancel cleanly when idle with no tool."""

    provider = create_kimi_service_provider(peer_config)
    try:
        dir1 = peer_config.root / "req-silent-tool"
        dir1.mkdir()
        op1 = ServiceOperationContext(
            request_id="req-silent-tool",
            turn_dir=dir1,
            authorize_native_write=lambda: None,
            record_handoff=lambda _: None,
            publish_event=lambda _: None,
            inactivity_timeout_seconds=0.12,
        )
        tool_result = provider.prompt("silent_tool", execution_model=None, operation=op1)
        assert tool_result.outcome == "completed"

        dir2 = peer_config.root / "req-idle-stall"
        dir2.mkdir()
        op2 = ServiceOperationContext(
            request_id="req-idle-stall",
            turn_dir=dir2,
            authorize_native_write=lambda: None,
            record_handoff=lambda _: None,
            publish_event=lambda _: None,
            inactivity_timeout_seconds=0.12,
        )
        idle_result = provider.prompt("idle_stall", execution_model=None, operation=op2)
        assert idle_result.outcome == "interrupted"
        assert any(
            e.payload and e.payload.get("timeout_reason") == "inactivity_timeout"
            for e in idle_result.events
        )
        assert provider.connection_ready is True
    finally:
        provider.close()


def test_kimi_timeout_degrades_to_uncertain_when_peer_ignores_cancel(
    peer_config: ServiceOwnerConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Degrade to uncertain only when native cancellation fails to settle in time."""

    monkeypatch.setattr(
        "houmao.agents.realm_controller.backends.kimi_acp_service._CANCEL_TIMEOUT", 0.15
    )
    provider = create_kimi_service_provider(peer_config)
    try:
        directory = peer_config.root / "req-ignore-cancel"
        directory.mkdir()
        op = ServiceOperationContext(
            request_id="req-ignore-cancel",
            turn_dir=directory,
            authorize_native_write=lambda: None,
            record_handoff=lambda _: None,
            publish_event=lambda _: None,
            turn_timeout_seconds=0.1,
        )
        result = provider.prompt("ignore_cancel", execution_model=None, operation=op)
        assert result.outcome == "uncertain"
        assert provider.connection_ready is False
    finally:
        provider.close()


def test_kimi_session_journal_resolves_enclosing_git_root_and_preserves_security_guards(
    tmp_path: Path,
) -> None:
    """Resolve Kimi 2.10+ sessions stored under enclosing Git/worktree roots with strict checks."""

    from houmao.agents.realm_controller.backends.kimi_acp_journal import kimi_session_journal

    home = tmp_path / "kimi-home"
    home.mkdir(mode=0o700)

    # 1. Regular Git repo subdirectory: session lives under repo root key, state["cwd"] == subdir.
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    subdir = repo / "sub" / "proj"
    subdir.mkdir(parents=True)
    sibling = repo / "sub" / "other"
    sibling.mkdir(parents=True)

    repo_session = kimi_native_workspace_path(home, repo) / "session-git-1"
    repo_session.mkdir(parents=True)
    state_file = repo_session / "state.json"
    state_file.write_text(
        json.dumps({"id": "session-git-1", "cwd": str(subdir.resolve())}), encoding="utf-8"
    )
    state_file.chmod(0o600)
    assert (
        kimi_session_journal(home, subdir, "session-git-1")
        == repo_session / "agents" / "main" / "wire.jsonl"
    )

    # Sibling directory in the same Git repo MUST NOT adopt subdir's session!
    with pytest.raises(BackendExecutionError, match="missing from the selected private workspace"):
        kimi_session_journal(home, sibling, "session-git-1")

    # 2. Linked Git worktree subdirectory: session lives under main repo root key.
    wt_meta = repo / ".git" / "worktrees" / "wt-a"
    wt_meta.mkdir(parents=True)
    (wt_meta / "commondir").write_text("../..\n", encoding="utf-8")
    wt_root = tmp_path / "wt-a"
    wt_sub = wt_root / "pkg"
    wt_sub.mkdir(parents=True)
    (wt_root / ".git").write_text(f"gitdir: {wt_meta}\n", encoding="utf-8")

    wt_session = kimi_native_workspace_path(home, repo) / "session-wt-1"
    wt_session.mkdir(parents=True)
    wt_state = wt_session / "state.json"
    wt_state.write_text(
        json.dumps({"id": "session-wt-1", "cwd": str(wt_sub.resolve())}), encoding="utf-8"
    )
    wt_state.chmod(0o600)
    assert (
        kimi_session_journal(home, wt_sub, "session-wt-1")
        == wt_session / "agents" / "main" / "wire.jsonl"
    )

    # 3. Symlinked state.json (live or broken) in exact cwd dir MUST be rejected, never bypassed.
    exact_session = kimi_native_workspace_path(home, subdir) / "session-git-1"
    exact_session.mkdir(parents=True)
    (exact_session / "state.json").symlink_to(state_file)
    with pytest.raises(BackendExecutionError, match="missing from the selected private workspace"):
        kimi_session_journal(home, subdir, "session-git-1")

    (exact_session / "state.json").unlink()
    (exact_session / "state.json").symlink_to(tmp_path / "nonexistent-target.json")
    with pytest.raises(BackendExecutionError, match="missing from the selected private workspace"):
        kimi_session_journal(home, subdir, "session-git-1")
