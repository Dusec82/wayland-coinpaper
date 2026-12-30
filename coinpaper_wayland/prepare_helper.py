"""Prepare the native Layer Shell helper before starting the interactive GUI."""

from __future__ import annotations

import argparse
import sys

from .adapters.layer_shell import build_helper, check_helper


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "only verify the existing helper header and host architecture "
            "without building"
        ),
    )
    args = parser.parse_args(argv)
    try:
        if args.check:
            path = check_helper()
        else:
            path = build_helper()
    except (OSError, RuntimeError) as error:
        print(f"prepare-helper: {error}", file=sys.stderr)
        return 1
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
