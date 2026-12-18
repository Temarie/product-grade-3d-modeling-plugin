#!/usr/bin/env python3
"""Run the bundled regression suite without requiring PYTHONPATH setup."""

from __future__ import annotations

import sys
import subprocess
import unittest
import os
from pathlib import Path


def main() -> int:
    scripts = Path(__file__).resolve().parent
    tests = scripts / "tests"
    sys.path.insert(0, str(scripts))
    sys.path.insert(0, str(tests))
    suite = unittest.defaultTestLoader.discover(str(tests), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        return 1
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            [
                str(scripts),
                str(tests),
                os.environ.get("PYTHONPATH", ""),
            ]
        ),
    }
    coverage = subprocess.run(
        [
            sys.executable,
            "-m",
            "coverage",
            "run",
            "--branch",
            "--source=scripts",
            "--omit=scripts/tests/*,scripts/blender_*.py,scripts/freecad_*.py,"
            "scripts/render_views.py,scripts/run_tests.py",
            "-m",
            "unittest",
            "discover",
            "-s",
            str(tests),
        ],
        cwd=scripts.parent,
        env=environment,
        check=False,
    )
    if coverage.returncode != 0:
        return coverage.returncode
    report = subprocess.run(
        [
            sys.executable,
            "-m",
            "coverage",
            "report",
            "--fail-under=80",
            "--omit=scripts/tests/*,scripts/blender_*.py,scripts/freecad_*.py,"
            "scripts/render_views.py,scripts/run_tests.py",
        ],
        cwd=scripts.parent,
        check=False,
    )
    return report.returncode


if __name__ == "__main__":
    raise SystemExit(main())
