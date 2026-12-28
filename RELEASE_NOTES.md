# Coinpaper Wayland 0.1.0-beta.2

**Release candidate `0.1.0-beta.2` is built on stable Core `v0.1.5` (`b0f9228a10c15879c3fe5f92e7ddf21a30913277`). The public `0.1.0-beta.1` release (`09a7d1d`) remains unchanged on Core `v0.1.3`.**

Coinpaper Wayland is a standalone live wallpaper edition for Wayland
compositors. The `0.1.0-beta.2` candidate builds on public beta.1 (`09a7d1d`)
and updates the bundled Core from `v0.1.3` to stable `v0.1.5`; it adds no new
application features. It retains the W6.4.1 Hyprland visibility corrections and
the settings-window UX fix from commit `5249824`. The earlier `0.1.0-alpha.1`
(`9f70608`, Core `v0.1.2`), `0.1.0-alpha.2` (Core `v0.1.3`) and public
`0.1.0-beta.1` archives remain unchanged.

## What changed in 0.1.0-beta.2

- The bundled Core moves from `v0.1.3` (public beta.1) to stable `v0.1.5`
  (`b0f9228a10c15879c3fe5f92e7ddf21a30913277`): it includes the Core 0.1.4
  visual updates (endpoint halo, Blueprint HIGH/LOW labels clear of the
  reticle, Terminal current-price line/price scale/update highlight, Landscape
  Sun/Moon mountain lighting, variable stars, earthshine and time-of-day
  beacon, revised typography and immediate chart color snap on pause) and Core
  0.1.5's restored crisp edges on both sides of the Aurora chart fill. The two
  EdgeFade Canvas items and `Screen.devicePixelRatio` strip snapping are
  removed, eliminating the fractional-scale vertical seam; the latest-price
  halo is kept and Zen is unchanged. `runtime.txt`, both shader binaries,
  public interfaces and license/attribution files are unchanged; relative to
  `v0.1.4` only `Aurora.qml` and `scripts/quotes.py` changed
  (`User-Agent: Coinpaper-Core/0.1.5`).
- The application and installation-kit version is `0.1.0-beta.2`; the archive
  is `coinpaper-wayland-install-0.1.0-beta.2.zip` with a separate `.sha256`
  and archive root `coinpaper-wayland-0.1.0-beta.2/`.
- Bilingual release documentation, CI checkout references, tests and W6.5 kit
  documentation are updated for Core 0.1.5 and beta.2, with explicit separation
  between current-candidate checks and historical beta.1 hardware evidence.

## Current candidate verification (0.1.0-beta.2, Core v0.1.5)

- Core provenance/export for all 27 runtime files, four license/attribution
  files, annotated tag/full commit verification, W3 `v0.1.0` compatibility and
  lazy `check_core` isolation passed.
- One full isolated test-suite run of the final beta.2 candidate passed with
  the software/offscreen backend (170 tests), including all five scene switches,
  pause/resume, pause color snap for Terminal/Aurora and the crisp-fill Aurora
  regression test (single full-width Shape fill without EdgeFade Canvas/DPR
  helpers).
- The beta.2 installation kit is deterministic and passes
  `check-release-kit.py` (archive composition, manifest, SHA-256 and Core
  provenance). Updating from public beta.1 with settings preserved and the
  subsequent uninstall were verified in isolated temporary directories.
- Independent W-R2 acceptance of Core 0.1.5 verified the nested Hyprland
  175% -> 100% -> 175% sequence: deviation at the former strip boundaries was 0
  on both 175% passes and up to 0.5 at the left boundary at 100%, with no visible
  seam in any case. This was a nested virtual output, not physical DRM. Core
  0.1.5 removes the Canvas-based Aurora overhead measured in 0.1.4, but no new
  hardware 4K CPU/DRM measurement was made in W-R2.
- **Hardware verification of the beta.2 candidate has not yet been performed.**
  Physical hardware checks, including physical fractional-scaling checks, remain
  with the coordinator before publication. The historical beta.1/W6.5 results
  below were collected on earlier artifacts and Core `v0.1.3`; they do not
  certify beta.2 hardware compatibility.

## Release artifacts

- `coinpaper-wayland-install-0.1.0-beta.2.zip`
- `coinpaper-wayland-install-0.1.0-beta.2.zip.sha256`

Verify the downloaded archive before extracting:

```sh
sha256sum -c coinpaper-wayland-install-0.1.0-beta.2.zip.sha256
```

The archive contains the application package, the bundled Coinpaper Core
runtime (`v0.1.5`, MIT plus data attribution files; the published
`0.1.0-beta.1` archive remains on Core `v0.1.3`), the prebuilt Layer Shell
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
sha256sum -c coinpaper-wayland-install-0.1.0-beta.2.zip.sha256
unzip coinpaper-wayland-install-0.1.0-beta.2.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0-beta.2/install.sh"
"$HOME/.local/bin/coinpaper-wayland" run
```

`set -eu` stops the sequence on a checksum or extraction error before the
installer runs; `mktemp -d` creates a unique temporary directory. If
`~/.local/bin` is not in `PATH`, invoke the launcher as
`"$HOME/.local/bin/coinpaper-wayland"`; `run` stays in the foreground until the
application exits.

The installer requires Python 3 with PySide6/Qt 6 and the system Layer Shell
Qt library; it performs a runtime compatibility check before changing any
files. Settings, cache and foreign files survive update and uninstall.

## Compatibility and hardware verification scope

See [COMPATIBILITY.md](COMPATIBILITY.md) and
[COMPATIBILITY.ru.md](COMPATIBILITY.ru.md) for the full matrix. The current
beta.2 candidate adds no new application features and keeps the beta.1 binary
requirements, but it has not yet passed physical hardware verification; no
hardware support claim for beta.2 is made before coordinator acceptance.

### Historical beta.1 support matrix (Core v0.1.3; not beta.2 qualification)

| Platform | Status (beta.1 evidence) |
|---|---|
| Omarchy / Arch Linux `x86_64` | Primary environment |
| Hyprland | Primary compositor |
| Sway | Preliminary support |
| Niri | Experimental support |
| Fedora 45, openSUSE Tumbleweed | Deferred until separate checks |

### Historical W6.5 hardware/runtime basis (Core v0.1.3)

Installed candidate `a38d462` and W6.5.1 stands `bc01b66` (Core `v0.1.3`; not
the `07d1a36` build and not beta.2):

- **Hyprland (primary):** M1 — installed application in the active
  Omarchy/Hyprland session on eDP-1: Aurora with real quotes, tray, settings,
  language change/reopen, pause/resume and clean quit with the previous
  wallpaper returning; M2 — 175% scaling on a nested Hyprland 0.57.2 stand
  with correct geometry, motion and layer-order visibility (`complete=false`,
  expected for the targeted check); M3 — Hyprland autostart block enable and
  disable with full nested Hyprland restarts and byte-exact config restoration.
- **Sway (preliminary):** M4 — installed application in a nested Sway 1.12
  session: Aurora/real quote, Blueprint/Aurora settings, pause/resume and quit
  visually confirmed by the owner, input check reported by the owner; no tray,
  no Sway layer inventory/live-check support and no screenshots/automated
  visibility. Earlier isolated headless Sway checks remain the additional
  basis.
- **Niri (experimental):** M5 — only the `w6.5-live-1` stand with fixed
  offline fixture in nested Niri 26.04 (winit): internal render/motion, layer
  `coinpaper-w3-live-niri-winit` on `Bottom`, release PASS and owner visual
  confirmation in the second run. The installed application was not tested on
  Niri; automatic visibility is `UNVERIFIED` (`visibility_confirmed=false`),
  `complete=false`, and the first run showed an empty window after unlock
  before the second visual confirmation.

### Historical beta.1 build verification (commit 07d1a36, Core v0.1.3)

The public `0.1.0-beta.1` build from commit `07d1a36` (Core `v0.1.3`) includes
the settings-window fix `5249824` and was verified by:

- an active Omarchy/Hyprland session (eDP-1 1920×1080 at 125%, one screen,
  separate profile): real BTC/USD 24H quote, Aurora, tray, language switch
  from automatic to Russian, Close/Cancel button states, absence of a false
  monitor override, pause/resume, quit and return of the wallpaper;
- a clean Arch `x86_64` rootless Podman container (Python 3.14.10, Qt/PySide6
  6.12.1, Layer Shell Qt 6.8.4, Mesa 26.3.3 llvmpipe via Xvfb/xcb, window API
  OpenGL): clean installation, update from `0.1.0-alpha.2` preserving settings,
  uninstallation and preflight refusal without `libLayerShellQtInterface.so.6`.
  This is not a live Wayland session in the container;
- isolated release checks: reproducible build, manifest/SHA-256/Core
  provenance, clean install, update from `0.1.0-alpha.2`, rollback and uninstall.

W6.5 hardware/runtime results above (installed candidate `a38d462` and stands
`bc01b66`) are a separate historical basis and are not attributed to the
`07d1a36` build. The beta.2 candidate with Core `v0.1.5` was verified by the
isolation checks above; no physical hardware or physical 175% run on beta.2 or
Core `v0.1.5` was performed yet.

## Settings and visibility fixes inherited since 0.1.0-alpha.2

- Hyprland layer visibility (W6.4.1): incomplete layer records are preserved
  and reported as `UNVERIFIED`; global logical coordinates are checked against
  the output rectangle from `hyprctl -j monitors`; the own surface requires
  complete geometry, `alpha > 0.01` and full coverage; fully transparent
  surfaces are ignored; opaque full-output upper layers are `blocked`;
  same-level overlaps are only `potential_conflict`; partial/translucent upper
  overlaps are `confirmed_partial_overlap` without FAIL.
- Settings window (`5249824`): the exit button shows Close (Закрыть) when
  there are no unsaved changes, including after a successful save, and Cancel
  (Отмена) when new changes appear; viewing a monitor that inherits defaults
  does not create an explicit override, while existing explicit overrides are
  preserved.
- At the beta.1 release Core was `v0.1.3`; the beta.2 candidate integrates
  Core `v0.1.5` with the same 27-file runtime layout. No new runtime
  dependencies were added.

## Known limitations

- The current `0.1.0-beta.2` candidate has not yet passed physical hardware
  verification (including physical 175%); this remains with the coordinator
  before publication. Historical beta.1/W6.5 hardware results were collected on
  earlier artifacts and Core `v0.1.3` and do not certify beta.2.
- Risk of mutual wallpaper overlap when Coinpaper Wayland and Coinpaper Live
  (Omarchy) or another bottom/top/overlay wallpaper service run at the same
  time; use one live wallpaper engine per screen. W6.5 M1 observed the
  same-level `coinpaper-live` and `coinpaper-wayland-eDP-1` layers together;
  the owner confirmed Aurora and the return of Coinpaper Live after quit, but
  simultaneous operation is not guaranteed conflict-free.
- Hyprland is the primary compositor for beta.1 evidence; 175% was checked on a
  nested Hyprland output rather than a physical DRM monitor. Real
  display-manager login/reboot with autostart, physical dual-monitor
  reconnect/sleep and physical 175% on the beta.1 artifact were not re-run;
  prior W3.1/W5.x results belong to earlier artifacts.
- Sway is preliminary: nested runtime only; physical DRM/KMS, hotplug, sleep,
  tray, real login autostart and automatic layer visibility remain unverified.
- Niri is experimental: stand-only verification, automatic visibility
  `UNVERIFIED`, first-run empty-window observation unresolved, `complete=false`,
  no installed-app/settings/tray/autostart/real-quotes verification, and no
  physical DRM/hotplug/sleep testing.
- M2 and M5 are targeted `complete=false` runs, not the full W3 matrix. Several
  results rely on owner visual confirmation rather than automated capture.
- Fedora 45 and openSUSE Tumbleweed are deferred until separate checks; stock
  Fedora 44, Debian 13, Ubuntu 24.04/26.04, GNOME Workstation, ARM64 and
  mixed pip PySide6/system LayerShellQt setups are not supported by this
  binary kit.
- Long-duration GPU/thermal/battery soak and real long network degradation
  were not repeated in W6.5 (W6.1/W6.2 isolated baselines remain); cumulative
  transparency, Niri `Request::Layers` diagnostics and third-party service
  detectors are not implemented.
- Current beta.2 candidate with Core `v0.1.5`: physical hardware verification
  is pending with the coordinator, and the W-R2 seam check used a nested
  Hyprland output. No new hardware 4K CPU/DRM measurement for Core 0.1.5 is
  available; removing the EdgeFade Canvas is expected to reduce the 0.1.4
  Aurora overhead, but this is not yet hardware-confirmed. Public beta.1
  artifacts and the R2/R3/W6.5 hardware evidence remain on Core `v0.1.3`.

## Clock hint and licensing

When no valid quote is available and Core reports exit code 3, the overlay
messages and system-time hint are localized (`LOADING QUOTES...` / `ЗАГРУЗКА
КОТИРОВОК...`, `NO QUOTES AVAILABLE` / `НЕТ КОТИРОВОК`, `CHECK THE SYSTEM
DATE AND TIME` / `ПРОВЕРЬТЕ ДАТУ И ВРЕМЯ НА КОМПЬЮТЕРЕ`); an already displayed
quote keeps its graph. HTTP 4xx/5xx and TLS failures provide no clock samples,
missing `Age` counts as zero.

The project is licensed under the MIT License (`LICENSE`). Bundled Core and
data attribution, plus external runtime/build dependencies, are documented in
`THIRD_PARTY_NOTICES.md` and `core/` license files. The complete change list
is in [CHANGELOG.md](CHANGELOG.md) / [CHANGELOG.ru.md](CHANGELOG.ru.md).
