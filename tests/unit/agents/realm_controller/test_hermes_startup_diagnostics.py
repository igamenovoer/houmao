"""Exercise private progress and timeout reporting for a managed Hermes service."""

from collections.abc import Callable
import json
import os
from pathlib import Path
import shlex
import stat
from types import SimpleNamespace

import pytest

from houmao.agents.hermes_profile import HermesProfileBinding
from houmao.agents.realm_controller.backends import service_runtime
from houmao.agents.realm_controller.backends.service_runtime import (
    HermesStartupPhase,
    ManagedServiceSession,
    ManagedServiceSessionState,
    ServiceDescriptor,
    ServiceOwnerConfig,
    _hermes_startup_timeout,
    _read_hermes_startup_phase,
    record_hermes_startup_phase,
    write_service_record,
)
from houmao.agents.realm_controller.errors import (
    BackendExecutionError,
    ServiceStartupCompatibilityError,
)
from houmao.agents.realm_controller.models import (
    LaunchPlan,
    RelaunchChatSessionSelection,
    RoleInjectionPlan,
    SessionControlResult,
)
from houmao.agents.realm_controller.startup_rollback import (
    current_runtime_startup,
    runtime_startup_scope,
)


@pytest.fixture
def config(tmp_path: Path) -> ServiceOwnerConfig:
    """Bind a synthetic service attempt to its private runtime directory."""

    root = tmp_path / "service" / "attempt"
    root.mkdir(parents=True, mode=0o700)
    return ServiceOwnerConfig(
        backend="hermes_service",
        executable="hermes",
        arguments=["acp"],
        working_directory=tmp_path,
        home_path=tmp_path,
        environment={},
        metadata={},
        root=root,
        manifest_path=tmp_path / "manifest.json",
        agent_id="agent",
        runtime_session_id="runtime",
        generation_id="generation",
        service_incarnation="attempt",
    )


def test_progress_atomically_replaces_private_record(config: ServiceOwnerConfig) -> None:
    """Readers holding the preceding file see a complete record across replacement."""

    path = config.root / "startup-progress.json"
    record_hermes_startup_phase(config, HermesStartupPhase.PROFILE)
    with path.open() as original:
        record_hermes_startup_phase(config, HermesStartupPhase.INITIALIZE)
        assert json.load(original)["phase"] == HermesStartupPhase.PROFILE
    assert _read_hermes_startup_phase(config) is HermesStartupPhase.INITIALIZE
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    "overrides",
    [
        {"phase": "nonpublic provider detail"},
        {"generation_id": "older"},
        {"service_incarnation": "other"},
        {"log_path": "/other/log"},
    ],
)
def test_progress_requires_current_attempt_and_known_fields(
    config: ServiceOwnerConfig, overrides: dict[str, str]
) -> None:
    """An untrusted phase or identity cannot describe this launch."""

    path = config.root / "startup-progress.json"
    record_hermes_startup_phase(config, HermesStartupPhase.PROFILE)
    payload = json.loads(path.read_bytes())
    path.write_text(json.dumps({**payload, **overrides}))
    assert _read_hermes_startup_phase(config) is None


def test_unavailable_progress_is_optional(config: ServiceOwnerConfig) -> None:
    """Missing, malformed, and publicly readable records yield an unknown step."""

    path = config.root / "startup-progress.json"
    assert _read_hermes_startup_phase(config) is None
    record_hermes_startup_phase(config, HermesStartupPhase.PROFILE)
    path.chmod(0o644)
    assert _read_hermes_startup_phase(config) is None
    path.chmod(0o600)
    path.write_text("{")
    assert _read_hermes_startup_phase(config) is None


def _expire_after_first_poll(monkeypatch: pytest.MonkeyPatch, publish: Callable[[], None]) -> None:
    """Deliver one observation just as the service wait reaches its original deadline."""

    now = 100.0

    def expire(_: float) -> None:
        """Publish once and advance the clock to the service deadline."""

        nonlocal now
        assert now == 100.0
        publish()
        now += 45.0

    clock = SimpleNamespace(monotonic=lambda: now, sleep=expire)
    monkeypatch.setattr(service_runtime, "time", clock)


@pytest.mark.parametrize("outcome", ["ready", "rejected_probe", "explicit_failure"])
def test_terminal_result_at_deadline(
    config: ServiceOwnerConfig, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    """The final observation still requires the same verified probe or specific failure."""

    service = ManagedServiceSession()
    service.m_manifest_path = config.manifest_path
    monkeypatch.setattr(service, "_managed_identity", lambda: {"agent_id": config.agent_id})
    descriptor = ServiceDescriptor(
        agent_id=config.agent_id,
        manifest_path=config.manifest_path,
        runtime_session_id=config.runtime_session_id,
        generation_id=config.generation_id,
        service_incarnation=config.service_incarnation,
        native_session_id="native",
        owner_pid=1,
        owner_birth_token="owner",
        native_pid=2,
        native_birth_token="child",
        socket_path=config.root / "socket",
        socket_device=1,
        socket_inode=2,
    )
    probes = []

    def publish() -> None:
        """Publish both outcomes when checking explicit failure precedence."""

        record_hermes_startup_phase(config, HermesStartupPhase.PUBLISH_READY)
        write_service_record(config.root / "descriptor.json", descriptor)
        if outcome == "explicit_failure":
            write_service_record(config.root / "startup-failure.json", {"check": "HERMES_SESSION"})

    def probe(received: ServiceDescriptor, operation: str) -> dict[str, str]:
        """Record the probe and identify the responding native session."""

        probes.append((received, operation))
        return {"native_session_id": "other" if outcome == "rejected_probe" else "native"}

    _expire_after_first_poll(monkeypatch, publish)
    monkeypatch.setattr(service, "_exchange", probe)
    if outcome == "explicit_failure":
        with pytest.raises(ServiceStartupCompatibilityError, match="bind the requested"):
            service._wait_for_service_startup(config)
        assert probes == []
    elif outcome == "rejected_probe":
        with pytest.raises(
            BackendExecutionError, match="did not establish native session authority"
        ):
            service._wait_for_service_startup(config)
        assert probes == [(descriptor, "probe")]
    else:
        assert service._wait_for_service_startup(config) == descriptor
        assert probes == [(descriptor, "probe")]


@pytest.mark.parametrize("has_progress", [True, False])
def test_final_progress_explains_timeout_without_extending_wait(
    config: ServiceOwnerConfig, monkeypatch: pytest.MonkeyPatch, has_progress: bool
) -> None:
    """Only a terminal signal can settle startup, even if the step changes at the deadline."""

    def publish() -> None:
        """Supply optional progress on the final poll."""

        if has_progress:
            record_hermes_startup_phase(config, HermesStartupPhase.CREATE_SESSION)

    _expire_after_first_poll(monkeypatch, publish)
    service = ManagedServiceSession()
    with pytest.raises(
        BackendExecutionError, match="Native service startup timed out after 45 s"
    ) as error:
        service._wait_for_service_startup(config)
    detail = str(error.value)
    if has_progress:
        assert "Last reported Hermes step was creating the ACP session." in detail
    else:
        assert "Waiting for the Hermes service supervisor to publish readiness." in detail
        assert "Last step unavailable." in detail
    assert service.m_state is None


@pytest.mark.parametrize("kind", ["private", "absent", "symlink", "public", "write_only", "fifo"])
def test_timeout_retains_only_verified_readable_log(config: ServiceOwnerConfig, kind: str) -> None:
    """Only the advertised file survives cleanup, and its contents stay private."""

    root = config.root / "fresh"
    attempt = config.model_copy(update={"root": root})
    path = root / "provider-stderr.log"
    content = "synthetic private provider output"
    with pytest.raises(BackendExecutionError) as error, runtime_startup_scope():
        startup = current_runtime_startup()
        assert startup is not None
        startup.create_directory(root)
        record_hermes_startup_phase(attempt, HermesStartupPhase.INITIALIZE)
        if kind == "symlink":
            other = config.root / "another-attempt.log"
            other.write_text(content)
            other.chmod(0o600)
            path.symlink_to(other)
        elif kind == "fifo":
            os.mkfifo(path, 0o600)
        elif kind != "absent":
            path.write_text(content)
            path.chmod({"private": 0o600, "public": 0o644, "write_only": 0o200}[kind])
        raise _hermes_startup_timeout(attempt)
    detail = str(error.value)
    assert content not in detail
    assert "negotiating ACP" in detail
    if kind == "private":
        assert detail.endswith(str(path))
        assert path.read_text() == content
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert list(root.iterdir()) == [path]
    else:
        assert "provider-stderr.log" not in detail and not root.exists()


def test_timeout_omits_log_under_redirected_attempt(config: ServiceOwnerConfig) -> None:
    """A symlinked incarnation directory cannot supply another attempt's log path."""

    sibling = config.root.with_name("sibling")
    config.root.rename(sibling)
    (sibling / "provider-stderr.log").touch(mode=0o600)
    config.root.symlink_to(sibling, target_is_directory=True)
    assert "provider-stderr.log" not in str(_hermes_startup_timeout(config))


@pytest.mark.parametrize("relaunch", [False, True])
def test_service_launch_and_relaunch_use_only_the_new_attempt(
    config: ServiceOwnerConfig, monkeypatch: pytest.MonkeyPatch, relaunch: bool
) -> None:
    """The manager's launch exception and relaunch result describe their own incarnation."""

    work = config.working_directory
    host = work / "prepared"
    profile = HermesProfileBinding(
        prepared_root=host,
        profile_home=host / "profiles" / "agent",
        profile_name="agent",
        context_id="local",
        gateway_lock_dir=host / "gateway-locks",
        project_home_link=work / "home",
        installation_build="a" * 40,
        profile_owner_id="owner",
        executable=host / "hermes",
        broker_socket=host / "broker.sock",
    )
    plan = LaunchPlan(
        backend="hermes_service",
        tool="hermes",
        executable=str(profile.executable),
        args=["acp"],
        working_directory=work,
        home_path=profile.profile_home,
        home_env_var="HERMES_HOME",
        env={},
        env_var_names=[],
        role_injection=RoleInjectionPlan(
            method="native_home_system_prompt", role_name="r", prompt="role"
        ),
        hermes_profile=profile,
        metadata={
            "tmux_socket_path": str(work / "test.sock"),
            "managed_service_identity": {
                "agent_id": config.agent_id,
                "runtime_session_id": config.runtime_session_id,
                "generation": config.generation_id,
            },
        },
    )
    record_hermes_startup_phase(config, HermesStartupPhase.RESUME_SESSION)
    (config.root / "provider-stderr.log").touch(mode=0o600)
    attempts = []

    def run_tmux(args: list[str]) -> SimpleNamespace:
        """Publish diagnostics under the actual new supervisor input directory."""

        if args[0] == "respawn-pane":
            path = Path(shlex.split(args[-1])[-1])
            attempt = ServiceOwnerConfig.model_validate_json(path.read_bytes())
            attempts.append(attempt)
            if relaunch:
                (attempt.root / "provider-stderr.log").touch(mode=0o600)
            else:
                record_hermes_startup_phase(attempt, HermesStartupPhase.PROFILE)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(ManagedServiceSession, "_shared_hermes", lambda *_: None)
    monkeypatch.setattr(service_runtime, "run_tmux", run_tmux)
    monkeypatch.setattr(service_runtime, "tmux_session_exists", lambda **_: False)
    monkeypatch.setattr(service_runtime, "create_tmux_session", lambda **_: None)
    monkeypatch.setattr(service_runtime, "cleanup_tmux_session", lambda **_: None)
    monkeypatch.setattr(service_runtime, "publish_tmux_launch_environment", lambda **_: None)
    monkeypatch.setattr(
        service_runtime,
        "prepare_headless_agent_window",
        lambda **_: SimpleNamespace(pane_id="%1", window_id="@1"),
    )
    _expire_after_first_poll(monkeypatch, lambda: None)
    if relaunch:
        previous = ManagedServiceSessionState(
            runtime_session_id=config.runtime_session_id,
            generation_id=config.generation_id,
            service_incarnation=config.service_incarnation,
            native_session_id="previous",
            tmux_session_name="test-service",
            tmux_pane_id="%0",
            working_directory=str(work),
        )
        service = ManagedServiceSession.from_launch_plan(
            launch_plan=plan, session_manifest_path=config.manifest_path, state=previous
        )
        monkeypatch.setattr(
            service, "terminate", lambda: SessionControlResult("ok", "stop", "stopped")
        )
        result = service.relaunch(
            chat_session=RelaunchChatSessionSelection(mode="exact", session_id="previous")
        )
        assert result.status == "error"
        assert "Last step unavailable" in result.detail
        assert result.detail.endswith(str(attempts[0].root / "provider-stderr.log"))
        assert (attempts[0].root / "provider-stderr.log").is_file()
        assert str(config.root / "provider-stderr.log") not in result.detail
    else:
        with pytest.raises(BackendExecutionError, match="activating the Hermes profile") as error:
            ManagedServiceSession.from_launch_plan(
                launch_plan=plan, session_manifest_path=config.manifest_path, provider_start=True
            )
        assert "provider-stderr.log" not in str(error.value)
    assert attempts[0].service_incarnation != config.service_incarnation
