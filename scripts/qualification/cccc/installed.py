"""Build and qualify independent wheels against an explicit stock CCCC binary."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def main() -> int:
    """Run local qualification without patched receiver or ambient service discovery."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "run"))
    parser.add_argument("--wheelhouse", type=Path, required=True)
    parser.add_argument("--binary", type=Path)
    args = parser.parse_args()
    project = Path(__file__).resolve().parents[3]
    wheelhouse = args.wheelhouse.resolve()
    try:
        if args.action == "prepare":
            wheelhouse.mkdir(parents=True, exist_ok=True)
            for source in (project, project / "packages/houmao-cccc"):
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "build",
                        "--wheel",
                        "--outdir",
                        str(wheelhouse),
                        str(source),
                    ],
                    check=True,
                    stdout=sys.stderr,
                )
            print(
                json.dumps(
                    {
                        "result": "passed",
                        "action": "prepare",
                        "wheels": len(list(wheelhouse.glob("*.whl"))),
                    }
                )
            )
            return 0
        for pattern in ("houmao-*.whl", "houmao_cccc-*.whl"):
            if len(list(wheelhouse.glob(pattern))) != 1:
                raise ValueError("Setup requires exactly one wheel for each distribution")
        if args.binary is None or not args.binary.is_file():
            raise ValueError("Select an existing unmodified stock CCCC binary")
        if subprocess.run(["docker", "info"], capture_output=True).returncode:
            raise ValueError("Installed qualification requires Docker")
        environment = {
            **os.environ,
            "HOUMAO_CCCC_STOCK_BINARY": str(args.binary.resolve()),
            "HOUMAO_CCCC_WHEELHOUSE": str(wheelhouse),
        }
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "tests/integration/cccc/test_gateway_deployment.py",
                "tests/integration/cccc/test_stock_managed_plugin.py",
                "-q",
            ],
            cwd=project,
            env=environment,
            check=True,
            stdout=sys.stderr,
        )
        print(
            json.dumps(
                {
                    "result": "passed",
                    "action": "run",
                    "stock_cccc": True,
                    "installed_profile": True,
                    "cross_user": True,
                    "https_container": True,
                    "managed_plugin": True,
                    "product_checkout_imports": False,
                }
            )
        )
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        # Subprocess output is retained by the test suite. Avoid reproducing commands or private paths.
        message = str(error) if isinstance(error, ValueError) else "Qualification failed"
        print(json.dumps({"result": "failed", "error": message}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
