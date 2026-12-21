#!/usr/bin/env python3
"""Launch the installed Coinpaper Wayland application."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

from coinpaper_wayland.application import main


if __name__ == "__main__":
    sys.exit(main())
