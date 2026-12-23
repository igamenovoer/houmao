"""Run the timed CUDA cooperation case through the authenticated stock gateway."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from hashlib import sha256
import json
from pathlib import Path
import sys
import sqlite3
import re
import time
from typing import Any

import cuda_coop_lab as coop


# This development helper consumes the maintained fixture runner from this checkout.
sys.path.insert(0, str(coop.REPO_ROOT))


def collect_communication(run_root: Path, paths: list[Path]) -> dict[str, Any]:
    """Audit retained native journals and metadata without issuing any operation."""
    evidence = run_root / "cuda-evidence"
    native = coop.read_json(evidence / "native-chat.json", label="native chat")
    communication: dict[str, Any] = {}
    database = sqlite3.connect(f"file:{run_root / 'state/coordination.sqlite3'}?mode=ro", uri=True)
    try:
        (
            communication["addressed_copies"],
            communication["acknowledged_copies"],
            communication["retrieved_copies"],
        ) = database.execute(
            "SELECT count(*),coalesce(sum(acknowledged),0),coalesce(sum(retrieved),0) FROM inbox"
        ).fetchone()
        communication["observations"] = database.execute(
            "SELECT stage,kind,count(*) FROM observations GROUP BY stage,kind"
        ).fetchall()
        communication["notice_outcomes"] = database.execute(
            "SELECT outcome,count(*) FROM notices GROUP BY outcome"
        ).fetchall()
    finally:
        database.close()
    messages = native["events"]
    communication["native_messages"] = len(messages)
    communication["greetings"] = sum(
        e["data"].get("text", "").startswith("STOCK-CUDA-GREETING") for e in messages
    )
    notices = []
    for path in paths:
        run_data = coop.read_json(path / "run.json", label="fixture run")
        run_manifest = coop.read_json(
            Path(run_data["identity"]["manifest_path"]), label="agent manifest"
        )
        selected = run_manifest["backend_state"].get("evidence_path")
        journals = (
            [Path(selected)]
            if selected
            else sorted(path.glob("runtime/homes/**/agents/main/wire.jsonl"))
        )
        if len(journals) != 1:
            communication.setdefault("journal_gaps", []).append(path.name)
            continue
        journal = journals[0]
        if not journal.is_file() or not journal.resolve().is_relative_to(path.resolve()):
            communication.setdefault("journal_gaps", []).append(path.name)
            continue
        for line in journal.read_text().splitlines():
            row = json.loads(line)
            if row.get("type") == "turn.prompt":
                for part in row.get("input", []):
                    text = part.get("text", "") if isinstance(part, dict) else ""
                    if re.match(r"^You have [1-9][0-9]* unread CCCC messages?\.", text):
                        notices.append(
                            {
                                "bytes": len(text.encode()),
                                "has_body_marker": "STOCK-CUDA-GREETING" in text,
                            }
                        )
    communication["count_notices"] = notices
    communication["bounded_notices"] = bool(notices) and all(
        n["bytes"] <= 1024 and not n["has_body_marker"] for n in notices
    )
    coop.write_json(evidence / "communication.json", communication)
    return communication


def run(arguments: Any) -> dict[str, Any]:
    """Drive four separate workspaces, freeze their submissions and verify on an idle GPU."""
    from scripts.qualification.cccc.real_agents import live_team

    manifest = coop.load_manifest(arguments.manifest, arguments.problem)
    toolchain = coop.check_cuda_toolchain(manifest["cuda"])
    manifest["resolved_gpu"] = toolchain["gpu"]
    duration = arguments.duration or manifest["duration_seconds"]
    evidence = arguments.run_root / "cuda-evidence"
    source = Path(manifest["problem"]["source_dir"])
    frozen = evidence / "cutoff"
    shared = arguments.run_root / "team"
    peers = manifest["peers"]
    snapshots: dict[str, Any] = {}
    communication: dict[str, Any] = {}
    with live_team(arguments, peers, "CUDA cooperation") as team:
        evidence.mkdir(parents=True, mode=0o700)
        shared.mkdir(mode=0o700)
        coop.write_json(evidence / "manifest.json", manifest)
        workspaces = [path / "workdir" for path in team.paths]
        for workspace in workspaces:
            coop.seed_cuda_workspace(source, workspace, manifest["resolved_gpu"]["arch"])
            (workspace / "team").symlink_to(shared, target_is_directory=True)
        start = time.time()
        deadline = start + duration
        deadline_text = datetime.fromtimestamp(deadline, UTC).isoformat()
        prompt = (
            f"Your team has {duration} seconds to optimize the CUDA workload in design-brief.md. "
            "Use make run-all for correctness and timing. Coordinate through houmao-mgr agents self chat, "
            "read selected messages explicitly and acknowledge them silently. Compare evidence and publish "
            "your fastest correct solution at team/solution.cu. Keep optimizing through the deadline "
            f"{deadline_text}. Each peer has its own physical workspace, and team is shared. "
            "Retain correctness for every workload and leave the driver and kernel header intact."
        )
        if arguments.communication_only:
            prompt = (
                f"This is a {duration}-second communication smoke using the CUDA workload as context. "
                "Do not compile or benchmark kernels. Inspect design-brief.md briefly. Immediately run "
                "houmao-mgr agents self chat send with --to for every other named peer and a short synthetic "
                "greeting starting STOCK-CUDA-GREETING. Save its JSON output as greeting-send.json. "
                "Use --print-json before agents when saving manager JSON. After sending, repeatedly use "
                "houmao-mgr agents self chat inbox during this window. For each received greeting, "
                "explicitly get-body HANDLE, then mark-read HANDLE, using the handle shown in the inbox. "
                "Acknowledge silently without sending acknowledgment chat. Save the inbox JSON and "
                "mark-read results in local files. Use chat progress HANDLE on your sent greeting once "
                "and save greeting-progress.json. Finish after all three peer greetings have been "
                f"retrieved and acknowledged, or at the deadline {deadline_text}. "
                f"The exact Actor IDs are {', '.join(peers)}. "
                "If a command fails, inspect its installed help and correct it."
            )
        coop.write_json(
            evidence / "release.json", {"start": start, "deadline": deadline, "duration": duration}
        )
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = [
                executor.submit(team.prompt, i, f"You are {peer}. {prompt}")
                for i, peer in enumerate(peers)
            ]
            while time.time() < deadline:
                time.sleep(max(0, min(1, deadline - time.time())))
            # Read each file once at cutoff, then grade these immutable captured bytes.
            for peer, workspace in [*zip(peers, workspaces, strict=True), ("team", shared)]:
                target = frozen / peer
                target.mkdir(parents=True)
                selected = workspace / "solution.cu"
                entry: dict[str, Any] = {"available": selected.is_file()}
                if entry["available"]:
                    data = selected.read_bytes()
                    (target / "solution.cu").write_bytes(data)
                    entry["sha256"] = sha256(data).hexdigest()
                snapshots[peer] = entry
            coop.write_json(evidence / "cutoff.json", {"time": time.time(), "sources": snapshots})
            prompt_results = []
            for future in futures:
                try:
                    future.result()
                    prompt_results.append({"status": "completed"})
                except Exception as error:
                    prompt_results.append({"status": "failed", "error_type": type(error).__name__})
            coop.write_json(evidence / "prompt-results.json", {"results": prompt_results})
        # Capture shared service evidence before cleanup stops the owned daemon.
        for index, client in enumerate(team.clients):
            history = client.request_plugin_json("GET", "/v1/plugins/cccc/chat/history?limit=100")
            coop.write_json(evidence / f"{peers[index]}-history.json", history)
        native = asyncio.run(
            team.stock.native.call(
                "ledger_search", {"group_id": team.group["group_id"], "kind": "chat", "limit": 100}
            )
        )
        coop.write_json(evidence / "native-chat.json", native)
        communication = collect_communication(arguments.run_root, team.paths)
    # live_team has stopped these agents and their isolated native service.
    reports = {}
    for peer, entry in snapshots.items():
        if arguments.communication_only:
            reports[peer] = {"status": "not_run_communication_smoke"}
            continue
        if not entry["available"]:
            reports[peer] = {"status": "missing_submission"}
            continue
        result = coop.verify_candidate(
            {"manifest": manifest},
            frozen / peer / "solution.cu",
            evidence / "verification" / peer,
            arguments.run_root / "verification-builds",
        )
        reports[peer] = {
            "exit_code": result,
            **coop.read_json(
                evidence / "verification" / peer / "independent-verify.json",
                label="independent CUDA verification",
            ),
        }
    report = {
        "problem": manifest["selected_problem"],
        "duration_seconds": duration,
        "sources": snapshots,
        "verification": reports,
        "stock_gateway": True,
        "communication": communication,
    }
    coop.write_json(evidence / "result.json", report)
    return report


def main() -> None:
    """Select explicit model credentials, stock binary and CUDA workload."""
    from scripts.qualification.cccc.real_agents import parser

    command = parser()
    command.description = __doc__
    command.add_argument(
        "--communication-only",
        action="store_true",
        help="Qualify synthetic messages without GPU compilation or benchmarks",
    )
    command.add_argument("--manifest", type=Path, default=coop.DEFAULT_MANIFEST)
    command.add_argument("--problem", choices=("gdn_prefill", "fused_moe"))
    command.add_argument(
        "--duration", type=int, help="Override the manifest window for an explicitly labeled smoke"
    )
    args = command.parse_args()
    if args.duration is not None and args.duration <= 0:
        command.error("Duration must be positive")
    print(json.dumps(run(args), indent=2))


if __name__ == "__main__":
    main()
