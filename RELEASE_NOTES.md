# Coinpaper Wayland 0.1.0

**Stable release `0.1.0` is built on stable Core `v0.1.6` (`155ed0278b6289bfc83183378c2a1c4f5e9f75db`), unchanged from public beta.3 (`084f8b3`). Target support matrix: Hyprland — stable support, Sway — preliminary support, Niri — experimental support. 0.1.0 hardware checks were performed on builds `5303e17`, `38a2d44` and `e43ba6f`; historical beta.3, beta.2 and beta.1 verification is preserved below.**

Coinpaper Wayland is a standalone live wallpaper edition for Wayland
compositors. The `0.1.0` stable release builds on public beta.3 (`084f8b3`)
with the same stable Core `v0.1.6`; it keeps all beta.3 features and fixes,
adds the XDG application-menu entry and fixes late tray availability and
autostart bytecode leaks. No new wallpaper scenes or Core runtime features were
added. It retains the W6.4.1 Hyprland visibility corrections and the
settings-window UX fix from commit `5249824`. Core, `core.lock` and earlier
alpha/beta archives remain unchanged.

## What changed in 0.1.0

- The application and installation-kit version is `0.1.0`; the archive is
  `coinpaper-wayland-install-0.1.0.zip` with a separate `.sha256` and archive
  root `coinpaper-wayland-0.1.0/`.
- **Target support matrix for 0.1.0:** **Hyprland — stable support** (primary
  compositor on Omarchy/Arch Linux `x86_64` with the tested Qt/PySide6 6.12 and
  LayerShellQt stack); **Sway — preliminary support** (nested runtime evidence
  only; no physical qualification); **Niri — experimental support**
  (fixed-fixture stand only; installed application and automatic visibility
  unverified). Fedora 45 and openSUSE Tumbleweed are deferred; stock Fedora 44,
  Debian 13, Ubuntu 24.04/26.04, GNOME Workstation, ARM64 and mixed pip
  PySide6/system LayerShellQt setups are not supported by this binary kit.
- Core `v0.1.6` (`155ed0278b6289bfc83183378c2a1c4f5e9f75db`) and `core.lock`
  are unchanged from public beta.3: all 27 runtime files, shader binaries, QML
  files, public interfaces and license/attribution files remain as shipped in
  beta.3. No new wallpaper scenes, runtime dependencies or Core changes were
  added. Bilingual documentation, release metadata and test version
  expectations are updated for 0.1.0; historical beta.3/beta.2/beta.1
  verification remains preserved.
- Added an XDG application menu entry (`coinpaper-wayland.desktop`) installed
  under `$XDG_DATA_HOME/applications` (fallback `~/.local/share/applications`)
  with EN/RU descriptions, `Terminal=false`, `Icon=coinpaper-wayland` and
  `open-settings`. Launching starts wallpaper and settings when stopped, or
  opens the existing instance's settings without a second process; autostart
  still runs `run` without opening settings, and existing CLI commands keep
  their behavior. `Exec` uses `/usr/bin/setsid --` (or `/usr/bin/env -C`
  fallback) with two-layer Desktop Entry string/Exec escaping for the absolute
  launcher path, supporting spaces, `%`, `$`, quotes, backslashes and `=`
  without shell interpretation. Both modern Exec formats are recognized
  regardless of current `setsid` availability; desktop files from 2623f75 and
  626870a installations are recognized during update/uninstall. The kit
  includes the approved Coinpaper brand SVG icon `coinpaper-wayland.svg`,
  installed at `$XDG_DATA_HOME/icons/hicolor/scalable/apps/coinpaper-wayland.svg`
  and referenced by `Icon=coinpaper-wayland`. Update/uninstall manage owned
  desktop/icon files atomically and preserve modified/foreign files; earlier
  installations without the icon are recognized.
- Fixed late tray appearance with an event-driven StatusNotifierWatcher watch
  and bounded retry backoff, keeping `--no-tray`/tray-less behavior safe and
  avoiding duplicate icons. Fixed autostart bytecode leaks by adding `-B` to
  generated autostart commands and the quote subprocess, disabling bytecode
  writes before Core load and keeping legacy managed blocks compatible.

## Verification of 0.1.0 (Core v0.1.6)

- Core provenance/export for all 27 runtime files, four license/attribution
  files, annotated tag/full commit verification, unchanged W3 `v0.1.0`
  compatibility and lazy `check_core` isolation passed (Core unchanged from
  beta.3).
- The full isolated test-suite run of the final build `e43ba6f` passed with the
  software/offscreen backend (188 tests, all successful), including all five
  scene switches, pause/resume, pause color snap, the crisp-fill Aurora
  regression, late tray/autostart, desktop entry and approved brand icon, real
  `gio launch` paths in both modern Exec formats, `setsid` availability
  transitions, legacy migration and install/update/uninstall/rollback checks.
- The 0.1.0 installation kit is deterministic and passes
  `check-release-kit.py` (archive composition, manifest, SHA-256 and Core
  provenance). Clean install, update from published beta.3 with settings
  preserved (settings, quote cache and compositor configurations) and the
  subsequent uninstall were verified in isolated temporary directories.
- **0.1.0 hardware verification (grouped by tested build; not attributed to
  one archive):**
  - `5303e17`: update from beta.3; two physical monitors 1920×1080 at 125% and
    3840×2160 at 200% with different settings; disconnect/reconnect;
    sleep/wake; all five scenes; pause; settings; tray; exit; uninstall and
    restoration of the previous wallpaper. This includes a functional 4K
    check, but no CPU/DRM performance/load measurements at 4K were taken.
  - `38a2d44`: two consecutive successful logins with autostart; tray
    registration; no Python cache; successful autostart disable and control
    third login.
  - `e43ba6f`: update of an installed version; approved brand icon; first and
    repeated launches from the Omarchy application menu; no duplicate process
    or icon.
  - Remaining limits: Sway and Niri have no physical hardware verification for
    0.1.0; physical 175% hardware verification was not performed for 0.1.0;
    4K was verified functionally only, and CPU/DRM performance measurements at
    4K are not available for Core 0.1.6. Historical beta.3/beta.2/beta.1
    hardware checks below remain evidence for their own artifacts only.

## Historical beta.3 changes (Core v0.1.6)

- The bundled Core moves from `v0.1.5` (public beta.2) to stable `v0.1.6`
  (`155ed0278b6289bfc83183378c2a1c4f5e9f75db`). Relative to `v0.1.5` only
  `Landscape.js`, `Sky.js` and `scripts/quotes.py` changed (`User-Agent:
  Coinpaper-Core/0.1.6`); `runtime.txt`, both shader binaries, QML files,
  public interfaces and license/attribution files are unchanged. Core 0.1.6
  improves the Landscape night scene (moonlit rock faces against distant slopes
  and mist, twilight contrast following the balance of sunlight and moonlight,
  clouds softly dimming the covered part of the Moon); Aurora, Blueprint,
  Terminal and Zen are unchanged.
- The application and installation-kit version is `0.1.0-beta.3`; the archive
  is `coinpaper-wayland-install-0.1.0-beta.3.zip` with a separate `.sha256`
  and archive root `coinpaper-wayland-0.1.0-beta.3/`.
- Bilingual release documentation, CI references, tests and W6.5 kit
  documentation are updated for Core 0.1.6/beta.3. The public beta.2 release
  and its hardware verification remain historical Core `v0.1.5` evidence.

## Historical public beta.3 verification (Core v0.1.6)

- Core provenance/export for all 27 runtime files, four license/attribution
  files, annotated tag/full commit verification, unchanged W3 `v0.1.0`
  compatibility and lazy `check_core` isolation passed.
- One full isolated test-suite run of the final beta.3 candidate passed with the
  software/offscreen backend (170 tests), including all five scene switches,
  pause/resume, pause color snap and the crisp-fill Aurora regression; a
  moonlit-night Landscape probe also passed with `User-Agent:
  Coinpaper-Core/0.1.6` and no QML/JS messages.
- The beta.3 installation kit is deterministic and passes
  `check-release-kit.py` (archive composition, manifest, SHA-256 and Core
  provenance). Clean install, update from public beta.2 with settings preserved
  (settings, quote cache and compositor configurations) and the subsequent
  uninstall were verified in isolated temporary directories.
- On 29 December 2026, beta.3 (aa9ba4f, Core v0.1.6) passed a live check on
  Omarchy/Hyprland in an isolated profile on eDP-1 at 1920×1080 and 125%
  scale. We verified nighttime Landscape (Moscow, BTC/USD 24H), the tray icon,
  pause, resume, clean exit and restoration of the previous wallpaper.
  Uninstall preserved settings and the quote cache. The beta.3 hardware check
  did not cover Sway, Niri, 175% scaling or 4K. No 4K CPU/DRM measurements
  were taken.

## Historical beta.2 changes (Core v0.1.5)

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
  between beta.2 verification and historical beta.1 hardware evidence.

## Historical public beta.2 verification (Core v0.1.5)

- Core provenance/export for all 27 runtime files, four license/attribution
  files, annotated tag/full commit verification, W3 `v0.1.0` compatibility and
  lazy `check_core` isolation passed.
- One full isolated test-suite run of the final beta.2 release passed with
  the software/offscreen backend (170 tests), including all five scene switches,
  pause/resume, pause color snap for Terminal/Aurora and the crisp-fill Aurora
  regression test (single full-width Shape fill without EdgeFade Canvas/DPR
  helpers).
- The beta.2 installation kit is deterministic and passes
  `check-release-kit.py` (archive composition, manifest, SHA-256 and Core
  provenance). Updating from public beta.1 with settings preserved and the
  subsequent uninstall were verified in isolated temporary directories.
- Independent Core 0.1.5 verification confirmed the nested Hyprland
  175% -> 100% -> 175% sequence: deviation at the former strip boundaries was
  0 on both 175% passes and up to 0.5 at the left boundary at 100%, with no
  visible seam in any case. This nested virtual check is supplementary and is
  not physical DRM. Core 0.1.5 removes the Canvas-based Aurora overhead measured
  in 0.1.4; no new hardware 4K CPU/DRM measurement is available.
- **Hardware verification (29 December 2026, Omarchy/Hyprland):** public beta.1
  was installed in an isolated profile and updated to beta.2; both ZIP checksums
  matched, settings were preserved and four host configuration checksums stayed
  unchanged. With a real BTC/USD 24H quote, visual checks confirmed Aurora at
  125% on eDP-1 1920×1080 (motion, data, crisp edges without stripes, tray
  icon) and correct display at 187.5%; all five scenes (Aurora, Landscape for
  Moscow, Terminal, Blueprint, Zen); the settings window with a Landscape
  graph, Russian language and default Aurora; pause with price/graph retained
  and glowing motion stopped; resumed motion; clean quit; return of the
  standard Aurora BTC 1H wallpaper and removal of the test tray icon. The test
  installation was removed while preserving profile settings and cache. A
  supplementary nested Hyprland check showed a clean 175% first frame at
  1344×756 with crisp edges and halo; the repeat scale-transition trial was
  invalid and is not counted.
- **Hardware scope:** physical 175% was not verified for beta.2 (the laptop
  check used 125% and 187.5%). Sway, Niri and 4K were not hardware-verified for
  beta.2; the historical beta.1/W6.5 results below were collected on earlier
  artifacts and Core `v0.1.3` and do not qualify beta.2.

## Release artifacts

- `coinpaper-wayland-install-0.1.0.zip`
- `coinpaper-wayland-install-0.1.0.zip.sha256`

Verify the downloaded archive before extracting:

```sh
sha256sum -c coinpaper-wayland-install-0.1.0.zip.sha256
```

The archive contains the application package, the bundled Coinpaper Core
runtime (`v0.1.6`, unchanged from beta.3; MIT plus data attribution files), the
prebuilt Layer Shell helper, `install.sh`, `install.py`, `uninstall.sh`,
`launch.py`, `LICENSE`, `THIRD_PARTY_NOTICES.md`, README files and
release/quick-start/compatibility documents.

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
sha256sum -c coinpaper-wayland-install-0.1.0.zip.sha256
unzip coinpaper-wayland-install-0.1.0.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0/install.sh"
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
[COMPATIBILITY.ru.md](COMPATIBILITY.ru.md) for the full matrix. The 0.1.0
stable release adds the XDG application-menu entry and approved brand icon and
fixes late tray availability and autostart bytecode leaks, keeping the same
binary kit requirements and no new wallpaper scenes or Core runtime features.
Its physical checks were performed on separate builds: `5303e17` (update from
beta.3; two physical monitors 1920×1080 at 125% and 3840×2160 at 200% with
different settings; disconnect/reconnect; sleep/wake; all five scenes; pause;
settings; tray; exit; uninstall; wallpaper restoration; functional 4K check
only), `38a2d44` (two consecutive successful autostart logins; tray
registration; no Python cache; successful autostart disable and control third
login) and `e43ba6f` (installed-version update; approved brand icon; first and
repeated Omarchy menu launches; no duplicate process or icon). Remaining limits:
Sway and Niri have no physical hardware verification for 0.1.0; physical 175%
was not hardware-verified for 0.1.0; the functional 4K check is not a CPU/DRM
load measurement and no 4K CPU/DRM performance measurements for Core 0.1.6 are
available. The historical beta.3 check (Core `v0.1.6`, `aa9ba4f`) on
Omarchy/Hyprland eDP-1 at 125% is beta.3 evidence only. Public beta.2 and
beta.1/W6.5 results are historical evidence and do not qualify 0.1.0.

### Support matrix for 0.1.0

| Compositor / environment | Status |
|---|---|
| Hyprland on Omarchy/Arch Linux `x86_64` | Stable support (primary; 0.1.0 physical checks across builds `5303e17`, `38a2d44`, `e43ba6f` recorded above) |
| Sway | Preliminary support (nested runtime evidence only; no physical qualification) |
| Niri | Experimental support (fixed-fixture stand only; installed app/automatic visibility unverified) |
| Fedora 45, openSUSE Tumbleweed | Deferred to separate checks |
| Stock Fedora 44, Debian 13, Ubuntu 24.04/26.04, GNOME Workstation, ARM64, mixed pip PySide6/system LayerShellQt | Not supported by this binary kit |

### Historical beta.1 support matrix (Core v0.1.3; historical evidence, not beta.2/beta.3/0.1.0 qualification)

| Platform | Status (beta.1 evidence) |
|---|---|
| Omarchy / Arch Linux `x86_64` | Primary environment |
| Hyprland | Primary compositor |
| Sway | Preliminary support |
| Niri | Experimental support |
| Fedora 45, openSUSE Tumbleweed | Deferred until separate checks |

### Historical W6.5 hardware/runtime basis (Core v0.1.3)

Installed candidate `a38d462` and W6.5.1 stands `bc01b66` (Core `v0.1.3`; not
the `07d1a36` build and not beta.2/beta.3/0.1.0):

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
`07d1a36` build. The beta.2 release with Core `v0.1.5` is covered by the
verification above (physical Omarchy/Hyprland eDP-1 at 125% and 187.5%, plus a
supplementary nested Hyprland 175% first-frame check); physical 175%, Sway,
Niri and 4K were not hardware-verified for beta.2. The historical beta.3
hardware check (Core `v0.1.6`) is recorded above; 0.1.0 hardware checks are
recorded in the 0.1.0 section and attributed to builds `5303e17`, `38a2d44`
and `e43ba6f`.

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
- At the beta.1 release Core was `v0.1.3`; the public beta.2 release remains on
  Core `v0.1.5`; public beta.3 and stable 0.1.0 use Core `v0.1.6` with the
  same 27-file runtime layout. No new runtime dependencies were added.

## Known limitations

- **0.1.0 hardware verification and remaining limits:** the checks were
  performed on separate builds and must not be attributed to one archive.
  `5303e17`: update from beta.3, two physical monitors 1920×1080 at 125% and
  3840×2160 at 200% with different settings, disconnect/reconnect, sleep/wake,
  all five scenes, pause, settings, tray, exit, uninstall and restoration of
  the previous wallpaper (functional 4K check only). `38a2d44`: two consecutive
  successful autostart logins, tray registration, no Python cache, successful
  autostart disable and control third login. `e43ba6f`: installed-version
  update, approved brand icon, first and repeated Omarchy menu launches, no
  duplicate process or icon. Remaining limits: Sway and Niri have no physical
  hardware verification for 0.1.0; physical 175% was not hardware-verified for
  0.1.0; the functional 4K check is not a CPU/DRM load measurement and no 4K
  CPU/DRM performance measurements for Core 0.1.6 are available. The
  historical beta.3 hardware check (Core `v0.1.6`, `aa9ba4f`) covered only
  Omarchy/Hyprland eDP-1 at 1920×1080 and 125% and remains beta.3 evidence
  only.
- Public beta.2 `0.1.0-beta.2` hardware verification (Core `v0.1.5`) covers Omarchy/Hyprland on laptop
  eDP-1 1920×1080 at 125% and 187.5% with all five scenes, a real quote, tray,
  settings, pause/resume, clean quit and wallpaper return, plus an
  isolated-profile update from public beta.1. Physical 175% was not verified
  (the laptop used 125% and 187.5%); Sway, Niri and 4K were not
  hardware-verified for beta.2 and historical beta.1/W6.5 results do not
  qualify beta.2 for them; these results do not qualify 0.1.0 either.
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
  prior W3.1/W5.x results belong to earlier artifacts. The beta.2 physical
  check used eDP-1 at 125% and 187.5% (not physical 175%) and did not verify
  real login/reboot autostart, dual-monitor reconnect/sleep or long-duration
  soak. The beta.3 check was limited to a single eDP-1 at 125%; the 0.1.0
  checks on builds `5303e17`, `38a2d44` and `e43ba6f` are recorded above and
  covered dual monitors, reconnect, sleep/wake, real login autostart and
  menu/icon launch. Physical 175% and Sway/Niri remain unverified for 0.1.0.
- Sway is preliminary for historical beta.1 evidence: nested runtime only;
  physical DRM/KMS, hotplug, sleep, tray, real login autostart and automatic
  layer visibility remain unverified. No physical Sway hardware verification exists for beta.2, beta.3 or 0.1.0.
- Niri is experimental for historical beta.1 evidence: stand-only verification,
  automatic visibility `UNVERIFIED`, first-run empty-window observation
  unresolved, `complete=false`, no installed-app/settings/tray/autostart/real-
  quotes verification, and no physical DRM/hotplug/sleep testing. No physical
  Niri hardware verification exists for beta.2, beta.3 or 0.1.0.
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
- Historical beta.2 with Core `v0.1.5`: the supplementary nested Hyprland 175%
  first-frame check showed crisp edges and halo, but physical 175% was not
  verified and Sway, Niri and 4K were not hardware-verified. No new hardware
  4K CPU/DRM measurement for Core 0.1.5 or 0.1.6 is available; removing the
  EdgeFade Canvas was expected to reduce the 0.1.4 Aurora overhead, but this is
  not hardware-confirmed. Public beta.1 artifacts and historical R2/R3/W6.5
  evidence remain on Core `v0.1.3`. The functional 4K check on `5303e17` is
  separate from load measurements; physical 175% remains unverified for 0.1.0.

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
