"""Prepare the native Layer Shell helper before starting the interactive GUI."""

from __future__ import annotations

import argparse
import sys

from .adapters.layer_shell import build_helper, helper_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="only verify that the helper is already built",
    )
    args = parser.parse_args(argv)
    try:
        path = helper_path()
        if args.check:
            if not path.is_file():
                raise RuntimeError(f"Layer Shell helper is not built: {path}")
        else:
            path = build_helper()
    except (OSError, RuntimeError) as error:
        print(f"prepare-helper: {error}", file=sys.stderr)
        return 1
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
