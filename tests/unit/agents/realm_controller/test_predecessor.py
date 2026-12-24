"""Verify predecessor shutdown against isolated private provider descriptors."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from houmao.agents.realm_controller import predecessor
from houmao.agents.realm_controller.errors import SessionManifestError


def _private(path: Path, data: dict[str, object]) -> None:
    """Write a synthetic private record."""

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    path.chmod(0o600)


@pytest.mark.parametrize("backend", ["kimi_web", "dsh_web", "kimi_acp", "dsh_acp"])
@pytest.mark.parametrize("outcome", ["ok", "conflict", "incomplete", "gone"])
def test_saved_provider_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str, outcome: str
) -> None:
    """Both private Web and service authorities require exact captured process evidence."""

    manifest_path = tmp_path / "manifest.json"
    web = backend.endswith("_web")
    bindings = {"agent_id": "a", "generation": "g", "runtime_session_id": "s"}
    common = {"working_directory": str(tmp_path), "tmux_session_name": "tmux"}
    native = {"native_pid": 22, "native_birth_token": "proc:2"}
    if web:
        root = tmp_path / "houmao-web" / "owner"
        supervisor = {"supervisor_pid": 11, "supervisor_birth_token": "proc:1", **native}
        state = {
            **common,
            **supervisor,
            "bootstrap_path": str(root / "bootstrap.json"),
            "control_path": str(root / "control.json"),
            "cookie_path": str(root / "cookie"),
            "evidence_path": str(root / "evidence"),
            "origin": "http://127.0.0.1:10000",
            "web_identity": {
                **bindings,
                "protocol_version": 1,
                "native_session_id": "native",
                "host_incarnation": "host",
                "agent_incarnation": "instance",
            },
        }
        _private(root / "control.json", bindings)
        _private(
            root / "supervisor.json",
            {**supervisor, "native_pid": 77 if outcome == "conflict" else 22},
        )
    else:
        identity = {
            "generation_id": "g",
            "runtime_session_id": "s",
            "service_incarnation": "owner",
            "native_session_id": "native",
        }
        state = {**common, **identity}
        _private(
            tmp_path / "service/owner/descriptor.json",
            {
                **identity,
                **native,
                "manifest_path": str(manifest_path),
                "agent_id": "a" if outcome != "conflict" else "foreign",
                "owner_pid": 11,
                "owner_birth_token": "proc:1",
                "socket_path": str(tmp_path / "fake.sock"),
                "socket_device": 1,
                "socket_inode": 2,
            },
        )
    manifest = SimpleNamespace(
        agent_id="a",
        backend=backend,
        tool=backend.split("_")[0],
        registry_generation_id="g",
        runtime=SimpleNamespace(has_started=True, session_id="s"),
        launch_plan=SimpleNamespace(home_selector=SimpleNamespace(home_path=str(tmp_path))),
        mode="web" if web else "service",
        backend_state=state,
        is_prepared_backend_state=False,
    )
    stopped = []
    monkeypatch.setattr(
        predecessor,
        "owner_process_has_exited",
        lambda pid, birth: outcome == "gone" or (outcome == "ok" and pid in stopped),
    )
    monkeypatch.setattr(
        predecessor, "_stop_service_process", lambda pid, birth: stopped.append(pid)
    )
    monkeypatch.setattr(predecessor, "_remove_retired_service_socket", lambda *_: None)
    monkeypatch.setattr(
        predecessor.DshWebSession, "_stop_supervisor_file", lambda *_: stopped.extend([11, 22])
    )
    if outcome == "conflict":
        with pytest.raises(SessionManifestError):
            predecessor.verified_provider_shutdown(manifest_path, manifest)
        assert stopped == []
        return
    shutdown = predecessor.verified_provider_shutdown(manifest_path, manifest)
    assert shutdown is not None
    if outcome == "incomplete":
        with pytest.raises(SessionManifestError, match="did not exit"):
            shutdown()
    else:
        shutdown()
        assert stopped == ([] if outcome == "gone" else [11, 22])
