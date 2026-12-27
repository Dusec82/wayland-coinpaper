#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

exec env PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH="$repo_root${PYTHONPATH:+:$PYTHONPATH}" \
    QT_QPA_PLATFORM=offscreen \
    QSG_RHI_BACKEND=opengl \
    LIBGL_ALWAYS_SOFTWARE=1 \
    python3 -B "$repo_root/tests/check_w6_1.py" "$@"
