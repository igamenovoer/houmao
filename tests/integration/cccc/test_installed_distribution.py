"""Require offline installed-wheel CCCC qualification against an actual selected service."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


def test_installed_setup_failure_is_explicit(tmp_path: Path) -> None:
    """Missing wheels fail setup before creating an environment or skipping tests."""

    source = Path(__file__).resolve().parents[3]
    result = subprocess.run(
        [
            sys.executable,
            str(source / "scripts/qualification/cccc/installed.py"),
            "run",
            "--wheelhouse",
            str(tmp_path / "empty"),
            "--work-root",
            str(tmp_path / "run"),
            "--endpoint",
            "http://127.0.0.1:8849",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "Setup requires exactly one wheel" in json.loads(result.stderr)["error"]
    assert not (tmp_path / "run/venv").exists()


def test_independent_wheels_in_both_gateway_process_modes(tmp_path: Path) -> None:
    """Install selected wheels and verify notice admission and actual inbox receipts."""

    wheelhouse = os.environ.get("HOUMAO_CCCC_WHEELHOUSE")
    endpoint = os.environ.get("HOUMAO_CCCC_TEST_URL")
    assert wheelhouse, "Installed qualification requires HOUMAO_CCCC_WHEELHOUSE"
    assert endpoint, "Installed qualification requires HOUMAO_CCCC_TEST_URL"
    source = Path(__file__).resolve().parents[3]
    work = tmp_path / "installed"
    result = subprocess.run(
        [
            sys.executable,
            str(source / "scripts/qualification/cccc/installed.py"),
            "run",
            "--wheelhouse",
            wheelhouse,
            "--work-root",
            str(work),
            "--endpoint",
            endpoint,
        ],
        cwd=source,
        capture_output=True,
        text=True,
        check=False,
        timeout=1200,
    )
    if result.returncode:
        log = work / "operations.log"
        summary = (
            [
                line
                for line in log.read_text(encoding="utf-8").splitlines()
                if line.startswith(('{"qualification_stage":', '{"result": "failed"'))
            ]
            if log.is_file()
            else []
        )
        raise AssertionError("\n".join([result.stderr, *summary[-5:]]))
    report = json.loads(result.stdout)
    assert report["checkout_imports"] is False
    assert report["offline_install"] is True
    assert report["actual_cccc"] is True
    assert report["receiver_protocol_version"] == 2
    assert report["cli_version_matches_metadata"] is True
    assert report["cleanup"] == "completed"
    assert {mode["execution_mode"] for mode in report["modes"]} == {
        "detached_process",
        "tmux_auxiliary_window",
    }
    for mode in report["modes"]:
        for evidence in (
            "owner_isolation",
            "chat_notice_handoff",
            "chat_explicit_read_and_ack",
            "reply_ancestry",
            "reference_continuity",
            "restart_no_replay",
            "attach_preserved_body",
            "validated_broad_listener",
            "open_and_key_required_controls",
            "verified_private_callers",
            "signed_message_trace",
            "signed_deferred_mail",
            "busy_chat_waits",
            "live_push_asap",
            "live_push_batch",
            "direct_cli_with_mail",
            "gateway_absence_pending_recovery",
            "installed_receipt_targets",
            "limited_receipt_history",
            "group_assertions",
            "lost_read_marker_recovered",
            "retired_listener_handle_refused",
            "redelivery_uses_original_handle",
        ):
            assert mode[evidence] is True
        assert mode["gateway_chat_inbox"] == "qualified"
    outcomes = {mode["execution_mode"]: mode for mode in report["modes"]}
    assert outcomes["detached_process"]["body_replacement_fenced"] is True
    assert outcomes["tmux_auxiliary_window"]["body_death_fenced"] is True
