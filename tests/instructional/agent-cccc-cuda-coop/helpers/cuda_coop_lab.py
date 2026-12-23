#!/usr/bin/env python3
"""Shared CUDA workload, evidence and fixture observation helpers."""

from __future__ import annotations

import difflib
import hashlib
import importlib.metadata
import json
import math
import os
import re
import stat
import shutil
import subprocess
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any

import httpx


BUNDLE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_MANIFEST = BUNDLE_ROOT / "manifest.toml"
DEFAULT_MANAGER = REPO_ROOT / ".pixi/envs/default/bin/houmao-mgr"
DEFAULT_CCCC = REPO_ROOT / ".pixi/envs/default/bin/houmao-cccc"
_TMUX_ENV_KEYS = ("TMUX", "TMUX_PANE", "TMUX_TMPDIR")
_PEERS = ("peer-a", "peer-b", "peer-c", "peer-d")
_RECEIVER_PROTOCOL_VERSION = 2


class LabError(RuntimeError):
    """Report one actionable four-agent harness failure."""


def read_json(path: Path, *, label: str) -> dict[str, Any]:
    """Read one JSON object without reflecting sensitive contents on failure."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LabError(f"Cannot read {label}: {path}") from exc
    if not isinstance(payload, dict):
        raise LabError(f"{label} is not a JSON object: {path}")
    return payload


def write_json(path: Path, payload: dict[str, Any], *, mode: int = 0o600) -> None:
    """Publish one owner-private JSON document atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    descriptor, temporary_name = tempfile.mkstemp(prefix=".cuda-coop-", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2, sort_keys=True)
            stream.write("\n")
        temporary.chmod(mode)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def manager_path() -> Path:
    """Resolve the selected houmao-mgr executable."""
    selected = os.environ.get("HOUMAO_MGR")
    path = Path(selected).expanduser() if selected else DEFAULT_MANAGER
    if not path.is_file():
        raise LabError(f"Selected houmao-mgr is unavailable: {path}")
    return path


def cccc_path() -> Path:
    """Resolve the houmao-cccc executable beside the selected manager."""
    selected = os.environ.get("HOUMAO_CCCC")
    path = Path(selected).expanduser() if selected else manager_path().with_name("houmao-cccc")
    if not path.is_file():
        raise LabError(f"Selected houmao-cccc is unavailable: {path}")
    return path


def detect_gpu_arch(configured_arch: str) -> dict[str, Any]:
    """Resolve CUDA sm_XX target architecture from manifest or nvidia-smi."""
    if configured_arch and configured_arch != "auto":
        return {"arch": configured_arch, "source": "manifest", "gpu_name": None}
    result = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,compute_cap", "--format=csv,noheader"],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise LabError("Unable to detect local NVIDIA GPU via nvidia-smi")
    first_line = result.stdout.strip().splitlines()[0]
    parts = [part.strip() for part in first_line.split(",")]
    if len(parts) < 2 or "." not in parts[1]:
        raise LabError(f"Unexpected nvidia-smi compute_cap output: {first_line}")
    major, minor = parts[1].split(".", 1)
    return {
        "arch": f"sm_{major}{minor}",
        "source": "nvidia-smi",
        "gpu_name": parts[0],
        "compute_cap": parts[1],
    }


def load_manifest(manifest_path: Path, problem_override: str | None = None) -> dict[str, Any]:
    """Load manifest.toml and resolve the selected problem definition."""
    resolved_manifest = manifest_path.expanduser().resolve()
    try:
        raw = tomllib.loads(resolved_manifest.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise LabError(f"Cannot parse manifest TOML: {resolved_manifest}") from exc
    if raw.get("schema_version") != 1:
        raise LabError(f"Unsupported manifest schema_version: {raw.get('schema_version')}")
    problems = raw.get("problems")
    if not isinstance(problems, dict) or not problems:
        raise LabError("Manifest defines no [problems.<id>] entries")
    selected_id = problem_override or raw.get("default_problem")
    if not isinstance(selected_id, str) or selected_id not in problems:
        valid = ", ".join(sorted(problems.keys()))
        raise LabError(f"Unknown problem '{selected_id}'. Available in manifest: {valid}")
    problem = dict(problems[selected_id])
    workloads = problem.get("expected_workloads")
    if not (
        isinstance(workloads, list)
        and workloads
        and all(isinstance(name, str) and name for name in workloads)
        and len(set(workloads)) == len(workloads)
    ):
        raise LabError(f"Problem '{selected_id}' must declare distinct expected_workloads")
    source_rel = problem.get("source_dir")
    if not isinstance(source_rel, str):
        raise LabError(f"Problem '{selected_id}' is missing source_dir")
    source_dir = (resolved_manifest.parent / source_rel).resolve()
    required_files = (
        "kernel_api.cuh",
        "driver.cu",
        "solution_starter.cu",
        "Makefile",
        "design-brief.md",
    )
    missing = [name for name in required_files if not (source_dir / name).is_file()]
    if missing:
        raise LabError(f"Problem source_dir {source_dir} is missing: {', '.join(missing)}")
    team = raw.get("team") or {}
    team_model = team.get("model")
    if not isinstance(team_model, str) or not team_model.strip():
        raise LabError("Manifest team.model must name the model for all four peers")
    peers = tuple(team.get("peers") or _PEERS)
    if peers != _PEERS:
        raise LabError(f"Manifest team.peers must be {list(_PEERS)}, got {list(peers)}")
    seconds = team.get("duration_seconds")
    if type(seconds) is not int or seconds <= 0:
        raise LabError("Manifest team.duration_seconds must be a positive integer")
    actors = {peer: peer for peer in _PEERS}
    cuda_cfg = raw.get("cuda") or {}
    delivery_cfg = raw.get("delivery") or {}
    return {
        "manifest_path": str(resolved_manifest),
        "default_problem": str(raw.get("default_problem")),
        "problem_override": problem_override,
        "selected_problem": selected_id,
        "available_problems": sorted(problems.keys()),
        "problem": {**problem, "source_dir": str(source_dir)},
        "cuda": {
            "arch_config": str(cuda_cfg.get("arch", "auto")),
            "nvcc": str(cuda_cfg.get("nvcc", "nvcc")),
        },
        "delivery": {
            "default_policy": str(delivery_cfg.get("default_policy", "batch")),
            "quiet_interval_seconds": float(delivery_cfg.get("quiet_interval_seconds", 6.0)),
            "max_wait_seconds": float(delivery_cfg.get("max_wait_seconds", 15.0)),
        },
        "peers": list(_PEERS),
        "team_model": team_model,
        "actors": actors,
        "duration_seconds": seconds,
    }


def execution_identity() -> dict[str, Any]:
    """Capture checkout and selected-tool identity for evidence correlation."""

    def git_output(arguments: list[str]) -> str:
        result = subprocess.run(
            ["git", *arguments],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        if result.returncode != 0:
            raise LabError(f"git {arguments[0]} failed while recording run identity")
        return result.stdout.strip()

    manager_version = subprocess.run(
        [str(manager_path()), "--version"],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    if manager_version.returncode != 0:
        raise LabError("Cannot record selected houmao-mgr version")
    return {
        "repo_root": str(REPO_ROOT),
        "branch": git_output(["branch", "--show-current"]),
        "commit_sha": git_output(["rev-parse", "HEAD"]),
        "dirty": bool(git_output(["status", "--porcelain"])),
        "manager_version": manager_version.stdout.strip(),
        "houmao_cccc_version": importlib.metadata.version("houmao-cccc"),
        "cccc_cli": str(cccc_path()),
    }


def run_env(run_dir: Path) -> dict[str, str]:
    """Build the isolated manager environment for one prepared fixture."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("HOUMAO_") and key not in _TMUX_ENV_KEYS
    }
    env.update(
        {
            "HOUMAO_GLOBAL_REGISTRY_DIR": str(run_dir / "registry"),
            "HOUMAO_GLOBAL_RUNTIME_DIR": str(run_dir / "runtime"),
            "HOUMAO_PROJECT_OVERLAY_DIR": str(run_dir / "workdir/.houmao"),
            "HOUMAO_GLOBAL_MAILBOX_DIR": str(run_dir / "workdir/.houmao/mailbox"),
            "HOUMAO_CLI_PRINT_STYLE": "json",
        }
    )
    return env


def manager_json(
    env: dict[str, str], arguments: list[str], *, timeout: float = 420
) -> dict[str, Any]:
    """Run one houmao-mgr operation and parse its JSON response."""
    try:
        result = subprocess.run(
            [str(manager_path()), "--print-json", *arguments],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise LabError(f"houmao-mgr timed out after {timeout}s") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        message = detail[-1] if detail else "no output"
        raise LabError(f"houmao-mgr failed with exit {result.returncode}: {message}")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise LabError("houmao-mgr returned non-JSON output") from exc
    if not isinstance(payload, dict):
        raise LabError("houmao-mgr returned an unexpected JSON shape")
    return payload


def load_run(run_dir: Path) -> dict[str, Any]:
    """Require one launched managed fixture."""
    payload = read_json(run_dir / "run.json", label="fixture run")
    identity = payload.get("identity")
    if payload.get("status") != "launched" or not isinstance(identity, dict):
        raise LabError(f"Fixture is not launched: {run_dir}")
    if not identity.get("agent_id"):
        raise LabError(f"Fixture has no managed agent identity: {run_dir}")
    return payload


def peer_run(meta: dict[str, Any], peer: str) -> tuple[Path, str]:
    """Resolve one peer's fixture directory and managed agent ID."""
    return Path(str(meta["runs"][peer])), str(meta["agent_ids"][peer])


def gateway_get(meta: dict[str, Any], peer: str, path: str) -> dict[str, Any]:
    """Read one public gateway route without ambient proxy or credentials."""
    base = str(meta["gateways"][peer]).rstrip("/")
    try:
        response = httpx.get(base + path, trust_env=False, timeout=20)
    except httpx.HTTPError as exc:
        raise LabError(f"Gateway {peer} is unavailable") from exc
    if response.status_code != 200:
        raise LabError(f"Gateway {peer} {path} returned HTTP {response.status_code}")
    payload = response.json()
    if not isinstance(payload, dict):
        raise LabError(f"Gateway {peer} {path} returned an invalid response")
    return payload


def live_observation(meta: dict[str, Any], peer: str) -> dict[str, Any]:
    """Project current Web or headless native readiness from public status."""
    state = gateway_get(meta, peer, "/v1/status")
    web = state.get("web")
    if not isinstance(web, dict):
        web = {}
    readiness: dict[str, Any] = {}
    if not web:
        readiness = gateway_get(meta, peer, "/v1/control/headless/state")
    return {
        "availability": web.get("availability") or state.get("managed_agent_connectivity"),
        "active_execution": state.get("active_execution"),
        "request_admission": state.get("request_admission"),
        "gateway_health": state.get("gateway_health"),
        "native_surface_eligibility": state.get("native_surface_eligibility"),
        "host_process_alive": web.get("host_process_alive", state.get("host_process_alive")),
        "can_accept_prompt_now": web.get(
            "can_accept_prompt_now", readiness.get("can_accept_prompt_now")
        ),
    }


def session_files(run_dir: Path, *, client: str, before_kickoff: bool = False) -> list[Path]:
    """Return native Web journals from this fixture's managed homes."""
    journal = {"dsh": "session.v4.jsonl", "kimi": "wire.jsonl"}.get(client)
    if journal is None:
        raise LabError(f"Native transcript capture is unavailable for Web client {client}")
    homes = (run_dir / "runtime" / "homes").resolve()
    files = sorted(
        (path for path in homes.rglob(journal) if path.is_file() and path.resolve() == path),
        key=lambda path: path.stat().st_mtime,
    )
    if before_kickoff and not files:
        return []
    if client == "kimi":
        run = load_run(run_dir)
        manifest = read_json(
            Path(run["identity"]["manifest_path"]), label="managed session manifest"
        )
        evidence = (manifest.get("backend_state") or {}).get("evidence_path")
        main = Path(evidence) if isinstance(evidence, str) else None
        if main is None or main not in files or main.parts[-3:] != ("agents", "main", "wire.jsonl"):
            raise LabError("Kimi Web manifest does not select a main journal in the fixture home")
        files.remove(main)
        files.append(main)
    return files


def workspace_makefile(source_dir: Path, arch: str) -> bytes:
    """Render the locked Makefile bytes for the selected GPU architecture."""
    template = (source_dir / "Makefile").read_text(encoding="utf-8")
    return re.sub(r"^ARCH\s*\?=.*$", f"ARCH ?= {arch}", template, flags=re.MULTILINE).encode()


def seed_cuda_workspace(source_dir: Path, workspace_dir: Path, arch: str) -> None:
    """Copy neutral problem files into the peer working directory."""
    workspace_dir.mkdir(parents=True, exist_ok=True)
    copies = {
        "kernel_api.cuh": "kernel_api.cuh",
        "driver.cu": "driver.cu",
        "solution_starter.cu": "solution.cu",
        "design-brief.md": "design-brief.md",
    }
    for src_name, dst_name in copies.items():
        shutil.copy2(source_dir / src_name, workspace_dir / dst_name)
    (workspace_dir / "Makefile").write_bytes(workspace_makefile(source_dir, arch))


def check_cuda_toolchain(cuda_cfg: dict[str, Any]) -> dict[str, Any]:
    """Verify nvcc and local GPU visibility without writing to repo."""
    gpu = detect_gpu_arch(str(cuda_cfg.get("arch_config", "auto")))
    nvcc = str(cuda_cfg["nvcc"])
    result = subprocess.run([nvcc, "--version"], capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise LabError(f"{nvcc} failed --version")
    return {"gpu": gpu, "tools": {"nvcc": result.stdout.strip()}}


def workloads_passed(workloads: object, expected: list[str]) -> bool:
    """Require one accurate, input-preserving result per named workload."""
    if not isinstance(workloads, list) or len(workloads) != len(expected):
        return False
    names: list[str] = []
    for row in workloads:
        if not isinstance(row, dict) or row.get("passed") is not True:
            return False
        if row.get("inputs_immutable") is not True or not isinstance(row.get("name"), str):
            return False
        names.append(row["name"])
    return sorted(names) == sorted(expected)


def verify_candidate(
    meta: dict[str, Any], submitted_src: Path, evidence_dir: Path, verify_root: Path
) -> int:
    """Compile and verify submitted solution.cu against the untouched locked driver."""
    manifest = meta["manifest"]
    problem = manifest["problem"]
    source_dir = Path(str(problem["source_dir"]))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    verify_root.mkdir(parents=True, exist_ok=True)
    verify_dir = Path(tempfile.mkdtemp(prefix="build-", dir=verify_root))

    # Copy untouched locked driver + API header + ONLY submitted solution.cu.
    shutil.copy2(source_dir / "kernel_api.cuh", verify_dir / "kernel_api.cuh")
    shutil.copy2(source_dir / "driver.cu", verify_dir / "driver.cu")
    shutil.copy2(submitted_src, verify_dir / "solution.cu")

    # Save immutable evidence copies of submitted solution and diff vs starter.
    captured = evidence_dir / "submitted-solution.cu"
    shutil.copy2(verify_dir / "solution.cu", captured)
    starter_lines = (
        (source_dir / "solution_starter.cu").read_text(encoding="utf-8").splitlines(keepends=True)
    )
    submitted_lines = captured.read_text(encoding="utf-8").splitlines(keepends=True)
    diff_text = "".join(
        difflib.unified_diff(
            starter_lines,
            submitted_lines,
            fromfile="solution_starter.cu",
            tofile="submitted-solution.cu",
        )
    )
    (evidence_dir / "solution-diff.patch").write_text(diff_text, encoding="utf-8")

    arch = str(manifest["resolved_gpu"]["arch"])
    nvcc = str(manifest["cuda"]["nvcc"])
    binary = verify_dir / "verify_kernel"
    compile_cmd = [
        nvcc,
        "-O3",
        "-std=c++17",
        f"-arch={arch}",
        "--use_fast_math",
        "-DEXTENDED_SHAPES=1",
        str(verify_dir / "driver.cu"),
        str(verify_dir / "solution.cu"),
        "-o",
        str(binary),
    ]
    compile_res = subprocess.run(
        compile_cmd, capture_output=True, text=True, check=False, timeout=180
    )
    report: dict[str, Any] = {
        "problem": manifest["selected_problem"],
        "arch": arch,
        "verify_dir": str(verify_dir),
        "solution_changed_from_starter": bool(diff_text.strip()),
        "compile_returncode": compile_res.returncode,
        "compile_stderr": compile_res.stderr.strip(),
        "min_speedup_target": problem.get("min_speedup"),
        "stretch_speedup_target": problem.get("stretch_speedup"),
    }

    if compile_res.returncode != 0:
        report["status"] = "compile_failed"
        write_json(evidence_dir / "independent-verify.json", report, mode=0o644)
        return 1

    run_res = subprocess.run(
        [str(binary), "--json"], capture_output=True, text=True, check=False, timeout=300
    )
    report["run_returncode"] = run_res.returncode
    report["run_stderr"] = run_res.stderr.strip()
    try:
        driver_json = json.loads(run_res.stdout)
        if not isinstance(driver_json, dict):
            raise ValueError("Expected a driver result object")
    except ValueError:
        report["status"] = "invalid_driver_output"
        report["raw_stdout"] = run_res.stdout[:2000]
        write_json(evidence_dir / "independent-verify.json", report, mode=0o644)
        return 1

    report["driver_result"] = driver_json
    report["workloads_passed"] = workloads_passed(
        driver_json.get("workloads"), problem["expected_workloads"]
    )
    driver_passed = (
        run_res.returncode == 0
        and driver_json.get("problem") == manifest["selected_problem"]
        and driver_json.get("passed") is True
        and driver_json.get("inputs_immutable") is True
        and report["workloads_passed"]
    )
    speedup = driver_json.get("geomean_speedup")
    if (
        not isinstance(speedup, (int, float))
        or isinstance(speedup, bool)
        or not math.isfinite(speedup)
    ):
        speedup = 0.0
    report["meets_gt_1x"] = speedup > 1.0
    report["meets_min_speedup_target"] = speedup >= float(problem.get("min_speedup", 3.0))
    report["meets_stretch_speedup_target"] = speedup >= float(problem.get("stretch_speedup", 10.0))
    report["status"] = "passed" if driver_passed else "failed"
    write_json(evidence_dir / "independent-verify.json", report, mode=0o644)
    return int(report["status"] != "passed")


_KICKOFF = (
    "Your four-person team has {minutes:g} minutes to produce one kernel: the fastest correct "
    "implementation of the operation in design-brief.md. Organize yourselves through CCCC. "
    "How you explore, share evidence, and decide which version to ship is up to all of you. "
    "Each of you has a private workspace for experiments. You can share source paths through "
    "chat. {research}Use make run-all to compare correctness and timing across all shapes; lower geometric "
    "mean custom_ms wins. Publish your best verified kernel in team/solution.cu (the same "
    "file in every workspace). Keep that submission available and use the full remaining time "
    "to optimize as much as you can. Keep exploring, benchmarking, and comparing improvements "
    "until the deadline. Replace the submission when you verify a faster correct kernel. "
    "The deadline is {deadline}."
)
_SOURCES = ("solution.cu", "driver.cu", "kernel_api.cuh", "Makefile")


def journal_offsets(run: Path, *, before_kickoff: bool = False) -> dict[str, int]:
    """Record append-only native journal positions for this peer's fixture."""
    client = load_run(run)["configuration"]["client"]
    files = session_files(run, client=client, before_kickoff=before_kickoff)
    return {str(path.relative_to(run)): path.stat().st_size for path in files}


def capture_source(
    path: Path, target: Path | None = None, cutoff_ns: int | None = None
) -> dict[str, str]:
    """Hash a stable regular file and preserve the bytes attributable to the deadline."""
    try:
        initial = path.lstat()
        if not stat.S_ISREG(initial.st_mode):
            raise LabError("Expected a regular source file")
        with path.open("rb") as stream:
            data = stream.read()
            last = os.fstat(stream.fileno())
        current = path.lstat()
        if (
            not os.path.samestat(initial, last)
            or not os.path.samestat(current, last)
            or initial.st_ctime_ns != last.st_ctime_ns
            or current.st_ctime_ns != last.st_ctime_ns
            or len(data) != last.st_size
            or (cutoff_ns is not None and max(last.st_ctime_ns, last.st_mtime_ns) > cutoff_ns)
        ):
            raise LabError("No stable version attributable to the cutoff")
        if target is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return {"sha256": hashlib.sha256(data).hexdigest()}
    except (OSError, LabError) as exc:
        return {"error": str(exc)}


def peer_control(
    meta: dict[str, Any], peer: str, arguments: list[str], timeout: float
) -> dict[str, Any]:
    """Record the dispatch time and the manager response for one peer independently."""
    run, agent_id = peer_run(meta, peer)
    result: dict[str, Any] = {"started_ns": time.time_ns()}
    try:
        result["response"] = manager_json(
            run_env(run), ["agents", "single", "--agent-id", agent_id, *arguments], timeout=timeout
        )
    except (LabError, OSError, ValueError) as exc:
        result["error"] = str(exc)
    result["finished_ns"] = time.time_ns()
    return result


def kill_private_tmux(run_dir: Path, socket_path: str | None) -> dict[str, Any]:
    """Stop one verified fixture-owned tmux server and remove its stale socket."""
    if not socket_path:
        return {"status": "not_recorded"}
    run = read_json(run_dir / "run.json", label="fixture run")
    if run.get("tmux_server_mode") != "new" or run.get("tmux_socket_path") != socket_path:
        return {"status": "unverified", "socket": socket_path}
    socket = Path(socket_path)
    if not socket.exists():
        return {"status": "already_absent", "socket": socket_path}
    result = subprocess.run(
        ["tmux", "-S", str(socket), "kill-server"],
        env={key: value for key, value in os.environ.items() if key not in _TMUX_ENV_KEYS},
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 and "no server running" not in result.stderr.lower():
        return {"status": "failed", "socket": socket_path, "error": result.stderr.strip()}
    socket.unlink(missing_ok=True)
    return {"status": "killed", "socket": socket_path}
