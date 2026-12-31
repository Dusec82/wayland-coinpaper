<a id="universal-kit"></a>
## Universal kit in development

The support matrix below applies to the published x86_64 release. ARM64 remains
experimental. The same test ZIP contains two native helpers and one shared Core.
The installer verifies both helpers before writing anything and installs only the
host variant. The selected Python must match the host architecture.

Use a consistent distribution stack with Python 3, PySide6 and Qt 6.12.x
(including Qt Quick, QML and Qt Wayland), the Qt_6.12 ABI, Layer Shell Qt
(libLayerShellQtInterface.so.6 and its Wayland shell plugin), Wayland client,
OpenGL/EGL and a compositor supporting wlr-layer-shell. On Arch Linux the main
packages are `python pyside6 qt6-base qt6-declarative qt6-wayland layer-shell-qt`.
Use the graphics drivers appropriate for the device. Installation does not
download these dependencies. Mixing pip Qt with distribution libraries or
overriding LD_LIBRARY_PATH is outside the supported installation procedure.

The Ubuntu 24.04 CI jobs on x86_64 and aarch64 use prepared dependencies
(PySide6 Essentials 6.12.1, LayerShellQt 6.8.3 and Wayland client 1.24).
They test installation, repeat update and removal. These jobs do not establish
stock Ubuntu compatibility. The separate Arch x86_64 check uses distribution
libraries, a headless Sway output, offline fixture data and software rendering.
It checks application startup and the Layer Shell protocol handshake.
Physical output, GPU rendering, tray and login on ARM remain unverified.
Before release, test the target ARM distribution with its own libraries and
compositor. Record versions and check all five scenes, input, pause and login.

Coinpaper Wayland release `0.1.0` is built on stable Coinpaper Core
`v0.1.6` (`155ed0278b6289bfc83183378c2a1c4f5e9f75db`), unchanged from public
beta.3 (`084f8b3`). Target support matrix: Hyprland — stable support, Sway —
preliminary support, Niri — experimental support. Public beta.3 (`084f8b3`,
Core `v0.1.6`), beta.2 (`113b824`, Core `v0.1.5`) and beta.1 (`09a7d1d`, Core
`v0.1.3`) remain unchanged. This matrix records only checks that were actually
performed and records 0.1.0 software/kit verification and hardware checks on
builds `5303e17`, `38a2d44` and `e43ba6f`, separate from historical
beta.3/beta.2/beta.1 hardware evidence.

## Release 0.1.0 (Core v0.1.6) — verification status

- **Version and Core:** `0.1.0` bundles stable Core `v0.1.6`
  (`155ed0278b6289bfc83183378c2a1c4f5e9f75db`) with all 27 runtime files, Git
  modes, sizes and SHA-256. Core and `core.lock` are unchanged from public
  beta.3. Relative to `v0.1.5` only `Landscape.js`, `Sky.js` and
  `scripts/quotes.py` changed (`User-Agent: Coinpaper-Core/0.1.6`), while
  `runtime.txt`, both shader binaries, QML files, public interfaces and
  license/attribution files are unchanged. Core 0.1.6 improves the Landscape
  night scene: moonlit rock faces stand out against distant slopes and mist;
  twilight contrast follows the balance of sunlight and moonlight; clouds softly
  dim the covered part of the Moon. Aurora, Blueprint, Terminal and Zen are
  unchanged. Relative to beta.3, 0.1.0 keeps Core unchanged and adds the XDG
  desktop entry, approved brand icon and `open-settings` launch integration,
  fixes late tray availability and autostart bytecode leaks, and updates the
  application/archive version and documentation; no new wallpaper scenes or
  Core runtime features were added.
- **Software and migration checks:** Core provenance/export for all 27 files,
  unchanged W3 `v0.1.0` compatibility, engine loading and all five scene
  switches, pause/resume, pause color snap, the crisp-fill Aurora regression and
  a night Landscape probe passed. The full isolated test-suite run of the final
  build `e43ba6f` passed (188 tests, all successful, software/offscreen
  backend), including late tray/autostart, desktop entry and approved brand
  icon, real `gio launch` paths in both modern Exec formats, `setsid`
  availability transitions and rollback. The 0.1.0 installation kit is
  deterministic and passes `check-release-kit.py`; clean install, update from
  published beta.3 with settings preserved and subsequent uninstall were
  verified in isolated temporary directories.
- **Hardware verification (grouped by tested build; not attributed to one
  archive):**
  - `5303e17`: update from beta.3; two physical monitors (1920×1080 at 125%
    and 3840×2160 at 200%) with different per-monitor settings;
    disconnect/reconnect; sleep/wake; all five scenes; pause; settings; tray;
    exit; uninstall and restoration of the previous wallpaper. This includes
    a functional 4K check, but no CPU/DRM performance/load measurements at 4K
    were taken.
  - `38a2d44`: two consecutive successful logins with autostart; tray
    registration; no Python cache; successful autostart disable and a control
    third login.
  - `e43ba6f`: update of an installed version; approved brand icon; first and
    repeated launches from the Omarchy application menu; no duplicate process
    or icon.
  - Remaining limits: Sway and Niri have no physical hardware verification for
    0.1.0; physical 175% hardware verification was not performed for 0.1.0;
    4K was verified functionally only, and CPU/DRM performance measurements at
    4K are not available for Core 0.1.6. Historical beta.3/beta.2/beta.1
    checks below remain evidence for their own artifacts only.

### Target support matrix for 0.1.0

| Platform / compositor | Status | Scope and evidence boundary |
|---|---|---|
| **Hyprland** | **Stable support** | Primary compositor on Omarchy/Arch Linux `x86_64` with the tested Qt/PySide6 6.12 and LayerShellQt 6.8.x stack. 0.1.0 physical checks on builds `5303e17`, `38a2d44` and `e43ba6f` covered dual monitors (1920×1080 125% and 3840×2160 200%, functional 4K), reconnect, sleep/wake, real login autostart, update, menu/icon launch and uninstall; earlier beta.1/beta.2/beta.3 checks and CI provide historical basis. Not a claim for every Hyprland configuration or every fractional scale; physical 175% and 4K CPU/DRM performance measurements are not verified for 0.1.0. |
| **Sway** | **Preliminary support** | Historical beta.1/W6.5 nested runtime evidence only (M4, earlier isolated headless checks); no physical DRM/KMS, hotplug, sleep, tray, real login autostart or automatic layer visibility; no physical hardware verification for beta.2, beta.3 or 0.1.0. |
| **Niri** | **Experimental support** | Historical beta.1/W6.5 fixed-fixture stand only (M5); installed application, settings/tray/autostart and automatic layer visibility are not verified, first-run empty-window observation unresolved, `complete=false`; no physical hardware verification for beta.2, beta.3 or 0.1.0. |
| **Fedora 45, openSUSE Tumbleweed** | **Deferred to separate checks** | Not claimed as supported in 0.1.0; package/ABI audit W6.3 exists, clean-VM/preflight checks remain separate work. |
| **Fedora 44, Debian 13, Ubuntu 24.04/26.04 (stock), GNOME Workstation, ARM64, mixed pip PySide6/system LayerShellQt** | **Not supported by this binary kit** | Require separate helper/runtime builds or a different adapter; see binary requirements below. |

## Historical public release 0.1.0-beta.3 (Core v0.1.6) — verification status

- **Version and Core:** `0.1.0-beta.3` bundles stable Core `v0.1.6`
  (`155ed0278b6289bfc83183378c2a1c4f5e9f75db`) with all 27 runtime files, Git
  modes, sizes and SHA-256. Relative to `v0.1.5` only `Landscape.js`, `Sky.js`
  and `scripts/quotes.py` changed (`User-Agent: Coinpaper-Core/0.1.6`), while
  `runtime.txt`, both shader binaries, QML files, public interfaces and
  license/attribution files are unchanged. Core 0.1.6 improves the Landscape
  night scene: moonlit rock faces stand out against distant slopes and mist;
  twilight contrast follows the balance of sunlight and moonlight; clouds softly
  dim the covered part of the Moon. Aurora, Blueprint, Terminal and Zen are
  unchanged. Relative to beta.2 (Core `v0.1.5`), beta.3 updates the bundled Core
  and application/archive version, keeps all beta.2 features and fixes and adds
  no new application features.
- **Software and migration checks:** Core provenance/export for all 27 files,
  unchanged W3 `v0.1.0` compatibility, engine loading and all five scene
  switches, pause/resume, pause color snap, the crisp-fill Aurora regression and
  a night Landscape probe passed; one full isolated test-suite run (170 tests)
  passed. The beta.3 installation kit is deterministic and passes
  `check-release-kit.py`; clean install, update from public beta.2 with settings
  preserved and subsequent uninstall were verified in isolated temporary
  directories.
- On 29 December 2026, beta.3 (aa9ba4f, Core v0.1.6) passed a live check on
  Omarchy/Hyprland in an isolated profile on eDP-1 at 1920×1080 and 125%
  scale. We verified nighttime Landscape (Moscow, BTC/USD 24H), the tray icon,
  pause, resume, clean exit and restoration of the previous wallpaper.
  Uninstall preserved settings and the quote cache. The beta.3 hardware check
  did not cover Sway, Niri, 175% scaling or 4K. No 4K CPU/DRM measurements
  were taken.

## Historical public release 0.1.0-beta.2 (Core v0.1.5) — verification status

- **Core and software isolation:** `core.lock` pins Core `v0.1.5`
  (`b0f9228a10c15879c3fe5f92e7ddf21a30913277`) with all 27 runtime files, Git
  modes, sizes and SHA-256; relative to `v0.1.4` only `Aurora.qml` and
  `scripts/quotes.py` changed (`User-Agent: Coinpaper-Core/0.1.5`), while
  `runtime.txt`, both shader binaries, public interfaces and license/attribution
  files are unchanged. Core provenance/export for all 27 files, all five scene
  switches, pause/resume, pause color snap and the crisp-fill Aurora regression
  test without EdgeFade Canvas/DPR helpers passed; one full isolated test-suite
  run of the final beta.2 release passed with the software/offscreen backend.
- **Kit and migration:** the beta.2 installation kit is deterministic and
  verified by `check-release-kit.py`; an isolated update from public beta.1 with
  settings preserved and the subsequent uninstall were also verified. These
  checks used temporary directories and did not touch a live desktop session.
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
- **Hardware scope and Core 0.1.5 verification:** physical 175% was not verified
  for beta.2 (the laptop check used 125% and 187.5%). Sway, Niri and 4K were not
  hardware-verified for beta.2; historical results below are beta.1/earlier
  artifact evidence on Core `v0.1.3` and not beta.2 qualification. Independent
  Core 0.1.5 verification confirmed the nested Hyprland 175% -> 100% -> 175%
  sequence: deviation at the former strip boundaries was 0 on both 175% passes
  and up to 0.5 at the left boundary at 100%, with no visible seam in any case;
  this was a nested virtual output, not physical DRM. Core 0.1.5 removed the
  EdgeFade Canvas; no new hardware 4K CPU/DRM measurement is available.

## Historical beta.1 support matrix (Core v0.1.3; historical evidence, not beta.2/beta.3/0.1.0 qualification)

| Platform | Status | Scope |
|---|---|---|
| **Omarchy / Arch Linux `x86_64`** | **Primary environment** | Supported for beta.1 with Hyprland as the primary compositor and the verified Qt/PySide6 6.12/LayerShellQt stack; beta.1 build `07d1a36` passed active Hyprland and clean Arch container checks. Beta.2 hardware verification covers Omarchy/Hyprland on eDP-1 at 125% and 187.5% (see historical beta.2 section above). |
| **Hyprland** | **Primary compositor** | Historical beta.1 primary platform: active Omarchy/Hyprland check of build `07d1a36`, W6.5 M1/M2/M3 and earlier physical W3.1/W5.x evidence. Beta.2 physical check: Omarchy/Hyprland eDP-1 1920×1080 at 125% and 187.5% (see historical beta.2 section above). |
| **Sway** | **Preliminary support** | Historical beta.1 evidence: W6.5 M4 installed app in nested Sway 1.12 and earlier isolated headless Sway checks; not a claim of physical DRM/desktop support or beta.2/beta.3/0.1.0 qualification. |
| **Niri** | **Experimental support** | Historical beta.1 evidence: W6.5 M5 fixed-fixture stand in nested Niri 26.04 only; installed application and automatic visibility are not verified; not beta.2/beta.3/0.1.0 qualification. |
| **Fedora 45, openSUSE Tumbleweed** | **Deferred to separate checks** | Not claimed as supported in beta.1, beta.2, beta.3 or 0.1.0; package/ABI compatibility audit W6.3 exists, but clean-VM/preflight checks remain separate work. |
| **Fedora 44, Debian 13, Ubuntu 24.04/26.04 (stock), GNOME Workstation, ARM64, mixed pip PySide6/system LayerShellQt** | **Not supported by this binary kit** | Require separate helper/runtime builds or a different adapter; see the binary requirements below. |

## Tested software environment

| Component | Tested environment |
|---|---|
| 0.1.0 hardware check — build `5303e17` (Core v0.1.6) | Omarchy/Hyprland: update beta.3 -> 0.1.0; two physical monitors 1920×1080 at 125% and 3840×2160 at 200% with different settings; disconnect/reconnect; sleep/wake; all five scenes; pause; settings; tray; exit; uninstall; wallpaper restoration. Functional 4K check only; no CPU/DRM performance/load measurements at 4K |
| 0.1.0 hardware check — build `38a2d44` (Core v0.1.6) | Omarchy/Hyprland: two consecutive successful logins with autostart; tray registration; no Python cache; successful autostart disable and control third login |
| 0.1.0 hardware check — build `e43ba6f` (Core v0.1.6) | Omarchy/Hyprland: update of installed version; approved brand icon; first and repeated launches through the Omarchy application menu; no duplicate process or icon. Full isolated test-suite run of `e43ba6f`: 188 tests, all successful |
| Historical beta.3 hardware check (Core v0.1.6) | Omarchy/Hyprland laptop eDP-1 1920×1080 at 125%, isolated profile (29 December 2026): nighttime Landscape, tray, pause/resume, exit, wallpaper return and uninstall preserving settings/cache; no Sway, Niri, 175%, 4K, dual monitors, reconnect, sleep or real login autostart |
| Public beta.2 hardware check (Core v0.1.5) | Omarchy/Hyprland on laptop eDP-1 1920×1080 at 125% and 187.5% with a real BTC/USD 24H quote (29 December 2026); no Sway, Niri or 4K beta.2 hardware checks |
| Primary OS/session | Historical beta.1/W6.5 evidence: Omarchy 4.6.3 / Arch Linux `x86_64`, Hyprland on Intel i915 |
| Python / PySide6 / Qt | Python 3.14.10, PySide6/Qt 6.12.1 |
| Layer Shell Qt | layer-shell-qt 6.8.3 (W6.5/Omarchy); layer-shell-qt 6.8.4 (clean Arch container) (`libLayerShellQtInterface.so.6`) |
| Graphics in isolation | Mesa 26.3.1 `llvmpipe`, OpenGL 4.6 (software, earlier isolated checks); Mesa 26.3.3 `llvmpipe` via Xvfb/xcb, OpenGL window API (clean Arch container) |
| Nested compositor checks | Historical evidence: Hyprland 0.57.2 / Aquamarine 0.16.0, Sway 1.12, Niri 26.04, with `renderD128` where applicable |
| Core | Historical beta.1 evidence: `v0.1.3` (`342db601c44a591bc9317e9e8f745d26db7d3727`); public beta.2 pin: `v0.1.5` (`b0f9228a10c15879c3fe5f92e7ddf21a30913277`); stable 0.1.0 pin: `v0.1.6` (`155ed0278b6289bfc83183378c2a1c4f5e9f75db`), 27 runtime files |

## Historical public beta.2 Core v0.1.5 verification details (isolated)

The beta.2 release pins stable Core `v0.1.5`
(`b0f9228a10c15879c3fe5f92e7ddf21a30913277`): `core.lock` records all 27 runtime
files with Git mode, size and SHA-256; `runtime.txt`, both shader binaries,
public interfaces and license/attribution files are unchanged from `v0.1.4`,
while `Aurora.qml` and `scripts/quotes.py` changed (`User-Agent` is
`Coinpaper-Core/0.1.5`). Core 0.1.5 restores crisp edges on both sides of the
Aurora fill and keeps the latest-price halo; the two EdgeFade Canvas items,
`Screen.devicePixelRatio` snapping and the fractional seam are gone. Independent
Core 0.1.5 verification checked the nested Hyprland 175% -> 100% -> 175%
sequence: deviation at the former strip boundaries was 0 on both 175% passes
and up to 0.5 at the left boundary at 100%, with no visible seam in any case;
this was a nested virtual output, not physical DRM. A supplementary beta.2
nested Hyprland first-frame check at 175% (1344×756) showed crisp edges and
halo; the repeat scale-transition trial was invalid and is not counted. Physical
175% was not verified for beta.2. Engine checks cover all five scene switches,
pause/resume, pause color snap and the single crisp Aurora Shape fill without
EdgeFade Canvas/DPR helpers. No new hardware 4K CPU/DRM measurement for Core
0.1.5 is available; removing the Canvas is expected to reduce the 0.1.4 Aurora
overhead, but this remains unconfirmed by hardware measurement.

## Historical beta.1 build verification (commit 07d1a36, Core v0.1.3)

The `0.1.0-beta.1` build from commit `07d1a36` (Core `v0.1.3`, including the
settings-window fix `5249824`) was verified by:

- **Active Omarchy/Hyprland:** eDP-1 1920×1080 at 125%, one screen, separate
  profile; real BTC/USD 24H quote, Aurora, tray, language switch from automatic
  to Russian, Close/Cancel button states, absence of a false monitor override,
  pause/resume, quit and return of the wallpaper.
- **Clean Arch `x86_64` container:** rootless Podman, Python 3.14.10, Qt/PySide6
  6.12.1, Layer Shell Qt 6.8.4, Mesa 26.3.3 llvmpipe via Xvfb/xcb, window API
  OpenGL; clean installation, update from `0.1.0-alpha.2` preserving settings,
  uninstallation and preflight refusal without
  `libLayerShellQtInterface.so.6`. This is not a live Wayland session in the
  container; live output was checked separately in the active Hyprland profile.
- **Release checks:** reproducible build, manifest/SHA-256/Core provenance and
  isolated clean install/update/rollback/uninstall. These beta.1 results are
  historical and do not qualify beta.2; current beta.2 verification is recorded
  above, and no beta.2 hardware checks were performed for Sway, Niri or 4K.

## W6.5 hardware and runtime verification (separate historical basis)

The W6.5 installed candidate was built from `a38d462` (`0.1.0-alpha.2`, Core
`v0.1.3`); stands were built from W6.5.1 `bc01b66` (`w6.5-live-1`). These runs
predate the settings-window fix `5249824` and remain a separate historical
basis, not verification of the `07d1a36` build.

- **M1 — installed candidate on Hyprland/Omarchy (physical active session).**
  Aurora BTC/USD 24H with a real quote, graph, glow motion and tray; settings
  window opened via IPC, language changed to `en` and confirmed after reopening;
  pause/resume verified; after `quit` the layer disappeared and the owner
  confirmed return of Coinpaper Live. The `hyprctl -j layers` snapshot showed
  `coinpaper-live` and `coinpaper-wayland-eDP-1` together on the same `bottom`
  level; this is the documented one-live-engine coexistence limitation, not a
  guarantee of conflict-free simultaneous operation. Visibility was confirmed
  visually by the owner; no external screenshots were saved.
- **M2 — stand on nested Hyprland 0.57.2 (175%).** The `w6.5-live-1` stand
  created its own surfaces with the fixed offline fixture; nested output
  `WAYLAND-1` (1344×756) was changed with `hl.monitor` and reload to scale
  1.75. Compose scale 1.75, Qt DPR 2.0, logical engine/surface size 768×432,
  frame 1344×756, `output_scale == 1.0`, motion 1.96–2.48% and Hyprland
  layer-order visibility PASS (`visibility_confirmed=true`); the owner
  confirmed no clipping or double scaling. Result PASS, exit code 0,
  `complete=false` (targeted check only); restored to 100%, layers empty,
  profile hashes matched. This is a **nested synthetic output**, not a
  physical DRM monitor test.
- **M3 — autostart on nested Hyprland.** The installed candidate added only
  the managed Lua block (`sha256=df20e285...`), preserved user lines; after a
  nested Hyprland restart with a fresh `XDG_RUNTIME_DIR`, one process and the
  `coinpaper-wayland-WAYLAND-1` layer started automatically with
  `ready`/`has_quote=true`. Disabling restored `hyprland.lua` byte-for-byte
  (`e33fd57c...`); the third restart had no layer, process or socket, and the
  candidate was uninstalled cleanly. This validates nested-compositor
  restarts, not a real display-manager login/reboot; no visual confirmation
  after autostart was recorded.
- **M4 — installed candidate on nested Sway 1.12.** The owner confirmed
  Aurora/real quote/graph, motion, no distortion, input check (terminal
  output not saved separately), Blueprint and Aurora settings applied with
  `displayed_scene`/`has_quote` status, pause/resume and quit with wallpaper
  disappearing inside Sway. Sway was started with `--no-tray`; `live_check`
  does not support Sway and Sway IPC has no layer-surface inventory, so there
  are no Sway visibility automation results or screenshots. The settings
  window UX issue found here led to fix `5249824`.
- **M5 — stand on nested Niri 26.04 (winit/experimental).** Only the
  `w6.5-live-1` stand with fixed fixture was run, not the installed
  application. First `--duration 90` run: PASS, code 0, `complete=false`; after
  unlock the owner saw an empty window. Second `--duration 600` run was
  stopped early (`interrupted=true`) for visual confirmation; PASS, code 0,
  `complete=false`; the owner confirmed Aurora, graph and glow motion;
  `input-check` PASS; layer `coinpaper-w3-live-niri-winit` on `Bottom` was
  present during the runs and layers were empty before/after; resource release
  PASS; profile hashes matched. Automatic visibility in `live_check` for Niri
  is **`UNVERIFIED`** (`visibility_confirmed=false`;
  `visibility_unverified_observed=true`) because Niri layer order/geometry are
  not queried and external screenshots were disabled. The first empty-window
  observation was not root-caused, and the run is a nested winit output, not
  a physical DRM monitor.
- **W6.5.1 kit integrity.** Stands `w6.5-live-1` were checked for Core
  `v0.1.3`, manifests, SHA-256, `core.lock` and Git objects; historical W3
  kits stay on Core `v0.1.0` and were verified unchanged.

Earlier hardware history still matters as background, not as re-verification
of the beta.1 artifact: W3.1 on Core `v0.1.0` covered two physical displays,
HDMI reconnect, 125/150/200%, sleep/wake and layer order; W5.8/alpha1-01 on
Core `v0.1.1` and the Core `v0.1.2` hardware check covered independent
scenes/assets/periods, real quotes, tray, compact settings, paused-monitor
settings and Landscape 4K IPC. Those runs used earlier artifacts.

## Binary kit requirements

The prebuilt binary kit targets Linux `x86_64`. Its native Layer Shell helper
requires the system `libQt6Core.so.6` to export the versioned symbol
`Qt_6.12` (Qt 6.12 ABI) and requires `libLayerShellQtInterface.so.6`.
W5.5 preflight rejects an incompatible system before changing files. Core
`v0.1.6` imports `QtQuick.Shapes` and `QtQuick.Effects`; Qt >= 6.5 is needed
for the latter, and LayerShellQt >= 6.6 is required by the helper calls.
GNOME Workstation and compositors without `wlr-layer-shell` are outside this
adapter.

## Remaining limitations

- **0.1.0 hardware verification and remaining limits:** checks were performed
  on separate builds and must not be attributed to one archive. `5303e17`:
  update from beta.3, two physical monitors 1920×1080 at 125% and 3840×2160 at
  200% with different settings, disconnect/reconnect, sleep/wake, all five
  scenes, pause, settings, tray, exit, uninstall and restoration of the
  previous wallpaper (functional 4K check only). `38a2d44`: two consecutive
  successful autostart logins, tray registration, no Python cache, successful
  autostart disable and control third login. `e43ba6f`: installed-version
  update, approved brand icon, first and repeated Omarchy menu launches, no
  duplicate process or icon. Remaining limits: Sway and Niri have no physical
  hardware verification for 0.1.0; physical 175% was not hardware-verified for
  0.1.0; the functional 4K check is not a CPU/DRM load measurement and no 4K
  CPU/DRM performance measurements for Core 0.1.6 are available. The historical
  beta.3 hardware check (Core `v0.1.6`, `aa9ba4f`) covered only
  Omarchy/Hyprland eDP-1 1920×1080 at 125%: nighttime Landscape, tray,
  pause/resume, exit, wallpaper return and uninstall preserving settings/cache,
  and remains evidence for beta.3 only.
- Public beta.2 `0.1.0-beta.2` hardware verification (Core `v0.1.5`) covers Omarchy/Hyprland on the
  laptop eDP-1 1920×1080 at 125% and 187.5% with a real BTC/USD 24H quote, all
  five scenes, tray/settings, pause/resume, clean quit and wallpaper return,
  plus an isolated-profile update from public beta.1. Physical 175% was not
  verified (only 125% and 187.5% were tested), and Sway, Niri and 4K were not
  hardware-verified for beta.2; these results do not qualify 0.1.0.
- The supplementary beta.2 nested Hyprland 175% first-frame check (1344×756)
  showed crisp edges and halo; the repeat scale-transition trial was invalid
  and is not counted. Nested sessions are not physical DRM. The functional 4K
  check on `5303e17` is not a CPU/DRM load measurement; no new hardware 4K
  CPU/DRM performance measurement for Core 0.1.5 or 0.1.6 is available.
  Removing EdgeFade Canvas is expected to reduce the 0.1.4 Aurora overhead,
  but this is not hardware-confirmed by load measurements.
- Historical beta.1/W6.5 hardware results in this matrix (beta.1 build
  `07d1a36`, W6.5 M1–M5, clean Arch container, earlier W3/W5 runs) were
  collected on Core `v0.1.3`/earlier artifacts and do not qualify beta.2, beta.3 or 0.1.0 for
  Sway, Niri, 4K or other physical scenarios. They remain valid only for their
  documented artifacts and scopes.
- Use one live wallpaper engine per screen. Simultaneous Coinpaper Wayland and
  Coinpaper Live/Omarchy or other `bottom`/`top`/`overlay` wallpaper services
  may overlap; no automatic stop or reconfiguration of foreign services is
  performed.
- Niri is experimental: historical beta.1 evidence is stand-only, fixed fixture,
  automatic visibility `UNVERIFIED`/visual confirmation only, first-run
  empty-window observation unresolved, `complete=false`; no installed-app,
  settings/tray/autostart, physical DRM/hotplug/sleep verification. No physical
  Niri hardware verification exists for beta.2, beta.3 or 0.1.0.
- Sway is preliminary: historical beta.1 evidence is nested runtime only; no
  physical DRM/KMS, hotplug, sleep, tray, real login-autostart or automatic
  layer visibility; M4 input and visual results are owner attestations without
  saved terminal output or screenshots. No physical Sway hardware
  verification exists for beta.2, beta.3 or 0.1.0.
- Hyprland beta.1 evidence has limits: the beta.1 build was checked in an
  active Omarchy/Hyprland profile on eDP-1 at 125% (single screen); 175% was
  tested on nested Hyprland, not physical DRM, and real display-manager
  login/reboot autostart and physical dual-monitor reconnect/sleep were not
  re-run on the beta.1 build. Beta.2 physical verification used eDP-1 at 125%
  and 187.5% with all five scenes, tray, settings, pause/resume and clean quit;
  it did not verify physical 175%, real login/reboot autostart, dual-monitor
  reconnect/sleep or long-duration soak. The beta.3 check added a 125%
  eDP-1 night Landscape, tray, pause/resume, exit, wallpaper return and
  isolated uninstall. The 0.1.0 checks on builds `5303e17`, `38a2d44` and
  `e43ba6f` are recorded above and covered dual monitors, reconnect,
  sleep/wake, real login autostart and menu/icon launch; physical 175% and
  Sway/Niri remain unverified for 0.1.0.
- M2/M5 are targeted `complete=false` runs; owner visual confirmation does not
  equal `visibility_confirmed` where automated visibility is unavailable.
- Fedora 45 and openSUSE Tumbleweed are deferred to separate checks; stock
  Fedora 44, Debian 13, Ubuntu 24.04/26.04, GNOME Workstation, ARM64 and mixed
  pip PySide6/system LayerShellQt setups are unsupported by this binary kit.
- Long-duration GPU/thermal/battery soak and real long network degradation
  were not repeated in W6.5 (W6.1/W6.2 isolated baselines remain); cumulative
  transparency, Niri `Request::Layers` diagnostics and third-party service
  detectors are not implemented.
- The beta.1 build from `07d1a36` was verified by the active Hyprland/Omarchy
  and clean Arch container checks above, plus isolated build/provenance and
  install/update-from-alpha.2/rollback/uninstall checks. The clean Arch
  container uses software OpenGL via Xvfb/xcb and is not a live Wayland
  session. These are historical beta.1 results, not beta.2, beta.3 or 0.1.0 qualification.

See [README.md](README.md) for the full W1–W6 history and
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for dependency notices.
