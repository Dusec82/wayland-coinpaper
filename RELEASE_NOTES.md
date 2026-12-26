# Coinpaper Wayland 0.1.0-alpha.2

**Local release candidate — not yet published or tagged.**

The previously published `v0.1.0-alpha.1` release (`9f70608`) remains on Core
`v0.1.2` and is unchanged. This candidate updates Coinpaper Wayland to Core
`v0.1.3` and includes the localized overlay and system-clock hint.

Coinpaper Wayland is a standalone live wallpaper edition for Wayland
compositors built on Coinpaper Core `v0.1.3`
(`342db601c44a591bc9317e9e8f745d26db7d3727`). It packages the renderer, five
Core scenes, per-monitor settings, shared quote channels, localized
system-clock hint, optional tray and compositor autostart, and the verified
standalone installation/update/uninstallation workflow.

## Release artifacts

- `coinpaper-wayland-install-0.1.0-alpha.2.zip`
- `coinpaper-wayland-install-0.1.0-alpha.2.zip.sha256`

Verify the downloaded archive before extracting:

```sh
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.2.zip.sha256
```

The archive contains the application package, the bundled Coinpaper Core
runtime (`v0.1.3`, MIT plus data attribution files), the prebuilt Layer Shell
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
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.2.zip.sha256
unzip coinpaper-wayland-install-0.1.0-alpha.2.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0-alpha.2/install.sh"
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
- **Sway:** verified in isolated headless/pixman sessions, including W5.11
  data/display checks with Core `v0.1.2` and current Core `v0.1.3` integration
  checks for W4.2 and southern Landscape sky; no hardware check was performed.
- **Niri:** no hardware check and no real or isolated Niri session; only
  unit/config logic is covered.
- **Clock hint:** when no valid quote is shown and Core reports exit code 3,
  the overlay messages and hint are localized (`LOADING QUOTES...` / `ЗАГРУЗКА
  КОТИРОВОК...`, `NO QUOTES AVAILABLE` / `НЕТ КОТИРОВОК`, `CHECK THE SYSTEM
  DATE AND TIME` / `ПРОВЕРЬТЕ ДАТУ И ВРЕМЯ НА КОМПЬЮТЕРЕ`); an already
  displayed quote keeps its graph. HTTP 4xx/5xx and TLS failures provide no clock samples,
  missing `Age` counts as zero, and concurrent waiters keep the generic error.

The `0.1.0-alpha.2` candidate kit with Core `v0.1.3` was built reproducibly
and verified only in isolation (provenance, targeted kit/tests, clean install,
update from `0.1.0-alpha.1` with settings preserved, rollback and uninstall);
no separate hardware run was performed with Core `v0.1.3` or the new kit. The
published `0.1.0-alpha.1` kit remains the Core `v0.1.2` release.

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
