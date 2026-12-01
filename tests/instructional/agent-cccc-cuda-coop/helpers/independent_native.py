#!/usr/bin/env python3
"""Launch the native CUDA worker and its tools under a per-fixture Linux Landlock policy."""

from __future__ import annotations

import ctypes
import errno
import json
import os
from pathlib import Path
import platform
import socket
import struct
import subprocess
import sys


def confine(config: dict) -> None:
    """Allow private fixture writes, shared system reads, and explicit TCP destinations."""
    if platform.system() != "Linux" or platform.machine() not in {"aarch64", "x86_64"}:
        raise RuntimeError("This fixture supports Linux aarch64 or x86_64 with Landlock ABI 6+")
    libc = ctypes.CDLL(None, use_errno=True)

    def syscall(number: int, *args: object) -> int:
        """Raise the kernel's errno when a policy could not be installed."""
        result = libc.syscall(number, *args)
        if result < 0:
            raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
        return result

    # Linux UAPI: execute, write/read file, read directory, remove/create, refer and truncate.
    read_file = (1 << 0) | (1 << 2)
    read_tree = read_file | (1 << 3)
    all_fs = (1 << 15) - 1
    connect_tcp = 1 << 1
    if syscall(444, 0, 0, 1) < 6:
        raise RuntimeError("Landlock ABI 6+ is required for TCP and IPC scoping")
    rules = struct.pack("=QQQ", all_fs, connect_tcp, 3)  # scope abstract sockets and signals
    ruleset = syscall(444, rules, len(rules), 0)

    def allow(path: Path, rights: int) -> None:
        """Add one existing hierarchy or file with type-compatible rights."""
        fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        try:
            syscall(445, ruleset, 1, struct.pack("=Qi", rights, fd), 0)
        finally:
            os.close(fd)

    try:
        for name in (
            "/usr",
            "/lib",
            "/lib64",
            "/bin",
            "/sbin",
            "/opt",
            "/etc",
            "/sys",
        ):
            p = Path(name)
            if p.exists():
                allow(p, read_tree if p.is_dir() else read_file)
        # CUDA reads its own maps and names threads through /proc/self/task/<tid>/comm.
        # Procfs restricts thread naming to the same thread group. Landlock's ptrace
        # check protects private process state across worker domains.
        allow(Path("/proc"), read_tree | (1 << 1) | (1 << 14))
        allow(Path(config["executable"]), read_file)
        allow(Path(config["run"]), all_fs)
        # CUDA needs the device nodes. Keep shared /dev/shm and /tmp outside the write set.
        allow(Path("/dev"), 1 << 3)
        for device in [
            *Path("/dev").glob("nvidia*"),
            Path("/dev/dri"),
            *(Path("/dev") / n for n in ("null", "zero", "urandom", "random", "tty")),
        ]:
            if device.exists():
                allow(device, (1 << 1) | (1 << 2) | ((1 << 3) if device.is_dir() else 0))
        for port in config["ports"]:
            syscall(445, ruleset, 2, struct.pack("=QQ", connect_tcp, port), 0)
        if libc.prctl(38, 1, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "PR_SET_NO_NEW_PRIVS")
        syscall(446, ruleset, 0)
    finally:
        os.close(ruleset)


def main() -> None:
    """Apply the worker's policy before starting Kimi or performing an operator probe."""
    config = json.loads(Path(sys.argv[1]).read_text())
    root = Path(config["run"])
    private = root / "local"
    for name in ("home", "tmp", "cache", "bin"):
        (private / name).mkdir(parents=True, exist_ok=True)
    os.environ.update(
        {
            "HOME": str(private / "home"),
            "TMPDIR": str(private / "tmp"),
            "TMP": str(private / "tmp"),
            "TEMP": str(private / "tmp"),
            "XDG_CACHE_HOME": str(private / "cache"),
            "CUDA_CACHE_PATH": str(private / "cache/cuda"),
            "NV_COMPUTE_PROFILER_LOCAL_CONNECTION_OVERRIDE": "uds",
            "PATH": str(private / "bin") + ":/usr/local/cuda/bin:/usr/local/bin:/usr/bin:/bin",
            "HOUMAO_CUDA_WORKER_ROOT": str(root),
        }
    )
    for key in ("TMUX", "TMUX_PANE", "TMUX_TMPDIR", "SSH_AUTH_SOCK"):
        os.environ.pop(key, None)
    if not Path.cwd().is_relative_to(root):
        os.chdir(root)
    confine(config)
    args = sys.argv[2:]
    if "web" in args:
        (private / "native-guard.json").write_text(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "workspace": str(Path.cwd()),
                    "allowed_tcp_ports": config["ports"],
                }
            )
        )
    if args and args[0] == "--isolation-probe":
        for forbidden in args[2:]:
            try:
                Path(forbidden).read_bytes()
            except PermissionError:
                continue
            raise RuntimeError("Unexpected readable path: " + forbidden)
        ports = [int(p) for p in args[1].split(",")]
        for port in ports:
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) != errno.EACCES:
                    raise RuntimeError(f"Unexpected access to TCP port {port}")
        print(
            json.dumps({"denied_files": len(args[2:]), "denied_tcp": True, "denied_ports": ports})
        )
        return
    if args and args[0] == "--cuda-probe":
        scratch = Path(args[1])
        source = scratch / "probe.cu"
        binary = scratch / "probe"
        source.write_text(
            "#include <cuda_runtime.h>\n#include <cstdio>\n__global__ void probe() {}\n"
            "int main() { probe<<<1,1>>>(); auto e = cudaDeviceSynchronize(); "
            'if (e) std::fprintf(stderr, "CUDA %d: %s\\n", (int)e, cudaGetErrorString(e)); '
            "return e != cudaSuccess; }\n"
        )
        subprocess.run(["nvcc", "-arch=" + args[2], source, "-o", binary], check=True)
        result = subprocess.run([binary], check=False)
        if result.returncode:
            sys.exit(f"CUDA device probe exited with status {result.returncode}")
        metrics = subprocess.run(
            ["ncu", "--metrics", "gpu__time_duration.sum", "--launch-count", "1", binary],
            capture_output=True,
            text=True,
            timeout=25,
        )
        if metrics.returncode or "gpu__time_duration.sum" not in metrics.stdout:
            sys.exit(f"Private Nsight Compute probe failed: {metrics.stdout} {metrics.stderr}")
        print(json.dumps({"kernel_executed": True, "profiled_metric": "gpu__time_duration.sum"}))
        return
    os.execv(config["executable"], [config["executable"], *args])


if __name__ == "__main__":
    main()
