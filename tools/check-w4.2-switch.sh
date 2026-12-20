#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

if ! command -v xvfb-run >/dev/null 2>&1; then
    printf 'check-w4.2-switch: xvfb-run is required for the isolated software OpenGL stand\n' >&2
    exit 2
fi

exec xvfb-run -a -s "-screen 0 1280x720x24" env \
    QT_QPA_PLATFORM=xcb \
    QSG_RHI_BACKEND=opengl \
    LIBGL_ALWAYS_SOFTWARE=1 \
    python3 -m coinpaper_wayland.check_w4_2_switch "$@"
