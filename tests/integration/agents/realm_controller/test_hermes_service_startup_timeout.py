"""Verify that a stalled ACP service leaves an actionable manager error after rollback."""

import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace

from click.testing import CliRunner
import pytest

from houmao.agents import brain_builder, hermes_profile_cleanup
from houmao.agents.hermes_installation import PreparedHermesEvidence, PreparedHermesInstallation
from houmao.agents.realm_controller import launch_plan
from houmao.agents.realm_controller.backends import hermes_native, service_runtime
from houmao.agents.realm_controller.backends.dispatch_control import _dispatch_origin_birth_token
from houmao.execution.tmux import TmuxCommandResult, TmuxServer
from houmao.srv_ctrl.commands.agents import core
from houmao.srv_ctrl.commands.main import cli


_PEER = """
import json, os, shutil, sys
from pathlib import Path

root = Path(__file__).parent
if sys.argv[1:3] == ["profile", "delete"]:
    name = sys.argv[3]
    assert Path(name).name == name and name.startswith("houmao-")
    shutil.rmtree(root / "profiles" / name)
    sys.exit(0)
assert sys.argv[1:] == ["acp"]
for line in sys.stdin:
    request = json.loads(line)
    if request["method"] == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": request["id"],
                          "result": {"protocolVersion": 1, "agentCapabilities": {}}}), flush=True)
    elif request["method"] == "session/new":
        print("synthetic private ACP output", file=sys.stderr, flush=True)
        pid_file = root / "peer.pid.tmp"
        pid_file.write_text(str(os.getpid()))
        pid_file.replace(root / "peer.pid")
        sys.stdin.read()
        break
"""

_SUPERVISOR = """
from houmao.agents.realm_controller.backends.hermes_native import HermesDaemon
from houmao.agents.realm_controller.backends.service_owner import main

HermesDaemon.ensure = lambda self, **kwargs: object()
HermesDaemon.native_command = lambda self, args: ([self.m_executable, *args], self.m_env)
HermesDaemon.stop = lambda self, **kwargs: None
raise SystemExit(main())
"""


def test_manager_retains_stalled_hermes_service_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Open the CLI's reported log after rollback reaps the exact supervisor and peer."""

    if shutil.which("tmux") is None:
        pytest.skip("tmux is required")
    for inherited in ("TMUX", "TMUX_PANE"):
        monkeypatch.delenv(inherited, raising=False)
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("HOUMAO_GLOBAL_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(tmp_path / "registry"))

    host = tmp_path / "prepared"
    host.mkdir(mode=0o700)
    executable = host / "hermes"
    executable.write_text(f"#!{sys.executable}\n{_PEER}")
    executable.chmod(0o700)
    installation = PreparedHermesInstallation(
        root=host,
        executable=str(executable),
        lock_dir=host / "gateway-locks",
        evidence=PreparedHermesEvidence("a" * 40, "0.23.4", host / "venv", "test-stamp"),
        node=host / "node",
    )
    installation.lock_dir.mkdir(mode=0o700)
    for module in (core, brain_builder, launch_plan, hermes_profile_cleanup, hermes_native):
        monkeypatch.setattr(
            module, "load_prepared_hermes_installation", lambda *a, **kw: installation
        )
    monkeypatch.setattr(hermes_native.HermesDaemon, "ensure_shared_host", lambda self: None)
    runner = CliRunner()
    for args in (
        ["project", "init"],
        [
            "project",
            "specialist",
            "create",
            "--name",
            "tester",
            "--tool",
            "hermes",
            "--model",
            "test-model",
            "--api-key",
            "synthetic-credential",
            "--base-url",
            "http://127.0.0.1:1/v1",
            "--system-prompt",
            "Test startup.",
        ],
        [
            "project",
            "profile",
            "create",
            "--name",
            "review",
            "--specialist",
            "tester",
            "--agent-name",
            "tester",
            "--mode",
            "service",
            "--no-gateway",
        ],
    ):
        setup = runner.invoke(cli, args)
        assert setup.exit_code == 0, setup.output

    original_tmux = service_runtime.run_tmux
    attempt_root: Path | None = None
    owner_pid: int | None = None
    peer_pid: int | None = None

    def launch_with_test_gateway(args: list[str]) -> TmuxCommandResult:
        """Run the packaged supervisor with the synthetic host on the isolated server."""

        nonlocal attempt_root
        if args[0] == "respawn-pane":
            command = shlex.split(args[-1])
            assert command[2:4] == ["-m", "houmao.agents.realm_controller.backends.service_owner"]
            attempt_root = Path(command[-1]).parent
            args = [*args[:-1], "exec " + shlex.join([command[1], "-c", _SUPERVISOR, *command[4:]])]
        return original_tmux(args)

    def advance_at_stall(seconds: float) -> None:
        """Advance the manager clock only after both processes have produced evidence."""

        nonlocal owner_pid, peer_pid
        time.sleep(seconds)
        if owner_pid is not None or attempt_root is None or not (host / "peer.pid").is_file():
            return
        if "synthetic private ACP output" not in (attempt_root / "provider-stderr.log").read_text():
            return
        phase = json.loads((attempt_root / "startup-progress.json").read_bytes())["phase"]
        assert phase == service_runtime.HermesStartupPhase.CREATE_SESSION
        owner_pid = json.loads((attempt_root / "startup-owner.json").read_bytes())["pid"]
        peer_pid = int((host / "peer.pid").read_text())

    monkeypatch.setattr(service_runtime, "run_tmux", launch_with_test_gateway)
    monkeypatch.setattr(
        service_runtime,
        "time",
        SimpleNamespace(
            monotonic=lambda: time.monotonic() + (45.0 if owner_pid is not None else 0),
            sleep=advance_at_stall,
        ),
    )
    with TemporaryDirectory(prefix="hm-startup-") as sockets:
        monkeypatch.setenv("TMUX_TMPDIR", sockets)
        socket = Path(sockets) / "isolated.sock"
        server = TmuxServer(socket)
        server.start(
            ["-f", "/dev/null", "new-session", "-d", "-s", "keeper"], environment=os.environ
        ).require_success()
        try:
            result = runner.invoke(
                cli,
                [
                    "project",
                    "agents",
                    "launch",
                    "--profile",
                    "review",
                    "--session-name",
                    "stalled",
                    "--tmux-server",
                    "socket",
                    "--tmux-socket-path",
                    str(socket),
                ],
            )
            assert result.exit_code == 1, (result.output, result.exception)
            assert "Native service startup timed out after 45 s." in result.output, result.output
            assert "Last reported Hermes step was creating the ACP session." in result.output
            assert "synthetic private ACP output" not in result.output
            assert "synthetic-credential" not in result.output
            log = Path(
                result.output.rstrip().split("See the private log on the execution owner at ")[1]
            )
            assert attempt_root is not None and log == attempt_root / "provider-stderr.log"
            assert "synthetic private ACP output" in log.read_text()
            assert stat.S_IMODE(log.stat().st_mode) == 0o600
            assert list(attempt_root.iterdir()) == [log]
            assert owner_pid is not None and _dispatch_origin_birth_token(owner_pid) is None
            assert peer_pid is not None and _dispatch_origin_birth_token(peer_pid) is None
            assert server.list_sessions() == {"keeper"}
        finally:
            server.command(["kill-server"], no_start=True)
