#!/usr/bin/env python3
"""Run four private Kimi CUDA sessions and select the best correct frozen implementation."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
from datetime import UTC, datetime
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import shlex
import shutil
import signal
import socket
from statistics import geometric_mean, median
import subprocess
import sys
import tempfile
from threading import Thread
import time
import tomllib
from urllib.parse import urlsplit

import cuda_coop_lab as coop

BUNDLE = coop.BUNDLE_ROOT
FIXTURE = coop.REPO_ROOT / "scripts/agents/test-fixtures/fixture.py"
GUARD = Path(__file__).with_name("independent_native.py").resolve()
PEERS = ("peer-a", "peer-b", "peer-c", "peer-d")
FILES = ("driver.cu", "kernel_api.cuh", "Makefile")
COMMON = (
    "Work independently in your starting directory. Rely on your own source, measurements, "
    "and public documentation. Do not communicate with anyone, inspect other workspaces "
    "or earlier runs, or exchange files. Use your private TMPDIR for temporary files."
)
SEARCH_CLIENT = """#!/usr/bin/python3
import sys
import urllib.request
if len(sys.argv) not in (3, 4) or sys.argv[1] != 'search' or sys.argv[3:] not in ([], ['--json']):
    sys.exit('Usage: tvly search "query" --json')
request = urllib.request.Request('http://127.0.0.1:PORT/search', data=sys.argv[2].encode())
with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=60) as response:
    sys.stdout.buffer.write(response.read())
"""


class PublicSearch(BaseHTTPRequestHandler):
    """Forward only stateless public searches; offer no messaging or shared storage."""

    def log_message(self, format: str, *args: object) -> None:
        """Keep query text out of operator logs."""

    def do_POST(self) -> None:
        """Perform one public search using the operator's installed read-only CLI."""
        if self.path != "/search":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 8192:
                raise ValueError("Invalid query length")
            query = self.rfile.read(length).decode()
            found = subprocess.run(
                ["tvly", "search", "--json", "--", query],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=50,
                check=True,
            )
        except (ValueError, OSError, subprocess.SubprocessError):
            self.send_error(502, "Public search unavailable")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(found.stdout)


def fixture(args: list[str], receipt: Path) -> dict:
    """Execute a real fixture operation and preserve its stdout and diagnostic output."""
    result = subprocess.run([sys.executable, str(FIXTURE), *args], capture_output=True, timeout=240)
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_bytes(result.stdout)
    receipt.with_suffix(".stderr").write_bytes(result.stderr)
    if result.returncode:
        raise RuntimeError(f"Fixture {args[0]} failed; inspect {receipt.with_suffix('.stderr')}")
    return json.loads(result.stdout)


def write_executable(path: Path, text: str) -> None:
    """Create a fresh run-scoped entry point."""
    path.write_text(text)
    path.chmod(0o700)


def prepare(
    root: Path, evidence: Path, meta: dict, args: argparse.Namespace, search_port: int
) -> None:
    """Select the model and prepare four fresh private native launch environments."""
    pool = args.model_pool.resolve()
    check = fixture(
        [
            "check",
            "--model-pool",
            str(pool),
            "--pool-key",
            args.pool_key,
            "--mode",
            "web",
            "--surface",
            "manager",
            "--live",
        ],
        evidence / "pool.json",
    )
    config = check["configuration"]
    if (config["client"], config["model"], config["model_options"].get("max_output_tokens")) != (
        "kimi",
        meta["manifest"]["team_model"],
        None,
    ):
        raise ValueError("Expected the manifest's Kimi model with no run-imposed token cap")
    endpoint = urlsplit(config["base_url"])
    if endpoint.hostname not in ("localhost", "127.0.0.1") or not endpoint.port:
        raise ValueError("Select the loopback model service and its dedicated port")
    entry = tomllib.loads(pool.read_text())["models"][args.pool_key]
    program = shutil.which(str(entry.get("executable", "kimi")))
    if not program:
        raise ValueError("Selected Kimi executable unavailable")
    for peer in PEERS:
        lane = root / "runtime" / peer
        lane.mkdir(parents=True)
        (lane / "marker").write_text(peer)
        bin_dir = lane / "local/bin"
        bin_dir.mkdir(parents=True)
        write_executable(bin_dir / "tvly", SEARCH_CLIENT.replace("PORT", str(search_port)))
        ncu = shlex.quote(shutil.which("ncu") or "/usr/local/cuda/bin/ncu")
        # Nsight otherwise serializes hardware-counter collection using a file in TMPDIR.
        # Workers have distinct TMPDIRs. An exclusive lock on the read-only tool coordinates it.
        write_executable(
            bin_dir / "ncu",
            f'#!/bin/sh\nexec 9<{ncu} || exit 1\nflock -x 9 || exit 1\nexec {ncu} "$@"\n',
        )
        policy = root / "scripts" / f"{peer}.json"
        coop.write_json(
            policy,
            {
                "run": str(lane),
                "executable": str(Path(program).resolve()),
                "ports": [endpoint.port, search_port],
            },
        )
        launcher = root / "scripts" / f"kimi-{peer}"
        write_executable(
            launcher,
            "#!/bin/sh\nexec "
            + shlex.join([sys.executable, "-I", "-B", str(GUARD), str(policy)])
            + ' "$@"\n',
        )
        role = root / "scripts" / f"{peer}.md"
        role.write_text(COMMON + "\n\n" + (BUNDLE / f"helpers/prompts/{peer}.md").read_text())
        result = fixture(
            [
                "prepare",
                "--model-pool",
                str(pool),
                "--pool-key",
                args.pool_key,
                "--mode",
                "web",
                "--surface",
                "manager",
                "--tmux-server",
                "new",
                "--no-system-skills",
                "--prompt-mode",
                "unattended",
                "--role",
                "developer",
                "--run-root",
                str(lane),
                "--executable",
                str(launcher),
                "--system-prompt-file",
                str(role),
            ],
            evidence / f"{peer}-prepare.json",
        )
        run = Path(result["run_dir"])
        meta["runs"][peer] = str(run)
        meta["workspaces"][peer] = str(run / "workdir")
        coop.write_json(root / "run-meta.json", meta)


def doctor(root: Path, evidence: Path, meta: dict) -> None:
    """Check actual native identity, isolation, gateway state and distinct workspaces."""
    observations = {}
    with socket.socket() as canary:
        canary.bind(("127.0.0.1", 0))
        canary.listen()
        for peer in PEERS:
            run = coop.load_run(Path(meta["runs"][peer]))
            lane = Path(meta["runs"][peer]).parent
            ident = run["identity"]
            meta["agent_ids"][peer] = ident["agent_id"]
            meta["gateways"][peer] = f"http://{ident['gateway_host']}:{ident['gateway_port']}"
            marker = json.loads((lane / "local/native-guard.json").read_text())
            manifest = json.loads(Path(ident["manifest_path"]).read_text())
            if marker["pid"] != manifest["backend_state"]["native_pid"]:
                raise ValueError(f"{peer}: guard PID differs from the managed native PID")
            if run["tmux_server_mode"] != "new" or Path(run["workdir"]).resolve() != Path(
                meta["workspaces"][peer]
            ):
                raise ValueError(f"{peer}: workspace or tmux ownership mismatch")
            forbidden = [
                str(Path(meta["runs"][other]).parent / "marker") for other in PEERS if other != peer
            ]
            forbidden.append(str(coop.REPO_ROOT / "README.md"))
            ports = [canary.getsockname()[1]]
            for other in PEERS:
                if other != peer:
                    other_lane = Path(meta["runs"][other]).parent
                    pid = json.loads((other_lane / "local/native-guard.json").read_text())["pid"]
                    forbidden.extend([f"/proc/{pid}/environ", f"/proc/{pid}/maps"])
                    other_id = coop.load_run(Path(meta["runs"][other]))["identity"]
                    other_native = json.loads(Path(other_id["manifest_path"]).read_text())[
                        "backend_state"
                    ]
                    ports.extend(
                        [
                            int(other_id["gateway_port"]),
                            int(urlsplit(other_native["browser_url"]).port),
                        ]
                    )
            if not all(Path(p).is_file() for p in forbidden):
                raise ValueError("Isolation control file missing")
            for port in ports[1:]:
                with socket.create_connection(("127.0.0.1", port), timeout=2):
                    pass
            probe = subprocess.check_output(
                [run["executable"], "--isolation-probe", ",".join(map(str, ports)), *forbidden],
                text=True,
            )
            with tempfile.TemporaryDirectory(dir=lane / "local", prefix="gpu-probe-") as temp:
                gpu_probe = subprocess.run(
                    [
                        run["executable"],
                        "--cuda-probe",
                        temp,
                        meta["manifest"]["resolved_gpu"]["arch"],
                    ],
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                if gpu_probe.returncode:
                    raise RuntimeError(f"{peer}: private CUDA preflight failed: {gpu_probe.stderr}")
            plugins = coop.gateway_get(meta, peer, "/v1/plugins")
            state = coop.live_observation(meta, peer)
            if (
                plugins["plugins"]
                or state["gateway_health"] != "healthy"
                or not state["host_process_alive"]
            ):
                raise ValueError(f"{peer}: unexpected plugins or unhealthy native body: {state}")
            if (Path(run["workdir"]) / "team").exists():
                raise ValueError(f"{peer}: unexpected team directory")
            observations[peer] = {
                "guard": marker,
                "probe": json.loads(probe),
                "cuda_probe": json.loads(gpu_probe.stdout),
                "state": state,
                "plugins": plugins["plugins"],
                "tmux": run["tmux_socket_path"],
                "native_version": run.get("client_version"),
            }
    if any(
        len(set(values)) != 4
        for values in (
            meta["agent_ids"].values(),
            meta["gateways"].values(),
            meta["workspaces"].values(),
            [r["tmux"] for r in observations.values()],
        )
    ):
        raise ValueError("Expected four independent identities, gateways, workspaces and sockets")
    coop.write_json(evidence / "doctor.json", observations)
    coop.write_json(root / "run-meta.json", meta)


def seed(meta: dict, evidence: Path) -> None:
    """Release identical CUDA inputs with the independent submission instruction."""
    source = Path(meta["manifest"]["problem"]["source_dir"])
    before = {}
    team_line = "Publish the chosen team implementation to `team/solution.cu` before the deadline."
    for peer, location in meta["workspaces"].items():
        work = Path(location)
        coop.seed_cuda_workspace(source, work, meta["manifest"]["resolved_gpu"]["arch"])
        brief = work / "design-brief.md"
        text = brief.read_text()
        if text.count(team_line) != 1:
            raise ValueError("Review the current cooperative submission instructions")
        brief.write_text(text.replace(team_line, "Keep your best implementation in `solution.cu`."))
        (work / "submissions").mkdir()
        before[peer] = {n: coop.capture_source(work / n) for n in (*FILES, "solution.cu")}
    coop.write_json(evidence / "baseline.json", before)


def private_sources(workspace: Path, temp_dir: Path) -> dict[str, Path]:
    """Find retained CUDA sources and named backups across both private development trees."""
    paths = {name: workspace / name for name in (*FILES, "solution.cu")}
    for prefix, root in (("", workspace), ("@private-tmp/", temp_dir)):
        for dirname, children, names in os.walk(root):
            directory = Path(dirname)
            children[:] = [
                n for n in children if not n.startswith(".") and not (directory / n).is_symlink()
            ]
            for name in names:
                source = directory / name
                if name.startswith("tmpxft_") or not (
                    source.suffix in {".cu", ".cc", ".cpp", ".orig", ".old", ".bak"}
                    or ".cu." in name
                ):
                    continue
                paths[prefix + str(source.relative_to(root))] = source
    return paths


def freeze(meta: dict, evidence: Path, cutoff_ns: int) -> None:
    """Capture regular standalone CUDA sources, locked files, and journal offsets at cutoff."""
    captured = {}
    for peer, location in meta["workspaces"].items():
        workspace = Path(location)
        destination = evidence / "cutoff" / peer
        paths = private_sources(workspace, Path(meta["runs"][peer]).parent / "local/tmp")
        sources = {}
        for name, src in sorted(paths.items()):
            sources[name] = coop.capture_source(src, destination / name, cutoff_ns)
        captured[peer] = {
            "sources": sources,
            "observed_ns": time.time_ns(),
            "journals": coop.journal_offsets(Path(meta["runs"][peer])),
        }
    coop.write_json(evidence / "cutoff.json", captured)


def drive(meta: dict, evidence: Path) -> None:
    """Send parallel assignments and freeze on a common monotonic deadline."""
    seconds = meta["manifest"]["duration_seconds"]
    if seconds != 1200:
        raise ValueError("This case uses exactly 1,200 seconds")
    seed(meta, evidence)
    start = time.monotonic()
    start_ns = time.time_ns()
    cutoff_ns = start_ns + seconds * 1_000_000_000
    deadline = datetime.fromtimestamp(cutoff_ns / 1e9, UTC).isoformat()
    prompt = (
        "You have 20 minutes to produce the fastest correct implementation of the operation "
        "in design-brief.md. Work entirely independently. Use make run-all across all five "
        "shapes; minimize the geometric mean of custom_ms. Keep the driver, header and Makefile "
        "intact. Save each promising complete version under submissions/ as a standalone .cu "
        "file so earlier successful ideas survive. Keep your best verified version in solution.cu. "
        "Use your full remaining time to explore and measure improvements. Public documentation "
        'search is available via tvly search "your query" --json. Work only in your own directory '
        "and your private TMPDIR. Use Nsight Compute (ncu) for hardware profiles. "
        "No messaging or exchange of files or results. "
        f"The deadline is {deadline}."
    )
    coop.write_json(
        evidence / "release.json",
        {
            "start_ns": start_ns,
            "cutoff_ns": cutoff_ns,
            "duration_seconds": seconds,
            "deadline": deadline,
            "prompt": prompt,
        },
    )
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {
            p: pool.submit(coop.peer_control, meta, p, ["control", "prompt", "--text", prompt], 65)
            for p in PEERS
        }
        receipts = {p: job.result() for p, job in jobs.items()}
        coop.write_json(evidence / "kickoffs.json", receipts)
        if not all(r.get("response", {}).get("sent") is True for r in receipts.values()):
            raise RuntimeError("A native session refused the common release; inspect kickoffs.json")
        print(f"Four assignments accepted. Cutoff {deadline}", flush=True)
        time.sleep(max(0, start + seconds - time.monotonic()))
        coop.write_json(
            evidence / "timer.json", {"elapsed_before_freeze_s": time.monotonic() - start}
        )
        freeze(meta, evidence, cutoff_ns)
        jobs = {
            p: pool.submit(coop.peer_control, meta, p, ["control", "interrupt"], 30) for p in PEERS
        }
        coop.write_json(evidence / "interrupts.json", {p: job.result() for p, job in jobs.items()})


def worker_processes(meta: dict, action: int | None = None) -> list[int]:
    """Inspect or signal only live descendants bearing an exact run-specific marker."""
    markers = {
        os.fsencode("HOUMAO_CUDA_WORKER_ROOT=" + str(Path(r).parent)) for r in meta["runs"].values()
    }
    # The Linux libc provides both functions on hosts whose Python omits the pidfd bindings.
    libc = ctypes.CDLL(None, use_errno=True)
    result = []
    for proc in Path("/proc").glob("[0-9]*"):
        fd = None
        try:
            if markers.isdisjoint((proc / "environ").read_bytes().split(b"\0")):
                continue
            fd = libc.pidfd_open(int(proc.name), 0)
            if fd < 0:
                raise OSError(ctypes.get_errno(), "pidfd_open")
            if markers.isdisjoint((proc / "environ").read_bytes().split(b"\0")):
                continue
            result.append(int(proc.name))
            if action is not None and libc.pidfd_send_signal(fd, action, None, 0) < 0:
                raise OSError(ctypes.get_errno(), "pidfd_send_signal")
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        finally:
            if fd is not None and fd >= 0:
                os.close(fd)
    return result


def stop(evidence: Path, meta: dict) -> None:
    """Stop every prepared fixture and verify ownership before removing its private socket."""
    receipts = {}
    for peer, path in meta["runs"].items():
        run_dir = Path(path)
        try:
            receipt = fixture(["stop", "--run-dir", path], evidence / f"{peer}-stop.json")
            run = json.loads((run_dir / "run.json").read_text())
            tmux = coop.kill_private_tmux(run_dir, run.get("tmux_socket_path"))
            receipts[peer] = {"state": receipt.get("status"), "tmux": tmux}
        except Exception as exc:
            receipts[peer] = {"error": str(exc)}
    leftovers = worker_processes(meta, signal.SIGTERM)
    if leftovers:
        time.sleep(2)
        worker_processes(meta, signal.SIGKILL)
        time.sleep(0.5)
    survivors = worker_processes(meta)
    coop.write_json(
        evidence / "stop.json",
        {"peers": receipts, "descendants_at_stop": leftovers, "surviving_workers": survivors},
    )
    if survivors or any(
        r.get("state") != "stopped" or r["tmux"]["status"] in {"failed", "unverified"}
        for r in receipts.values()
    ):
        raise RuntimeError("Incomplete owned fixture cleanup; inspect stop.json")


def audit(meta: dict, evidence: Path) -> None:
    """Index native tool calls and preserve bounded evidence for independent review."""
    release = json.loads((evidence / "release.json").read_text())
    cutoff = json.loads((evidence / "cutoff.json").read_text())
    counts = {}
    for peer, run in meta["runs"].items():
        total = 0
        with (evidence / f"{peer}-tools.jsonl").open("w") as out:
            for journal, length in cutoff[peer]["journals"].items():
                with (Path(run) / journal).open("rb") as stream:
                    for line, raw in enumerate(stream.read(length).splitlines(), 1):
                        r = json.loads(raw)
                        ts = r.get("time", 0) * 1_000_000
                        event = r.get("event") or {}
                        if (
                            event.get("type") == "tool.call"
                            and release["start_ns"] <= ts <= release["cutoff_ns"]
                        ):
                            total += 1
                            out.write(
                                json.dumps(
                                    {
                                        "row": line,
                                        "journal": journal,
                                        "time_ms": r["time"],
                                        "tool": event["name"],
                                        "args": event["args"],
                                    }
                                )
                                + "\n"
                            )
        counts[peer] = total
    coop.write_json(evidence / "journal-counts.json", counts)


def measurement(payload: dict, expected: list[str]) -> float | None:
    """Return a geometric mean only for correct, immutable, positively timed workloads."""
    rows = payload.get("workloads", [])
    if not (
        payload.get("passed") is True
        and payload.get("inputs_immutable") is True
        and coop.workloads_passed(rows, expected)
    ):
        return None
    times = [row.get("custom_ms") for row in rows]
    if not all(type(t) in (float, int) and math.isfinite(t) and t > 0 for t in times):
        return None
    return geometric_mean(times)


def rank(root: Path, evidence: Path, meta: dict) -> None:
    """Independently compile distinct frozen implementations and repeat timings serially."""
    cleanup = json.loads((evidence / "stop.json").read_text())
    if cleanup["surviving_workers"] or any(
        r.get("state") != "stopped" for r in cleanup["peers"].values()
    ):
        raise RuntimeError("Stop all run-owned workers before ranking")
    cutoff = json.loads((evidence / "cutoff.json").read_text())
    baseline = json.loads((evidence / "baseline.json").read_text())
    changed_locked = {
        p: [n for n in FILES if cutoff[p]["sources"][n] != baseline[p][n]] for p in PEERS
    }
    by_hash: dict[str, dict] = {}
    rejected = []
    for peer, data in cutoff.items():
        for name, record in data["sources"].items():
            if name in FILES:
                continue
            if changed_locked[peer]:
                rejected.append({"peer": peer, "file": name, "reason": "locked inputs changed"})
                continue
            path = evidence / "cutoff" / peer / name
            digest = record.get("sha256")
            if not digest or not path.is_file():
                rejected.append(
                    {"peer": peer, "file": name, "reason": record.get("error", "absent")}
                )
                continue
            source = path.read_bytes()
            if hashlib.sha256(source).hexdigest() != digest:
                raise ValueError("Frozen file hash mismatch")
            if b"launch_gdn_prefill_custom" not in source or digest in {
                r["sha256"] for r in baseline[peer].values()
            }:
                rejected.append(
                    {"peer": peer, "file": name, "reason": "helper or unchanged starter"}
                )
                continue
            entry = by_hash.setdefault(digest, {"path": str(path), "owners": [], "geomeans_ms": []})
            entry["owners"].append({"peer": peer, "file": name})
    expected = meta["manifest"]["problem"]["expected_workloads"]
    complete = True
    for repetition in range(3):
        ordered = sorted(by_hash, reverse=repetition == 1)
        for digest in ordered:
            entry = by_hash[digest]
            work = evidence / "cuda" / digest
            if entry.get("error") or entry.get("status") == "incorrect":
                continue
            try:
                if repetition == 0:
                    code = coop.verify_candidate(
                        meta, Path(entry["path"]), work, root / "runtime/verify"
                    )
                    verified = json.loads((work / "independent-verify.json").read_text())
                    entry["compile_status"] = verified["status"]
                    if code:
                        entry["status"] = "incorrect"
                        continue
                    entry["binary"] = str(Path(verified["verify_dir"]) / "verify_kernel")
                    payload = verified["driver_result"]
                else:
                    proc = subprocess.run(
                        [entry["binary"], "--json"], capture_output=True, text=True, timeout=300
                    )
                    (work / f"repeat-{repetition + 1}.stderr").write_text(proc.stderr)
                    if proc.returncode:
                        entry["status"] = "incorrect"
                        (work / f"repeat-{repetition + 1}.stdout").write_text(proc.stdout)
                        continue
                    payload = json.loads(proc.stdout)
                    coop.write_json(work / f"repeat-{repetition + 1}.json", payload)
                latency = measurement(payload, expected)
                if latency is None:
                    entry["status"] = "incorrect"
                else:
                    entry["geomeans_ms"].append(latency)
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                entry["error"] = str(exc)
                complete = False
        coop.write_json(
            evidence / "grading-progress.json",
            {"completed_passes": repetition + 1, "submissions": by_hash},
        )
    scores = []
    for digest, entry in by_hash.items():
        if len(entry["geomeans_ms"]) == 3:
            entry["median_ms"] = median(entry["geomeans_ms"])
            scores.append((entry["median_ms"], digest))
    scores.sort()
    winners = [key for score, key in scores if score == scores[0][0]]
    report = {
        "measured_all": complete,
        "ranked_hashes": [key for _, key in scores],
        "winning_hashes": winners,
        "submissions": by_hash,
        "omissions": rejected,
        "locked_files": changed_locked,
    }
    if winners:
        shutil.copyfile(by_hash[winners[0]]["path"], evidence / "winner.cu")
    coop.write_json(evidence / "ranking.json", report)
    if not complete or not scores:
        raise RuntimeError("Incomplete comparison or no correct submissions; inspect ranking.json")
    print(f"Selected {winners[0]} at {scores[0][0]:.6f} ms", flush=True)


def run(root: Path, args: argparse.Namespace) -> None:
    """Prepare, preflight, drive, stop, then score the four independent real sessions."""
    if not root.is_relative_to((coop.REPO_ROOT / "tmp").resolve()):
        raise ValueError("Choose a fresh run directory inside the checkout's ignored tmp tree")
    subprocess.run(["git", "check-ignore", "-q", str(root)], cwd=coop.REPO_ROOT, check=True)
    root.mkdir(parents=True, exist_ok=False)
    (root / "scripts").mkdir()
    evidence = root / "evidence/agent-cccc-cuda-coop/four-agent-independent"
    evidence.mkdir(parents=True)
    meta = {
        "execution_identity": coop.execution_identity(),
        "runs": {},
        "workspaces": {},
        "gateways": {},
        "agent_ids": {},
        "pool_key": args.pool_key,
        "evidence_root": str(evidence),
        "manifest": coop.load_manifest(coop.DEFAULT_MANIFEST, "gdn_prefill"),
    }
    gpu = coop.check_cuda_toolchain(meta["manifest"]["cuda"])
    meta["manifest"]["resolved_gpu"] = gpu["gpu"]
    coop.write_json(root / "run-meta.json", meta)
    coop.write_json(evidence / "gpu.json", gpu)
    with ThreadingHTTPServer(("127.0.0.1", 0), PublicSearch) as search:
        Thread(target=search.serve_forever, daemon=True).start()
        try:
            prepare(root, evidence, meta, args, search.server_port)
            with ThreadPoolExecutor(max_workers=4) as pool:
                jobs = [
                    pool.submit(
                        fixture, ["launch", "--run-dir", p], evidence / f"{peer}-launch.json"
                    )
                    for peer, p in meta["runs"].items()
                ]
                for job in jobs:
                    job.result()
            doctor(root, evidence, meta)
            drive(meta, evidence)
        finally:
            search.shutdown()
            stop(evidence, meta)
    audit(meta, evidence)
    rank(root, evidence, meta)


def main() -> None:
    """Parse the live-run or offline regrading entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    start = modes.add_parser("run")
    start.add_argument("--run-root", required=True, type=Path)
    start.add_argument("--model-pool", required=True, type=Path)
    start.add_argument("--pool-key", required=True)
    repeat = modes.add_parser("rank")
    repeat.add_argument("--run-root", required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    for key in ("TMUX", "TMUX_PANE", "TMUX_TMPDIR"):
        os.environ.pop(key, None)
    root = args.run_root.resolve()
    if args.mode == "run":
        run(root, args)
    else:
        meta = json.loads((root / "run-meta.json").read_text())
        rank(root, Path(meta["evidence_root"]), meta)


if __name__ == "__main__":
    main()
