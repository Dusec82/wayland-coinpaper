# Coinpaper Wayland quick start

This is a short guide for the `0.1.0-beta.2` release candidate: see
[COMPATIBILITY.md](COMPATIBILITY.md) and the limitations below.

The current `0.1.0-beta.2` candidate bundles stable Core `v0.1.5`
(`b0f9228a10c15879c3fe5f92e7ddf21a30913277`); public beta.1 (`09a7d1d`) remains
on Core `v0.1.3`. Beta.2 adds no new application features and has passed
isolated software/kit checks (Core provenance, all five scene switches,
pause/resume, pause color snap, crisp Aurora regression test, deterministic kit,
update from public beta.1 with settings preserved and uninstall). **Physical
hardware verification of beta.2, including physical 175%, has not been performed
and remains with the coordinator.** Historical beta.1/W6.5 hardware results
below were collected on Core `v0.1.3`/earlier artifacts and do not certify
beta.2.

## Requirements and beta.1-approved scope

- Linux `x86_64` with a Wayland compositor. Approved beta.1 scope (the beta.2
  candidate adds no new features but its physical qualification is pending):
  Omarchy / Arch Linux is the primary environment, Hyprland the primary
  compositor, Sway preliminary and Niri experimental. Fedora 45 and openSUSE
  Tumbleweed are deferred until separate checks.
- **Qt ABI symbol:** the system `libQt6Core.so.6` must provide the versioned
  symbol `Qt_6.12` (Qt 6.12 ABI); the system Layer Shell Qt library
  (`libLayerShellQtInterface.so.6`) must also be present. The installer
  preflight rejects an incompatible system before changing files.
- Python 3 with PySide6/Qt 6 (tested with Python 3.14.10 and PySide6/Qt
  6.12.1); Layer Shell Qt was tested with 6.8.3 (W6.5) and 6.8.4 (clean Arch
  container).
- A working OpenGL/Wayland stack (Mesa or a vendor GPU driver).
- No root, system package modification or network connection is required for
  installation, update or uninstallation.

The current beta.2 candidate bundles stable Core `v0.1.5`
(`b0f9228a10c15879c3fe5f92e7ddf21a30913277`). Relative to public beta.1 (Core
`v0.1.3`), it includes Core 0.1.4 visual updates plus Core 0.1.5 crisp Aurora
fill edges, removes the EdgeFade Canvas/DPR strip snapping and the
fractional-scale seam, keeps the latest-price halo and leaves Zen unchanged.
`core.lock` records the current 27-file runtime; no new runtime dependencies
were added. The candidate retains the W6.4.1 Hyprland visibility fixes and the
settings-window fix `5249824`: the exit button shows Close/Закрыть after a
successful save and Cancel/Отмена when new changes appear; viewing a monitor
that inherits defaults does not create an override.

Historical beta.1 verification (not beta.2 qualification): the public
`0.1.0-beta.1` build from commit `07d1a36` (Core `v0.1.3`) was verified in an
active Omarchy/Hyprland session (eDP-1 1920×1080 at 125%, one screen, separate
profile) and in a clean Arch `x86_64` rootless Podman container (Python 3.14.10,
Qt/PySide6 6.12.1, Layer Shell Qt 6.8.4, Mesa 26.3.3 llvmpipe via Xvfb/xcb,
window API OpenGL); the container is not a live Wayland session. W6.5 M1–M5 on
candidate `a38d462` and stands `bc01b66` remains a separate historical basis on
Core `v0.1.3`. Independent Core 0.1.5 acceptance W-R2 verified the nested
Hyprland 175% -> 100% -> 175% sequence: deviation at the former strip boundaries
was 0 on both 175% passes and up to 0.5 at the left boundary at 100%, with no
visible seam in any case (nested virtual output, not physical DRM).

When no valid quote is available and Core exits with code 3 (at least two
exchange HTTP clocks agree within a minute and indicate a system-time offset of
at least five minutes), the overlay messages and hint are localized (`LOADING
QUOTES...` / `ЗАГРУЗКА КОТИРОВОК...`, `NO QUOTES AVAILABLE` / `НЕТ КОТИРОВОК`,
`CHECK THE SYSTEM DATE AND TIME` / `ПРОВЕРЬТЕ ДАТУ И ВРЕМЯ НА КОМПЬЮТЕРЕ`);
correct the system date/time and the next refresh recovers normally.

## Verify and install

```sh
set -eu
kit=$(mktemp -d)
sha256sum -c coinpaper-wayland-install-0.1.0-beta.2.zip.sha256
unzip coinpaper-wayland-install-0.1.0-beta.2.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0-beta.2/install.sh"
```

With `set -eu`, a failed `sha256sum -c` or `unzip` stops the commands
immediately, before the installer runs. `mktemp -d` creates a unique temporary
directory for this extraction.

By default the application is installed into
`$XDG_DATA_HOME/coinpaper-wayland` (`~/.local/share/coinpaper-wayland`) and a
launcher symlink is created at `~/.local/bin/coinpaper-wayland`. Select another
Python interpreter with
`"$kit/coinpaper-wayland-0.1.0-beta.2/install.sh" --python /path/to/python`;
print the version with `"$kit/coinpaper-wayland-0.1.0-beta.2/install.sh"
--version`. The installer verifies the kit, checks the selected
Python/PySide6/Qt and loads the kit's native Layer Shell helper before making
changes.

## Run and control

`run` uses the Layer Shell adapter and bundled Core by default and stays in
the foreground, occupying its terminal until the application exits. Start it
in a first terminal:

```sh
"$HOME/.local/bin/coinpaper-wayland" run
```

While it is running, use a second terminal for independent control commands.
The explicit `"$HOME/.local/bin/coinpaper-wayland"` path works even when
`~/.local/bin` is not in `PATH`; if the directory is in `PATH`, plain
`coinpaper-wayland` is equivalent.

```sh
"$HOME/.local/bin/coinpaper-wayland" status
"$HOME/.local/bin/coinpaper-wayland" settings
"$HOME/.local/bin/coinpaper-wayland" pause
"$HOME/.local/bin/coinpaper-wayland" resume
"$HOME/.local/bin/coinpaper-wayland" quit
```

Settings are stored in `$XDG_CONFIG_HOME/coinpaper-wayland/settings.json`;
quotes are cached in `$XDG_CACHE_HOME/coinpaper-wayland`. The optional tray
appears when a StatusNotifierItem watcher is available; `--no-tray` disables
it. Autostart is off by default and can be enabled in the settings window only
for the detected compositor.

## Update

First verify and extract the new kit; this block does not stop or update the
application yet:

```sh
set -eu
kit=$(mktemp -d)
sha256sum -c coinpaper-wayland-install-0.1.0-beta.2.zip.sha256
unzip coinpaper-wayland-install-0.1.0-beta.2.zip -d "$kit"
```

If the application is running, stop it from another terminal and wait until
the process has exited before continuing. If it is not running, skip the quit
command:

```sh
"$HOME/.local/bin/coinpaper-wayland" quit
```

Only after the application has exited, run the update from the extraction
terminal. Both update and uninstallation use the same installation lock and
must not run concurrently:

```sh
set -eu
"$kit/coinpaper-wayland-0.1.0-beta.2/install.sh" --update
```

The checksum and extraction must succeed before the application is stopped or
the update starts; `set -eu` stops either block on a failure.

The update checks kit integrity, installation ownership and runtime
compatibility before replacing installed application files. A preflight
failure leaves the current installation untouched. If a failure happens after
file replacement begins, the installer attempts automatic rollback, but
rollback can be incomplete in exceptional cases (for example an I/O error or
concurrent modification); restoration is not unconditional. The previous
installation is reused unless `--python` selects another interpreter. Updating
from public `0.1.0-beta.1` preserves settings and is covered by the release
checks. If the update or rollback reports an error, preserve the complete
diagnostic output and do not manually delete installation or user data.

## Uninstall

First verify and extract the kit without stopping the application in the same
block:

```sh
set -eu
kit=$(mktemp -d)
sha256sum -c coinpaper-wayland-install-0.1.0-beta.2.zip.sha256
unzip coinpaper-wayland-install-0.1.0-beta.2.zip -d "$kit"
```

If the application is running, stop it from another terminal and wait until
the process has exited:

```sh
"$HOME/.local/bin/coinpaper-wayland" quit
```

Only after it has exited, remove the installation from the extracted kit:

```sh
set -eu
"$kit/coinpaper-wayland-0.1.0-beta.2/uninstall.sh"
# or: "$kit/coinpaper-wayland-0.1.0-beta.2/install.sh" --uninstall
```

Uninstallation uses the same lock as update and must not run concurrently with
it. Only files owned by the Coinpaper manifest and matching their hashes are
removed. Managed autostart blocks in Hyprland/Sway/Niri configs are removed
without changing user lines or unrelated files. Settings, quote cache,
modified or foreign files are preserved and reported; a repeated run is safe.
A preflight failure leaves the installation untouched; if a later uninstall or
rollback reports an error, preserve the complete diagnostics and do not delete
installation or user data manually.

## Limitations and troubleshooting

- Use one live wallpaper engine per screen. Coinpaper Wayland and
  Coinpaper Live/Omarchy or another `bottom`/`top`/`overlay` wallpaper service
  may overlap if run together; Coinpaper does not stop or reconfigure foreign
  services.
- The current `0.1.0-beta.2` candidate has not yet undergone physical hardware
  verification, including physical 175%; it remains with the coordinator before
  publication. Historical beta.1/W6.5 results below were collected on Core
  `v0.1.3`/earlier artifacts and do not certify beta.2.
- Hyprland is primary for historical beta.1 evidence; the beta.1 build was
  checked in an active Omarchy/Hyprland profile on eDP-1 at 125% (single
  screen). Physical 175% on DRM, real display-manager login/reboot with
  autostart and physical dual-monitor reconnect/sleep were not re-run; nested
  M2/M3 and earlier physical runs cover narrower scopes and do not qualify
  beta.2.
- Core 0.1.5 removes the EdgeFade Canvas overhead measured in 0.1.4, but no new
  hardware 4K CPU/DRM measurement for 0.1.5 was made in W-R2, and physical 175%
  hardware verification with Core 0.1.5/beta.2 remains with the coordinator.
  Public beta.1 artifacts and the R2/R3/W6.5 hardware evidence remain on Core
  `v0.1.3`.
- Sway is preliminary: nested runtime only; no physical DRM/hotplug/sleep,
  tray, real login autostart or automatic layer visibility.
- Niri is experimental: only the fixed-fixture stand was tested; the installed
  application, settings, tray, autostart and real quotes were not verified.
  Automatic visibility is `UNVERIFIED`, the first visual run showed an empty
  window before the second-run owner confirmation, and `complete=false`.
- M2/M5 were targeted `complete=false` runs; some results rely on owner visual
  confirmation rather than automated captures.
- The clean Arch container check uses software OpenGL via Xvfb/xcb and is not a
  live Wayland session; live output was verified separately in the active
  Omarchy/Hyprland profile.
- Fedora 45 and openSUSE Tumbleweed are deferred to separate checks; stock
  Fedora 44, Debian 13, Ubuntu 24.04/26.04, GNOME Workstation, ARM64 and mixed
  pip PySide6/system LayerShellQt setups are unsupported by this binary kit.
- Native Layer Shell helper compatibility is limited to Linux `x86_64`, the
  `Qt_6.12` symbol in `libQt6Core.so.6` and
  `libLayerShellQtInterface.so.6`; preflight loads the helper but does not
  create a live Wayland surface. See [COMPATIBILITY.md](COMPATIBILITY.md).
- If installation, update or uninstallation fails, read the diagnostic: it
  names the selected Python, PySide6/Qt versions and the missing library,
  symbol or helper path. A preflight failure leaves the current installation
  untouched; if a later stage fails, automatic rollback is attempted but can
  be incomplete in exceptional cases, so preserve the full diagnostic output
  and do not delete data manually.
- Licensing and dependency notices: [LICENSE](LICENSE),
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Changes and known limitations: [CHANGELOG.md](CHANGELOG.md),
  [RELEASE_NOTES.md](RELEASE_NOTES.md).
