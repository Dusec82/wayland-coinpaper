#!/usr/bin/env bash
# Run only in a disposable, unprivileged profile with a private runtime directory.
set -euo pipefail
test "$EUID" -ne 0
test "$HOME" = "${CI_KIT_SANDBOX:?}/profile"
test "$XDG_RUNTIME_DIR" = "$HOME/run"
test -z "${DISPLAY-}${WAYLAND_DISPLAY-}${SWAYSOCK-}${LD_LIBRARY_PATH-}"
test -d "$XDG_RUNTIME_DIR" && test -z "$(ls -A "$XDG_RUNTIME_DIR")"
export WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_HEADLESS_OUTPUTS=1
export LIBGL_ALWAYS_SOFTWARE=1 QT_QUICK_BACKEND=software
export XDG_CURRENT_DESKTOP=sway TEST_SYSTEM_SWAY=1
export XDG_CACHE_HOME="$HOME/cache"
mkdir -p "$XDG_CACHE_HOME/coinpaper-wayland"
cp "$(dirname "$0")/../fixtures/btc_24h.json" "$XDG_CACHE_HOME/coinpaper-wayland/btc.json"
printf 'swaybg_command -\noutput * mode 1280x720\n' > "$XDG_RUNTIME_DIR/sway.conf"
# Arch Sway may carry cap_sys_nice=ep, outside the container bounding set.
# A headless compositor needs no file capabilities. Copy bytes only.
install -m 700 /usr/bin/sway "$XDG_RUNTIME_DIR/sway"
test "$(sha256sum < /usr/bin/sway)" = "$(sha256sum < "$XDG_RUNTIME_DIR/sway")"
# Keep compositor fontconfig writes outside the profile checked for mutations.
XDG_CACHE_HOME="$CI_KIT_SANDBOX/sway-cache" "$XDG_RUNTIME_DIR/sway" -c "$XDG_RUNTIME_DIR/sway.conf" &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" || true' EXIT
for ((i=0; i<100; i++)); do
    kill -0 "$pid"
    for socket in "$XDG_RUNTIME_DIR"/wayland-*; do
        if test -S "$socket"; then
            export WAYLAND_DISPLAY="${socket##*/}"
            python3 -IB "$(dirname "$0")/ci-universal.py"
            exit 0
        fi
    done
    sleep 0.1
done
echo "No headless Wayland socket" >&2
exit 1
