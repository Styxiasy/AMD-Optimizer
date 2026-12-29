#!/usr/bin/env python3
"""Run the PulseTune test suite.

On Windows, one test is skipped: test_cli_smoke_test_fails_cleanly_off_windows
checks the message that ADLX prints on non-Windows systems, so it only applies
on Linux/macOS.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WINDOWS_ONLY_SKIP = "test_cli_smoke_test_fails_cleanly_off_windows"


def main():
    sys.path.insert(0, str(ROOT))
    loader = unittest.TestLoader()
    discovered = loader.discover(str(ROOT / "tests"))
    suite = unittest.TestSuite()
    skipped = 0

    def collect(item):
        nonlocal skipped
        if isinstance(item, unittest.TestSuite):
            for child in item:
                collect(child)
            return
        if sys.platform == "win32" and WINDOWS_ONLY_SKIP in item.id():
            skipped += 1
            return
        suite.addTest(item)

    collect(discovered)
    print(f"Running {suite.countTestCases()} tests" + (f" (skipped {skipped} on Windows)" if skipped else ""))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
