"""Verify semantic Web output and exact supervisor cleanup authority."""

from contextlib import nullcontext
from pathlib import Path
import json
import shlex
import stat
import threading
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

import houmao.agents.realm_controller.backends.dsh_web as backend_module
import houmao.agents.realm_controller.backends.dsh_web_file_mount as skill_mount_module
from houmao.agents.realm_controller.backends.dsh_web import (
    DshWebSession,
    DshWebSessionState,
    recover_dsh_web_prompt_result,
)
from houmao.agents.realm_controller.backends.dsh_web_client import DshWebError
from houmao.agents.realm_controller.backends.dsh_web_file_mount import DshWebFileMount
from houmao.agents.realm_controller.backends.dispatch_control import HeadlessDispatchControl
from houmao.agents.realm_controller.errors import BackendExecutionError, SessionManifestError
from houmao.agents.realm_controller.models import LaunchPlan, RoleInjectionPlan
from houmao.agents.realm_controller.runtime import RuntimeSessionController
from houmao.gateway._access_storage import GatewayAccessError


@pytest.fixture
def browser_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[DshWebSession, Mock, Mock]:
    """Construct an owned DSH binding and a separate temporary browser verification peer."""

    bootstrap = tmp_path / "bootstrap.json"
    origin = "http://127.0.0.1:1234"
    bootstrap.write_text(json.dumps({"version": 1, "origin": origin, "launch_token": "private+"}))
    bootstrap.chmod(0o600)
    identity = {
        "protocol_version": 1,
        "agent_id": "agent",
        "runtime_session_id": "runtime",
        "generation": "generation",
        "host_incarnation": "host",
        "native_session_id": "session",
        "agent_incarnation": "native-agent",
    }
    session = DshWebSession()
    session.m_state = DshWebSessionState(
        origin=origin,
        web_identity=identity,
        bootstrap_path=str(bootstrap),
        cookie_path=str(tmp_path / "api-credential.json"),
        control_path=str(tmp_path / "control.json"),
        supervisor_pid=42,
        supervisor_birth_token="supervisor",
        tmux_session_name="owned",
        evidence_path=str(tmp_path / "evidence.jsonl"),
        working_directory=str(tmp_path),
        native_pid=43,
        native_birth_token="native",
    )
    session.m_client = Mock()
    independent = Mock(
        state=Mock(
            return_value={
                "identity": identity,
                "available": True,
                "browser_workspace_id": "owned-workspace",
            }
        )
    )
    connect = Mock(return_value=independent)
    listener = Mock(return_value=True)
    monkeypatch.setattr(backend_module, "_dispatch_origin_birth_token", lambda _: "supervisor")
    monkeypatch.setattr(backend_module, "owns_ipv4_web_listener", listener)
    monkeypatch.setattr(backend_module.DshWebClient, "from_connection", connect)
    return session, connect, listener


def test_browser_entry_verifies_the_bound_peer_without_mutating_programmatic_connection(
    browser_session: tuple[DshWebSession, Mock, Mock],
) -> None:
    """A busy but available native Agent supplies the root browser exchange independently."""

    session, connect, listener = browser_session
    existing = session.m_client
    peer = connect.return_value
    peer.state.return_value["active_turn"] = {"turn": 2}
    entry = session.browser_entry()
    location = urlsplit(entry.redirect_url(expected_origin=session.state.origin))
    assert location.path == "/" and parse_qs(location.query) == {"token": ["private+"]}
    assert parse_qs(location.fragment) == {"houmao-entry": ["native-agent"]}
    listener.assert_called_with(43, "native", 1234)
    peer.state.assert_called_once_with(session.state.web_identity)
    peer.close.assert_called_once_with()
    assert "cookie_file" not in connect.call_args.kwargs
    assert session.m_client is existing
    assert isinstance(existing, Mock) and existing.mock_calls == []
    assert not Path(session.state.cookie_path).exists()


def test_browser_entry_accepts_explicit_native_bootstrap_owner(
    browser_session: tuple[DshWebSession, Mock, Mock], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A root controller recognizes only its selected non-root native bootstrap owner."""

    session, _, _ = browser_session
    session.m_plan = Mock(env={"NATIVE_PROCESS_UID": "29001"})
    original_fstat = backend_module.os.fstat

    def native_stat(descriptor: int) -> SimpleNamespace:
        """Retain actual file mode and size while simulating the selected owner."""

        actual = original_fstat(descriptor)
        return SimpleNamespace(st_mode=actual.st_mode, st_size=actual.st_size, st_uid=29001)

    monkeypatch.setattr(backend_module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(backend_module.os, "fstat", native_stat)
    assert session._read_web_launch_token(session.state) == "private+"
    session.m_plan = Mock(env={"NATIVE_PROCESS_UID": "29002"})
    with pytest.raises(DshWebError, match="invalid_credentials"):
        session._read_web_launch_token(session.state)


def test_read_only_web_state_uses_an_unpersisted_peer(
    browser_session: tuple[DshWebSession, Mock, Mock],
) -> None:
    """Inspect the exact native state without replacing or persisting the control peer."""

    session, connect, listener = browser_session
    existing = session.m_client
    cookie_path = session.state.cookie_path
    peer = connect.return_value

    assert session.observe_web_state_read_only() == peer.state.return_value
    listener.assert_called_with(43, "native", 1234)
    peer.state.assert_called_once_with(session.state.web_identity)
    peer.close.assert_called_once_with()
    assert "cookie_file" not in connect.call_args.kwargs
    assert session.m_client is existing
    assert session.state.cookie_path == cookie_path
    assert not Path(cookie_path).exists()


@pytest.mark.parametrize(
    ("native_error", "reply", "expected"),
    [
        ("outcome_uncertain", None, "file_native_admission_unconfirmed"),
        ("protocol_mismatch", None, "file_native_admission_unconfirmed"),
        ("transport_failure", None, "file_native_admission_unconfirmed"),
        (None, {"maintenance_token": "unexpected"}, "file_native_admission_unconfirmed"),
        ("busy", None, "file_native_busy"),
        ("conflict", None, "file_native_conflict"),
        ("unavailable", None, "file_native_unavailable"),
    ],
)
def test_skill_mount_preserves_uncertainty_after_open_dispatch(
    native_error: str | None, reply: object, expected: str
) -> None:
    """Distinguish a lost or malformed open response from a definite native refusal."""

    peer = Mock()
    peer.call.return_value = reply
    if native_error is not None:
        peer.call.side_effect = DshWebError(native_error, "Synthetic failure")
    mount = DshWebFileMount(Mock(), Mock(), {}, lambda _timeout: nullcontext(peer))
    with pytest.raises(GatewayAccessError) as raised:
        with mount.native_transaction(
            "operation", "2" * 40, "1" * 40, deadline_monotonic=time.monotonic() + 5
        ):
            pytest.fail("Unconfirmed native admission must not yield a transaction")
    assert raised.value.code == expected
    assert peer.call.call_count == 1 and peer.call.call_args.args[0] == "skill_mount_open"


def test_skill_mount_no_peer_or_receipt_cannot_imply_native_admission() -> None:
    """Treat a failed connection as unavailability and empty status as no evidence."""

    open_peer = Mock(side_effect=DshWebError("outcome_uncertain", "Connection setup failed"))
    mount = DshWebFileMount(Mock(), Mock(), {}, open_peer)
    with pytest.raises(GatewayAccessError) as raised:
        with mount.native_transaction(
            "operation", "2" * 40, "1" * 40, deadline_monotonic=time.monotonic() + 5
        ):
            pytest.fail("A native connection is required")
    assert raised.value.code == "file_native_unavailable"
    peer = Mock()
    peer.call.return_value = None
    open_peer.side_effect = None
    open_peer.return_value = nullcontext(peer)
    assert mount.native_status("operation") == {}


def test_skill_mount_checks_deadline_again_after_peer_authentication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Leave native admission untouched when peer authentication spends the deadline."""

    peer = Mock()
    mount = DshWebFileMount(Mock(), Mock(), {}, lambda _timeout: nullcontext(peer))
    clock = SimpleNamespace(monotonic=Mock(side_effect=[1.0, 3.0]))
    monkeypatch.setattr(skill_mount_module, "time", clock)
    with pytest.raises(GatewayAccessError) as raised:
        with mount.native_transaction("operation", "2" * 40, "1" * 40, deadline_monotonic=2.0):
            pytest.fail("Expired native admission must not dispatch")
    assert raised.value.code == "file_native_unavailable"
    peer.call.assert_not_called()


def test_browser_entry_requires_current_workspace_membership(
    browser_session: tuple[DshWebSession, Mock, Mock],
) -> None:
    """Withhold the destination when the live session lacks verified native membership."""

    session, connect, _ = browser_session
    peer = connect.return_value
    peer.state.return_value["browser_workspace_id"] = None

    with pytest.raises(
        BackendExecutionError, match="Managed native Session membership could not be verified"
    ):
        session.browser_entry()

    peer.close.assert_called_once_with()


@pytest.mark.parametrize("failure", ["permissions", "symlink", "origin", "bootstrap_version"])
def test_browser_entry_refuses_unverified_bootstrap(
    browser_session: tuple[DshWebSession, Mock, Mock], failure: str, tmp_path: Path
) -> None:
    """Never read from another authority, expose a credential, or adopt another host."""

    session, connect, _ = browser_session
    bootstrap = Path(session.state.bootstrap_path)
    if failure == "permissions":
        bootstrap.chmod(0o644)
    elif failure == "symlink":
        secret = tmp_path / "private-source.json"
        bootstrap.rename(secret)
        bootstrap.symlink_to(secret)
    else:
        payload = json.loads(bootstrap.read_text())
        if failure == "origin":
            payload["origin"] = "http://127.0.0.1:1235"
        else:
            payload["version"] = True
        bootstrap.write_text(json.dumps(payload))
    with pytest.raises(BackendExecutionError, match="Private DSH Web bootstrap is unavailable"):
        session.browser_entry()
    connect.assert_not_called()


def test_browser_entry_refuses_replaced_listener_or_companion_identity(
    browser_session: tuple[DshWebSession, Mock, Mock],
) -> None:
    """Port reuse and a changed Agent incarnation both withdraw the destination."""

    session, connect, listener = browser_session
    listener.return_value = False
    with pytest.raises(BackendExecutionError, match="listener ownership changed"):
        session.browser_entry()
    connect.assert_not_called()

    listener.return_value = True
    peer = connect.return_value
    peer.state.return_value["identity"] = {**session.state.web_identity, "agent_incarnation": "new"}
    with pytest.raises(BackendExecutionError, match="execution identity changed"):
        session.browser_entry()
    peer.close.assert_called_once_with()


def test_startup_reports_redacted_exit_and_native_log(tmp_path: Path) -> None:
    """The supervisor reason stays useful without copying tokens or private keys into errors."""

    (tmp_path / "exit.json").write_text(
        json.dumps({"returncode": 1, "error": "Plugin failed to activate"}), encoding="utf-8"
    )
    (tmp_path / "bootstrap.json").write_text(
        json.dumps({"launch_token": "test-launch-secret"}), encoding="utf-8"
    )
    raw = "EADDRINUSE test-launch-secret API-Key: test-key\nCookie: value=private; other=secret"
    artifact = tmp_path / "native-private.log"
    artifact.write_text(raw, encoding="utf-8")
    for path in (tmp_path / "exit.json", tmp_path / "bootstrap.json", artifact):
        path.chmod(0o600)
    summary = backend_module._startup_failure_detail(tmp_path, ("test-key",))
    assert "native exit 1" in summary
    assert "Plugin failed to activate EADDRINUSE" in summary
    assert "[REDACTED]" in summary
    assert "test-launch-secret" not in summary and "test-key" not in summary
    assert "value=private" not in summary and "other=secret" not in summary
    assert "\n" not in summary
    assert artifact.read_text() == raw


@pytest.mark.parametrize("native_web_port", [None, 10096])
@pytest.mark.parametrize("startup_mcp", [False, True])
def test_dsh_publishes_before_starting_private_supervisor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, native_web_port: int | None, startup_mcp: bool
) -> None:
    """Home preparation preserves declared values while deriving DSH-owned paths."""

    setup = tmp_path / "tool-params.json"
    setup.write_text(
        json.dumps(
            {
                "native_web_port": native_web_port,
                "mcp_servers": [
                    {"name": "approved", "type": "http", "url": "http://127.0.0.1:9876/mcp"}
                ]
                if startup_mcp
                else [],
                "provider": {
                    "adapter": "pi-ai",
                    "protocol": "openai-completions",
                    "route": "fixture",
                    "base_url_env": "OPENAI_BASE_URL",
                    "api_key_env": "OPENAI_API_KEY",
                },
                "models": [
                    {
                        "id": "fixture",
                        "context_window": 4096,
                        "max_output_tokens": 256,
                        "reasoning_efforts": False,
                    }
                ],
            }
        )
    )
    home = tmp_path / "home"
    (home / "skills").mkdir(parents=True)
    public_env = {"REVIEW_BASE_URL": "http://127.0.0.1:9876"}
    plan = LaunchPlan(
        backend="dsh_web",
        tool="dsh",
        executable="dsh",
        args=[],
        working_directory=tmp_path,
        home_path=home,
        home_env_var="DSH_HOME",
        env={
            **public_env,
            "OPENAI_BASE_URL": "http://127.0.0.1:8080/v1",
            "OPENAI_API_KEY": "synthetic-private",
        },
        env_var_names=["REVIEW_BASE_URL", "OPENAI_BASE_URL", "OPENAI_API_KEY"],
        public_env=public_env,
        private_env_var_names=frozenset({"OPENAI_API_KEY"}),
        role_injection=RoleInjectionPlan(
            method="native_home_system_prompt", role_name="r", prompt="role"
        ),
        metadata={
            "managed_web_identity": {
                "agent_id": "agent",
                "runtime_session_id": "runtime",
                "generation": "generation",
            },
            "dsh": {
                "setup_path": str(setup),
                "operator_prompt_mode": "unattended",
                "permissions": {"sandbox": "danger-full-access", "approval": "never"},
            },
        },
    )
    calls: list[str] = []

    def publish(*, session_name: str, launch_plan: LaunchPlan) -> None:
        assert session_name == "owned-test-web"
        assert launch_plan.public_env == public_env
        calls.append("publish")

    def run_tmux(args: list[str]) -> SimpleNamespace:
        if args[0] == "respawn-pane":
            calls.append("spawn")
            assert "synthetic-private" not in args[-1]
            artifact = Path(shlex.split(args[-1])[-1])
            assert stat.S_IMODE(artifact.stat().st_mode) == 0o600
            private = json.loads(artifact.read_text())
            assert private["provider"] == "dsh"
            environment = private["environment"]
            assert "KIMI_CODE_HOME" not in environment
            command = json.loads(artifact.read_text())["command"]
            patch = json.loads(Path(command[command.index("--patch") + 1]).read_text())
            managers = [row for row in patch if row.get("id") == "mcp-manager"]
            assert len(managers) == int(startup_mcp)
            if startup_mcp:
                connector = managers[0]["config"]["servers"]["approved"]
                assert connector["transport"] == "streamable-http"
                assert connector["url"] == "http://127.0.0.1:9876/mcp"
            assert command[command.index("--port") + 1] == str(native_web_port or 0)
            assert environment["DSH_HOME"] == str(home)
            assert environment["DSH_AGENTS_HOME"] == str(home / "shared-agents")
            assert environment["REVIEW_BASE_URL"] == public_env["REVIEW_BASE_URL"]
            assert environment["OPENAI_API_KEY"] == "synthetic-private"
            return SimpleNamespace(returncode=1)
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(
        backend_module.subprocess,
        "run",
        Mock(
            return_value=SimpleNamespace(
                stdout="0.2.2-rc.3\n",
            )
        ),
    )
    monkeypatch.setattr(backend_module, "tmux_session_exists", lambda **_: False)
    monkeypatch.setattr(backend_module, "create_tmux_session", lambda **_: None)
    monkeypatch.setattr(
        backend_module,
        "prepare_headless_agent_window",
        lambda **_: SimpleNamespace(pane_id="%1", window_id="@1"),
    )
    monkeypatch.setattr(backend_module, "publish_tmux_launch_environment", publish)
    monkeypatch.setattr(backend_module, "run_tmux", run_tmux)
    with pytest.raises(BackendExecutionError, match="DSH Web supervisor could not start"):
        DshWebSession.from_launch_plan(
            launch_plan=plan,
            session_manifest_path=tmp_path / "manifest.json",
            role_name="r",
            provider_start=True,
            tmux_session_name="owned-test-web",
        )

    assert calls == ["publish", "spawn"]
    assert not list(home.glob("houmao-web/*/supervisor-input.json"))


def test_web_control_failure_exposes_code_and_sanitized_message(tmp_path: Path) -> None:
    """Surface the native admission diagnostic without mutating request accounting semantics."""

    session = DshWebSession()
    session.m_manifest_path = tmp_path / "manifest.json"
    identity = {"native_session_id": "native"}
    session.m_state = Mock(
        spec=DshWebSessionState, web_identity=identity, evidence_path="owned", turn_index=0
    )
    session.m_client = Mock(conversation=Mock(return_value={"current_cursor": 0}))
    session.m_usage_service = Mock()
    session.m_client.prompt.side_effect = backend_module.DshWebError(
        "not_ready", "Native request could not start. Authorization: Bearer synthetic-auth"
    )
    with pytest.raises(
        BackendExecutionError, match="not_ready: Native request could not start"
    ) as failed:
        session.send_web_prompt("prompt", turn_artifact_dir_name="test-turn")
    assert "[REDACTED]" in str(failed.value) and "synthetic-auth" not in str(failed.value)
    session.m_client.prompt.assert_called_once()


def test_native_tool_output_remains_a_tool_result_in_its_claimed_turn() -> None:
    """Tool text cannot become fabricated assistant output or a later human result."""

    session = DshWebSession()
    session.m_state = Mock(
        spec=DshWebSessionState, web_identity={"native_session_id": "native"}, turn_index=2
    )
    entry = {
        "type": "tool/result",
        "turn": 3,
        "native_sequence": 15,
        "call_id": "call-1",
        "name": "bash",
        "content": [{"type": "text", "text": "controlled tool stdout"}],
        "is_error": False,
    }
    events = session._semantic_events(entry, {3})
    assert [event.kind for event in events] == ["tool_result"]
    assert events[0].payload["content"] == entry["content"]
    assert events[0].payload["native_turn"] == 3
    assert session._semantic_events({**entry, "turn": 4}, {3}) == []


def test_supervisor_pid_reuse_never_authorizes_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A private artifact cannot authorize signalling a replacement PID."""

    path = tmp_path / "supervisor.json"
    path.write_text('{"supervisor_pid": 12345, "supervisor_birth_token": "original"}')
    monkeypatch.setattr(backend_module, "_dispatch_origin_birth_token", lambda _: "replacement")
    signal_process = Mock(side_effect=AssertionError("Never signal a replacement process"))
    monkeypatch.setattr(backend_module.os, "kill", signal_process)
    DshWebSession._stop_supervisor_file(path)
    signal_process.assert_not_called()


def test_changed_supervisor_marker_refuses_tmux_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Force cleanup cannot remove another session that reused the captured name."""

    session = DshWebSession()
    session.m_state = Mock(
        spec=DshWebSessionState,
        web_identity={"native_session_id": "native"},
        bootstrap_path=str(tmp_path / "bootstrap.json"),
        tmux_session_name="old-name",
        control_path=str(tmp_path / "control.json"),
    )
    session.m_client = Mock()
    session.configure_stop_force_cleanup(force_cleanup=True)
    monkeypatch.setattr(backend_module, "tmux_session_exists", lambda **_: True)
    monkeypatch.setattr(
        backend_module, "run_tmux", lambda _: Mock(returncode=0, stdout="replacement")
    )
    remove_session = Mock(side_effect=AssertionError("Never remove a replacement session"))
    monkeypatch.setattr(backend_module, "kill_tmux_session", remove_session)
    result = session.terminate()
    assert result.status == "error"
    remove_session.assert_not_called()


def test_reconstruction_refuses_a_different_workspace_before_any_connection(tmp_path: Path) -> None:
    """A saved Web binding cannot be silently reused under another workspace."""

    plan = Mock(working_directory=tmp_path / "new-workspace")
    state = Mock(spec=DshWebSessionState, working_directory=str(tmp_path / "original"))
    with pytest.raises(BackendExecutionError, match="recorded workspace"):
        DshWebSession.from_launch_plan(
            launch_plan=plan,
            session_manifest_path=tmp_path / "manifest.json",
            role_name="controlled",
            state=state,
        )


def test_dispatch_cancellation_revokes_permission_without_waiting_for_http_lock(
    tmp_path: Path,
) -> None:
    """Caller cancellation is immediate even while native preparation owns the API lock."""

    control = HeadlessDispatchControl.from_callbacks(
        allowed=lambda: True, confirmed=lambda: None, deadline=time.monotonic() + 30
    )
    permission = control.prepare_bridge_permission(tmp_path)
    session = DshWebSession()
    session.m_state = Mock(spec=DshWebSessionState, web_identity={"native_session_id": "native"})
    entered, release, settled = threading.Event(), threading.Event(), threading.Event()

    def interrupt(*_args: object, **_kwargs: object) -> None:
        """Represent a client call waiting for an in-flight native prompt preparation."""

        entered.set()
        try:
            assert release.wait(5)
        finally:
            settled.set()

    session.m_client = Mock(interrupt=interrupt)
    session.m_active_operations[id(control)] = "original-operation"
    try:
        started = time.monotonic()
        session.cancel_request_dispatch(control)
        assert time.monotonic() - started < 0.5
        assert control.m_cancelled.is_set()
        assert '"active": false' in permission.read_text()
        assert entered.wait(1)
    finally:
        release.set()
        assert settled.wait(2)


def test_refresh_uses_independent_authority_without_blocking_native_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A long refresh cannot claim the ordinary client's HTTP serialization lock."""

    bootstrap = tmp_path / "bootstrap.json"
    bootstrap.write_text('{"origin":"http://127.0.0.1:1234","launch_token":"synthetic-only"}')
    bootstrap.chmod(0o600)
    session = DshWebSession()
    identity = {"native_session_id": "native"}
    session.m_state = Mock(
        spec=DshWebSessionState,
        supervisor_pid=123,
        supervisor_birth_token="owned",
        bootstrap_path=str(bootstrap),
        origin="http://127.0.0.1:1234",
        web_identity=identity,
    )
    session.m_client = Mock(state=Mock(return_value={"available": True}))
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def native_refresh(*_args: object, **_kwargs: object) -> dict[str, str]:
        """Hold only the separately authenticated refresh connection."""

        entered.set()
        assert release.wait(3)
        return {"outcome": "refreshed"}

    independent = Mock(refresh_common_plugins=native_refresh)
    connect = Mock(return_value=independent)
    monkeypatch.setattr(backend_module, "_dispatch_origin_birth_token", lambda _: "owned")
    monkeypatch.setattr(backend_module.DshWebClient, "from_connection", connect)

    def request() -> None:
        """Complete the original operation without replay or connection borrowing."""

        try:
            assert session.refresh_common_plugins(2)["outcome"] == "refreshed"
        finally:
            finished.set()

    thread = threading.Thread(target=request)
    thread.start()
    try:
        assert entered.wait(1)
        started = time.monotonic()
        assert session.observe_web_state() == {"available": True}
        assert time.monotonic() - started < 0.2
    finally:
        release.set()
        thread.join(3)
    assert finished.is_set()
    independent.close.assert_called_once()
    connect.assert_called_once()
    assert connect.call_args.args == ("http://127.0.0.1:1234",)
    assert connect.call_args.kwargs["launch_token"] == "synthetic-only"
    assert 0 < connect.call_args.kwargs["timeout_seconds"] <= 2
    assert json.loads(bootstrap.read_text())["launch_token"] == "synthetic-only"
    session.m_client.refresh_common_plugins.assert_not_called()


def test_authentication_cannot_extend_native_refresh_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An authenticated connection closes without mutation after its original budget."""

    bootstrap = tmp_path / "bootstrap.json"
    bootstrap.write_text('{"origin":"http://127.0.0.1:1234","launch_token":"synthetic-only"}')
    bootstrap.chmod(0o600)
    session = DshWebSession()
    session.m_state = Mock(
        spec=DshWebSessionState,
        supervisor_pid=123,
        supervisor_birth_token="owned",
        bootstrap_path=str(bootstrap),
        origin="http://127.0.0.1:1234",
        web_identity={"native_session_id": "native"},
    )
    clock = [100.0]
    monkeypatch.setattr(backend_module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(backend_module, "_dispatch_origin_birth_token", lambda _: "owned")
    client = Mock()

    def authenticate(*_args: object, **kwargs: object) -> Mock:
        """Consume the whole original budget during synthetic authentication."""

        assert kwargs["timeout_seconds"] == 2.0
        clock[0] = 103.0
        return client

    monkeypatch.setattr(backend_module.DshWebClient, "from_connection", authenticate)
    with pytest.raises(backend_module.DshWebError) as expired:
        session.refresh_common_plugins(30, deadline_monotonic=102.0)
    assert expired.value.code == "expired"
    client.refresh_common_plugins.assert_not_called()
    client.close.assert_called_once()


def test_authentication_cannot_retarget_refresh_to_a_replacement_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit native reset during authentication cannot receive stale work."""

    bootstrap = tmp_path / "bootstrap.json"
    bootstrap.write_text('{"origin":"http://127.0.0.1:1234","launch_token":"synthetic-only"}')
    bootstrap.chmod(0o600)
    session = DshWebSession()
    session.m_state = Mock(
        spec=DshWebSessionState,
        supervisor_pid=123,
        supervisor_birth_token="owned",
        bootstrap_path=str(bootstrap),
        origin="http://127.0.0.1:1234",
        web_identity={"native_session_id": "old"},
    )
    monkeypatch.setattr(backend_module, "_dispatch_origin_birth_token", lambda _: "owned")
    client = Mock()

    def authenticate(*_args: object, **_kwargs: object) -> Mock:
        """Publish a replacement exactly where the native owner connection waits."""

        session.state.web_identity = {"native_session_id": "replacement"}
        return client

    monkeypatch.setattr(backend_module.DshWebClient, "from_connection", authenticate)
    with pytest.raises(backend_module.DshWebError) as stale:
        session.refresh_common_plugins(5)
    assert stale.value.code == "stale_identity"
    client.refresh_common_plugins.assert_not_called()
    client.close.assert_called_once()


def test_captured_service_identity_is_checked_before_native_authentication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A changed Agent between service preflight and backend entry cannot be selected."""

    session = DshWebSession()
    session.m_state = Mock(
        spec=DshWebSessionState,
        web_identity={"native_session_id": "replacement"},
    )
    connect = Mock(side_effect=AssertionError("No stale authentication"))
    monkeypatch.setattr(backend_module.DshWebClient, "from_connection", connect)
    with pytest.raises(backend_module.DshWebError) as stale:
        session.refresh_common_plugins(5, expected_identity={"native_session_id": "old"})
    assert stale.value.code == "stale_identity"
    connect.assert_not_called()


def _dsh_web_identity(**overrides: str) -> dict[str, Any]:
    """Build a valid DSH Web execution identity mapping for backend tests."""

    return {
        "protocol_version": 1,
        "agent_id": "agent-1",
        "runtime_session_id": "runtime-1",
        "generation": "gen-1",
        "host_incarnation": "host-1",
        "native_session_id": "native-1",
        "agent_incarnation": "incarnation-1",
        **overrides,
    }


def _make_prompt_session(tmp_path: Path) -> tuple[DshWebSession, dict[str, Any]]:
    """Create a minimal bound DshWebSession ready for unit-tested prompt execution."""

    identity = _dsh_web_identity()
    session = DshWebSession()
    session.m_manifest_path = tmp_path / "manifest.json"
    session.m_state = DshWebSessionState(
        origin="http://127.0.0.1:4321",
        web_identity=identity,
        bootstrap_path=str(tmp_path / "bootstrap.json"),
        cookie_path=str(tmp_path / "cookie.json"),
        control_path=str(tmp_path / "control.json"),
        supervisor_pid=401,
        supervisor_birth_token="proc:401",
        tmux_session_name="owned-web",
        evidence_path=str(tmp_path / "evidence.jsonl"),
        working_directory=str(tmp_path),
        native_pid=402,
        native_birth_token="proc:402",
    )
    session.m_usage_service = Mock()
    return session, identity


def test_long_dsh_web_turn_survives_past_300s_with_unbounded_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Default turn_timeout_seconds=None lets turns past 300s settle cleanly as completed."""

    session, identity = _make_prompt_session(tmp_path)
    now = [0.0]
    polls = [0]

    def fake_sleep(interval: float) -> None:
        now[0] += max(interval, 150.0)

    def receipt(_identity: dict[str, Any], operation: str) -> dict[str, Any]:
        polls[0] += 1
        if polls[0] < 4:
            return {
                "operation_id": operation,
                "message_id": "msg-1",
                "identity": identity,
                "status": "claimed",
                "turns": [1],
                "claims": [{"turn": 1, "native_sequence": 1}],
                "activity": {
                    "phase": "thinking",
                    "last_activity_at_utc": "2026-12-04T00:00:00Z",
                    "activity_sequence": polls[0],
                    "active_tool_count": 0,
                    "thought_chunks_seen": polls[0],
                    "message_chunks_seen": 0,
                },
            }
        return {
            "operation_id": operation,
            "message_id": "msg-1",
            "identity": identity,
            "status": "terminal",
            "turns": [1],
            "claims": [{"turn": 1, "native_sequence": 1}],
            "result": "completed",
            "end_sequence": 5,
            "activity": None,
        }

    client = Mock()
    client.conversation.side_effect = [
        {"current_cursor": 0},
        {
            "cursor": 5,
            "has_more": False,
            "entries": [
                {
                    "type": "assistant/message",
                    "turn": 1,
                    "native_sequence": 4,
                    "content": [{"type": "text", "text": "completed after 450s"}],
                }
            ],
        },
    ]
    client.prompt.return_value = {
        "operation_id": "long-turn",
        "message_id": "msg-1",
        "identity": identity,
        "status": "prepared",
        "turns": [],
        "claims": [],
    }
    client.receipt.side_effect = receipt
    session.m_client = client
    monkeypatch.setattr(backend_module, "owner_process_has_exited", lambda *_: False)
    monkeypatch.setattr(backend_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(backend_module.time, "sleep", fake_sleep)

    events = session.send_web_prompt("solve slowly", turn_artifact_dir_name="long-turn")
    assert now[0] >= 450.0
    assert events[-1].kind == "done"
    assert events[-1].payload is not None and events[-1].payload["outcome"] == "completed"
    client.interrupt.assert_not_called()
    turn_dir = tmp_path / "manifest.turn-artifacts" / "long-turn"
    result_data = json.loads((turn_dir / "web-result.json").read_text())
    assert result_data["outcome"] == "completed"
    assert "activity" not in result_data["receipt"]


@pytest.mark.parametrize("native_result", ["aborted", "interrupted"])
def test_explicit_turn_timeout_cancels_first_and_settles_interrupted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, native_result: str
) -> None:
    """An expired turn_timeout_seconds cancels the captured turn and settles interrupted."""

    session, identity = _make_prompt_session(tmp_path)
    now = [0.0]
    cancelled = [False]

    def fake_sleep(interval: float) -> None:
        now[0] += interval

    def fake_interrupt(
        _identity: dict[str, Any], *, turn_start_seq: int | None, operation_id: str | None = None
    ) -> dict[str, Any]:
        assert turn_start_seq == 12
        assert operation_id == "timed-turn"
        cancelled[0] = True
        return {"interrupted": True, "removed": False}

    def receipt(_identity: dict[str, Any], operation: str) -> dict[str, Any]:
        if cancelled[0]:
            return {
                "operation_id": operation,
                "message_id": "msg-1",
                "identity": identity,
                "status": "terminal",
                "turns": [2],
                "claims": [{"turn": 2, "native_sequence": 13}],
                "result": native_result,
                "end_sequence": 20,
                "activity": None,
            }
        return {
            "operation_id": operation,
            "message_id": "msg-1",
            "identity": identity,
            "status": "claimed",
            "turns": [2],
            "claims": [{"turn": 2, "native_sequence": 13}],
            "activity": {
                "phase": "thinking",
                "last_activity_at_utc": "2026-12-04T00:00:00Z",
                "activity_sequence": 2,
                "active_tool_count": 0,
                "thought_chunks_seen": 1,
                "message_chunks_seen": 0,
            },
        }

    client = Mock()
    client.conversation.side_effect = [
        {"current_cursor": 10},
        {"cursor": 20, "has_more": False, "entries": []},
    ]
    client.prompt.return_value = {
        "operation_id": "timed-turn",
        "message_id": "msg-1",
        "identity": identity,
        "status": "prepared",
        "turns": [],
        "claims": [],
    }
    client.state.return_value = {"active_turn": {"turn": 2, "start_sequence": 12}}
    client.receipt.side_effect = receipt
    client.interrupt.side_effect = fake_interrupt
    session.m_client = client
    monkeypatch.setattr(backend_module, "owner_process_has_exited", lambda *_: False)
    monkeypatch.setattr(backend_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(backend_module.time, "sleep", fake_sleep)

    events = session.send_web_prompt(
        "bounded task", turn_artifact_dir_name="timed-turn", turn_timeout_seconds=0.3
    )
    client.interrupt.assert_called_once_with(identity, turn_start_seq=12, operation_id="timed-turn")
    assert events[-1].kind == "done"
    assert events[-1].payload is not None and events[-1].payload["outcome"] == "interrupted"
    timeout_events = [
        e
        for e in events
        if e.kind == "status" and (e.payload or {}).get("timeout_reason") == "turn_timeout"
    ]
    assert len(timeout_events) == 1
    assert timeout_events[0].payload is not None
    assert timeout_events[0].payload["timeout_seconds"] == 0.3
    result_file = tmp_path / "manifest.turn-artifacts" / "timed-turn" / "web-result.json"
    assert json.loads(result_file.read_text())["outcome"] == "interrupted"


def test_inactivity_timeout_pauses_during_tools_and_permissions_then_cancels_on_silence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Active tools and pending interactions pause inactivity; silence past budget cancels first."""

    session, identity = _make_prompt_session(tmp_path)
    now = [0.0]
    step = [0]
    cancelled = [False]

    def fake_sleep(interval: float) -> None:
        now[0] += interval

    def fake_interrupt(
        _identity: dict[str, Any], *, turn_start_seq: int | None, operation_id: str | None = None
    ) -> dict[str, Any]:
        assert turn_start_seq == 5
        assert operation_id == "inactivity-turn"
        cancelled[0] = True
        return {"interrupted": True, "removed": False}

    # Timeline (inactivity_timeout_seconds = 1.0):
    # polls 1..8: tool_running (active_tool_count=1) across > 2.0s -> must NOT cancel
    # polls 9..16: awaiting_permission (active_tool_count=0) across > 2.0s -> must NOT cancel
    # poll 17: thinking (unpaused) resets anchor at now
    # polls 18+: stalled thinking with unchanged activity_sequence -> cancels after 1.0s
    def receipt(_identity: dict[str, Any], operation: str) -> dict[str, Any]:
        step[0] += 1
        if cancelled[0]:
            return {
                "operation_id": operation,
                "message_id": "msg-1",
                "identity": identity,
                "status": "terminal",
                "turns": [1],
                "claims": [{"turn": 1, "native_sequence": 6}],
                "result": "aborted",
                "end_sequence": 10,
                "activity": None,
            }
        if step[0] <= 8:
            now[0] += 0.3
            act = {
                "phase": "tool_running",
                "last_activity_at_utc": "2026-12-04T00:00:00Z",
                "activity_sequence": 2,
                "active_tool_count": 1,
                "thought_chunks_seen": 1,
                "message_chunks_seen": 0,
            }
        elif step[0] <= 16:
            now[0] += 0.3
            act = {
                "phase": "awaiting_permission",
                "last_activity_at_utc": "2026-12-04T00:00:01Z",
                "activity_sequence": 3,
                "active_tool_count": 0,
                "thought_chunks_seen": 1,
                "message_chunks_seen": 0,
            }
        else:
            act = {
                "phase": "thinking",
                "last_activity_at_utc": "2026-12-04T00:00:02Z",
                "activity_sequence": 4,
                "active_tool_count": 0,
                "thought_chunks_seen": 1,
                "message_chunks_seen": 0,
            }
        return {
            "operation_id": operation,
            "message_id": "msg-1",
            "identity": identity,
            "status": "claimed",
            "turns": [1],
            "claims": [{"turn": 1, "native_sequence": 6}],
            "activity": act,
        }

    client = Mock()
    client.conversation.side_effect = [
        {"current_cursor": 4},
        {"cursor": 10, "has_more": False, "entries": []},
    ]
    client.prompt.return_value = {
        "operation_id": "inactivity-turn",
        "message_id": "msg-1",
        "identity": identity,
        "status": "prepared",
        "turns": [],
        "claims": [],
    }
    client.state.return_value = {"active_turn": {"turn": 1, "start_sequence": 5}}
    client.receipt.side_effect = receipt
    client.interrupt.side_effect = fake_interrupt
    session.m_client = client
    monkeypatch.setattr(backend_module, "owner_process_has_exited", lambda *_: False)
    monkeypatch.setattr(backend_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(backend_module.time, "sleep", fake_sleep)

    events = session.send_web_prompt(
        "tool then stall",
        turn_artifact_dir_name="inactivity-turn",
        inactivity_timeout_seconds=1.0,
    )
    assert step[0] > 17
    client.interrupt.assert_called_once()
    timeout_events = [
        e
        for e in events
        if e.kind == "status" and (e.payload or {}).get("timeout_reason") == "inactivity_timeout"
    ]
    assert len(timeout_events) == 1
    assert events[-1].payload is not None and events[-1].payload["outcome"] == "interrupted"


def test_unsettled_timeout_cancellation_degrades_to_uncertain_after_settlement_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When native cancel never settles within 20s, degrade to outcome_uncertain without replay."""

    session, identity = _make_prompt_session(tmp_path)
    now = [0.0]

    def fake_sleep(interval: float) -> None:
        now[0] += max(interval, 5.0)

    client = Mock()
    client.conversation.return_value = {"current_cursor": 0}
    client.prompt.return_value = {
        "operation_id": "stuck-cancel",
        "message_id": "msg-1",
        "identity": identity,
        "status": "prepared",
        "turns": [],
        "claims": [],
    }
    client.state.return_value = {"active_turn": {"turn": 1, "start_sequence": 1}}
    client.receipt.return_value = {
        "operation_id": "stuck-cancel",
        "message_id": "msg-1",
        "identity": identity,
        "status": "claimed",
        "turns": [1],
        "claims": [{"turn": 1, "native_sequence": 2}],
        "activity": {
            "phase": "cancelling",
            "last_activity_at_utc": "2026-12-04T00:00:00Z",
            "activity_sequence": 2,
            "active_tool_count": 0,
            "thought_chunks_seen": 0,
            "message_chunks_seen": 0,
        },
    }
    client.interrupt.return_value = {"interrupted": True, "removed": False}
    session.m_client = client
    monkeypatch.setattr(backend_module, "owner_process_has_exited", lambda *_: False)
    monkeypatch.setattr(backend_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(backend_module.time, "sleep", fake_sleep)

    with pytest.raises(DshWebError) as exc_info:
        session.send_web_prompt(
            "stuck", turn_artifact_dir_name="stuck-cancel", turn_timeout_seconds=0.5
        )
    assert exc_info.value.code == "outcome_uncertain"
    assert now[0] >= 20.5
    client.prompt.assert_called_once()
    client.interrupt.assert_called_once()
    turn_dir = tmp_path / "manifest.turn-artifacts" / "stuck-cancel"
    assert not (turn_dir / "web-result.json").exists()
    assert json.loads((turn_dir / "web-error.json").read_text())["outcome"] == "uncertain"


@pytest.mark.parametrize("bad_value", [0, -5, float("nan"), float("inf"), True])
def test_invalid_dsh_web_timeouts_fail_before_dispatch(tmp_path: Path, bad_value: Any) -> None:
    """Invalid turn or inactivity timeouts fail validation before creating attempts or calling RPC."""

    session, _identity = _make_prompt_session(tmp_path)
    session.m_client = Mock()
    with pytest.raises(DshWebError) as first:
        session.send_web_prompt(
            "hello", turn_artifact_dir_name="bad-turn", turn_timeout_seconds=bad_value
        )
    assert first.value.code == "invalid_request"
    with pytest.raises(DshWebError) as second:
        session.send_web_prompt(
            "hello", turn_artifact_dir_name="bad-inact", inactivity_timeout_seconds=bad_value
        )
    assert second.value.code == "invalid_request"
    session.m_client.prompt.assert_not_called()
    assert not (tmp_path / "manifest.turn-artifacts").exists()


def test_adaptive_polling_and_change_gated_receipt_writes_and_host_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unchanged receipts step sleep from 0.1s to 0.25s, avoid disk rewrites, and detect host exit."""

    session, identity = _make_prompt_session(tmp_path)
    sleeps: list[float] = []
    receipt_writes: list[dict[str, Any]] = []
    real_write = backend_module.write_usage_json

    def tracking_write(path: Path, payload: dict[str, Any]) -> None:
        if path.name == "web-receipt.json":
            receipt_writes.append(dict(payload))
        real_write(path, payload)

    polls = [0]

    def receipt(_identity: dict[str, Any], operation: str) -> dict[str, Any]:
        polls[0] += 1
        if polls[0] <= 5:
            return {
                "operation_id": operation,
                "message_id": "msg-1",
                "identity": identity,
                "status": "claimed",
                "turns": [1],
                "claims": [{"turn": 1, "native_sequence": 1}],
                "activity": {
                    "phase": "thinking",
                    "last_activity_at_utc": "2026-12-04T00:00:00Z",
                    "activity_sequence": 2,
                    "active_tool_count": 0,
                    "thought_chunks_seen": 1,
                    "message_chunks_seen": 0,
                },
            }
        if polls[0] == 6:
            return {
                "operation_id": operation,
                "message_id": "msg-1",
                "identity": identity,
                "status": "claimed",
                "turns": [1],
                "claims": [{"turn": 1, "native_sequence": 1}],
                "activity": {
                    "phase": "responding",
                    "last_activity_at_utc": "2026-12-04T00:00:01Z",
                    "activity_sequence": 3,
                    "active_tool_count": 0,
                    "thought_chunks_seen": 1,
                    "message_chunks_seen": 1,
                },
            }
        return {
            "operation_id": operation,
            "message_id": "msg-1",
            "identity": identity,
            "status": "terminal",
            "turns": [1],
            "claims": [{"turn": 1, "native_sequence": 1}],
            "result": "completed",
            "end_sequence": 4,
            "activity": None,
        }

    client = Mock()
    client.conversation.side_effect = [
        {"current_cursor": 0},
        {"cursor": 4, "has_more": False, "entries": []},
    ]
    client.prompt.return_value = {
        "operation_id": "poll-opt",
        "message_id": "msg-1",
        "identity": identity,
        "status": "prepared",
        "turns": [],
        "claims": [],
    }
    client.receipt.side_effect = receipt
    session.m_client = client
    monkeypatch.setattr(backend_module, "owner_process_has_exited", lambda *_: False)
    monkeypatch.setattr(backend_module, "write_usage_json", tracking_write)
    monkeypatch.setattr(backend_module.time, "sleep", lambda interval: sleeps.append(interval))

    session.send_web_prompt("steady work", turn_artifact_dir_name="poll-opt")
    # 3 material transitions: initial prepared -> claimed -> terminal (not 8 writes!)
    assert [row["status"] for row in receipt_writes] == ["prepared", "claimed", "terminal"]
    assert all("activity" not in row for row in receipt_writes)
    # Adaptive cadence: poll1 material change (0.1), poll2..5 unchanged (0.1, 0.15, 0.2, 0.25), poll6 activity change (0.1)
    assert sleeps == [0.1, 0.1, 0.15, 0.2, 0.25, 0.1]

    # Now verify owner_process_has_exited stops polling immediately with clear diagnostic.
    session2, identity2 = _make_prompt_session(tmp_path / "dead")
    (tmp_path / "dead").mkdir()
    client2 = Mock()
    client2.conversation.return_value = {"current_cursor": 0}
    client2.prompt.return_value = {
        "operation_id": "dead-host",
        "message_id": "msg-2",
        "identity": identity2,
        "status": "prepared",
        "turns": [],
        "claims": [],
    }
    client2.receipt.return_value = {
        "operation_id": "dead-host",
        "message_id": "msg-2",
        "identity": identity2,
        "status": "claimed",
        "turns": [1],
        "claims": [{"turn": 1, "native_sequence": 1}],
        "activity": None,
    }
    session2.m_client = client2
    monkeypatch.setattr(backend_module, "owner_process_has_exited", lambda *_: True)
    with pytest.raises(DshWebError, match="host exited") as dead_exc:
        session2.send_web_prompt("hello", turn_artifact_dir_name="dead-host")
    assert dead_exc.value.code == "outcome_uncertain"


def test_native_dispatch_setup_restores_missing_ancestor_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Root native-dispatch preparation reuses native_identity traversal helpers."""

    run_dir = tmp_path / "run"
    runtime_dir = run_dir / "runtime"
    home_dir = runtime_dir / "homes" / "dsh"
    home_dir.mkdir(parents=True)
    run_dir.chmod(0o700)
    runtime_dir.chmod(0o700)

    session, identity = _make_prompt_session(runtime_dir)
    session.m_plan = LaunchPlan(
        backend="dsh_web",
        tool="dsh",
        executable="dsh",
        args=[],
        working_directory=tmp_path,
        home_path=home_dir,
        home_env_var="DSH_HOME",
        env={"NATIVE_PROCESS_UID": "2001", "NATIVE_PROCESS_GID": "2001"},
        env_var_names=[],
        role_injection=RoleInjectionPlan(
            method="native_home_system_prompt", role_name="r", prompt=""
        ),
    )
    control = HeadlessDispatchControl.from_callbacks(
        allowed=lambda: True, confirmed=lambda: None, deadline=time.monotonic() + 30
    )
    session.configure_request_dispatch(control)
    client = Mock()
    client.conversation.return_value = {"current_cursor": 0}
    client.prompt.side_effect = DshWebError("not_ready", "Refused before turn")
    session.m_client = client
    monkeypatch.setattr(backend_module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(backend_module.os, "chown", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        control, "prepare_bridge_permission", lambda *_args, **_kwargs: runtime_dir / "perm.json"
    )

    with pytest.raises(DshWebError, match="not_ready"):
        session.send_web_prompt("hello", turn_artifact_dir_name="dispatch-check")
    assert stat.S_IMODE(run_dir.stat().st_mode) == 0o711
    assert stat.S_IMODE(runtime_dir.stat().st_mode) == 0o711


def test_recover_dsh_web_prompt_result_from_live_host_and_persisted_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recovery materializes web-result.json from live or persisted proof and rejects mismatches."""

    home = tmp_path / "home"
    home.mkdir()
    bootstrap = tmp_path / "bootstrap.json"
    origin = "http://127.0.0.1:4321"
    bootstrap.write_text(json.dumps({"version": 1, "origin": origin, "launch_token": "tok"}))
    bootstrap.chmod(0o600)
    identity = _dsh_web_identity()
    manifest_path = tmp_path / "manifest.json"
    manifest_payload = {
        "backend": "dsh_web",
        "registry_generation_id": identity["generation"],
        "working_directory": str(tmp_path),
        "launch_plan": {"home_selector": {"home_path": str(home)}},
        "backend_state": {
            "origin": origin,
            "web_identity": identity,
            "bootstrap_path": str(bootstrap),
            "cookie_path": str(tmp_path / "cookie.json"),
            "control_path": str(tmp_path / "control.json"),
            "supervisor_pid": 401,
            "supervisor_birth_token": "proc:401",
            "tmux_session_name": "owned",
            "evidence_path": str(tmp_path / "evidence.jsonl"),
            "working_directory": str(tmp_path),
            "native_pid": 402,
            "native_birth_token": "proc:402",
        },
    }
    manifest_path.write_text(json.dumps(manifest_payload))

    # Case 1: Live host provides terminal receipt.
    live_dir = tmp_path / "manifest.turn-artifacts" / "req-live"
    live_dir.mkdir(parents=True)
    (live_dir / "web-attempt.json").write_text(
        json.dumps({"version": 1, "operation_id": "req-live", "identity": identity})
    )
    live_receipt = {
        "operation_id": "req-live",
        "message_id": "msg-live",
        "identity": identity,
        "status": "terminal",
        "turns": [3],
        "claims": [{"turn": 3, "native_sequence": 9}],
        "result": "completed",
        "end_sequence": 12,
        "activity": None,
    }
    peer = Mock(receipt=Mock(return_value=live_receipt))
    usage_mock = Mock()
    monkeypatch.setattr(backend_module, "owner_process_has_exited", lambda *_: False)
    monkeypatch.setattr(backend_module, "_dispatch_origin_birth_token", lambda _: "proc:401")
    monkeypatch.setattr(backend_module, "owns_ipv4_web_listener", lambda *_: True)
    monkeypatch.setattr(backend_module.DshWebClient, "from_connection", Mock(return_value=peer))
    monkeypatch.setattr(backend_module.UsageService, "from_manifest", Mock(return_value=usage_mock))

    recover_dsh_web_prompt_result(manifest_path, identity["generation"], "req-live")
    recovered = json.loads((live_dir / "web-result.json").read_text())
    assert recovered["outcome"] == "completed"
    assert recovered["receipt"]["turns"] == [3]
    assert "activity" not in recovered["receipt"]
    peer.prompt.assert_not_called()
    usage_mock.settle_dsh_web_turn.assert_called_once()
    usage_mock.reconcile_dsh_web.assert_called_once()

    # Case 2: Host exited, persisted houmao-web-receipts.json has terminal interrupted receipt.
    disk_dir = tmp_path / "manifest.turn-artifacts" / "req-disk"
    disk_dir.mkdir(parents=True)
    (disk_dir / "web-attempt.json").write_text(
        json.dumps({"version": 1, "operation_id": "req-disk", "identity": identity})
    )
    (home / "houmao-web-receipts.json").write_text(
        json.dumps(
            {
                "version": 1,
                "receipts": [
                    {
                        "operation_id": "req-disk",
                        "message_id": "msg-disk",
                        "identity": identity,
                        "status": "terminal",
                        "turns": [4],
                        "claims": [{"turn": 4, "native_sequence": 14}],
                        "result": "interrupted",
                        "end_sequence": 19,
                    },
                    {
                        "operation_id": "req-incomplete",
                        "message_id": "msg-inc",
                        "identity": identity,
                        "status": "terminal",
                        "turns": [],
                        "claims": [],
                        "result": "completed",
                    },
                ],
                "history": [],
                "sequence": 1,
            }
        )
    )
    monkeypatch.setattr(backend_module, "owner_process_has_exited", lambda *_: True)
    recover_dsh_web_prompt_result(manifest_path, identity["generation"], "req-disk")
    disk_recovered = json.loads((disk_dir / "web-result.json").read_text())
    assert disk_recovered["outcome"] == "interrupted"
    assert disk_recovered["receipt"]["turns"] == [4]

    # Case 3: Completed receipt with empty turns or wrong generation must be rejected.
    bad_dir = tmp_path / "manifest.turn-artifacts" / "req-incomplete"
    bad_dir.mkdir(parents=True)
    (bad_dir / "web-attempt.json").write_text(
        json.dumps({"version": 1, "operation_id": "req-incomplete", "identity": identity})
    )
    recover_dsh_web_prompt_result(manifest_path, identity["generation"], "req-incomplete")
    assert not (bad_dir / "web-result.json").exists()
    recover_dsh_web_prompt_result(manifest_path, "wrong-gen", "req-disk")


def test_runtime_controller_forwards_dsh_web_timeouts_and_rejects_tui_headless(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RuntimeSessionController forwards DSH Web timeouts and rejects unsupported modes/values."""

    session, _identity = _make_prompt_session(tmp_path)
    recorded: list[dict[str, Any]] = []
    monkeypatch.setattr(
        session,
        "send_web_prompt",
        lambda prompt, **kwargs: recorded.append({"prompt": prompt, **kwargs}) or [],
    )
    plan = LaunchPlan(
        backend="dsh_web",
        tool="dsh",
        executable="dsh",
        args=[],
        working_directory=tmp_path,
        home_path=tmp_path / "home",
        home_env_var="DSH_HOME",
        env={},
        env_var_names=[],
        role_injection=RoleInjectionPlan(
            method="native_home_system_prompt", role_name="r", prompt=""
        ),
    )
    controller = RuntimeSessionController(
        launch_plan=plan,
        role_name="r",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=tmp_path / "manifest.json",
        backend_session=session,
    )
    monkeypatch.setattr(controller, "persist_manifest", lambda **_: None)
    controller.send_prompt(
        "long prompt", turn_timeout_seconds=120.0, inactivity_timeout_seconds=30.0
    )
    assert len(recorded) == 1
    assert recorded[0]["turn_timeout_seconds"] == 120.0
    assert recorded[0]["inactivity_timeout_seconds"] == 30.0

    with pytest.raises(SessionManifestError, match="turn_timeout_seconds"):
        controller.send_web_prompt("bad", turn_timeout_seconds=0)

    headless_controller = RuntimeSessionController(
        launch_plan=LaunchPlan(
            backend="dsh_headless",
            tool="dsh",
            executable="dsh",
            args=[],
            working_directory=tmp_path,
            home_path=tmp_path / "home",
            home_env_var="DSH_HOME",
            env={},
            env_var_names=[],
            role_injection=RoleInjectionPlan(
                method="native_home_system_prompt", role_name="r", prompt=""
            ),
        ),
        role_name="r",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=tmp_path / "manifest2.json",
        backend_session=Mock(),
    )
    with pytest.raises(
        SessionManifestError,
        match="supported only for service, structured Codex TUI, and Web",
    ):
        headless_controller.send_prompt("hello", turn_timeout_seconds=60.0)
