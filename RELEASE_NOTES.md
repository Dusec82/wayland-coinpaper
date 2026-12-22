# Coinpaper Wayland 0.1.0-alpha.1

**Local release candidate — not yet published or tagged.**

Coinpaper Wayland is a standalone live wallpaper edition for Wayland
compositors built on Coinpaper Core `v0.1.2`
(`af48175f0d02fae0867d53dc2e4ab3c4b021fa3d`). This first alpha packages the
renderer, five Core scenes, per-monitor settings, shared quote channels,
optional tray and compositor autostart, and the verified standalone
installation/update/uninstallation workflow. The version remains
`0.1.0-alpha.1` because there has been no public release yet; the earlier local
candidate kit was preserved separately with its checksum, and a new kit was
rebuilt reproducibly from the final local commit.

## Release artifacts

- `coinpaper-wayland-install-0.1.0-alpha.1.zip`
- `coinpaper-wayland-install-0.1.0-alpha.1.zip.sha256`

Verify the downloaded archive before extracting:

```sh
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.1.zip.sha256
```

The archive contains the application package, the bundled Coinpaper Core
runtime (`v0.1.2`, MIT plus data attribution files), the prebuilt Layer Shell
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

## Compatibility and hardware results

See [COMPATIBILITY.md](COMPATIBILITY.md) and
[COMPATIBILITY.ru.md](COMPATIBILITY.ru.md) for the full matrix. Summary:

- **Hyprland (Intel i915):** hardware checks were completed in previous runs
  and in a check with the new Core. The previous run verified W3.1 layer order
  and reconnect, independent scenes/assets/periods, real quotes, the system
  tray and paused-monitor settings. The check with Core `af48175` / `v0.1.2`
  used laptop eDP-1 1920×1080 at 125% (Blueprint ETH 7D) and external HDMI-A-1
  3840×2160 at 200% (Landscape SOL 1H Moscow) with real quotes, a compact floating settings
  window, saving settings for a paused monitor and applying them after resume,
  and the Landscape 4K optimization: 610 successful IPC requests without
  timeouts and a maximum registered latency of 339.64 ms in the last run.
  Scaling 175% was not verified on hardware.
- **Sway:** verified in isolated headless/pixman sessions, including the
  W5.11 data/display check with Core `v0.1.2`; no hardware check was performed.
- **Niri:** no hardware check and no real or isolated Niri session; only
  unit/config logic is covered.

The final installation kit was verified only in isolation (clean install,
update from the previous saved kit with settings preserved, uninstall and the
Sway check); no separate hardware run was performed with the final kit.

Known limitations: possible mutual overlap of wallpapers when Coinpaper
Wayland and Coinpaper Omarchy run at the same time (use one wallpaper service
at a time); no hardware verification of Niri or Sway; 175% scaling on Hyprland
unverified; real login/reboot with autostart unverified; native Layer Shell
helper and Qt compatibility restricted to Linux `x86_64`, the `Qt_6.12` symbol
and `libLayerShellQtInterface.so.6` (preflight loads the helper but does not
create a live Wayland surface); clean-machine/other-distribution checks and
long-duration performance/network recovery remain unverified. Do not expect
production desktop integration from this alpha.

## Licensing and source

The project is licensed under the MIT License (`LICENSE`). Bundled Core and
data attribution, plus external runtime/build dependencies, are documented in
`THIRD_PARTY_NOTICES.md` and `core/` license files. The complete change list
is in [CHANGELOG.md](CHANGELOG.md) / [CHANGELOG.ru.md](CHANGELOG.ru.md).
