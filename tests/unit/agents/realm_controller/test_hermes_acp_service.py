"""Exercise Hermes ACP multiplexing, reverse permission requests, and settlement."""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
import sys
import time
from typing import Any

import pytest

from houmao.agents.realm_controller.backends import service_runtime
from houmao.agents.realm_controller.backends.dsh_acp_connection import DshAcpConnection
from houmao.agents.realm_controller.backends.hermes_acp_service import (
    HermesAcpServiceProvider,
    _AcpPrompt,
)
from houmao.agents.realm_controller.backends.hermes_native import (
    HermesDaemon,
    HermesDaemonIdentity,
    HermesSessionSnapshot,
)
from houmao.agents.realm_controller.backends.service_runtime import (
    HermesStartupPhase,
    ServiceOperationContext,
    ServiceOwnerConfig,
    _read_hermes_startup_phase,
)
from houmao.agents.realm_controller.errors import ServiceStartupCompatibilityError


_PEER = """
import json
from pathlib import Path
import sys

mode_path = Path("native-edit-mode")

def send(frame):
    print(json.dumps({"jsonrpc": "2.0", **frame}), flush=True)

def update(text):
    send({
        "method": "session/update",
        "params": {
            "sessionId": "local-exact",
            "update": {"sessionUpdate": "agent_message_chunk",
                       "content": {"type": "text", "text": text}},
        },
    })

def tool_update(update, session_id="local-exact"):
    send({"method": "session/update", "params": {"sessionId": session_id, "update": update}})

while line := sys.stdin.readline():
    frame = json.loads(line)
    method = frame.get("method")
    params = frame["params"]
    if method == "initialize":
        result = {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}}
    elif method in {"session/new", "session/load"}:
        if method == "session/load":
            assert params["sessionId"] == "local-exact"
            update("earlier transcript")
        result = {"sessionId": "local-exact", "modes": {"currentModeId": mode_path.read_text() if mode_path.exists() else "default",
                            "availableModes": [{"id": "default"}, {"id": "accept_edits"}, {"id": "dont_ask"}]}}
    elif method == "session/set_mode":
        assert params["sessionId"] == "local-exact"
        mode_path.write_text(params["modeId"])
        result = {}
    elif method == "session/prompt":
        assert params["sessionId"] == "local-exact"
        prompt = params["prompt"][0]["text"]
        if prompt == "viewer eof":
            break
        if prompt == "cancel me":
            cancel = json.loads(sys.stdin.readline())
            assert cancel["method"] == "session/cancel"
            assert cancel["params"]["sessionId"] == "local-exact"
            result = {"stopReason": "cancelled"}
        elif prompt == "tools":
            start = {"sessionUpdate": "tool_call", "toolCallId": "private-id", "title": "private title", "kind": "read"}
            tool_update(start, "another-session")
            tool_update({"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "private thought"}})
            tool_update(start)
            tool_update(start)
            tool_update({"sessionUpdate": "tool_call_update", "toolCallId": "private-id", "status": "completed", "rawOutput": "private output"})
            update(prompt)
            result = {"stopReason": "end_turn"}
        elif prompt == "silent_tool":
            import time as _time
            tool_update({"sessionUpdate": "tool_call", "toolCallId": "slow-1", "status": "in_progress", "kind": "execute"})
            _time.sleep(0.22)
            tool_update({"sessionUpdate": "tool_call_update", "toolCallId": "slow-1", "status": "completed"})
            update("done")
            result = {"stopReason": "end_turn"}
        elif prompt == "ignore_cancel":
            cancel = json.loads(sys.stdin.readline())
            assert cancel["method"] == "session/cancel"
            continue
        else:
            options = [
                {"kind": "allow_always", "optionId": "approve"},
                {"kind": "reject_once", "optionId": "explicit-refusal"},
            ]
            if prompt == "only approval":
                options.pop()
            if prompt == "malformed options":
                options = {"kind": "allow_always", "optionId": "approve"}
            send({
                "id": "permission",
                "method": "terminal/create" if prompt == "unsupported" else "session/request_permission",
                "params": {"sessionId": "local-exact", "options": options},
            })
            update(prompt)
            reply = json.loads(sys.stdin.readline())
            if prompt == "unsupported":
                assert reply["error"]["code"] == -32601
            elif prompt in {"only approval", "malformed options"}:
                assert reply["result"]["outcome"] == {"outcome": "cancelled"}
            else:
                assert reply["result"]["outcome"] == {
                    "outcome": "selected", "optionId": "explicit-refusal",
                }
            result = {"stopReason": "end_turn"}
    else:
        raise RuntimeError(method)
    send({"id": frame["id"], "result": result})
"""


class _Daemon:
    """Model a verified, separately owned daemon over the real ACP child."""

    def __init__(self, home: Path) -> None:
        """Retain the stable private daemon evidence."""

        self.m_identity = HermesDaemonIdentity(
            home, 1, "birth", "instance", 1, str(home), "ws://127.0.0.1:12345"
        )
        self.m_stopped = False

    def ensure(self, *, unattended: bool = False) -> HermesDaemonIdentity:
        """Return the already managed native authority."""

        return self.m_identity

    def discover(self) -> HermesDaemonIdentity:
        """Return the same live native authority."""

        return self.m_identity

    def resolve_session(self, session_id: str) -> HermesSessionSnapshot:
        """Supply exact native workspace and empty admission evidence."""

        assert session_id == "local-exact"
        mode_path = self.m_identity.home / "native-edit-mode"
        edit_mode = mode_path.read_text() if mode_path.exists() else "default"
        policy = {"default": "ask", "accept_edits": "workspace_session", "dont_ask": "session"}[
            edit_mode
        ]
        return HermesSessionSnapshot(
            session_id,
            {
                "pending": [],
                "prompts": [],
                "open_requests": [],
                "running": False,
                "info": {"edit_approval_policy": policy},
            },
            self.m_identity.instance_id,
        )

    def stop(self) -> None:
        """Record lifecycle cleanup independently from viewer EOF."""

        self.m_stopped = True


def _provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, prompt_mode: str, session_id: str | None
) -> tuple[HermesAcpServiceProvider, _Daemon]:
    """Prepare a real private ACP peer and a stable synthetic gateway."""

    executable = tmp_path / "hermes"
    executable.write_text(f"#!{sys.executable}\n{_PEER}", encoding="utf-8")
    executable.chmod(0o700)
    daemon = _Daemon(tmp_path)
    monkeypatch.setattr(HermesDaemon, "from_inputs", lambda **_kwargs: daemon)
    instance = HermesAcpServiceProvider(
        ServiceOwnerConfig(
            backend="hermes_service",
            executable=str(executable),
            arguments=["acp"],
            working_directory=tmp_path,
            home_path=tmp_path,
            environment={},
            metadata={"launch_policy_request": {"operator_prompt_mode": prompt_mode}},
            root=tmp_path,
            manifest_path=tmp_path / "manifest.json",
            agent_id="managed",
            runtime_session_id="runtime",
            generation_id="generation",
            service_incarnation="incarnation",
            session_id=session_id,
        )
    )
    return instance, daemon


@pytest.fixture
def provider(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request):
    """Start a real private protocol child behind a stable fake daemon."""

    instance, daemon = _provider(
        tmp_path,
        monkeypatch,
        prompt_mode=getattr(request, "param", "as_is"),
        session_id="local-exact",
    )
    try:
        instance.start()
        yield instance, daemon
    finally:
        instance.close()
        assert daemon.m_stopped


@pytest.mark.parametrize("session_id", [None, "local-exact"])
def test_provider_records_phase_before_native_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session_id: str | None
) -> None:
    """Native calls see the step for their operation, including fresh and resumed sessions."""

    instance, daemon = _provider(
        tmp_path, monkeypatch, prompt_mode="unattended", session_id=session_id
    )
    phases = []

    def observe(target: object, name: str) -> None:
        """Read the published step immediately before invoking the native operation."""

        original = getattr(target, name)

        def observed(*args: Any, **kwargs: Any) -> Any:
            """Capture the step and delegate to the original method."""

            phases.append(_read_hermes_startup_phase(instance.m_config))
            return original(*args, **kwargs)

        monkeypatch.setattr(target, name, observed)

    observe(daemon, "ensure")
    observe(daemon, "resolve_session")
    observe(instance, "_startup_request")
    observe(instance, "_establish_edit_mode")
    observe(DshAcpConnection, "from_command")
    try:
        instance.start()
        assert phases == [
            HermesStartupPhase.PROFILE,
            *([HermesStartupPhase.VERIFY_SESSION] if session_id else []),
            HermesStartupPhase.START_CLIENT,
            HermesStartupPhase.INITIALIZE,
            HermesStartupPhase.RESUME_SESSION if session_id else HermesStartupPhase.CREATE_SESSION,
            HermesStartupPhase.VERIFY_SESSION,
            HermesStartupPhase.EDIT_MODE,  # Enter edit-mode verification.
            HermesStartupPhase.EDIT_MODE,  # Set the native edit mode.
            HermesStartupPhase.EDIT_MODE,  # Read back the native session.
        ]
    finally:
        instance.close()


def test_progress_write_error_preserves_native_readiness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unavailable progress file cannot prevent a healthy ACP service from starting."""

    instance, _ = _provider(tmp_path, monkeypatch, prompt_mode="as_is", session_id=None)
    write = service_runtime.write_service_record

    def unavailable(path: Path, value: Any) -> None:
        """Refuse only the optional progress record."""

        if path.name == "startup-progress.json":
            raise PermissionError(path)
        write(path, value)

    monkeypatch.setattr(service_runtime, "write_service_record", unavailable)
    try:
        instance.start()
        assert instance.connection_ready and instance.native_session_id == "local-exact"
        assert _read_hermes_startup_phase(instance.m_config) is None
    finally:
        instance.close()


def _operation(tmp_path: Path, name: str, events: list[str]) -> ServiceOperationContext:
    """Track the existing service owner handoff hooks."""

    return ServiceOperationContext(
        name,
        tmp_path,
        lambda: events.append("authorized"),
        lambda _native: events.append("handed_off"),
        lambda _event: None,
    )


@pytest.mark.parametrize("provider", ["unattended", "as_is"], indirect=True)
def test_acp_tool_grants_require_unattended_and_exact_current_permission(provider, tmp_path):
    """Accept only current structured tool requests with a one-time option."""

    backend, _daemon = provider
    unattended = backend.m_unattended
    mode_path = tmp_path / "native-edit-mode"
    assert mode_path.exists() == unattended
    if unattended:
        assert mode_path.read_text() == "dont_ask"
    edit = {
        "kind": "edit",
        "status": "pending",
        "toolCallId": "edit-approval-1",
        "rawInput": {
            "tool": "write_file",
            "arguments": {"path": "/other/file", "content": "hello"},
        },
        "content": [{"type": "diff", "path": "/other/file", "newText": "hello"}],
    }
    execute = {
        "kind": "execute",
        "status": "pending",
        "toolCallId": "perm-check-2",
        "rawInput": {"command": "./task", "description": "approval required"},
    }
    options = [
        {"kind": "allow_once", "optionId": "single"},
        {"kind": "allow_always", "optionId": "persistent"},
        {"kind": "reject_once", "optionId": "no"},
    ]
    request = {"sessionId": "local-exact", "toolCall": edit, "options": options}
    method = "session/request_permission"
    response = Future()
    backend.m_active = _AcpPrompt("request", response=response)
    allow = {"outcome": {"outcome": "selected", "optionId": "single"}}
    deny = {"outcome": {"outcome": "selected", "optionId": "no"}}
    cancelled = {"outcome": {"outcome": "cancelled"}}

    assert backend._handle_request(method, request) == (allow if unattended else deny)
    assert backend._handle_request(method, {**request, "toolCall": execute}) == (
        allow if unattended else deny
    )
    for raw in ({"question": "pick an answer", "choices": ["A"]}, {"model": "replacement"}):
        other = {**edit, "kind": "other", "rawInput": raw}
        assert backend._handle_request(method, {**request, "toolCall": other}) == deny
    assert backend._handle_request(method, {**request, "sessionId": "someone-else"}) == cancelled
    assert backend._handle_request(method, {**request, "options": options[1:]}) == deny
    assert backend._handle_request(method, {**request, "options": [*options, options[0]]}) == deny
    backend.m_active.cancel_deadline = time.monotonic()
    assert backend._handle_request(method, request) == cancelled
    backend.m_active.cancel_deadline = None
    response.set_result({})
    assert backend._handle_request(method, request) == cancelled
    backend.m_active = None


@pytest.mark.parametrize("problem", ["unadvertised", "readback"])
@pytest.mark.parametrize("provider", ["unattended"], indirect=True)
def test_acp_edit_mode_requires_advertisement_and_native_readback(provider, tmp_path, problem):
    """Reject an unsupported maximum and an ACP success with stale native policy."""

    backend, _daemon = provider
    modes = {"currentModeId": "dont_ask", "availableModes": [{"id": "dont_ask"}]}
    if problem == "unadvertised":
        modes["availableModes"] = [{"id": "default"}]
    else:
        (tmp_path / "native-edit-mode").write_text("default")
    with pytest.raises(ServiceStartupCompatibilityError, match="native edit approval mode"):
        backend._establish_edit_mode({"modes": modes})


@pytest.mark.parametrize("provider", ["unattended"], indirect=True)
def test_as_is_restores_the_edit_mode_saved_by_the_previous_projection(provider, tmp_path):
    """The existing owned conversation can return to its earlier edit policy."""

    backend, _daemon = provider
    backend.m_unattended = False
    backend._establish_edit_mode(
        {
            "modes": {
                "currentModeId": "dont_ask",
                "availableModes": [{"id": "default"}, {"id": "dont_ask"}],
            }
        }
    )
    assert (tmp_path / "native-edit-mode").read_text() == "default"
    assert not list((tmp_path / "hermes-acp-edit-modes").glob("*.json"))


def test_acp_two_prompts_ignore_replayed_transcript_and_refuse_permissions(provider, tmp_path):
    """Read reverse requests and progress concurrently on one owned session."""

    backend, _daemon = provider
    assert backend.native_session_id == "local-exact"
    pid = backend.process_id
    for name in ("new first", "new second", "only approval", "malformed options", "unsupported"):
        events = []
        result = backend.prompt(
            name, execution_model=None, operation=_operation(tmp_path, name, events)
        )
        assert result.outcome == "completed"
        assert [event.message for event in result.events] == [name]
        assert events == ["authorized", "handed_off"]
        assert backend.process_id == pid


def test_acp_cancellation_is_scoped_and_eof_does_not_settle(provider, tmp_path):
    """Require the current operation ID and keep daemon work uncertain on EOF."""

    backend, daemon = provider
    events = []
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(
            backend.prompt,
            "cancel me",
            execution_model=None,
            operation=_operation(tmp_path, "target", events),
        )
        deadline = time.monotonic() + 3
        assert not backend.cancel("other")
        while not backend.cancel("target"):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert future.result(timeout=3).outcome == "interrupted"

    events = []
    result = backend.prompt(
        "viewer eof", execution_model=None, operation=_operation(tmp_path, "eof", events)
    )
    assert events == ["authorized"]
    assert result.outcome == "uncertain"
    assert not backend.connection_ready
    assert not daemon.m_stopped


def test_acp_tool_updates_keep_only_attributable_progress(provider, tmp_path):
    """Suppress duplicates and private tool data in the selected operation."""

    backend, _daemon = provider
    result = backend.prompt(
        "tools", execution_model=None, operation=_operation(tmp_path, "tools", [])
    )

    assert result.outcome == "completed"
    assert [event.kind for event in result.events] == ["tool_call", "tool_result", "assistant"]
    first, last, _ = result.events
    assert first.payload == {"tool_call_id": "1", "tool_kind": "read", "status": "pending"}
    assert last.payload == {"tool_call_id": "1", "tool_kind": "read", "status": "completed"}
    assert all("private" not in event.message for event in result.events)


def test_acp_streams_live_activity_redacted_tools_and_cancel_first_timeouts(
    provider, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Publish live mid-turn activity, pause inactivity during tools, and cancel before uncertainty."""

    from houmao.agents.realm_controller.managed_control import ServiceTurnActivityV1
    from houmao.agents.realm_controller.models import SessionEvent

    backend, _daemon = provider
    observed: list[ServiceTurnActivityV1] = []
    published: list[SessionEvent] = []
    op_tools = ServiceOperationContext(
        request_id="req-tools",
        turn_dir=tmp_path,
        authorize_native_write=lambda: None,
        record_handoff=lambda _: None,
        publish_event=published.append,
        report_activity=observed.append,
    )
    res_tools = backend.prompt("tools", execution_model=None, operation=op_tools)
    assert res_tools.outcome == "completed"
    phases = [snap.phase for snap in observed]
    assert "thinking" in phases
    assert "tool_running" in phases
    assert "responding" in phases
    assert max(snap.thought_chunks_seen for snap in observed) >= 1
    assert [e.kind for e in published] == ["tool_call", "tool_result"]
    assert all("private" not in e.message for e in published)

    # Silent active tool execution pauses inactivity timeout.
    op_tool_wait = ServiceOperationContext(
        request_id="req-silent-tool",
        turn_dir=tmp_path,
        authorize_native_write=lambda: None,
        record_handoff=lambda _: None,
        publish_event=lambda _: None,
        inactivity_timeout_seconds=0.1,
    )
    assert (
        backend.prompt("silent_tool", execution_model=None, operation=op_tool_wait).outcome
        == "completed"
    )

    # Configured wall-clock timeout sends session/cancel and settles as interrupted.
    op_timeout = ServiceOperationContext(
        request_id="req-timeout",
        turn_dir=tmp_path,
        authorize_native_write=lambda: None,
        record_handoff=lambda _: None,
        publish_event=lambda _: None,
        turn_timeout_seconds=0.1,
    )
    res_timeout = backend.prompt("cancel me", execution_model=None, operation=op_timeout)
    assert res_timeout.outcome == "interrupted"
    assert any(
        e.payload and e.payload.get("timeout_reason") == "turn_timeout" for e in res_timeout.events
    )
    assert backend.connection_ready is True

    # Ignored cancel degrades to uncertain after _CANCEL_TIMEOUT.
    monkeypatch.setattr(
        "houmao.agents.realm_controller.backends.hermes_acp_service._CANCEL_TIMEOUT", 0.12
    )
    op_stuck = ServiceOperationContext(
        request_id="req-stuck",
        turn_dir=tmp_path,
        authorize_native_write=lambda: None,
        record_handoff=lambda _: None,
        publish_event=lambda _: None,
        turn_timeout_seconds=0.08,
    )
    res_stuck = backend.prompt("ignore_cancel", execution_model=None, operation=op_stuck)
    assert res_stuck.outcome == "uncertain"
    assert backend.connection_ready is False
