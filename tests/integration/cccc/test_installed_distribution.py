"""Check explicit setup failures for independent stock CCCC qualification."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys


def test_installed_setup_failure_is_explicit(tmp_path: Path) -> None:
    """Missing wheels fail before starting a daemon or installing packages."""

    project = Path(__file__).resolve().parents[3]
    result = subprocess.run(
        [
            sys.executable,
            str(project / "scripts/qualification/cccc/installed.py"),
            "run",
            "--wheelhouse",
            str(tmp_path / "empty"),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "exactly one wheel" in json.loads(result.stderr)["error"]


def test_installed_runner_does_not_accept_receiver_endpoint(tmp_path: Path) -> None:
    """Old receiver endpoints cannot replace explicit stock binary selection."""

    project = Path(__file__).resolve().parents[3]
    result = subprocess.run(
        [
            sys.executable,
            str(project / "scripts/qualification/cccc/installed.py"),
            "run",
            "--wheelhouse",
            str(tmp_path),
            "--endpoint",
            "http://127.0.0.1:8849",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
