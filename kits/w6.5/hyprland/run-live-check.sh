#!/usr/bin/env bash
set -euo pipefail

kit_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$kit_root"
export PYTHONUNBUFFERED=1
export PYTHONDONTWRITEBYTECODE=1
export QT_QPA_PLATFORM=wayland
export QT_WAYLAND_SHELL_INTEGRATION="${QT_WAYLAND_SHELL_INTEGRATION:-layer-shell}"
export QSG_RHI_BACKEND="${QSG_RHI_BACKEND:-opengl}"

exec python3 -m coinpaper_wayland.live_check \
    --target hyprland \
    --kit-profile w6.5-live-1 \
    "$@"
