# Coinpaper Wayland quick start

This is a short guide for the `0.1.0-alpha.1` release candidate. It is an
alpha: see [COMPATIBILITY.md](COMPATIBILITY.md) and the limitations below.

## Requirements

- Linux with a Wayland compositor (Hyprland, Sway or Niri; see the
  compatibility matrix for what was actually verified).
- Python 3 with PySide6/Qt 6 (tested with Python 3.14.10 and PySide6/Qt
  6.12.1) and the system Layer Shell Qt library (`libLayerShellQtInterface.so.6`;
  tested with 6.8.3).
- A working OpenGL/Wayland stack (Mesa or a vendor GPU driver).
- No root, system package modification or network connection is required for
  installation, update or uninstallation.

## Verify and install

```sh
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.1.zip.sha256
unzip coinpaper-wayland-install-0.1.0-alpha.1.zip -d /tmp/coinpaper-kit
/tmp/coinpaper-kit/coinpaper-wayland-0.1.0-alpha.1/install.sh
```

By default the application is installed into
`$XDG_DATA_HOME/coinpaper-wayland` (`~/.local/share/coinpaper-wayland`) and a
launcher symlink is created at `~/.local/bin/coinpaper-wayland`. Select another
Python interpreter with `./install.sh --python /path/to/python`; print the
version with `./install.sh --version`. The installer verifies the kit, checks
the selected Python/PySide6/Qt and loads the kit's native Layer Shell helper
before making changes.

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
coinpaper-wayland quit
/tmp/coinpaper-kit/coinpaper-wayland-0.1.0-alpha.1/install.sh --update
```

The update checks ownership and runtime compatibility before changing files,
preserves settings, cache, compositor configuration and foreign files, and
rolls back on failure. The previous installation is reused unless `--python`
selects another interpreter.

## Uninstall

From the extracted kit:

```sh
/tmp/coinpaper-kit/coinpaper-wayland-0.1.0-alpha.1/uninstall.sh
# or: .../install.sh --uninstall
```

Only files owned by the Coinpaper manifest and matching their hashes are
removed. Managed autostart blocks in Hyprland/Sway/Niri configs are removed
without changing user lines or unrelated files. Settings, quote cache,
modified or foreign files are preserved and reported; a repeated run is safe.

## Limitations and troubleshooting

- Niri has not been verified in a Niri session; Sway was verified only in
  isolation; Hyprland hardware checks cover W3.1 only. See
  [COMPATIBILITY.md](COMPATIBILITY.md).
- If installation or update fails, read the diagnostic: it names the selected
  Python, PySide6/Qt versions and the missing library, symbol or helper path.
  The previous installation remains untouched on a failed preflight/update.
- Licensing and dependency notices: [LICENSE](LICENSE),
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Changes and known limitations: [CHANGELOG.md](CHANGELOG.md),
[RELEASE_NOTES.md](RELEASE_NOTES.md).
