# Changelog

Each release lists its bundled Core version.

## 0.1.0 - 2026-12-29

First stable Coinpaper Wayland release, built on stable Coinpaper Core `v0.1.6`
(`155ed0278b6289bfc83183378c2a1c4f5e9f75db`), unchanged from public
`0.1.0-beta.3` (`084f8b3`). It keeps all beta.3 features and fixes, adds the
XDG application-menu entry and fixes late tray availability and autostart
bytecode leaks; no new wallpaper scenes or Core runtime features were added,
and earlier beta/alpha archives remain unchanged.

### Changed

- Application and installation-kit version is `0.1.0` in
  `delivery.KIT_VERSION` and `coinpaper_wayland.__version__`; the archive is
  `coinpaper-wayland-install-0.1.0.zip` with a separate `.sha256` and archive
  root `coinpaper-wayland-0.1.0/`.
- Target support matrix fixed for 0.1.0: **Hyprland — stable support**,
  **Sway — preliminary support**, **Niri — experimental support**. Fedora 45
  and openSUSE Tumbleweed remain deferred; stock Fedora 44, Debian 13, Ubuntu
  24.04/26.04, GNOME Workstation, ARM64 and mixed pip PySide6/system
  LayerShellQt setups remain unsupported by this binary kit.
- Added an XDG desktop entry `coinpaper-wayland.desktop` installed at
  `$XDG_DATA_HOME/applications/coinpaper-wayland.desktop` (or
  `~/.local/share/applications`), with English/Russian descriptions,
  `Terminal=false`, `Icon=coinpaper-wayland` and `Exec=... open-settings`.
  Launching it starts the wallpaper and opens settings when stopped, or opens
  the existing instance's settings without starting a second process; autostart
  still runs `run` without settings and existing CLI commands keep their
  behavior. `Exec` uses `/usr/bin/setsid --` (or `/usr/bin/env -C` fallback)
  with two-layer Desktop Entry string/Exec escaping for the absolute launcher
  path, supporting spaces, `%`, `$`, quotes, backslashes and `=` without shell
  interpretation. Both modern Exec formats (`setsid --` and the `env -C`
  fallback) are recognized regardless of current `setsid` availability, and
  legacy desktop files from 2623f75 and 626870a are recognized during
  update/uninstall. The kit includes the approved Coinpaper brand SVG icon
  `coinpaper-wayland.svg` (installed at
  `$XDG_DATA_HOME/icons/hicolor/scalable/apps/coinpaper-wayland.svg` and
  referenced by `Icon=coinpaper-wayland`); installer updates and uninstalls
  owned desktop/icon files atomically, preserves modified/foreign files and
  recognizes earlier installations without the icon.
- Fixed late tray appearance when `StatusNotifierWatcher` becomes available
  after startup using an event-driven DBus watcher with bounded backoff; no
  duplicate icons are created, `--no-tray` keeps tray polling disabled and
  tray-less environments remain a safe no-op.
- Fixed autostart bytecode leaks: generated autostart commands and the default
  quote subprocess use `python -B`, and the application disables bytecode
  writes before loading Core. Existing legacy managed autostart blocks remain
  readable, updatable and removable; Core integrity checks are unchanged.
- Core `v0.1.6` and `core.lock` are unchanged from public beta.3 (27 runtime
  files, same shader binaries, QML files, public interfaces and
  licenses/attribution). README, QUICKSTART, COMPATIBILITY, CHANGELOG and
  RELEASE_NOTES EN/RU and the test version expectations were updated for
  0.1.0. Historical beta.3/beta.2/beta.1 verification and limitations remain
  preserved and clearly separated.

### Verified

- Core provenance/export for all 27 runtime files, four license/attribution
  files, annotated tag/full commit verification, unchanged W3 `v0.1.0`
  compatibility and lazy `check_core` isolation passed.
- The full isolated test-suite run of the final build `e43ba6f` passed (188
  tests, all successful, software/offscreen backend), including all five scene
  switches, pause/resume, pause color snap, the crisp-fill Aurora regression,
  late tray/autostart, desktop entry and approved brand icon, real `gio launch`
  paths in both modern Exec formats, `setsid` availability transitions,
  legacy migration and install/update/uninstall/rollback checks.
- **Hardware verification (0.1.0, grouped by tested build):** the checks must
  not be attributed to one archive. `5303e17`: update from beta.3; two
  physical monitors 1920×1080 at 125% and 3840×2160 at 200% with different
  settings; disconnect/reconnect; sleep/wake; all five scenes; pause; settings;
  tray; exit; uninstall and restoration of the previous wallpaper (functional
  4K check only; no CPU/DRM load measurements at 4K). `38a2d44`: two
  consecutive successful logins with autostart; tray registration; no Python
  cache; successful autostart disable and control third login. `e43ba6f`:
  update of an installed version; approved brand icon; first and repeated
  Omarchy menu launches; no duplicate process or icon.
- The 0.1.0 installation ZIP is deterministic and verified by
  `check-release-kit.py`; repeated builds are byte-identical. Clean install,
  update from the published beta.3 archive with settings preserved (settings,
  quote cache, monitor overrides and compositor configurations) and the
  subsequent uninstall were verified in isolated temporary directories. Docs
  links, shell syntax and EN/RU parity passed.

### Limitations

- **0.1.0 hardware scope and remaining limits:** Sway and Niri have no physical
  hardware verification for 0.1.0; physical 175% hardware verification was not
  performed for 0.1.0; the functional 4K check on `5303e17` is not a CPU/DRM
  load measurement and no 4K CPU/DRM performance measurements for Core 0.1.6
  are available. The checks are attributed to builds `5303e17`, `38a2d44` and
  `e43ba6f` above and must not be attributed to one archive.
- The historical beta.3 hardware check (`aa9ba4f`, Core `v0.1.6`) covered only
  Omarchy/Hyprland eDP-1 1920×1080 at 125%: nighttime Landscape, tray,
  pause/resume, exit, wallpaper return and uninstall preserving settings/cache.
  It did not cover all five scenes/settings on beta.3, Sway, Niri, 175%, 4K,
  two monitors, reconnect, sleep or real login autostart. Public beta.2 and
  beta.1/W6.5 results remain historical evidence and do not qualify 0.1.0. No
  4K CPU/DRM performance measurements for Core 0.1.6 are available; the
  functional 4K check on `5303e17` is separate.

## 0.1.0-beta.3 - 2026-12-29

Third public beta of Coinpaper Wayland, built on stable Coinpaper Core
`v0.1.6` (`155ed0278b6289bfc83183378c2a1c4f5e9f75db`). It builds on public
beta.2 (`113b824`, Core `v0.1.5`) and adds no new application features; the
beta.2 and earlier archives remain unchanged.

### Changed

- The application and installation-kit version is `0.1.0-beta.3` in
  `delivery.KIT_VERSION` and `coinpaper_wayland.__version__`; the archive is
  `coinpaper-wayland-install-0.1.0-beta.3.zip` with a separate `.sha256` and
  archive root `coinpaper-wayland-0.1.0-beta.3/`.
- The bundled Core moves from `v0.1.5` (public beta.2) to stable `v0.1.6`.
  Relative to `v0.1.5` only `Landscape.js`, `Sky.js` and `scripts/quotes.py`
  changed (`User-Agent: Coinpaper-Core/0.1.6`); `runtime.txt`, both shader
  binaries, QML files, public interfaces and license/attribution files are
  unchanged. Core 0.1.6 improves the Landscape night scene (moonlit rock faces
  against distant slopes and mist, twilight contrast following the balance of
  sunlight and moonlight, clouds softly dimming the covered part of the Moon);
  Aurora, Blueprint, Terminal and Zen are unchanged.
- README, COMPATIBILITY, RELEASE_NOTES, QUICKSTART, CHANGELOG, CI references,
  tests, W6.5 kit documentation, PLAN and THIRD_PARTY_NOTICES were updated for
  Core 0.1.6/beta.3. Historical beta.2/Core `v0.1.5` changes and hardware
  verification remain preserved in the beta.2 changelog entry below.

### Verified

- Core v0.1.6 annotated tag and commit verified against Git objects; `core.lock`
  covers all 27 runtime files, four license/attribution files, unchanged W3
  `v0.1.0` compatibility and lazy `check_core` isolation.
- Targeted isolated checks covered the changed Landscape/`Sky` runtime, the
  `Coinpaper-Core/0.1.6` User-Agent, engine loading, all five scenes,
  pause/resume, pause color snap, Aurora's crisp-fill regression and a
  moonlit-night Landscape probe. One full isolated test-suite run of the final
  beta.3 candidate passed (170 tests, software/offscreen backend).
- The beta.3 installation ZIP is deterministic and verified by
  `check-release-kit.py`. Clean install, update from public beta.2 with settings
  preserved (settings, quote cache and compositor configurations) and the
  subsequent uninstall were verified in isolated temporary directories.

### Limitations

- On 29 December 2026, beta.3 (aa9ba4f, Core v0.1.6) passed a live check on
  Omarchy/Hyprland in an isolated profile on eDP-1 at 1920×1080 and 125%
  scale. We verified nighttime Landscape (Moscow, BTC/USD 24H), the tray icon,
  pause, resume, clean exit and restoration of the previous wallpaper.
  Uninstall preserved settings and the quote cache. The beta.3 hardware check
  did not cover Sway, Niri, 175% scaling or 4K. No 4K CPU/DRM measurements
  were taken.
- Historical beta.2 limitations remain unchanged for the public beta.2 release.

## 0.1.0-beta.2 - 2026-12-29

Second public beta release of Coinpaper Wayland, built on stable Coinpaper
Core `v0.1.5` (`b0f9228a10c15879c3fe5f92e7ddf21a30913277`). The public beta.1
archive (`09a7d1d`, Core `v0.1.3`) and earlier alpha archives remain unchanged;
no new application features were added.

### Changed

- The application and installation-kit version is `0.1.0-beta.2` in
  `delivery.KIT_VERSION` and `coinpaper_wayland.__version__`; the archive is
  `coinpaper-wayland-install-0.1.0-beta.2.zip` with a separate `.sha256` and
  archive root `coinpaper-wayland-0.1.0-beta.2/`.
- The bundled Core moves from `v0.1.3` (public beta.1) to stable `v0.1.5`.
  Relative to `v0.1.4` only `Aurora.qml` and `scripts/quotes.py` changed
  (`User-Agent: Coinpaper-Core/0.1.5`); `runtime.txt`, both shader binaries,
  public interfaces and license/attribution files are unchanged. Beta.2
  includes the Core 0.1.4 visual updates (endpoint halo, Blueprint HIGH/LOW
  labels clear of the reticle, Terminal current-price line/price
  scale/update highlight, Landscape Sun/Moon lighting, variable stars,
  earthshine and time-of-day beacon, revised typography and pause color snap)
  and Core 0.1.5's restored crisp Aurora fill edges. The EdgeFade Canvas items
  and `Screen.devicePixelRatio` strip snapping are removed, eliminating the
  fractional-scale vertical seam; the halo remains and Zen is unchanged.
- README, COMPATIBILITY, RELEASE_NOTES, QUICKSTART, CHANGELOG, CI references,
  tests, PLAN, THIRD_PARTY_NOTICES and W6.5 kit documentation were updated for
  Core 0.1.5/beta.2, with explicit separation between beta.2 verification and
  historical beta.1 hardware evidence. Obsolete EdgeFade/P3-6 limitations
  were removed from current sections. After hardware verification the five
  user documents (EN/RU) were updated with the verified scope and results.

### Verified

- Core v0.1.5 annotated tag and commit verified against Git objects; `core.lock`
  covers all 27 runtime files, four license/attribution files, unchanged W3
  `v0.1.0` compatibility and lazy `check_core` isolation.
- One full isolated test-suite run of the final beta.2 release with the
  software/offscreen backend passed (170 tests), including all five scene
  switches, pause/resume, pause color snap for Terminal/Aurora and the new
  crisp-fill Aurora regression test (single full-width Shape fill without
  EdgeFade Canvas/DPR helpers).
- The beta.2 installation ZIP is deterministic and verified by
  `check-release-kit.py` (archive composition, manifest, SHA-256 and Core
  provenance). Updating from public beta.1 with settings preserved and the
  subsequent uninstall were verified in isolated temporary directories.
- Independent Core 0.1.5 verification confirmed the nested Hyprland
  175% -> 100% -> 175% sequence: deviation at the former strip boundaries was 0
  on both 175% passes and up to 0.5 at the left boundary at 100%, with no visible
  seam in any case (nested virtual output, not physical DRM).
- Hardware verification on 29 December 2026 in Omarchy/Hyprland: public beta.1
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

### Limitations

- Hardware verification of `0.1.0-beta.2` covers Omarchy/Hyprland on laptop
  eDP-1 1920×1080 at 125% and 187.5% with all five scenes, a real BTC/USD 24H
  quote, tray/settings, pause/resume, clean quit and wallpaper return, plus an
  isolated-profile update from public beta.1. Physical 175% was not verified
  (the laptop check used 125% and 187.5%); Sway, Niri and 4K were not
  hardware-verified for beta.2, and historical beta.1 build `07d1a36`, W6.5
  M1–M5 and earlier artifacts on Core `v0.1.3` do not qualify beta.2 for those
  areas.
- No new hardware 4K CPU/DRM measurement for Core 0.1.5 is available; removing
  the EdgeFade Canvas is expected to reduce the 0.1.4 Aurora overhead, but this
  is not yet hardware-confirmed. The supplementary nested Hyprland 175%
  first-frame check (1344×756) showed crisp edges and halo; the repeat
  scale-transition trial was invalid and is not counted.
- Historical beta.1 limitations remain applicable where relevant: Niri is
  experimental/stand-only, Sway is preliminary/nested-only, Fedora 45/openSUSE
  Tumbleweed are deferred, one wallpaper engine per screen is recommended, and
  real login/reboot autostart, physical dual-monitor reconnect/sleep and
  long-duration soak were not re-run. Beta.2 has no hardware verification for
  Sway, Niri or 4K.

## 0.1.0-beta.1 - 2026-12-27

First beta candidate of Coinpaper Wayland, built on the unchanged stable
Coinpaper Core `v0.1.3`
(`342db601c44a591bc9317e9e8f745d26db7d3727`). The earlier `0.1.0-alpha.1`
(`9f70608`, Core `v0.1.2`) and `0.1.0-alpha.2` archives remain unchanged.

### Added

- W6.5 hardware verification basis and the approved beta.1 support matrix:
  Omarchy/Arch Linux `x86_64` as the primary environment, Hyprland as the
  primary compositor, Sway with preliminary support and Niri as experimental;
  Fedora 45 and openSUSE Tumbleweed are deferred until separate checks.
- W6.5.1 standalone Hyprland and Niri live-check kits (`w6.5-live-1`, Core
  `v0.1.3`, W6.4.1 fixes) as separate verification artifacts; historical W3
  kits stay pinned to Core `v0.1.0`.

### Changed

- The application and installation-kit version is `0.1.0-beta.1` in
  `delivery.KIT_VERSION` and `coinpaper_wayland.__version__`; the archive is
  `coinpaper-wayland-install-0.1.0-beta.1.zip` with a separate `.sha256`
  and archive root `coinpaper-wayland-0.1.0-beta.1/`. Core `v0.1.3`,
  `core.lock`, runtime dependencies and configuration formats are unchanged.
- README, QUICKSTART, COMPATIBILITY, RELEASE_NOTES and release metadata on
  both languages now describe the W6.5 verification levels, the approved
  support matrix and remaining limitations.

### Fixed

- Hyprland layer visibility (W6.4.1): preserve incomplete layer records and
  report them as `UNVERIFIED`; use global logical coordinates with monitor
  geometry from `hyprctl -j monitors`; require complete geometry,
  non-transparent `alpha > 0.01` and full coverage for the own surface;
  ignore fully transparent layers; classify opaque full-output upper layers
  as `blocked`, same-level overlaps as `potential_conflict` and
  partial/translucent upper overlaps as `confirmed_partial_overlap` without
  FAIL.
- Settings window (`5249824`): toggle the exit button between Cancel/Close and
  Отмена/Закрыть based on unsaved changes, show Close after a successful save,
  and avoid creating an explicit monitor override when merely viewing a
  monitor that inherits defaults while preserving existing explicit overrides.

### Verified

- Separate historical W6.5 M1–M5 basis (installed candidate `a38d462` and
  stands `bc01b66`, not the `07d1a36` build): installed candidate M1 (`a38d462`, installed application in
  active Omarchy/Hyprland, settings, language, tray, pause/resume, quit) and
  M4 (installed application in nested Sway 1.12); stands M2 (`w6.5-live-1`
  Hyprland nested 0.57.2 at 175%, `complete=false`) and M5 (`w6.5-live-1` Niri
  nested 26.04, visual confirmation in the second run, `UNVERIFIED` automatic
  visibility, `complete=false`); M3 autostart enable/disable with full nested
  Hyprland restarts and byte-exact config restoration. Nested sessions are not
  equivalent to physical DRM sessions.
- `0.1.0-beta.1` build from commit `07d1a36`: verified in an active
  Omarchy/Hyprland session (eDP-1 1920×1080 at 125%, one screen, separate
  profile: real BTC/USD 24H quote, Aurora, tray, auto-to-Russian language
  switch, Close/Cancel button states, no false monitor override, pause/resume,
  quit and wallpaper return) and in a clean Arch `x86_64` rootless Podman
  container (Python 3.14.10, Qt/PySide6 6.12.1, Layer Shell Qt 6.8.4, Mesa
  26.3.3 llvmpipe via Xvfb/xcb, window API OpenGL: clean install, update from
  `0.1.0-alpha.2` preserving settings, uninstall and preflight refusal without
  `libLayerShellQtInterface.so.6`; not a live Wayland session).
- Isolated release checks: reproducible build, manifest/SHA-256/Core
  provenance, clean installation, update from `0.1.0-alpha.2`, rollback and
  uninstallation, plus settings tests on the repository
  (`tests/test_settings.py`).

### Limitations

- Niri is experimental: only the fixed-fixture stand was tested; the installed
  application, settings, tray, autostart and real quotes were not verified;
  automatic visibility is `UNVERIFIED`, the first visual run showed an empty
  window before the second-run confirmation, and physical DRM/hotplug/sleep
  remain untested.
- Sway is preliminary: nested runtime only; physical DRM/KMS, hotplug, sleep,
  tray, real login autostart and automatic Sway layer visibility remain
  unverified.
- Hyprland is primary, but physical 175% on DRM, real display-manager
  login/reboot with autostart, and physical dual-monitor reconnect/sleep on the
  beta.1 artifact were not re-run; prior W3.1/W5.x results belong to earlier
  artifacts. M1 observed same-level `coinpaper-live` coexistence; use one
  wallpaper engine per screen.
- Fedora 45 and openSUSE Tumbleweed are deferred; stock Fedora 44, Debian 13,
  Ubuntu 24.04/26.04, GNOME Workstation, ARM64 and mixed pip
  PySide6/system LayerShellQt setups are not supported by this binary kit.
- Long-duration GPU/thermal/battery soak and real long network degradation
  were not repeated; cumulative transparency, Niri `Request::Layers`
  diagnostics and third-party service detectors are not implemented.

## 0.1.0-alpha.2 - 2026-12-26

Alpha release of Coinpaper Wayland with stable Core v0.1.3. The earlier
`0.1.0-alpha.1` release (`9f70608`) remains on Core `v0.1.2`.

### Added

- Localized clock-skew hint when all exchange clocks agree within a minute and
  differ from local time by at least five minutes (Core exit code 3):
  `QuoteService` emits the `clock_skew` status, `DisplaySession`/`RenderEngine`
  pass it to the existing no-quotes overlay, and the overlay and loading
  messages are localized in English/Russian (`LOADING QUOTES...` / `ЗАГРУЗКА
  КОТИРОВОК...`, `NO QUOTES AVAILABLE` / `НЕТ КОТИРОВОК`, `CHECK THE SYSTEM
  DATE AND TIME` / `ПРОВЕРЬТЕ ДАТУ И ВРЕМЯ НА КОМПЬЮТЕРЕ`) and update live
  when the settings language changes. Cache, retry schedule, independent
  monitors and recovery after a successful refresh are preserved.
- Regression coverage for exit code 3 status/replay, cache preservation,
  session state/language/restore, overlay localization live updates, runtime
  language propagation and southern-hemisphere Landscape orientation.
- Core 0.1.3 southern Landscape sky compatibility check (Cape Town morning and
  Perth afternoon mirror check in the render engine).

### Changed

- `core.lock`, `coinpaper_wayland/core.py`, tests and GitHub Actions Core
  checkout reference use `v0.1.3` (`342db601c44a591bc9317e9e8f745d26db7d3727`);
  all 27 runtime files and licenses are verified, only runtime `Sky.js` and
  `scripts/quotes.py` differ from `v0.1.2`, and Core sources are not modified.
  Accepted W3 kits remain pinned to `v0.1.0`.
- The application and installation-kit version is `0.1.0-alpha.2` in
  `delivery.KIT_VERSION` and `coinpaper_wayland.__version__`; the archive is
  `dist/coinpaper-wayland-install-0.1.0-alpha.2.zip` with a separate `.sha256`
  and archive root `coinpaper-wayland-0.1.0-alpha.2/`. Previously accepted
  archives, including the public `v0.1.0-alpha.1` kit, are unchanged.
- Documentation on both languages, quick start, compatibility matrix, release
  notes and manifest were updated for the new version and Core `v0.1.3`.

### Verified

- Core `v0.1.3` provenance (27 files, four license/attribution files, W3
  `v0.1.0` compatibility) and prior full Wayland suite on the integration
  commit (`139` tests).
- Reproducible autonomous kit build and manifest/SHA-256 verification.
- Isolated clean install, update from the saved `0.1.0-alpha.1` kit with
  settings/cache/config preservation, automatic rollback and uninstallation.
- No new hardware, live exchange or public release checks were performed for
  this release.

### Limitations

- The clock hint replaces the no-quotes overlay only when no valid snapshot is
  shown; an existing displayed quote keeps its graph and Core stale indication.
- Core detects skew only from HTTP `Date`/`Age` samples of received responses:
  HTTP 4xx/5xx and TLS failures provide no samples, missing `Age` counts as
  zero, and concurrent waiters receive the generic failure even with an old
  cache. No extra network requests are made.
- The release is not hardware-tested; see [COMPATIBILITY.md](COMPATIBILITY.md)
  for the remaining hardware limitations.

## 0.1.0-alpha.1 - 2026-12-23

First public alpha of Coinpaper Wayland with Core v0.1.2.

### Added

- Wayland wallpaper edition built on the adapter-independent `RenderEngine`
  and the five Coinpaper Core scenes: Aurora, Landscape, Zen, Terminal and
  Blueprint.
- Per-monitor selection of scene, asset (BTC/ETH/SOL), period
  (1H/24H/7D/30D) and city, with persistent XDG settings and a bilingual
  settings window.
- Shared quote channels with XDG cache, background refresh, network recovery,
  stale-data marking and wall-clock ticking.
- Single-process application with IPC controls (`run`, `settings`, `pause`,
  `resume`, `toggle-pause`, `status`, `ping`, `close-settings`, `quit`),
  optional StatusNotifierItem tray and opt-in compositor autostart.
- Layer Shell presentation on the `bottom` layer through a small native
  helper, with click-through input handling, per-screen geometry and explicit
  helper preparation.
- Reproducible standalone installation kit for Core `v0.1.2` with user-level
  install, transactional update and rollback, safe uninstallation, runtime
  dependency compatibility preflight, bundled Core provenance verification and
  bilingual documentation.
- MIT project license, third-party/dependency notices, release notes, user
  quick-start guides and a compatibility matrix.
- W5.10 compact floating settings window with paused-monitor save notice and
  distinct IPC timeout diagnostics, plus W5.11 documentation of hardware
  results, known limitations and the separation of previous hardware runs,
  the new-Core check and the final-kit isolated verification.

### Changed

- The release kit version stays `0.1.0-alpha.1`; the archive is
  `coinpaper-wayland-install-0.1.0-alpha.1.zip` with a separate `.sha256`.
- The bundled Core is pinned to stable `v0.1.2`
  (`af48175f0d02fae0867d53dc2e4ab3c4b021fa3d`): all 27 runtime files are
  verified against `core.lock`, Core sources are not modified, and accepted W3
  live kits remain pinned to `v0.1.0`.
- Core 0.1.2 scales Landscape cloud geometry directly and samples sky
  position/lighting at most every five seconds except on clock rollback,
  reducing full-screen Landscape repaint cost at 4K; the quotes client
  identifies itself as `Coinpaper-Core/0.1.2`.
- The local release candidate kit was rebuilt reproducibly from the final local
  commit (two identical builds with SHA-256), while the previous verified kit
  was preserved separately with its checksum.

### Verified

- Hardware (Hyprland, Intel i915):
  - Previous runs: W3.1 on Core `v0.1.0` kits (two physical displays, HDMI
    reconnect, 125/150/200% scaling, sleep/wake, layer order) and alpha1-01 on
    Core `v0.1.1` (laptop eDP-1 1920×1080 at 125%, external HDMI-A-1
    3840×2160 at 200%, independent scenes/currencies/assets/periods, real quotes, system tray, paused-monitor
    settings applied after resume; autostart toggle without a real login).
  - New-Core check (Core `af48175` / `v0.1.2`, Wayland `4af350c` runtime from
    Git, temporary profile without installation or tray): Blueprint ETH 7D on
    laptop eDP-1 1920×1080 at 125% and Landscape SOL 1H Moscow on external
    HDMI-A-1 3840×2160 at 200%, real quotes, compact floating settings window 369×253, saving a
    paused monitor and applying after resume, Landscape 4K optimization with
    610 successful IPC requests without timeouts and maximum registered latency
    339.64 ms in the last run (IPC timing, not frame latency).
- Isolated checks: Core `v0.1.2` provenance for all 27 files, full automated
  test suite, clean installation from the new ZIP, update from the preserved
  previous kit with settings preserved, uninstallation, and an isolated Sway
  data/display check. The final kit itself was not hardware-tested.
- Earlier isolated W1–W2 Xvfb/Sway checks, W3 Sway scaling/multi-output/hotplug/
  simulated-sleep/coexistence checks, W4 features and load measurements, and
  W5.1–W5.7 targeted installation, update, rollback, uninstall, licensing and
  release-kit checks remain historical records.

### Limitations

- Risk of mutual wallpaper overlap when Coinpaper Wayland and Coinpaper Omarchy
  run at the same time; use one wallpaper service at a time.
- No hardware verification of Niri or Sway; Sway is covered only by isolated
  headless/pixman checks and Niri only by unit/config logic.
- 175% scaling on Hyprland was not verified on hardware (only in isolated
  Sway).
- A real login/reboot with autostart enabled was not verified.
- Native Layer Shell helper and Qt compatibility is limited to Linux `x86_64`,
  the `Qt_6.12` symbol in `libQt6Core.so.6` and
  `libLayerShellQtInterface.so.6`; W5.5 preflight loads the helper but does not
  create a live Wayland surface, and other distributions or Qt/LayerShellQt
  versions remain unverified.
- The final installation kit was verified only in isolation; clean-machine and
  other-distribution installation, long-running network recovery and
  long-duration performance remain unverified. See [COMPATIBILITY.md](COMPATIBILITY.md)
  and the W5.11 known limitations in the README.
