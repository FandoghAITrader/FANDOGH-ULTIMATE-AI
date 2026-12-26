"""Deprecated legacy launcher.

The supported scheduled/manual GitHub Actions entry point is run_cycle.py.
This file intentionally refuses to start an independent analysis loop.
"""

import sys


def main():
    print(
        "This launcher is deprecated. Use the FANDOGH ULTIMATE AI "
        "GitHub Actions workflow, which runs run_cycle.py and the full "
        "test suite. No independent process was started.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
