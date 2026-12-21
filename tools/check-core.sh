#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

exec env PYTHONUNBUFFERED=1 python3 -B -m coinpaper_wayland.check_core "$@"
