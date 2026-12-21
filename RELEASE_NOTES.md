# Coinpaper Wayland 0.1.0-alpha.1

**Local release candidate — not yet published or tagged.**

Coinpaper Wayland is a standalone live wallpaper edition for Wayland
compositors built on Coinpaper Core `v0.1.1`. This first alpha packages the
renderer, five Core scenes, per-monitor settings, shared quote channels,
optional tray and compositor autostart, and the verified standalone
installation/update/uninstallation workflow.

## Release artifacts

- `coinpaper-wayland-install-0.1.0-alpha.1.zip`
- `coinpaper-wayland-install-0.1.0-alpha.1.zip.sha256`

Verify the downloaded archive before extracting:

```sh
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.1.zip.sha256
```

The archive contains the application package, the bundled Coinpaper Core
runtime (`v0.1.1`, MIT plus data attribution files), the prebuilt Layer Shell
helper, `install.sh`, `install.py`, `uninstall.sh`, `launch.py`, `LICENSE`,
`THIRD_PARTY_NOTICES.md`, README files and release/quick-start/compatibility
documents.

**Binary kit requirements:** Linux `x86_64`; the system `libQt6Core.so.6`
must provide the versioned symbol `Qt_6.12` (Qt 6.12 ABI), and the system
Layer Shell Qt library (`libLayerShellQtInterface.so.6`) must be installed.
The installer preflight rejects an incompatible system before changing files.

## Quick start

See [QUICKSTART.md](QUICKSTART.md) (English) or
[QUICKSTART.ru.md](QUICKSTART.ru.md) (Russian). The short version is:

```sh
set -eu
kit=$(mktemp -d)
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.1.zip.sha256
unzip coinpaper-wayland-install-0.1.0-alpha.1.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0-alpha.1/install.sh"
coinpaper-wayland run
```

`set -eu` stops the sequence on a checksum or extraction error before the
installer runs; `mktemp -d` creates a unique temporary directory.

The installer requires Python 3 with PySide6/Qt 6 and the system Layer Shell
Qt library; it performs a runtime compatibility check before changing any
files. Settings, cache and foreign files survive update and uninstall.

## Compatibility

See [COMPATIBILITY.md](COMPATIBILITY.md) and
[COMPATIBILITY.ru.md](COMPATIBILITY.ru.md) for the full matrix. Summary:

- **Hyprland:** W3.1 hardware checks passed (two physical displays, HDMI
  reconnect, 125/150/200% scaling, sleep/wake, layer order); W4–W5 live
  desktop validation and 175% scaling were not performed.
- **Sway:** verified in isolated headless/pixman sessions (scaling, outputs,
  hotplug, simulated sleep, W4 features, load); physical hardware/live desktop
  validation was not performed.
- **Niri:** not verified in a real or isolated Niri session; only unit/config
  logic is covered.

Physical GPU performance, clean-machine/other-distribution installation, live
exchange feeds, real tray panels and real login autostart remain unverified.
Do not expect production desktop integration from this alpha.

## Licensing and source

The project is licensed under the MIT License (`LICENSE`). Bundled Core and
data attribution, plus external runtime/build dependencies, are documented in
`THIRD_PARTY_NOTICES.md` and `core/` license files. The complete change list
is in [CHANGELOG.md](CHANGELOG.md) / [CHANGELOG.ru.md](CHANGELOG.ru.md).
