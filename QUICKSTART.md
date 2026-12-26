# Coinpaper Wayland quick start

This is a short guide for the `0.1.0-alpha.2` release candidate. It is an
alpha: see [COMPATIBILITY.md](COMPATIBILITY.md) and the limitations below.

## Requirements

- Linux with a Wayland compositor (Hyprland, Sway or Niri; see the
  compatibility matrix for what was actually verified).
- **Binary kit architecture:** Linux `x86_64` (the prebuilt native Layer
  Shell helper and archive target this architecture).
- **Qt ABI symbol:** the system `libQt6Core.so.6` must provide the versioned
  symbol `Qt_6.12` (Qt 6.12 ABI); the system Layer Shell Qt library
  (`libLayerShellQtInterface.so.6`) must also be present. The installer
  preflight rejects an incompatible system before changing any files.
- Python 3 with PySide6/Qt 6 (tested with Python 3.14.10 and PySide6/Qt
  6.12.1); Layer Shell Qt was tested with 6.8.3.
- A working OpenGL/Wayland stack (Mesa or a vendor GPU driver).
- No root, system package modification or network connection is required for
  installation, update or uninstallation.

The `0.1.0-alpha.2` release candidate bundles Coinpaper Core `v0.1.3`
(`342db601c44a591bc9317e9e8f745d26db7d3727`); the published `0.1.0-alpha.1`
release remains on Core `v0.1.2`. Hardware checks on Hyprland with
Intel i915 covered laptop eDP-1 1920×1080 at 125% and external HDMI-A-1 3840×2160
at 200%, independent scenes/currencies/assets/periods, real quotes, the system tray in the previous
run, a compact floating settings window, saving settings for a paused monitor
and applying them after resume, and Landscape 4K IPC (610 successful requests
without timeouts, maximum 339.64 ms in the last run). The `0.1.0-alpha.2` candidate was verified only in isolation.
When no valid quote is available and Core exits with code 3 (at least two
exchange HTTP clocks agree within a minute and indicate a system-time offset of
at least five minutes), the
overlay messages and hint are localized (`LOADING QUOTES...` / `ЗАГРУЗКА
КОТИРОВОК...`, `NO QUOTES AVAILABLE` / `НЕТ КОТИРОВОК`, `CHECK THE SYSTEM
DATE AND TIME` / `ПРОВЕРЬТЕ ДАТУ И ВРЕМЯ НА КОМПЬЮТЕРЕ`); correct the system date/time and
the next refresh recovers normally. Cache and retry behavior are preserved;
an already displayed quote keeps its graph.

## Verify and install

```sh
set -eu
kit=$(mktemp -d)
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.2.zip.sha256
unzip coinpaper-wayland-install-0.1.0-alpha.2.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0-alpha.2/install.sh"
```

With `set -eu`, a failed `sha256sum -c` or `unzip` stops the commands
immediately, before the installer runs. `mktemp -d` creates a unique temporary
directory for this extraction.

By default the application is installed into
`$XDG_DATA_HOME/coinpaper-wayland` (`~/.local/share/coinpaper-wayland`) and a
launcher symlink is created at `~/.local/bin/coinpaper-wayland`. Select another
Python interpreter with
`"$kit/coinpaper-wayland-0.1.0-alpha.2/install.sh" --python /path/to/python`;
print the version with `"$kit/coinpaper-wayland-0.1.0-alpha.2/install.sh"
--version`. The installer verifies the kit, checks the selected
Python/PySide6/Qt and loads the kit's native Layer Shell helper before making
changes.

## Run and control

```sh
coinpaper-wayland run
coinpaper-wayland status
coinpaper-wayland settings
coinpaper-wayland pause
coinpaper-wayland resume
coinpaper-wayland quit
```

`run` uses the Layer Shell adapter and the bundled Core by default. If
`~/.local/bin` is not in `PATH`, invoke `~/.local/bin/coinpaper-wayland`
directly or add that directory to `PATH`.

Settings are stored in `$XDG_CONFIG_HOME/coinpaper-wayland/settings.json`;
quotes are cached in `$XDG_CACHE_HOME/coinpaper-wayland`. The optional tray
appears when a StatusNotifierItem watcher is available; `--no-tray` disables
it. Autostart is off by default and can be enabled in the settings window
only for the detected compositor.

## Update

Quit the running application, verify and extract the new kit, then run:

```sh
set -eu
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.2.zip.sha256
kit=$(mktemp -d)
unzip coinpaper-wayland-install-0.1.0-alpha.2.zip -d "$kit"
coinpaper-wayland quit || true
"$kit/coinpaper-wayland-0.1.0-alpha.2/install.sh" --update
```

The checksum and extraction must succeed before the application is quit or
the update starts; any error stops the script because of `set -eu`.

The update checks ownership and runtime compatibility before changing files,
preserves settings, cache, compositor configuration and foreign files, and
rolls back on failure. The previous installation is reused unless `--python`
selects another interpreter.

## Uninstall

From the extracted kit:

```sh
set -eu
kit=$(mktemp -d)
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.2.zip.sha256
unzip coinpaper-wayland-install-0.1.0-alpha.2.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0-alpha.2/uninstall.sh"
# or: "$kit/coinpaper-wayland-0.1.0-alpha.2/install.sh" --uninstall
```

Only files owned by the Coinpaper manifest and matching their hashes are
removed. Managed autostart blocks in Hyprland/Sway/Niri configs are removed
without changing user lines or unrelated files. Settings, quote cache,
modified or foreign files are preserved and reported; a repeated run is safe.

## Limitations and troubleshooting

- Risk of mutual wallpaper overlap when Coinpaper Wayland and Coinpaper Omarchy
  run at the same time; use one wallpaper service at a time.
- Niri and Sway have no hardware verification: Sway was verified only in
  isolated headless sessions, and Niri has no runtime session checks. Hyprland
  was hardware-checked on Intel i915 at 125% and 200%, but 175% scaling, real
  login/reboot with autostart, clean-machine installation and long-duration
  desktop load remain unverified.
- Native Layer Shell helper compatibility is limited to Linux `x86_64`, the
  `Qt_6.12` symbol in `libQt6Core.so.6` and
  `libLayerShellQtInterface.so.6`; preflight loads the helper but does not
  create a live Wayland surface. See [COMPATIBILITY.md](COMPATIBILITY.md).
- The clock hint is shown only in the no-quotes overlay and only when Core can
  read at least two agreeing HTTP `Date`/`Age` clocks from received responses
  (all usable samples must agree within 60 seconds and differ by at least five
  minutes); HTTP 4xx/5xx and TLS failures provide no samples, missing `Age`
  counts as zero, and concurrent waiters keep the generic error. The
  `0.1.0-alpha.2` candidate is local and untagged until publication is
  approved; the published `0.1.0-alpha.1` kit remains on Core `v0.1.2`.
- If installation or update fails, read the diagnostic: it names the selected
  Python, PySide6/Qt versions and the missing library, symbol or helper path.
  The previous installation remains untouched on a failed preflight/update.
- Licensing and dependency notices: [LICENSE](LICENSE),
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Changes and known limitations: [CHANGELOG.md](CHANGELOG.md),
[RELEASE_NOTES.md](RELEASE_NOTES.md).
