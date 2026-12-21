#!/usr/bin/env python3
"""Install a verified standalone Coinpaper Wayland kit for the current user."""

from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    from coinpaper_wayland import delivery

    try:
        delivery.verify_kit(ROOT)
        from coinpaper_wayland import installer

        return installer.main(ROOT, argv)
    except (
        delivery.DeliveryError,
        OSError,
        RuntimeError,
        ValueError,
    ) as error:
        print(
            f"coinpaper-wayland installer: error: {error}",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
