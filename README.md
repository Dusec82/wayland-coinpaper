# Coinpaper Wayland

[По-русски](README.ru.md) · Design and milestones (PLAN.md, in repository) · [Quick start](QUICKSTART.md) · [Compatibility](COMPATIBILITY.md) · [Changelog](CHANGELOG.md) · [Release notes](RELEASE_NOTES.md)

**Development builds.** The published 0.1.0 ZIP is x86_64 only. The experimental
universal ZIP selects its x86_64 or aarch64 helper automatically. It still needs
compatible system libraries. See [test coverage and prerequisites](COMPATIBILITY.md#universal-kit).
CI artifacts may carry the release filename. Use the published release and its
matching checksum for normal installation.

**Release `0.1.0` is built on stable Core `v0.1.6` (`155ed0278b6289bfc83183378c2a1c4f5e9f75db`). Target support matrix: Hyprland — stable support, Sway — preliminary support, Niri — experimental support. The public beta.3 tag `v0.1.0-beta.3` (`084f8b3`) and earlier beta releases remain unchanged; their hardware verification is preserved as historical evidence below.**

Live wallpapers for Hyprland, Sway and Niri. The `0.1.0` stable release
builds on public beta.3 (`084f8b3`) with the same stable Core `v0.1.6`; it
keeps all beta.3 features and fixes, adds the XDG application-menu entry and
fixes late tray availability and autostart bytecode leaks. No new wallpaper
scenes or Core runtime features were added. It retains the W6.4.1 Hyprland
visibility fixes and the settings-window fix `5249824`. Core, `core.lock` and
the earlier alpha/beta archives remain unchanged.

## 0.1.0 release

- **Version:** `0.1.0` in the package and installation kit; the archive is
  `coinpaper-wayland-install-0.1.0.zip` with a separate `.sha256` and root
  `coinpaper-wayland-0.1.0/`.
- **Core:** stable `v0.1.6`, commit
  `155ed0278b6289bfc83183378c2a1c4f5e9f75db`, unchanged from public beta.3;
  `core.lock` records all 27 runtime files with Git mode, size and SHA-256.
  Relative to `v0.1.5` only `Landscape.js`, `Sky.js` and `scripts/quotes.py`
  changed (`User-Agent: Coinpaper-Core/0.1.6`); the runtime list, both shader
  binaries, QML files, public interfaces and license/attribution files are
  unchanged. Core 0.1.6 improves the Landscape night scene: moonlit rock faces
  stand out more clearly against distant slopes and mist; at twilight the
  contrast follows the balance of sunlight and moonlight; and clouds softly dim
  the part of the Moon they cover. Aurora, Blueprint, Terminal and Zen are
  unchanged. Core and `core.lock` were not modified for 0.1.0.
- **Target support matrix:** **Hyprland — stable support** (primary compositor;
  Omarchy/Arch Linux `x86_64` with the tested Qt/PySide6 6.12 and
  LayerShellQt stack). **Sway — preliminary support** (nested runtime evidence
  only; no physical DRM/KMS, autostart, sleep or automatic visibility
  qualification). **Niri — experimental support** (fixed-fixture stand only;
  installed application and automatic visibility are not verified). Fedora 45
  and openSUSE Tumbleweed remain deferred; stock Fedora 44, Debian 13, Ubuntu
  24.04/26.04, GNOME Workstation, ARM64 and mixed pip PySide6/system
  LayerShellQt setups are not supported by this binary kit. See
  [COMPATIBILITY.md](COMPATIBILITY.md) for evidence boundaries.
- **Application menu entry:** the kit installs and updates an XDG desktop
  entry at `$XDG_DATA_HOME/applications/coinpaper-wayland.desktop` (or
  `~/.local/share/applications/coinpaper-wayland.desktop` when
  `XDG_DATA_HOME` is unset or relative) with English/Russian descriptions,
  `Terminal=false` and `Icon=coinpaper-wayland`, compatible with application
  launchers in Hyprland, Sway and Niri. Launching it runs `open-settings`: when
  Coinpaper Wayland is stopped it starts the wallpaper and opens settings;
  when an instance is already running it opens that instance's settings
  without starting a second process. `Exec` invokes `/usr/bin/setsid --` with
  the absolute launcher path escaped per Desktop Entry string/Exec rules
  (falling back to `/usr/bin/env -C` when `setsid` is unavailable), supporting
  spaces, `%`, `$`, quotes, backslashes and `=` without shell
  interpretation. Both modern Exec formats (`setsid --` and the `env -C`
  fallback) are recognized regardless of current `setsid` availability, and
  desktop files from earlier 2623f75 and 626870a installations are recognized
  during update and removal. Autostart at login still runs `run` without
  opening settings, and existing CLI commands keep their behavior. The kit
  includes the approved Coinpaper brand SVG icon `coinpaper-wayland.svg`
  (installed at `$XDG_DATA_HOME/icons/hicolor/scalable/apps/coinpaper-wayland.svg`,
  referenced by `Icon=coinpaper-wayland`). Update replaces the owned
  desktop/icon files and uninstall removes only unchanged files owned by the
  application; user-modified or foreign files are preserved, and installations
  from earlier kits without the icon are recognized during update/removal.
- **Verification:** Core provenance/export for all 27 files and unchanged W3
  `v0.1.0` compatibility passed; the full isolated test-suite run of the final
  build `e43ba6f` passed (188 tests, all successful, software/offscreen
  backend), including all five scene switches, pause/resume, pause color snap,
  crisp-fill Aurora regression, late tray/autostart, desktop entry and approved
  brand icon, real `gio launch` paths in both modern Exec formats, `setsid`
  availability transitions and rollback. The 0.1.0 installation kit is
  deterministic and passes `check-release-kit.py`; clean install, update from
  published beta.3 with settings preserved and subsequent uninstall were
  verified in isolated temporary directories. Docs links, shell syntax and
  EN/RU parity passed.
- **Hardware verification (0.1.0, grouped by tested build):** the checks must
  not be attributed to a single archive. `5303e17`: update from beta.3; two
  physical monitors (1920×1080 at 125% and 3840×2160 at 200%) with different
  per-monitor settings; disconnect/reconnect; sleep/wake; all five scenes;
  pause; settings; tray; exit; uninstall and restoration of the previous
  wallpaper. This includes a functional 4K check, but no CPU/DRM
  performance/load measurements at 4K were taken. `38a2d44`: two consecutive
  successful logins with autostart; tray registration; no Python cache;
  successful autostart disable and a control third login. `e43ba6f`: update of
  an installed version; approved brand icon; first and repeated launches from
  the Omarchy application menu; no duplicate process or icon. Remaining limits:
  Sway and Niri have no physical hardware verification for 0.1.0; physical 175%
  hardware verification was not performed for 0.1.0; 4K was verified
  functionally only, and CPU/DRM performance measurements at 4K are not
  available for Core 0.1.6. Historical beta.3/beta.2/beta.1 checks below remain
  evidence for their own artifacts, not 0.1.0 qualification.

Release artifacts are built in a separate ignored directory:

```sh
python3 -B tools/build-install-kit.py --output-dir dist/0.1.0
python3 -B tools/check-release-kit.py \
  --archive dist/0.1.0/coinpaper-wayland-install-0.1.0.zip
```

## Historical public release 0.1.0-beta.3 (Core v0.1.6)

- **Version and Core:** public beta.3 (`084f8b3`, tag `v0.1.0-beta.3`) shipped
  archive `coinpaper-wayland-install-0.1.0-beta.3.zip` with root
  `coinpaper-wayland-0.1.0-beta.3/` and stable Core `v0.1.6`
  (`155ed0278b6289bfc83183378c2a1c4f5e9f75db`); relative to `v0.1.5` only
  `Landscape.js`, `Sky.js` and `scripts/quotes.py` changed (`User-Agent:
  Coinpaper-Core/0.1.6`). The 27-file runtime list, shader binaries, QML files,
  public interfaces and licenses/attribution were unchanged.
- **Verification:** Core provenance/export, W3 `v0.1.0`, engine loading and all
  five scene switches, pause/resume, pause color snap, crisp Aurora regression
  and a moonlit-night Landscape probe passed; one full isolated test-suite run
  passed (170 tests). The beta.3 kit was deterministic and verified by
  `check-release-kit.py`; clean install, update from public beta.2 and
  uninstall were verified in isolated temporary directories.
- **Hardware check (29 December 2026):** beta.3 (`aa9ba4f`, release commit
  `084f8b3` changed documents only; public archive SHA-256 starts
  `5b48f1be...`) passed a live check on Omarchy/Hyprland in an isolated profile
  on eDP-1 at 1920×1080 and 125% scale: nighttime Landscape (Moscow, BTC/USD
  24H), tray icon, pause, resume, clean exit, restoration of the previous
  wallpaper and uninstall preserving settings and quote cache. It did not
  cover Sway, Niri, 175% scaling, 4K, two monitors, reconnect, sleep, real
  login autostart or all five scenes/settings on beta.3; no 4K CPU/DRM
  measurements were taken.

## Historical public release 0.1.0-beta.2 (Core v0.1.5)


- **Version:** `0.1.0-beta.2` in the package and installation kit; the archive is
  `coinpaper-wayland-install-0.1.0-beta.2.zip` with a separate `.sha256` and
  root `coinpaper-wayland-0.1.0-beta.2/`.
- **Core:** stable `v0.1.5`, commit
  `b0f9228a10c15879c3fe5f92e7ddf21a30913277`; `core.lock` records all 27 runtime
  files with Git path, mode, size and SHA-256. Relative to Core `v0.1.4` only
  `Aurora.qml` and `scripts/quotes.py` changed (`User-Agent:
  Coinpaper-Core/0.1.5`); the runtime list, both shader binaries, public
  interfaces and license/attribution files are unchanged. Relative to beta.1
  (Core `v0.1.3`) beta.2 includes the Core 0.1.4 visual updates (endpoint halo,
  Blueprint HIGH/LOW labels clear of the reticle, Terminal current-price line,
  price scale and update highlight, Landscape Sun/Moon lighting, variable
  stars, earthshine and time-of-day beacon, revised typography and immediate
  chart color snap on pause) and Core 0.1.5's restored crisp Aurora fill edges.
  The two EdgeFade Canvas items and `Screen.devicePixelRatio` strip snapping are
  removed, eliminating the fractional-scale vertical seam; Zen is unchanged.
- **Isolation and Core checks:** Core provenance/export for all 27 files, all
  five scene switches, pause/resume, pause color snap, the crisp-fill Aurora
  regression test without EdgeFade Canvas/DPR helpers, one full isolated
  test-suite run, deterministic kit build/verification, and update from public
  beta.1 with settings preserved plus uninstall in isolation passed. Independent
  Core 0.1.5 verification confirmed the nested Hyprland 175% -> 100% -> 175%
  sequence: deviation at the former strip boundaries was 0 on both 175% passes
  and up to 0.5 at the left boundary at 100%, with no visible seam in any case.
  Core 0.1.5 removes the Canvas-based Aurora overhead measured in 0.1.4; no new
  hardware 4K CPU/DRM measurement is available.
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
  beta.2; historical results in this repository for those areas are
  beta.1/earlier-artifact evidence on Core `v0.1.3` and do not qualify beta.2.

## Historical beta.1 verification (Core v0.1.3, historical evidence, not beta.2/beta.3/0.1.0 qualification)

The public `0.1.0-beta.1` build from commit `07d1a36` (release commit `09a7d1d`)
was built on Coinpaper Core `v0.1.3`
(`342db601c44a591bc9317e9e8f745d26db7d3727`) with the W6.4.1 Hyprland
visibility fixes and the settings-window fix `5249824`. Approved beta.1 scope:
Omarchy/Arch Linux `x86_64` — primary environment; Hyprland — primary
compositor; Sway — preliminary support; Niri — experimental support; Fedora 45
and openSUSE Tumbleweed — deferred until separate checks. Separate historical
W6.5 hardware/runtime basis (installed candidate `a38d462` and stands
`bc01b66`, not the `07d1a36` build): M1 installed application in active
Omarchy/Hyprland; M2 175% on a nested Hyprland 0.57.2 stand; M3 autostart across
nested Hyprland restarts; M4 installed application in nested Sway 1.12; M5 Niri
26.04 stand only. The `0.1.0-beta.1` build from `07d1a36` was additionally
verified in an active Omarchy/Hyprland session (eDP-1 1920×1080 at 125%, one
screen, separate profile) and in a clean Arch `x86_64` rootless Podman
container (software OpenGL via Xvfb/xcb, not a live Wayland session). See
[COMPATIBILITY.md](COMPATIBILITY.md) and [RELEASE_NOTES.md](RELEASE_NOTES.md)
for evidence boundaries: nested sessions are not physical DRM, Niri is
stand-only with `UNVERIFIED` automatic visibility and no installed-app check,
and physical Sway/Niri, physical 175%, real login autostart, long GPU soak and
simultaneous wallpaper-service coexistence remain limitations.

## W1 offscreen prototype

The adapter-independent `RenderEngine` loads Core `Stage.qml` directly and receives the scene, normalized quote data, time, logical size and output scale. It exposes a Qt Quick render surface to display adapters and supports resize, pause, resume and release. The W1 `OffscreenAdapter` uses that surface only for the isolated check.

- Core source: Coinpaper Core tag `v0.1.6`, commit `155ed0278b6289bfc83183378c2a1c4f5e9f75db`. The check verifies the annotated tag, full commit, file composition and SHA-256 values against `core.lock`, including licenses and attribution, then exports the files listed in `runtime.txt` from Git objects into a temporary directory (see W5.1 below). Core files are not copied into this repository and are not edited.
- Data: deterministic offline BTC/USD 24H Coinbase fixture `fixtures/btc_24h.json` with time fixed at `2024-07-12T09:00:00Z`. No network, real wallpaper or Layer Shell code is used.
- Scenes are not duplicated: Aurora, its shaders and market parsing come from the exported Core.

### Reproducible check

Requirements: Git, Python 3 with PySide6/Qt Quick 6.12.1, `xvfb-run` and Mesa software OpenGL. From the repository root:

```sh
./tools/check-w1.sh
```

The wrapper runs the check in a private Xvfb display with `QT_QPA_PLATFORM=xcb`, `QSG_RHI_BACKEND=opengl` and `LIBGL_ALWAYS_SOFTWARE=1`. By default Core is read from `../coinpaper-core`; override the path with `./tools/check-w1.sh --core-repo /path/to/coinpaper-core`. On an already isolated OpenGL-capable system, `python3 -m coinpaper_wayland.check_w1` can be called directly.

The check verifies: scene loading without QML/shader messages; non-empty frames; motion at constant price; pause and resume; geometry and scale changes producing the expected output frame size; controlled time; and clean release. Animation comparisons exclude the top 30% (clock, symbol, price and change) and bottom 8% (exchange label), and allow a 4/255 per-channel render-noise floor.

### Verified conditions and limitations

Verified on this machine in the sandbox: Qt 6.12.1, Qt Quick `GraphicsApi.OpenGL` via `xcb` in Xvfb, OpenGL 4.6 Compatibility Profile on Mesa 26.3.1 `llvmpipe` (software, 256-bit). Plain `QT_QPA_PLATFORM=offscreen` selects the Qt Quick Software backend, where `ShaderEffect` animation is not rendered, so the check rejects it. W1 uses a synthetic scene transform for scale; W2 covers isolated Wayland output scaling. Physical GPU rendering, a live desktop session, a compositor matrix and a GNOME adapter remain for later stages and the separate GNOME evaluation.

## W2 Layer Shell output

The `LayerShellAdapter` attaches the unchanged `RenderEngine` surface to the lower Wayland wallpaper layer (`bottom`) through a small native LayerShellQt helper. The helper maps the `QQuickView` window with:

- layer `bottom` (level 1 in `wlr-layer-shell`), anchors on all four edges and exclusive zone `-1`;
- keyboard interactivity `none` and `activateOnShow` disabled;
- `Qt::WindowTransparentForInput`, which makes Qt Wayland send an empty `wl_surface` input region (click-through);
- engine logical size synchronized to the screen while Qt applies the output device pixel ratio; the engine receives scale `1.0` to avoid double scaling.

The helper is built explicitly from `coinpaper_wayland/native/layershell_helper.cpp` into the ignored `.local/coinpaper-wayland/` directory using `g++`, `pkg-config`, Qt 6 development headers and `layer-shell-qt`. No system packages are modified. The interactive adapter never runs the compiler: packaging, W3 kits and check harnesses prepare it in advance with `python3 -m coinpaper_wayland.prepare_helper` (or `prepare_helper --check`) before entering the Qt GUI path. Missing `pkg-config`, compiler, headers/library or build failures produce a clear error before the GUI starts.

The `bottom` level is intentional. `wlr-layer-shell` orders levels as `background` < `bottom` < `top` < `overlay`, so the wallpaper stays above the system background (`omarchy-background` on `background`) regardless of surface creation order within one level, while remaining below normal windows. This is the architectural fix for the W3.1 defect: after a monitor reconnect, a background surface created later by another application appeared above Coinpaper on the `background` level. The `bottom` layer reserves no work area (`exclusive_zone = -1`), takes no input or focus, and is part of the standard protocol supported by Hyprland, Sway and Niri; the engine, Core and the boundary for a future GNOME Shell adapter are unchanged.

### Reproducible W2 check

Requirements: the W1 requirements plus `sway`, `swaymsg`, `grim`, `foot`, `wtype`, `xvfb-run`, `g++`, `pkg-config`, Qt 6 and `layer-shell-qt` development files. From the repository root:

```sh
./tools/check-w2.sh
```

The check creates a private temporary `XDG_RUNTIME_DIR` and isolated config/cache/data directories, starts one headless Sway (`WLR_BACKENDS=headless`, `WLR_RENDERER=pixman`) with a single `1280x720` output at scale `2` (logical `640x360`), connects Qt through `QT_QPA_PLATFORM=wayland` and software OpenGL, and stops Sway and probes on exit. It verifies:

- the same Aurora/BTC/24H fixture and unchanged `engine.py` (SHA-256 compared between adapters) through the Layer Shell adapter;
- a focused `foot` window keeps focus and receives `wtype` keyboard input while the layer is mapped;
- bottom layer `1`, anchors `15`, exclusive zone `-1`, keyboard interactivity `none` and an empty `wl_surface` input region in the Wayland protocol log;
- non-empty frames, motion at constant price, pause and resume, and clean release;
- runtime output resolution and scale changes without double scaling;
- destruction of the layer and `wl_surface`, actual `QQuickView` destruction after deferred deletion, and return to the isolated background;
- an abrupt child-process exit removes its layer and restores the baseline;
- the isolated Sway background config sentinel is unchanged;
- comparison of movement/pause/resume metrics and frame sizes with the offscreen adapter, run in a separate `xvfb-run` child process.

Core is read from `../coinpaper-core` by default; override it with `./tools/check-w2.sh --core-repo /path/to/coinpaper-core`.

### W2 verified conditions and limitations

Verified in the sandbox: Qt 6.12.1, Qt Quick `GraphicsApi.OpenGL` on Wayland via isolated Sway 1.12 headless/pixman, Mesa `llvmpipe` software rendering, output `1280x720 @2` (`640x360` logical), runtime changes to `960x540 @2` and `960x540 @1`. The headless Sway session has no `swaybg` and no real desktop wallpaper setting; preservation is checked by an unchanged isolated config sentinel and restored baseline. Pointer click-through is verified by the empty Wayland input region; the headless seat has no physical pointer device, so physical pointer injection was not tested. Hyprland, Niri, physical monitors/GPU, a live desktop session and GNOME Shell are not tested; W3 Sway checks are described below.

## W3 scaling, monitors and coexistence

`LayerShellAdapter` now tracks a per-screen `geometryChanged` subscription, switches that subscription when the Qt window's screen changes, and disconnects screen and window signals on `close()`. It accepts an explicit `screen` for per-output adapters, exposes `closed` and `dismissed`, and asks LayerShellQt to close on compositor dismissal. A Wayland layer surface is bound to one compositor output, so hotplug reconnection is handled by releasing a dismissed adapter/engine and creating a new adapter for the new `QScreen`.

### Reproducible W3 check (Sway)

Requirements: the W2 requirements (`sway`, `swaymsg`, `grim`, `g++`, `pkg-config`, Qt 6 and `layer-shell-qt`; `xvfb-run`, `foot` and `wtype` are not needed). From the repository root:

```sh
./tools/check-w3.sh
```

The check uses an isolated headless Sway (`pixman`) with a private runtime/config/cache/data directory and verifies:

- coexistence with a `background` layer service in both orders: Aurora on `bottom` stays above the previous wallpaper even when the background service is created after Aurora; the previous wallpaper is restored after Aurora exits, and the baseline returns after the previous service exits;
- fractional scaling at 125% (`1280x720 -> 1024x576`), 150% (`1920x1080 -> 1280x720`) and 175% (`1680x840 -> 960x480`), including animation motion at 125%;
- mixed scales and independent per-screen settings: Aurora at 125% and Zen at 150% on two simultaneous outputs, with pausing the second screen leaving the first animating;
- disconnecting the second output: the layer is dismissed, `QQuickView` is destroyed, the screen subscription is cleared and the primary output stays intact;
- reconnecting a new output at 175% and changing its scale to 150%, with the new adapter bound to the new `QScreen` and synchronized to logical geometry;
- removing the primary screen: the default adapter rebinds its `geometryChanged` subscription to the surviving screen and releases cleanly;
- simulated sleep/return with a Sway output `power off`/`power on` cycle plus engine pause/resume, restoring the frame and resuming motion;
- unchanged isolated Sway background config sentinel and no Qt/QML messages.

### W3 verified conditions and limitations

Verified in the sandbox: Sway 1.12 headless/pixman, Qt 6.12.1 Wayland/OpenGL (`llvmpipe`). With fractional Sway scales 1.25, 1.5 and 1.75, Qt 6.12 reports `QScreen.devicePixelRatio() == 2.0` while the Sway logical rect is `physical / scale`; the adapter keeps engine `output_scale == 1.0` and the captured compositor frame equals the physical output mode, avoiding double scaling.

In the isolated Sway sandbox Hyprland and Niri are not exercised: Niri is not installed and isolated Hyprland starts fail with `CBackend::create() failed!` because Aquamarine needs a DRM/GBM allocator or a dmabuf-capable parent, while the sandbox has no `/dev/dri`. Hyprland hardware verification was completed separately and accepted in W3.1 (HDMI reconnect, two monitors, 125/150/200% scaling, sleep/wake); Niri and 175% scaling on Hyprland remain unverified limitations. The active desktop session was not used by the checks. Coexistence was tested against an isolated synthetic background layer service, not a real `swaybg`/`hyprpaper`/`swww` daemon (none are installed). Physical GPU, real system suspend/VRAM loss and W4–W5 remain outside this prototype's checks.

## W3.1 layer-order fix after reconnect

During hardware verification of kit w3-live-3 (`20e6386`) in Hyprland, after HDMI-A-1 was disconnected and reconnected the internal Qt frame contained the chart, but the screen showed static Aurora: `omarchy-background`, created later on the same `background` level, was drawn above Coinpaper. The internal `grabWindow()` capture could not see this and incorrectly reported PASS.

Fix:

- the adapter and native helper use the `bottom` level (`LayerShellQt::Window::LayerBottom`), matching Coinpaper Omarchy (`WlrLayer.Bottom`); background surface creation order no longer affects wallpaper visibility, and the engine and Core are unchanged;
- the live check separates internal rendering (`grabWindow`) from actual visibility: `render`/`render:motion` verify the in-process frame and animation, while `visibility` verifies compositor visibility;
- on Hyprland layers are read with `hyprctl -j layers`; the own surface is excluded from occluder candidates, and geometry, coordinates, sizes and alpha are validated against the monitor's global logical rectangle from `hyprctl -j monitors` (layer geometry is in global logical coordinates; if the monitor rectangle cannot be determined unambiguously, the check returns `UNVERIFIED`). The own surface must have complete geometry and non-transparent alpha (`alpha > 0.01`), otherwise it does not confirm visibility and yields `UNVERIFIED`. FAIL `visibility` is reserved for a confirmed opaque full-output upper-layer cover (or external visual evidence); same-level order never proves full occlusion and is reported as a potential conflict, partial/translucent upper covers are confirmed partial overlaps without FAIL, transparent surfaces are ignored, and missing/invalid data yields an explicit `UNVERIFIED` status that is not counted as PASS;
- external `grim` captures remain opt-in via `--external-screenshots`; when enabled, they additionally confirm actual visibility and animation;
- full hardware acceptance (`--require-full`, `complete`) requires confirmed visibility (`visibility_confirmed`) and is not granted from `grabWindow()` alone.

Verified in isolation: unit tests and the isolated Sway check (`tools/check-w3.sh`, including a background created after Aurora) passed. Hyprland hardware verification (HDMI reconnect, dual monitors, 125/150/200% scaling, sleep/wake) was accepted separately in W3.1; Niri and 175% scaling on Hyprland remain unverified limitations.

## W4.1 all Core scenes and per-screen selection

The renderer pins stable Coinpaper Core `v0.1.6` (`155ed0278b6289bfc83183378c2a1c4f5e9f75db`). The 27-file runtime list is unchanged from `v0.1.0`. Relative to `v0.1.5`, only `Landscape.js`, `Sky.js` and `scripts/quotes.py` changed (`User-Agent: Coinpaper-Core/0.1.6`); the shader binaries, QML files and public interfaces are unchanged. Core 0.1.6 improves the Landscape night scene: moonlit rock faces stand out against distant slopes and mist, twilight contrast follows the balance of sunlight and moonlight, and clouds softly dim the part of the Moon they cover (Aurora, Blueprint, Terminal and Zen are unchanged). Earlier v0.1.5 capabilities remain: crisp Aurora fill edges and latest-price halo with EdgeFade Canvas/DPR snapping removed; earlier v0.1.4 capabilities: Blueprint reticle-aware HIGH/LOW labels, Terminal current-price line/price scale/update highlight, Landscape Sun/Moon lighting, variable stars, earthshine and time-of-day beacon, revised typography and immediate chart color snap on pause (Zen unchanged); earlier v0.1.3 capabilities: the system-clock hint and mirrored Landscape sky for cities south of the equator; earlier v0.1.2 capabilities: scaling Landscape cloud geometry directly and sampling sky position/lighting at most every five seconds except on clock rollback, reducing repeated full-screen Landscape repaints at high host tick rates. The quotes client identifies itself as `Coinpaper-Core/0.1.6`. Earlier v0.1.1 capabilities also remain: an adjustable exchange label margin, recovery after long breaks in 24H history, the five-minute volume threshold in both Python and QML, and timestamp warnings more than 60 seconds ahead of the clock. The accepted W3 kits stay reproducible on Core `v0.1.0`: `tools/build-w3-kits.py` explicitly verifies and exports the `v0.1.0` tag and commit, and the live runner checks its manifest against that pin.

`RenderEngine` validates and switches all five Core scenes (`Aurora`, `Landscape`, `Zen`, `Terminal`, `Blueprint`) without duplicating scene code, passes the selected city record to `Stage.qml`, supports runtime `set_scene()` and `set_city()` changes on the same surface and stays independent of Layer Shell. `DisplaySession` (`coinpaper_wayland/session.py`) keeps an independent in-memory scene selection per screen name, creates one engine and adapter per screen through an injected adapter factory, switches scenes in place without recreating the engine or surface, releases adapter, engine and surface resources on disconnect, and restores the stored scene when the same output name returns during the session.

`fixtures/moscow.json` is the fixed offline city record (Moscow, `Dfb`) taken from Core's city data and used by Landscape.

### Reproducible W4.1 check

Requirements: `sway`, `swaymsg`, `grim`, `g++`, `pkg-config`, Qt 6 Wayland/OpenGL and Mesa software OpenGL. From the repository root:

```sh
./tools/check-w4.sh
```

The check starts a private headless Sway (`pixman`) with isolated runtime/config/cache/data directories, based on the W3 Sway stand, and verifies:

- Core `v0.1.6` annotated tag, full commit and runtime layout;
- all five scenes one after another in the same engine and adapter without recreation, with non-empty internal and compositor frames and destruction of the previous scene item after each switch;
- two virtual outputs with different scenes, independent switching (switching one output keeps the other scene and its motion), and resource release on each switch;
- disconnect and reconnect of the second output with the same name (`output disable`/`enable`): adapter/engine/surface resources are released, the selected scene is preserved and restored on reconnect, and the primary output is unaffected;
- clean final release of both monitors (QQuickView destruction, engine release, cleared signals, restored black baseline), unchanged isolated Sway configuration sentinel and no Qt/QML messages.

Core is read from `../coinpaper-core` by default; override it with `./tools/check-w4.sh --core-repo /path/to/coinpaper-core`.

### W4.1 verified conditions and limitations

Verified in the sandbox: Sway 1.12 headless/pixman, Qt 6.12.1 Wayland/OpenGL (`llvmpipe`), two `1280x720` scale `1.0` virtual outputs, deterministic BTC/USD 24H Coinbase fixture, fixed Moscow city record and fixed time `2024-07-12T09:00:00Z`. Unit tests cover scene validation, independent selections, in-place switching, reconnect restoration and resource release. Physical GPU, Niri, 175% scaling on Hyprland (Hyprland hardware results are in W3.1), the settings window, tray, autostart and the rest of W4–W5 are outside W4.1; quoted network data is covered by W4.2.

## W4.2 quotes, caching and data channels

`coinpaper_wayland/feeds.py` adds a data layer separate from `RenderEngine` and Layer Shell. `QuoteService` uses Core `scripts/quotes.py` from the exported runtime for all fetching, validation, five-minute volume failover, concurrency locks and atomic cache publication; the editor does not duplicate quote logic. The default cache directory follows XDG: `$XDG_CACHE_HOME/coinpaper-wayland` (or `~/.cache/coinpaper-wayland` when `XDG_CACHE_HOME` is unset or relative).

Each `(symbol, period)` pair owns one `QuoteChannel`. All subscribers (monitors and scenes) share that channel and its cache file; different pairs have independent channels and refresh threads. A channel reads the last validated cache snapshot immediately on subscription, then refreshes through a background worker every 60 seconds (configurable for tests). Network work runs in a subprocess driven by the channel thread, so the Qt graphic thread is never blocked. `QuoteService.poll()` delivers queued updates to subscribers on the caller thread; `DisplaySession.poll()` forwards it and applies the quote to the matching engine.

When a screen changes asset or period, `DisplaySession.select_asset()`, `select_period()` or `select_pair()` clears the old quote and rebinds the screen to the new shared channel. The previous subscription is removed, the channel is stopped (including an in-flight subprocess) when its last subscriber leaves, and queued responses from the old channel or old pair are ignored. Channel stop is non-blocking: the GUI thread only signals stop/terminate, while a background reaper joins the worker and escalates to kill after a short grace period. `QuoteService.close()` performs a bounded synchronous shutdown at orderly application exit (`shutdown_timeout`), escalating to kill and joining worker/reaper threads so no child processes or threads remain. Disconnecting a monitor unsubscribes it and releases unused channels while retaining per-screen selections for the session. Network failure keeps the last quote and graph; Core scene stale marking (`STALE DATA` after 15 minutes) remains active, and the next scheduled refresh after connectivity returns updates the quote automatically. The existing fixed-fixture mode (`DisplaySession(fixture=...)` without `feeds`) remains unchanged for W1–W4.1 checks.

Engine host pending state is explicit: when a new pair has no quote yet, the old graph is hidden under an opaque overlay (`LOADING QUOTES...` in English or `ЗАГРУЗКА КОТИРОВОК...` in Russian); failed refreshes switch it to `NO QUOTES AVAILABLE` / `НЕТ КОТИРОВОК` (or to `clock_skew` with the localized system-clock hint when Core exits with code 3), and `RenderEngine.state()` reports `data_state`, `clock_skew`, `clock_hint` and `has_quote` consistent with the rendered frame. The loading/unavailable messages and clock hint are localized (`LOADING QUOTES...` / `ЗАГРУЗКА КОТИРОВОК...`, `NO QUOTES AVAILABLE` / `НЕТ КОТИРОВОК`, `CHECK THE SYSTEM DATE AND TIME` / `ПРОВЕРЬТЕ ДАТУ И ВРЕМЯ НА КОМПЬЮТЕРЕ`), follow the settings language and update live when the language changes. Failures on a pair that already has a valid quote keep the graph and Core stale indication instead of showing the overlay. A cached pair applies synchronously during the switch without a loading flash; the next successful automatic refresh restores `ready` state after network connectivity returns. Exit code 3 does not modify cache files or the retry schedule.

When `time_ms` is omitted, `RenderEngine` and `DisplaySession` follow the current wall-clock time. `RenderEngine` owns the logical `now` value and updates it only on explicit `refresh_time()`/`set_data()`/`set_time()`; it has no internal timer so any host can supply time. `DisplaySession` owns one `QTimer` per auto-time session while screens are attached; its 250 ms tick calls the same `poll()` path (one wall-clock read and at most one refresh per screen, skipped when the time value is unchanged) and also delivers queued feed updates, so stale marking and quotes keep working during long offline periods without external `poll()` calls. Fixed sessions create no timer, and `set_time()` stops it. `RenderEngine.state()` is a pure read without clock side effects. `set_time()` or an explicit `time_ms` pins a fixed clock for deterministic tests. The W4.2 check prebuilds the Layer Shell helper before timing-sensitive startup assertions and verifies cached startup with the default clock.

### Reproducible W4.2 check

Requirements: the W4.1 requirements (`sway`, `swaymsg`, `grim`, `g++`, `pkg-config`, Qt 6 Wayland/OpenGL and Mesa software OpenGL) plus Python 3. Simulated exchange responses are produced by `tests/sim_quotes.py`, which loads Core `scripts/quotes.py` and replaces only `request_json` with deterministic Coinbase/Kraken/Bitstamp payloads and controllable outages/delays. From the repository root:

```sh
./tools/check-w4.2.sh
```

The check runs in isolated headless Sway with a private XDG cache/config/runtime directory and verifies:

- XDG cache directory and all 12 BTC/ETH/SOL × 1H/24H/7D/30D combinations, each rendered on the same engine/adapter/surface with valid cache files;
- startup without cache (no quote until first simulated fetch), then quote and cache creation;
- two monitors sharing one BTC/24H channel (one channel, one process per refresh, identical quote on both) and two monitors with independent channels (separate channel IDs and prices), with unused channel release on switch;
- network loss keeping the graph and last quote, stale marking after 15 minutes, and automatic refresh recovery without engine recreation;
- failover from Coinbase without recent volume to Kraken, from unavailable Coinbase/Kraken to Bitstamp, and return to Coinbase, all through Core logic;
- late delayed responses ignored after asset-only and period-only switches, including when another monitor keeps the old channel alive;
- startup with a saved cache showing the last valid quote before a delayed network reply, including with the default wall clock and no explicit `time_ms`;
- clean release of monitors, channels, QQuickViews and background processes, including terminating an in-flight process without damaging cache files, and all 12 cache files remaining valid;
- unchanged isolated Sway config sentinel and no Qt/QML messages.

Core is read from `../coinpaper-core` by default; override it with `./tools/check-w4.2.sh --core-repo /path/to/coinpaper-core`. Unit tests (`python3 -m unittest discover -s tests -v`) cover XDG path resolution, channel sharing/independence/release, corrupted-cache rejection and repair, and session callback filtering.

The focused automatic-clock regression check runs in an isolated Xvfb/OpenGL stand:

```sh
./tools/check-w4.2-clock.sh
```

It advances a mocked wall clock and verifies quote acceptance at +60, +120 and +180 seconds without any external `set_time()`, clock progression during offline periods without feed events, the Core `STALE DATA` state, recovery after the connection resumes, and that an explicit fixed clock stays pinned until manual `set_time()`.

The focused pair-switch check runs in the same isolated Xvfb/OpenGL stand:

```sh
./tools/check-w4.2-switch.sh
```

It verifies that network loss on the current pair keeps its graph, switching to an uncached pair offline replaces the old graph with loading and unavailable indicators, network restoration recovers the new pair automatically, and switching to a cached pair applies synchronously without a pending flash.

### W4.2 verified conditions and limitations

Verified in the sandbox: Sway 1.12 headless/pixman, Qt 6.12.1 Wayland/OpenGL (`llvmpipe`), two `1280x720` scale `1.0` virtual outputs, Core `v0.1.1` at W4.2 acceptance (re-checked in isolation with the `v0.1.2` pin in W5.11 and the `v0.1.3` pin during Core 0.1.3 integration), simulated exchange payloads exercising Core parsing, validation, failover and cache publication without network. One control read-only request to the public Coinbase candles endpoint from the sandbox returned HTTP 200; W4.2 itself did not perform a live quote integration run, and real quotes were later confirmed in hardware runs (see W5.11). Physical GPU, Niri, 175% scaling on Hyprland (Hyprland hardware results are in W3.1), tray, autostart, GNOME integration and the remaining W4–W5 features are not implemented or verified in W4.2 (the settings window is covered by W4.3).

## W4.3 per-monitor settings and settings window

`coinpaper_wayland/settings.py` stores settings in the XDG config tree: `$XDG_CONFIG_HOME/coinpaper-wayland/settings.json` (or `~/.config/coinpaper-wayland/settings.json` when `XDG_CONFIG_HOME` is unset/relative). The versioned JSON holds `defaults` for new monitors, per-monitor `monitors` entries keyed by `QScreen` name, and `language` (`auto`/`ru`/`en`). Each monitor has `scene`, `symbol`, `period` and `city`. Scenes, assets and periods are validated against the exported Core runtime; cities are resolved offline through Core `scripts/cities.py`/`data/cities.db` (exact names and aliases are canonicalized, for example `москва` → `Moscow`). Reads reject malformed/unknown data with `SettingsError`; saves are validated first and written atomically with mode `0600`, so a failed save leaves the previous file untouched.

`SettingsController` loads/saves settings and applies them live to `DisplaySession`: defaults go to `set_defaults()`, each stored monitor is applied with `configure_monitor()` (scene, asset, period, per-monitor city) whether the monitor is currently attached or detached, so reconnecting an output restores its individual settings. Apply/save is transactional: the session snapshot (defaults, selections, active engine scene/city/raw quote/channel binding) is restored on any failure, and the configuration file is written only after successful application (with atomic replacement if saving fails), so a failure on a second monitor cannot leave the first monitor or the file partially changed. If restoring the snapshot also fails, `SettingsController` raises `SettingsRollbackError` containing both the original apply error and every rollback error (and records them in `last_rollback_errors`); the settings window displays both errors instead of hiding the second one, and the session must be treated as partially applied until reloaded. `RenderEngine`/`DisplaySession` now support per-screen `select_city()` and `city()`; cached quote channels and scenes continue to work unchanged.

`coinpaper_wayland/settings_window.py` provides a bilingual Qt Widgets window: monitor selector (default plus stored/active monitors), scene, asset, period, city (enabled for Landscape while preserving the value for other scenes), language (`Auto`/`Russian`/`English`), Save/Cancel and an error/status line. Saving validates the whole model, persists it atomically and applies it through `SettingsController`; invalid values keep the previous file. The standalone window can be opened with:

```sh
python3 -m coinpaper_wayland.settings_window --core-repo /path/to/coinpaper-core
```

`--core-dir` accepts an already exported Core runtime and `--settings` overrides the settings file. Unit tests (`python3 -m unittest discover -s tests -v`) cover XDG paths, defaults, round-trip, canonical city resolution, rejection of malformed settings without overwriting, controller application to per-monitor defaults/overrides, session city persistence across detach/reattach and the offscreen settings window workflow. This stage itself does not include autostart or desktop launcher integration; W4.4 wires the window into the running application, W4.5 adds the optional tray, W4.6 adds opt-in autostart, and W5.1/W5.2/W5.3/W5.4/W5.5/W5.6 are implemented below while production desktop integration remains future work.

## W4.4 long-running application and live settings window

`coinpaper_wayland/application.py` is the single long-running wallpaper process. It builds/loads the exported Core runtime, creates one shared `QuoteService`, loads per-monitor settings, applies them to `DisplaySession` before the initial screen attach, then starts screen tracking. The default adapter is `LayerShellAdapter` (the native helper is built explicitly before Qt startup); `RenderEngine`, `DisplaySession`, feeds and settings remain adapter-independent, so a future GNOME Shell transport can replace only the adapter factory.

The settings window is created in the same Qt event loop as the wallpapers. Opening it via `settings` does not restart rendering; saving calls `SettingsController` transactionally and applies scene/asset/period/city to each monitor in place. Closing the window deletes only the widget and does not stop the process or release the engines. Per-monitor and global pause/resume are supported both in the window and through IPC; pause is runtime state (not stored in `settings.json`).

The process holds an exclusive lock and local Unix socket in `$XDG_RUNTIME_DIR` (`coinpaper-wayland.sock`). A second `run` exits with "already running" instead of starting another renderer; stale sockets are removed when the lock is free. Commands can be sent without a system tray:

```sh
python3 -m coinpaper_wayland.application run --core-repo /path/to/coinpaper-core
python3 -m coinpaper_wayland.application settings
python3 -m coinpaper_wayland.application pause [--monitor HDMI-A-1]
python3 -m coinpaper_wayland.application resume [--monitor HDMI-A-1]
python3 -m coinpaper_wayland.application toggle-pause [--monitor HDMI-A-1]
python3 -m coinpaper_wayland.application status
python3 -m coinpaper_wayland.application close-settings
python3 -m coinpaper_wayland.application quit
```

`status` prints JSON (pid, screens with scene/asset/period/city/paused/engine state, settings path, window visibility, tray and autostart status). `--core-dir`, `--settings` and `--socket` override defaults; `--adapter offscreen --offline` is available for isolated tests without Layer Shell/network. The app normalizes `QT_WAYLAND_SHELL_INTEGRATION` for the layer-shell mode so the wallpaper remains a `zwlr_layer_surface_v1` while the settings dialog is a normal `xdg_toplevel`. The socket directory must be owned by the current user and have mode `0700` (otherwise the app refuses to start without modifying it). The single-instance guard never removes regular files, symlinks or active sockets at the configured path and only removes its own stale socket after acquiring the lock; a non-owner `release()` is a no-op. IPC connections are handled with nonblocking Qt socket notifiers, so an idle client cannot block rendering or other commands; a connection that does not complete its command within 1 second (including a silent or partial client) is closed by a nonblocking timer. Verification: `tests/test_application.py` runs the real CLI in a temporary runtime/config environment with offscreen adapter and offline quotes, checks startup per-monitor settings, opening/closing the settings window in the same process, duplicate-instance rejection, per-monitor and global pause/resume, engine continuity while the window closes, and clean `quit`; `tests/test_settings.py` verifies live in-process apply/pause/window lifecycle, and `tests/test_session.py` verifies independent monitor pause and snapshot rollback. An isolated Sway headless/pixman check at W4.4 acceptance with Core `v0.1.1` confirmed one Layer Shell wallpaper surface, a normal xdg settings window, live IPC controls and clean shutdown. No live physical/desktop Sway/Hyprland/Niri hardware run was done for W4.4; desktop launcher and the rest of W5 remain future work (W5.1/W5.2/W5.3/W5.4/W5.5/W5.6 are implemented below; the optional tray is covered by W4.5 and opt-in autostart by W4.6).

## W4.5 optional system tray

`coinpaper_wayland/tray.py` adds an optional Qt `QSystemTrayIcon` backed by StatusNotifierItem/DBusMenu on Wayland. The tray is created only when a StatusNotifierWatcher is available (`QSystemTrayIcon.isSystemTrayAvailable()`); `--no-tray` disables it explicitly. If the tray is unavailable or creation fails, the wallpaper and IPC controls continue unchanged (`status` reports `tray_enabled`, `tray_available`, `tray_visible` and `tray_error`).

The tray icon is generated in code (no icon-theme dependency). Its menu is localized from the settings language (`auto`/`ru`/`en`) and contains: a status header, `Settings…` (opens the same-process window), `Pause`/`Resume` for all screens, a `Monitors` submenu with per-monitor active/paused toggles, and `Quit`. Activating the icon opens settings. Menu refresh updates persistent `QAction`/`QMenu` objects in place (no per-update menu allocation) and each tray action triggers one refresh. Pause/resume commands, settings-window changes and IPC updates refresh the tray live and synchronize only the pause controls of an open settings window, preserving unsaved scene/asset/period/city/language edits; settings saved from the window also update its language.

Verification: `tests/test_tray.py` covers localized menu labels, settings/pause/resume/monitor/quit actions and safe no-op behavior when unavailable or disabled; `tests/test_application.py` runs the CLI with `--no-tray` and checks the IPC-only fallback; an isolated `dbus-run-session` check with a fake `org.kde.StatusNotifierWatcher` (offscreen adapter, offline quotes, Core `v0.1.1`, W4.5 acceptance) confirmed `RegisterStatusNotifierItem`, DBusMenu export with localized actions for the monitor, live clicking of `Settings…` (same pid window opened) and `Pause` (status changed to paused), and clean shutdown. A live tray icon was later confirmed on Hyprland in the previous hardware run (see W5.11); no new-Core or final-kit tray hardware check was done. W5.1/W5.2/W5.3/W5.4/W5.5/W5.6 are implemented below, and autostart is covered by W4.6.

## W4.6 disabled-by-default compositor autostart

Autostart is opt-in: `"autostart": false` is the default in `settings.json` and the settings window has a localized `Start at login` checkbox. The checkbox reflects the actual autostart state of the current compositor (its managed block in the detected session), not just the stored `settings.json` value; opening the window in Sway or Niri shows that session's state. Saving changes applies autostart together with the rest of the settings; if the settings save fails, the autostart entry is rolled back and the checkbox returns to the actual current-compositor state. An autostart error is shown in the window without saving settings. No configuration is touched while the checkbox stays disabled.

`coinpaper_wayland/autostart.py` detects the active session via `HYPRLAND_INSTANCE_SIGNATURE`, `SWAYSOCK`, `NIRI_SOCKET` or `XDG_CURRENT_DESKTOP`/`XDG_SESSION_DESKTOP`/`DESKTOP_SESSION`. Before writing, it requires exactly one existing active user config for the detected compositor and never creates a missing main config; if no config or multiple candidates exist, it refuses with an explanation and leaves files untouched. Supported configs:

- Hyprland: existing `HYPRLAND_CONFIG` target, `hypr/hyprland.lua` with `hl.on("hyprland.start", function() ... hl.exec_cmd(...) end)`, or `hypr/hyprland.conf` with `exec-once = ...`.
- Sway: existing `$XDG_CONFIG_HOME/sway/config` or `$HOME/.sway/config` with `exec ...`.
- Niri: existing `niri/config.kdl` with `spawn-at-startup ...`.

Enabling modifies only the detected compositor's active config; other compositor files are not touched. Ordinary disabling (`disable_change()`/`disable()` without a compositor, and the settings-window checkbox) removes only our validated managed blocks from the detected current compositor; if no compositor is detected it changes nothing. Configs of other compositors remain byte-for-byte identical, including file mode and modification time (no user lines, unrelated files, file mode or symlinks are changed, and config files are never deleted). Global removal requires an explicit choice: `disable(ALL_COMPOSITORS)`, `disable(all_compositors=True)`, `disable_all()`, or the matching `*_change()` methods; enabling all compositors at once is rejected. Each managed block starts with `# >>> coinpaper-wayland autostart >>>` (Lua uses `--`, Niri uses `//`) and contains a digest-verified metadata line; if the user adds or edits lines inside the block, both replacement and removal refuse with `AutostartError` and preserve the file byte-for-byte. Files are rewritten atomically (temporary file + `os.replace`), preserve CRLF/LF style, and exact user content (including without a trailing newline) is restored after enable/disable. Malformed markers, non-regular files, non-UTF-8 configs and missing directories are rejected without modification.

Operations are transactional: before writing, snapshots (exact content, mode and absence) are taken for every affected file. If a write fails, all snapshotted files are restored exactly, including mode and original absence; if restoring fails, `AutostartRollbackError` reports the incomplete rollback with both errors. Settings-window rollback after a settings-save failure restores the same snapshots of the current compositor while other compositors stay untouched; when both Sway and Niri are explicitly disabled together, both snapshots are restored. The generated command runs the normal single-instance application (`python -m coinpaper_wayland.application run` with resolved Core/options and `PYTHONPATH`), so the lock/socket rejects duplicate instances; a regression test executes the Sway entry while the app is running and confirms “already running”.

Verification is isolated in temporary XDG directories: `tests/test_autostart.py` covers compositor detection, active-config selection/ambiguity and no-creation, `HYPRLAND_CONFIG`, all three formats, idempotent updates, exact user-content preservation, modified-block rejection (replace and remove), missing trailing newline, non-UTF-8, malformed/foreign blocks, symlink and mode preservation, current-compositor-only disable with other compositors' bytes/mode/mtime unchanged, explicit global disable, partial-write rollback with snapshots, incomplete-rollback reporting, and absence/mode restore; `tests/test_settings.py` covers the settings-window checkbox actual-state synchronization in Sway and Niri sessions, current-compositor-only enable/disable, rollback of snapshots on settings-save failure, incomplete-rollback reporting, language/config round-trip and unknown-compositor error; `tests/test_application.py` covers default-off status and duplicate-instance rejection of the generated autostart command. No live login session, active desktop configuration or physical Hyprland/Sway/Niri reboot test was performed. W5.1/W5.2/W5.3/W5.4/W5.5/W5.6 are implemented below.

## W5.1 Core v0.1.6 pin and provenance verification

The stable Core runtime is pinned in `core.lock` (schema 1): tag `v0.1.6`, full commit `155ed0278b6289bfc83183378c2a1c4f5e9f75db`, 27 runtime files with Git path, mode, size and SHA-256, plus required licenses and attribution: `LICENSE` (MIT), `ORIGIN.md`, `data/NOTICE.md` (GeoNames and Beck et al., CC BY 4.0) and `data/SunCalc-LICENSE.txt` (BSD). Core files are still not copied into this repository.

`coinpaper_wayland/core.py` verifies the annotated tag and its resolved full SHA, reads `runtime.txt` and files only from Git objects of the verified commit (`git ls-tree`/`git cat-file`), and compares the exact list, order, modes, sizes and SHA-256 values with `core.lock`. Symlink entries and any non-regular files in the Git tree are rejected. Export is allowed only into an empty real directory with no symbolic links in the path; files are created with `O_EXCL`/`O_NOFOLLOW` using the locked modes. After writing, the directory is rescanned without following links to check missing entries, extra files and directories, substituted content, modes and symbolic links. Paths containing a `..` component are rejected before normalization and before any write for both verification and export. `verify_exported_runtime()` checks every component of the runtime path with `lstat`, rejects any symbolic link in the path and never creates missing directories. Required license and attribution files are included in `core.lock` and verified like the rest of the runtime.

W3 compatibility is preserved: explicit export for the pinned `W3_CORE_TAG`/`W3_CORE_COMMIT` (`v0.1.0`, `923214f2616c45e850d37b888d596a8f38abae88`) still verifies the annotated tag, `runtime.txt` and Git objects of that commit, requires licenses and attribution, and does not depend on the `v0.1.6` `core.lock`. Accepted W3 kits were not rebuilt.

Reproducible check (from the repository root; Core defaults to `../coinpaper-core`, override with `--core-repo`):

```sh
./tools/check-core.sh
```

The command uses `TemporaryDirectory`, makes no network requests, requires no Qt and changes neither Core nor the system; it verifies `core.lock`, exports and verifies the `v0.1.6` runtime, and also confirms the W3 `v0.1.0` export. The package entry point is lazy, so `python3 -B -S -m coinpaper_wayland.check_core` works without site-packages or PySide6 while preserving the public package API. Targeted tests:

```sh
python3 -B -m unittest discover -s tests -p 'test_core.py' -v
```

Positive tests confirm lock loading, export and verification of all 27 files and licenses against Git objects (working-tree edits in Core do not affect the export), W3 compatibility, and the `-S` CLI run without site-packages or Qt. Negative tests reject substituted runtime and license content, missing files, extra files and directories, symbolic links in place of a file or directory, a symlink in the parent path of `verify_exported_runtime()` without creating missing directories, `..` components for verification and export without side effects, a symlink/non-empty directory/symlink in the destination path, `runtime.txt` mismatch with the lock, wrong SHA/mode/commit/tag, lightweight tags, invalid metadata and required licenses, and a symlink in the Git tree. Verified in isolation on 21 December 2026: 23 tests passed and `./tools/check-core.sh` finished with `CORE CHECK PASSED`.

Limitations: this verifies runtime export from the local Core Git repository and its composition; the bundled copy and clean standalone installation are implemented in W5.2 below, update and automatic rollback in W5.3 below, safe uninstallation in W5.4 below, runtime dependency compatibility checking in W5.5 below and license/third-party notice packaging in W5.6 below. GPG tag signatures are not checked: provenance is bound to the annotated tag and full commit SHA. No network, installation or live desktop was used.

## W5.2 standalone installation kit and clean install

`tools/build-install-kit.py` builds a reproducible self-contained archive; for `0.1.0` it is built with `--output-dir dist/0.1.0` as `dist/0.1.0/coinpaper-wayland-install-0.1.0.zip` with `dist/0.1.0/coinpaper-wayland-install-0.1.0.zip.sha256`. It verifies and exports Core `v0.1.6` from Git objects according to `core.lock` (27 runtime files plus licenses and attribution), includes the Wayland package, the native Layer Shell helper prebuilt for the current Qt 6 ABI, `core.lock`, `install.py`, `install.sh`, `uninstall.sh`, `launch.py`, `LICENSE`, `THIRD_PARTY_NOTICES.md`, both READMEs, release notes, changelog, quick-start and compatibility documents and a deterministic schema 1 `manifest.json` with per-file mode, size and SHA-256. Archive entries are sorted and use fixed timestamps; repeated builds from the same tree are byte-identical.

The prebuilt binary kit targets Linux `x86_64`; its native helper requires the
system `libQt6Core.so.6` to provide the versioned symbol `Qt_6.12` (Qt 6.12
ABI) and requires the system Layer Shell Qt library
(`libLayerShellQtInterface.so.6`). The W5.5 preflight rejects an incompatible
system before changing files. Clean user installation requires no root, no
network and no system package changes:

```sh
set -eu
python3 -B tools/build-install-kit.py --output-dir dist/0.1.0
(cd dist/0.1.0 && sha256sum -c coinpaper-wayland-install-0.1.0.zip.sha256)
kit=$(mktemp -d)
unzip dist/0.1.0/coinpaper-wayland-install-0.1.0.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0/install.sh"
```

The archive SHA-256 is verified against the separate `.sha256` file before extraction; `set -eu` stops the sequence on a checksum or extraction error, and `mktemp -d` creates a unique temporary directory for the extracted kit. The build helper uses exclusive temporary files and atomic replacement so existing symlinked archive/checksum paths are replaced without touching their targets. The installer can also be called as `python3 -B .../install.py [--python PATH]`; `--version` prints the kit version and `--python` selects an interpreter that already has PySide6/Qt 6. The default installation is `$XDG_DATA_HOME/coinpaper-wayland` (`~/.local/share/coinpaper-wayland` if unset) with a launcher symlink at `~/.local/bin/coinpaper-wayland`. The installed tree contains the package, bundled `core/` runtime, `core.lock`, `manifest.json`, `install.json`, a generated shell wrapper and the prebuilt native helper. Existing installation directories, launchers or path collisions are refused for clean install; use `--update` from W5.3 below to update an owned Coinpaper installation. Paths containing `..` are rejected before normalization for environment paths and for an explicit bundled `--core-dir`. The installer never modifies compositor configuration files, autostart entries, settings or cache, and autostart stays opt-in in the settings window.

The installed application detects bundled `core/` with `install.json`, verifies it against the installed `core.lock` before use and does not need the neighbouring `../coinpaper-core` repository. The application and settings entry points default to the bundled Core in an installed tree, and generated autostart commands use `--core-dir <install>/core`. In a source checkout without a bundled `core/` directory the previous sibling-repository export remains the default.

Integrity and failure handling: `manifest.json` is verified for exact file and directory sets, no symlinks or special files, modes, sizes, hashes and required files, including top-level `LICENSE` and `THIRD_PARTY_NOTICES.md` and the Core license/attribution files; `core.lock` is checked against the pinned Core constants and the bundled runtime is verified through W5.1. `install.py` performs its own standard-library pre-check of the manifest and every extracted file before importing the kit package or `delivery.py`, so corrupted files (including broken Python syntax) are reported as integrity errors before any kit code runs; only then is full delivery/Core verification invoked. The installer probes the selected Python/PySide6/Qt modules, verifies that the verified kit contains the native Layer Shell helper and that the selected interpreter can load it with its required libraries, compatible Qt and the exported `coinpaper_layer_shell_configure` symbol (W5.5 below), checks destination and launcher collisions plus path components, stages files in a hidden sibling directory with per-file hash verification, writes the wrapper and `install.json`, re-verifies the bundled Core, moves staging into place with atomic `renameat2(RENAME_NOREPLACE)` so an existing foreign destination is refused, and creates the launcher symlink. Rollback verifies the inode/device identity of the installation directory itself and removes only files and directories belonging to this installation (matching manifest/generated hashes and ownership); unexpected or modified foreign files are preserved, a substituted installation directory is preserved whole, the launcher is removed only if it is our unchanged symlink, and any retained objects are reported as an incomplete rollback. Update, automatic rollback, safe uninstallation, runtime dependency compatibility checking and license/notice packaging are implemented in W5.3/W5.4/W5.5/W5.6 below.

Verification: `tests/test_install.py` covers deterministic repeated build and archive/manifest checks, clean isolated installation with sentinel Sway/Hyprland/Niri configs, settings, notes and cache preserved, standalone offscreen/offline launch and clean quit through the installed launcher without a neighbouring Core repository, tampered-kit rejection before changes, rejection of a corrupted `delivery.py` by the standard-library pre-check before import, refusal of existing targets/launchers and unusable Python, symlinked archive/checksum/predictable temporary output targets preserved by safe atomic build writes, `..` rejection for XDG paths without side effects, rollback after launcher-symlink failure, preservation/incomplete-rollback reporting for foreign or modified files, refusal of a foreign empty target created immediately before atomic rename, preservation of a replaced installation directory during rollback, W5.5 preflight rejection of incompatible helper/Qt/symbol, missing helper or helper path not matching the packaged source digest, and W5.6 archive composition/license preservation/missing-license rejection; `tests/test_core.py` also covers `..` rejection in explicit bundled Core selection. Verified in isolation in `bwrap` on 21 December 2026: all 15 tests in `tests/test_install.py` (11 W5.2 + 3 W5.5 preflight + 1 W5.6 license/archive) passed; the 53 related W5.1/W4 tests were verified in the preceding revision. Limitations: the installed launch check is isolated Qt offscreen without a live compositor or hardware GPU; the prebuilt helper matches the build host's Qt 6/LayerShellQt ABI and W5.5 checks that the selected interpreter can load the expected helper before install/update; update, automatic rollback and uninstallation are covered by W5.3/W5.4 below.

## W5.3 updating an existing installation and automatic rollback

The verified kit updates an existing owned Coinpaper Wayland installation in place:

```sh
set -eu
python3 -B tools/build-install-kit.py --output-dir dist/0.1.0
(cd dist/0.1.0 && sha256sum -c coinpaper-wayland-install-0.1.0.zip.sha256)
kit=$(mktemp -d)
unzip dist/0.1.0/coinpaper-wayland-install-0.1.0.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0/install.sh" --update
```

`install.py --update` (or `install.sh --update`) first verifies the downloaded kit with its standard-library pre-check and full delivery/Core verification. Before changing anything it checks that the target directory is a real owned Coinpaper installation: `install.json` matches `manifest.json` (kit name, version, Core pin and manifest SHA-256), every file listed by the existing manifest matches its mode, size and SHA-256, the bundled Core matches `core.lock` and `verify_exported_runtime()`, the launcher wrapper matches the recorded Python interpreter, and `~/.local/bin/coinpaper-wayland` is the expected symlink. A foreign directory, missing or changed owned file, invalid metadata or foreign launcher is refused without changes. Existing foreign files inside the installation directory are allowed and preserved; a new managed path that collides with a foreign path is refused before writes.

Settings (`$XDG_CONFIG_HOME/coinpaper-wayland/settings.json`, monitor options and the persisted autostart flag), the quote cache (`$XDG_CACHE_HOME/coinpaper-wayland`), compositor configuration files and autostart blocks are outside the installation tree and are never touched by update. The Python interpreter recorded in `install.json` is reused unless `--python PATH` explicitly selects another interpreter. The installer acquires the same exclusive single-instance lock in `$XDG_RUNTIME_DIR` that the application uses and holds it for the entire update, including rollback, releasing it on success, refusal and every failure. While held, neither the application nor a second update can start; if the application is already running or another update holds the lock, update refuses with a clear message before any file change. Quit the application before updating, it is not stopped or restarted automatically.

The update is transactional for managed files: old owned files and their modes are snapshotted in memory, existing managed files are checked unchanged, new or changed files are written atomically through exclusive temporary files in the target directory (`mkstemp` + `fsync` + `fchmod` + `os.replace`), obsolete managed files and now-empty owned directories are removed, and the bundled Core is verified again. The installer tracks exactly which files it changed or removed. Any failure restores only those changed files and modes, removes files and directories added by the failed update, and leaves foreign files and user configuration intact. Concurrent third-party changes are preserved: if an untouched managed file or an already-updated file differs from both the old snapshot and the installer's new content, rollback leaves the current file untouched and reports an incomplete rollback with its path; the same applies if restoring a changed file fails. The launcher symlink is validated before update and left unchanged.

Verification: `tests/test_update.py` covers updating a W5.2-labeled installation with an obsolete file and changed launcher script to the new kit, preserving settings, quote cache, monitor settings, autostart flag and compositor configs byte-for-byte, preserving foreign files inside the installation directory, removing obsolete files, adding new files and launching the updated standalone application; partial write failure triggering automatic rollback to the exact old installation and foreign/user files; rollback failure reporting an incomplete rollback; refusal of a foreign installation directory and of an update while the installed application is running, with the running instance continuing unaffected; holding the single-instance lock throughout update and rollback, blocking a second update, and releasing the lock after failure and after refusal; preserving a concurrent edit to an untouched managed file or to an already-updated file and reporting it in an incomplete rollback with the path; uninstalling an installation after updating it from W5.2; and W5.5 preflight failure (incompatible Qt or helper path mismatch) leaving the current installation and user data untouched. Verified in isolation in `bwrap` on 21 December 2026: all 10 tests in `tests/test_update.py` (8 W5.3 + 2 W5.5 preflight) passed. Limitations: the update check uses an isolated offscreen profile without a live compositor; the transaction protects against process-level failures, not power-loss/crash journaling; downgrade remains future work.

## W5.4 safe uninstallation

The verified kit removes an owned installation, its launcher and its managed autostart entries without root:

```sh
set -eu
python3 -B tools/build-install-kit.py --output-dir dist/0.1.0
(cd dist/0.1.0 && sha256sum -c coinpaper-wayland-install-0.1.0.zip.sha256)
kit=$(mktemp -d)
unzip dist/0.1.0/coinpaper-wayland-install-0.1.0.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0/uninstall.sh"
# or: "$kit/coinpaper-wayland-0.1.0/install.sh" --uninstall
```

`uninstall.sh` and `install.py --uninstall` verify the kit with the standard-library pre-check and full delivery/Core verification, then acquire the same exclusive single-instance lock as the application for the whole uninstall, including ownership checks, autostart cleanup and file removal. While held, neither the application nor an update/uninstall can start; if the application is running or an update/uninstall holds the lock, uninstallation refuses before changes. The lock is released on success, refusal and every failure.

Ownership is verified before any file or autostart change: the target must be a real directory, `manifest.json` must be a valid Coinpaper manifest and `install.json` must be present and match it. A directory containing only a copied manifest/README or an invalid marker is refused without moving files or touching autostart; interrupted uninstall is distinguished by requiring matching metadata and by restoring removed metadata if deleting the pair is interrupted. Restoration uses an atomic no-replace rename: if a new `install.json` appeared in the meantime, it is preserved untouched and the conflict is reported in `incomplete uninstallation` with its path; without a conflict the old metadata is restored atomically without overwriting anything. Only files listed by the manifest/generated metadata whose mode and SHA-256 still match are removed; a modified owned file, foreign file/directory/symlink or modified launcher is preserved and reported. Immediately before each deletion the installer verifies the identity of the installation directory, its parent chain, the file inode/type/mode (or launcher symlink identity/target) and performs unlink through an opened parent directory descriptor; if the directory or launcher is replaced mid-run, the new object is preserved untouched and the result is reported as an incomplete uninstallation with its path. Empty owned directories are removed deepest-first with the same identity checks, and the installation root is removed only if it becomes empty.

Managed autostart blocks are removed across Hyprland, Sway and Niri using the same digest-verified block logic as W4.6 (`AutostartManager.remove_all_entries_change()`): user lines, file modes and unrelated configs are preserved byte-for-byte; modified or malformed managed blocks are left untouched and reported. User settings (`$XDG_CONFIG_HOME/coinpaper-wayland/settings.json`, monitor options and autostart preference), quote cache (`$XDG_CACHE_HOME/coinpaper-wayland`) and user compositor configuration are never deleted. On partial failure, deletion errors are collected, metadata files are retained so a repeated run can resume removing remaining owned files, and preserved paths are reported; re-running after complete removal with preserved foreign files succeeds with `not installed` and leaves those files untouched; a missing target removes orphan launcher/autostart entries or reports `not installed` without touching user files.

Verification: `tests/test_uninstall.py` covers clean uninstall after clean install (app directory, launcher and managed autostart blocks for all three compositors removed, user configs/settings/cache/other configs preserved, repeated run idempotent), preservation of foreign and modified files with successful repeated run after cleanup, refusal for a foreign installation directory, copied manifest without `install.json` (autostart and files untouched), running app and foreign launcher preservation, mid-run replacement of the installation directory and launcher with new objects preserved and incomplete-uninstallation reporting, conflict preservation and clean restoration during interrupted metadata deletion, and resumable recovery after a simulated unlink failure; `tests/test_update.py` covers uninstallation after updating a W5.2 installation. Verified in isolation in `bwrap` on 21 December 2026: all 8 W5.4 tests passed (including both metadata-restore cases); the 8 W5.3 update and 11 W5.2 install regression tests were verified in the preceding revision. Limitations: the uninstall check uses an isolated offscreen profile without a live compositor; settings and cache are intentionally kept (no purge flag); a directory containing preserved foreign/modified files remains with those files and without Coinpaper metadata; downgrade is not implemented.

## W5.5 runtime dependency compatibility check

Before installing or updating, the installer checks that the native Layer Shell helper from the verified kit can be loaded by the selected Python interpreter together with its PySide6/Qt runtime. The kit version was not bumped in this stage (it remained `w5.4` until W5.7 sets the release candidate version `0.1.0-alpha.1`).

The expected helper path is computed exactly as at runtime: `.local/coinpaper-wayland/liblayershell_helper_<first 16 hex of SHA-256 of coinpaper_wayland/native/layershell_helper.cpp>.so`. The selected interpreter (`--python`, the interpreter recorded in `install.json` during update, or `sys.executable` for a clean install) runs a child probe that imports PySide6/Qt modules, loads that manifest-verified helper from the kit with `RTLD_NOW`, resolves required shared libraries (including `libLayerShellQtInterface` and Qt6 Core/Gui) and Qt symbol versions, and verifies that the library exports `coinpaper_layer_shell_configure`. A missing helper source or helper, a helper whose name does not match the source digest (including renamed or extra `liblayershell_helper_*.so` files), a missing shared library, incompatible Qt/ABI or missing exported symbol produce a concise diagnostic with the expected/actual path, selected Python, PySide6/Qt versions and loader/symbol detail, without a traceback.

On clean install the check runs after kit verification and target checks, before staging files or creating the launcher. On update it runs after checking the existing installation and selecting the interpreter, before any installation file is modified, so a failed preflight preserves the current installation directory, launcher, settings, cache and compositor configuration byte-for-byte (no rollback is needed). Successful install/update output reports that the Layer Shell helper was loaded by the selected Python and `coinpaper_layer_shell_configure` was verified.

Verification: `tests/test_install.py` adds cases for a missing shared library (`libLayerShellQtInterface.so.X`), incompatible Qt symbol version (`Qt_6.99`), missing `coinpaper_layer_shell_configure`, a verified kit without the helper and a renamed helper library whose manifest was rebuilt (rejected because its name does not match the source digest); each fails with the expected diagnostic before any installation files or launcher appear. `tests/test_update.py` adds a Qt-incompatible kit update and a renamed-helper kit update that both fail before changes, preserving the complete existing installation snapshot, launcher target, settings and cache. Verified in isolation in `bwrap` on 21 December 2026: all 15 tests in `tests/test_install.py` and all 10 tests in `tests/test_update.py` passed (25 total; the extra install test checks W5.6 license/archive composition below). Limitations: the probe loads the native library without creating a Qt GUI/Wayland surface or calling `coinpaper_layer_shell_configure`, and it runs against the current host's libraries; a clean-machine/other-distribution check remains future work.

## W5.6 MIT license and public-distribution notices

Coinpaper Wayland is distributed under the MIT License (`LICENSE`, Copyright (c) 2026 dusec), matching Coinpaper Core and the KDE and Omarchy editions. The kit version was not bumped in this stage (it remained `w5.4` until W5.7 sets the release candidate version `0.1.0-alpha.1`).

`THIRD_PARTY_NOTICES.md` documents both bundled third-party components and external dependencies that are not redistributed:

- bundled Coinpaper Core `v0.1.6` under MIT (`core/LICENSE`, `core/ORIGIN.md`), GeoNames geographic data and Beck et al. climate classes under CC BY 4.0 (`core/data/NOTICE.md`), and SunCalc 2.1.4 under BSD 2-Clause (`core/data/SunCalc-LICENSE.txt`);
- the prebuilt Layer Shell helper compiled from the project's MIT source and linked dynamically against the system Layer Shell Qt and Qt 6 libraries;
- external runtime dependencies not bundled with the kit: Python 3 (PSF-2.0), PySide6/Qt 6 (LGPL-3.0/GPL-2.0/GPL-3.0 variants), Layer Shell Qt (tested package declares GPL-2.0-or-later/LGPL-2.0-or-later), Wayland/graphics/font libraries and compositor/tray services;
- development/check-only tooling (Git, C++ compiler, `pkg-config`, Qt/Layer Shell Qt development headers, Xvfb, Sway and helper tools, Pillow for optional city-index rebuild) that is not required at runtime and not included in the kit.

`tools/build-install-kit.py` includes `LICENSE` and `THIRD_PARTY_NOTICES.md` at the archive root; the Core export also retains `core/LICENSE`, `core/ORIGIN.md`, `core/data/NOTICE.md` and `core/data/SunCalc-LICENSE.txt`. `manifest.json` records all of these files with mode, size and SHA-256; `delivery.verify_kit()` and the standard-library pre-check in `install.py` require the top-level license/notice files, while Core verification keeps the Core license/attribution hashes locked to `core.lock`. Clean install and update place these files in the installed tree; uninstall treats them as owned manifest files.

Verification: `tests/test_install.py` checks that the archive contains `LICENSE`, `THIRD_PARTY_NOTICES.md`, all four Core license/attribution files and `uninstall.sh`; compares the top-level license and notices byte-for-byte with the repository; verifies every Core license/attribution SHA-256 against `core.lock`; confirms `LICENSE` and `THIRD_PARTY_NOTICES.md` appear in a clean installed tree; and rejects a verified kit whose license/notice files are missing before any installation change. The reproducible-build test still requires byte-identical repeated archives with sorted entries and fixed timestamps. Verified in isolation in `bwrap` on 21 December 2026: all 15 tests in `tests/test_install.py`, all 10 in `tests/test_update.py` and all 8 in `tests/test_uninstall.py` passed (33 total). Limitations: dependency license statements reflect the tested environment metadata (Python 3.14.10, PySide6/Qt 6.12.1, layer-shell-qt 6.8.3); other distributions may ship different versions and license files. No third-party binaries other than the bundled Core/data files are redistributed; GitHub, CI and release automation remain out of scope.

## W5.7 release candidate history (0.1.0-alpha.2)

The W5.7/W5.11 alpha release version was `0.1.0-alpha.2` in both `delivery.KIT_VERSION` (manifest, `install.json`, installer `--version`, archive name and root directory) and `coinpaper_wayland.__version__`. The archive is `dist/coinpaper-wayland-install-0.1.0-alpha.2.zip` with `dist/coinpaper-wayland-install-0.1.0-alpha.2.zip.sha256`; the archive root is `coinpaper-wayland-0.1.0-alpha.2/`. The bundled Core is pinned to `v0.1.3` (`342db601c44a591bc9317e9e8f745d26db7d3727`); accepted W3 live kits remain on `v0.1.0`. The published `0.1.0-alpha.1` release (`9f70608`) remains pinned to Core `v0.1.2`; the `0.1.0-alpha.2` release preserves that earlier kit and updates the bundled Core and overlay localization.

The ready binary kit targets Linux `x86_64`; the system `libQt6Core.so.6` must provide the versioned symbol `Qt_6.12` (Qt 6.12 ABI), and `libLayerShellQtInterface.so.6` must be present. Installation/update instructions use a unique `mktemp -d` directory and `set -eu`, so a failed checksum or extraction stops before installation.

Release materials were added in both languages and included in the kit and its manifest: `CHANGELOG.md`/`CHANGELOG.ru.md`, `RELEASE_NOTES.md`/`RELEASE_NOTES.ru.md`, `QUICKSTART.md`/`QUICKSTART.ru.md` and `COMPATIBILITY.md`/`COMPATIBILITY.ru.md`. The compatibility matrix records only performed checks: Hyprland W3.1 hardware results, isolated Sway headless/pixman checks, and Niri explicitly marked unverified; physical GPU/desktop performance, clean-machine/other-distribution installation, live feeds, real tray panels and login autostart remain limitations. The quick-start documents cover verification, install, run/control, update and safe uninstall; release notes describe the alpha and reference the checksum file without embedding a self-referential archive hash.

Verification: deterministic rebuild remains byte-identical with sorted entries and fixed timestamps; the archive/manifest test checks the exact release version, archive/root names, all eight release documents (byte-for-byte against the repository), `LICENSE`, `THIRD_PARTY_NOTICES.md` and Core license/attribution hashes; the clean install test confirms release documents are installed and `install.json` carries `0.1.0-alpha.2`. Earlier W5.7 isolated `bwrap` tests passed the install, update and uninstall suites (historical); for the `0.1.0-alpha.2` release, isolated targeted checks cover clean installation, update from the saved `0.1.0-alpha.1` kit with settings preserved, automatic rollback, uninstallation and reproducible manifest/SHA-256 verification. Limitations: clean-machine verification, Niri/Sway hardware checks, physical GPU tests and production desktop integration remain future work.

## W5.10 compact floating settings window and IPC diagnostics

`SettingsWindow` now opens as a compact fixed-size dialog adapted to tiling compositors: it uses `Qt.WindowType.Dialog` with title/close hints, fixed horizontal/vertical size policies and `QLayout.SizeConstraint.SetFixedSize`, reduced layout margins (8 px) and spacing, right-aligned Save/Cancel buttons, and a word-wrapped status line that is hidden while empty (no blank reserved row). The exit button is labelled Close (Закрыть) when there are no unsaved changes, including immediately after a successful save, and Cancel (Отмена) when new unsaved changes appear in the form. Viewing a monitor that inherits defaults does not create an individual override; existing explicit overrides are preserved. The application and standalone settings window use the stable Wayland desktop-file/app id `coinpaper-wayland`. In an isolated headless Sway session the actual window opened as a floating `floating_con` with app id `coinpaper-wayland` and outer size about 260×255 (content 256×253 in English; Russian labels about 303×253). Hyprland/Niri compositor window-rule behavior was not tested; because `xdg_toplevel` has no standard floating hint, those compositors may still need a float/open-floating window rule.

Saving settings while an affected monitor is paused (per-monitor pause, pause-all, or global default pause) now shows the localized message `Settings saved; changes for a paused monitor will take effect after resume.` / `Настройки сохранены; изменения для приостановленного монитора вступят в силу после возобновления.` instead of the plain saved message. Affected monitors are those whose effective `for_monitor()` settings differ between the last successfully saved state and the normalized settings being saved, including edits accumulated on several monitors before one save; an unchanged paused monitor does not trigger the warning, and language-only/autostart-only saves or standalone runs keep `Settings saved`. Changing the language re-renders any visible status message in the new language.

`send_command()` now separates IPC failure modes instead of reporting every `OSError` as a missing application: connection failures after the retry window raise `Coinpaper Wayland is not running (...)`, request/connect timeouts raise `InstanceTimeoutError` with `Coinpaper Wayland IPC timeout: timed out after ...`, and an accepted connection closed without a response has its own error. After a connection is established commands are not retried, avoiding duplicate IPC actions; the default 2 s request timeout and 0.5 s connect retry are unchanged. The CLI exits with status 2 for IPC timeouts and 1 for a missing application. Core, the rendering engine, the 250-ms clock timer and the `0.1.0-alpha.1` version were not changed.

Verification: all 13 tests in `tests/test_settings.py` passed in isolated `bwrap` after the affected-monitor refinement (including dialog flags/fixed size, hidden empty status line, compact dimensions, bilingual paused-monitor save notice for per-monitor and global pause, the regression where a paused HDMI-A-1 is untouched while active eDP-1 changes, and multi-monitor edits before one save); the 19 settings/IPC tests had also passed in the preceding revision, and the compact window was confirmed as a floating window in isolated headless Sway. Targeted tests cover the Cancel/Close and Отмена/Закрыть label switching based on unsaved changes, including successful save, failed save, language change and autostart, as well as browsing a monitor without creating an override, a real change with return to original values, and preservation of existing explicit overrides. Only targeted settings checks were run; the kit ZIP was not rebuilt in this task.

## W5.11 Core v0.1.2 integration and public alpha readiness (historical)

The runtime pin is stable Coinpaper Core `v0.1.2`: annotated tag `v0.1.2`
resolves to commit `af48175f0d02fae0867d53dc2e4ab3c4b021fa3d`. `core.lock`
records all 27 runtime files with Git mode, size and SHA-256 and the four
license/attribution files; only runtime `LandscapeLayers.qml`, `Sky.js` and
`scripts/quotes.py` differ from `v0.1.1` (the 27-file list and order are
unchanged). Core sources were not modified. Accepted W3 kits and their
historical pin remain on `v0.1.0` (`923214f2616c45e850d37b888d596a8f38abae88`);
tests expecting the previous version and the GitHub Actions Core checkout
reference were updated to `v0.1.2`.

Core 0.1.2 scales Landscape cloud geometry directly and samples sky
position/lighting at most every five seconds except on clock rollback, avoiding
repeated full-screen Landscape repaints at high host tick rates. The quotes
client identifies itself as `Coinpaper-Core/0.1.2`. The rendering engine and
the GNOME-reuse boundary were not changed.

Hardware results are separate from the isolated checks in this task:

- Previous hardware runs (Hyprland, Intel i915): W3.1 on Core `v0.1.0` kits
  covered two physical displays, HDMI reconnect, 125/150/200% scaling,
  sleep/wake and layer order. The W5.8/alpha1-01 candidate-kit run on Core
  `v0.1.1` covered eDP-1 1920×1080 at 125% and HDMI-A-1 3840×2160 at 200%,
  independent scenes, assets and periods, real exchange quotes, the working
  StatusNotifierItem system tray, and settings including saving a paused
  monitor and applying after resume; the autostart toggle was checked in an
  isolated `hyprland.lua` without a real login. After an HDMI reconnect the
  settings were restored, but the Coinpaper Omarchy layer covered Coinpaper
  Wayland on HDMI.
- Hardware check with the new Core (`af48175` / stable `v0.1.2`, Wayland
  `4af350c` runtime from Git, temporary profile, without installation or the
  tray): Hyprland on Intel i915, laptop eDP-1 1920×1080 at 125% (Blueprint ETH 7D) and
  external HDMI-A-1 3840×2160 at 200% (Landscape SOL 1H Moscow), independent
  scenes, currencies/assets and periods, real exchange quotes, the compact floating settings
  window 369×253 on eDP-1 in Russian, saving a setting for a paused monitor
  with the pause notice and applying it after resume, and the Landscape 4K
  optimization with 610 successful IPC requests without timeouts across the
  initial and final measurements. The maximum registered latency in the last
  run was 339.64 ms (median 0.94 ms, 95th percentile 1.44 ms after resume; 2 s
  pause, resume reply 4.28 ms, first ping 63.83 ms; CPU 7.46%/8.76% of one
  core in the two final samples). These are IPC request timings, not
  frame-presentation latency.
- Final installation kit: the rebuilt `0.1.0-alpha.1` ZIP was verified only in
  isolation — Core `v0.1.2` provenance, full automated tests, an isolated Sway
  data/display check, clean installation, update from the preserved previous
  kit with settings preserved, and uninstallation. No separate hardware run
  was performed with the final kit.

Release candidate and versioning: the version stays `0.1.0-alpha.1` because no
public release has occurred. The previous verified kit
(`coinpaper-wayland-install-0.1.0-alpha.1.zip`, SHA-256
`e94212a7e43840266710c3694df9de3694c87ef64b98601557a99bad9d0baa20`) was
preserved separately with its checksum before rebuilding. The updated
standalone ZIP was built from the final local commit and confirmed reproducible
with two builds; its SHA-256 is recorded in the separate `.sha256` file.

Known limitations:

- Risk of mutual wallpaper overlap when Coinpaper Wayland and Coinpaper Omarchy
  run simultaneously; use one wallpaper service at a time.
- No hardware verification of Niri and Sway; Sway is covered only by isolated
  headless/pixman checks and Niri only by unit/config logic.
- 175% scaling on Hyprland has not been verified on hardware (only isolated
  Sway).
- A real login/reboot with autostart enabled has not been verified.
- Native Layer Shell helper and Qt compatibility is limited to Linux `x86_64`,
  the `Qt_6.12` symbol in `libQt6Core.so.6` and
  `libLayerShellQtInterface.so.6`; W5.5 preflight loads the helper but does not
  create a live Wayland surface, and other distributions or Qt/LayerShellQt
  versions remain unverified.
- The final kit has not been hardware-tested; clean-machine/other-distribution
  installation and long-duration desktop/network behavior remain unverified.

## Core v0.1.3 integration: clock hint and southern sky

The W5.11 `0.1.0-alpha.2` release was pinned to stable Coinpaper Core
`v0.1.3` (`342db601c44a591bc9317e9e8f745d26db7d3727`). `core.lock` records all
27 runtime files and four license/attribution files; only runtime `Sky.js` and
`scripts/quotes.py` differ from `v0.1.2`. Core sources were not modified.
Accepted W3 kits remain on `v0.1.0`. The published release tag
`v0.1.0-alpha.1` (`9f70608`) remains on Core `v0.1.2`; the `0.1.0-alpha.2`
release includes the Core 0.1.3 integration and localized overlay fixes.

Core 0.1.3 adds a clock-skew hint and southern-hemisphere sky orientation:

- When no venue supplies a valid snapshot, at least two exchange HTTP clocks
  (`Date`/`Age`) are usable, **all** usable samples agree within 60 seconds,
  and each differs from local time by at least five minutes; Core then exits
  with code 3 and writes a hint to stderr.
  `QuoteService` maps this exit code to the `clock_skew` status, preserves the
  cache and retry schedule, and replays the status to later subscribers of the
  same failed channel. `DisplaySession` passes the status to the engine
  without changing other monitors. With no valid quote, the existing data
  overlay and its loading/unavailable messages are localized (`LOADING
  QUOTES...` / `ЗАГРУЗКА КОТИРОВОК...`, `NO QUOTES AVAILABLE` / `НЕТ
  КОТИРОВОК`) together with the hint `CHECK THE SYSTEM DATE AND TIME` /
  `ПРОВЕРЬТЕ ДАТУ И ВРЕМЯ НА КОМПЬЮТЕРЕ`, following the language setting and
  updating live when it changes. An already displayed quote keeps
  its graph and Core stale indication through a failed refresh; a later
  successful refresh returns to `ready`.
- `Sky.js` mirrors the Landscape sky east/west for cities south of the
  equator: the view faces north, east is on the right, and the Moon tilt stays
  consistent. Wayland passes city records through unchanged. The engine
  regression test renders Cape Town (morning, east on the right) and Perth
  (afternoon, west on the left) at the same fixed time and checks the mirrored
  sun position; Core's own sky reference covers Sydney and other southern
  locations.
- Core limitations are unchanged: HTTP 4xx/5xx and TLS failures provide no
  clock samples; missing `Age` counts as zero; concurrent waiters receive the
  generic failure even with an old cache; no additional network requests are
  made.

Verification: Core v0.1.3 provenance and composition (27 files), the prior
full automated test suite, isolated W4.2 Sway checks, localized overlay tests,
reproducible build of the historical `0.1.0-alpha.2` kit, and isolated clean
install, update from `0.1.0-alpha.1`, rollback and uninstall checks. No new
hardware or live exchange run was performed for this release.

## W4 isolated load measurements

`coinpaper_wayland/check_w4_perf.py` (wrapper `./tools/check-w4-perf.sh`) measures motion, pause and two-screen load through the W4 path: `DisplaySession` with the deterministic fixture and `LayerShellAdapter` surfaces on an isolated headless Sway (`WLR_BACKENDS=headless`, `WLR_RENDERER=pixman`). It creates private XDG directories and two `1280x720` scale `1.0` virtual outputs, exports the pinned Core (`v0.1.6` in the current tree; the recorded measurements used `v0.1.1`), uses Aurora BTC/USD 24H with the fixed Moscow city and fixed time, and never touches the active session. Each scenario runs in a fresh process: 3 s moving warmup, pause scenarios pause all engines and settle for 0.5 s, then a 10 s Qt event-loop sample with two repeats in symmetric order (`motion-1`, `pause-1`, `motion-2`, `pause-2`, then reversed). CPU is `process_time` across all threads as percent of one logical core, RSS is `VmRSS` at the end, and frame rate is `QQuickView.frameSwapped` per screen.

Verified in isolation on 21 December 2026 with Qt 6.12.1, QPA `wayland`, OpenGL 4.6 Mesa 26.3.1 `llvmpipe` (software, no `/dev/dri` in the sandbox). The table shows the mean of two runs; parentheses give the CPU range:

| Scenario | Screens | State | CPU, % of one core | RSS at end, MiB | frames/s per screen |
|---|---:|---|---:|---:|---:|
| `motion-1` | 1 | moving | 216.4 (195.8–237.1) | 275.0 | 10.45 |
| `pause-1` | 1 | paused | 0.004 | 263.4 | 0.00 |
| `motion-2` | 2 | moving | 356.2 (338.5–373.8) | 351.0 | 10.40 |
| `pause-2` | 2 | paused | 0.003 | 349.3 | 0.00 |

Motion held 10.4–10.5 frames/s per screen on one and two outputs; pausing stopped `frameSwapped` (0 frames) and reduced CPU to about 0.004% of one core. A second screen added about 76 MiB RSS and raised software-render CPU from about 216% to 356% of one core (about 1.65x). Absolute CPU/RSS values belong to the isolated software renderer and include Python, Qt and Mesa; they are not a physical-GPU or live-desktop measurement. Relative behavior matches the v0.9.1 Qt offscreen baseline (steady about 10 fps per window, more memory with two views, stop on pause), while absolute values are not directly comparable because the backend and environment differ. Reproduce with `./tools/check-w4-perf.sh` (defaults: `--warmup 3 --duration 10 --repeats 2`); the run passed with motion frames on one and two screens and zero frames with near-zero CPU on pause. Physical GPU, compositor/desktop load, Niri, live sessions and W5 remain outside this check.

## Architecture, lifecycle and resource notes (P2 audit)

### Time responsibility (P2-3)

- `RenderEngine` is passive: it owns the logical quote time (`now`) and accepts explicit time/data updates; it contains no timer and remains reusable by adapters with their own event loop.
- `DisplaySession` owns the single automatic timer for interactive use: one timer while auto-time screens are attached, stopped when the last screen detaches, when fixed time is selected with `set_time()`, and on `close()`. One timer covers both clock refresh and feed-queue delivery, avoiding per-engine timers and repeated updates. A custom host may still call `poll()`/`refresh_time()` itself; the duplicate-time guard prevents redundant `Stage.now` writes.

### Layer Shell helper preparation (P2-4)

`prepare_helper.py` and `build_helper()` are the only places that compile the native helper. `LayerShellAdapter`/`_Helper` load the already-built library and raise a descriptive error when it is missing or cannot be loaded. Checks and the W3 live runner call `build_helper()` before creating Qt surfaces; the accepted W3 kits remain pinned to Core `v0.1.0`, and newly built kits keep the same helper source and build flow.

### Screen lifecycle boundaries (P2-5)

`DisplaySession` owns per-screen engine/adapter lifetimes, saved scene/asset/period selections, safe `detach_screen()` (idempotent, exception-safe cleanup and signal disconnection), and `reconcile_screens()`. Reconcile handles removed screens, invalid/replaced `QScreen` objects and `LayerShellAdapter.dismissed`, recreating only the affected screen with its previous settings. Optional `track_screens=True` connects `QGuiApplication.screenAdded/screenRemoved` and reconciles automatically; the default remains manual so existing checks and custom hosts keep control. `stop_screen_tracking()` disables automatic reconciliation, and `close()` marks the session closed: subsequent `poll()`, `reconcile_screens()` or tracking calls cannot recreate screens or engines, and `attach_screen()` is rejected. The future application owns the Qt event loop, deciding which screens are active, settings/tray/UI; adapters expose `dismissed` and never access destroyed surfaces.

### GNOME reuse boundary (P2-6)

`engine.py` has no Layer Shell, compositor or native helper dependency; all LayerShellQt code is isolated in `adapters/layer_shell.py` and the native helper, and quote channels are separate in `feeds.py`. However the current engine still directly creates and exposes a concrete `QQuickView` (`RenderEngine._view`, `surface`), and `EngineHost.qml` is loaded into that Qt Quick window. This is a confirmed architectural limitation for GNOME Shell reuse, not a runtime defect of W1–W4.2.

Minimal future boundary (requires a separate design decision for the refactor, not implemented now): keep the logical operations (`set_scene`, `set_city`, `set_data`/pending state, `set_time`/`refresh_time`, pause/resume/resize, release) and inject/separate a render backend that owns the Qt Quick view/surface and exposes a frame-ready or texture/presenter output. A GNOME adapter would run Qt rendering offscreen (`QQuickRenderControl`/FBO or equivalent) and share GPU frames via a texture/dmabuf/PipeWire-style mechanism; otherwise `grabWindow()` costs a CPU copy per frame (about 3.7 MB per 1280×720 frame) and is suitable only for fallback/debug capture. GNOME Shell extensions cannot host a `wlr-layer-shell` surface, so the current Layer Shell presentation path is not reusable there; the GNOME editor itself is out of scope.

### Resource release (P2-7)

`RenderEngine.release()` now clears the scene, quote, JS/QML references (`_js`, `_read_quote`, `_decimals`, city) and processes deferred deletion immediately when a Qt application exists; partial constructor failures use the same disposal path. `LayerShellAdapter.close()` clears its engine/helper/surface references and initialization failures disconnect any partial subscriptions. `DisplaySession.attach_screen()`/`detach_screen()`/`close()` use exception-safe cleanup, stop timers/tracking, keep selections for reconnection, and repeated attach/detach cycles leave no active entries or owned surfaces. Physical GPU/QML driver memory reclamation and future app-level caches remain outside this prototype.

## Standalone live-verification kits (Hyprland and Niri)

### W6.5 verification kits (current Core v0.1.6, W6.4.1 fixes)

Separate W6.5 stands are built with `python3 tools/build-w6.5-kits.py`:

- `dist/coinpaper-wayland-w6.5-hyprland-kit.zip`;
- `dist/coinpaper-wayland-w6.5-niri-kit.zip`;
- `dist/coinpaper-wayland-w6.5-kits.sha256`.

They use the current Core `v0.1.6` from `core.lock`, the deterministic offline fixture and the W6.4.1 fixes; each archive contains `core.lock`, `core/core-manifest.json`, `kit.json` (version `w6.5-live-1`) and `manifest.json` with SHA-256 for every file. At startup `live_check` verifies the kit version/target, manifest, SHA-256, `core.lock` and the `core-manifest.json` pin `v0.1.6`. The published beta.2 hardware verification (Core `v0.1.5`) covered Omarchy/Hyprland on eDP-1 at 125% and 187.5%; no Sway, Niri or 4K beta.2 hardware runs were performed. The beta.3 hardware check (Core `v0.1.6`, historical beta.3 evidence, not a 0.1.0 qualification) covered a 125% eDP-1 night Landscape, tray, pause/resume, exit, wallpaper restoration and uninstall preserving settings/cache; 0.1.0 hardware checks on builds `5303e17`, `38a2d44` and `e43ba6f` are recorded in the 0.1.0 release section above (functional 4K verified on `5303e17`; physical 175%, Sway, Niri and 4K CPU/DRM load measurements remain outside the verified scope). W6.5.1 hardware records and archives built earlier remain historical Core `v0.1.3` artifacts, not beta.2/beta.3/0.1.0 qualification. `python3 tools/check-w6.5-kits.py --check-w3-history` verifies the archives, SHA-256, Core Git-object correspondence and unchanged historical W3 files. Historical W3 archives and `tools/build-w3-kits.py` on Core `v0.1.0` are not overwritten or changed. W6.5 kits are fixed-data stands with their own surfaces (not the installed candidate); run with `./run-live-check.sh --duration 90`; instructions are in `kits/w6.5/hyprland/` and `kits/w6.5/niri/`.

### Historical W3 kits (Core v0.1.0)

Ready-to-run archives for coordinated hardware testing can be built from this repository:

```sh
python3 tools/build-w3-kits.py
```

The build verifies Core `v0.1.0` (`923214f...`) for the accepted W3 kits and writes locally ignored archives to `dist/`. The exact accepted W3 archives reproduce from commit `950d64d`; later W4.1 changes keep the same Core pin.

- `dist/coinpaper-wayland-w3-hyprland-kit.zip`
- `dist/coinpaper-wayland-w3-niri-kit.zip`
- `dist/coinpaper-wayland-w3-kits.sha256`

Each archive is standalone and contains the Core runtime export with `core-manifest.json` (every file is SHA-256 checked by the runner), the engine, Layer Shell adapter, native helper source, deterministic fixture, `run-live-check.sh`, `kit.json` (version `w3-live-4`) and bilingual instructions (`README.ru.md`, `README.md`). The native helper is compiled into `.local/` inside the extracted kit; no system packages or settings are changed. Instructions are also available in the repository at `kits/hyprland/README.ru.md` and `kits/niri/README.ru.md`.

Extract the needed kit into a writable directory in the agreed test session, then run:

```sh
./run-live-check.sh --duration 300
```

Useful options: `--duration 0` until `Ctrl+C`; `--results-dir DIR`; `--require-full` (exit code 2 if required W3 coverage is incomplete, including interruption by `Ctrl+C` or unconfirmed visibility); `--external-screenshots` (explicit opt-in for `grim` compositor captures, which may contain other windows; by default only internal `QQuickView::grabWindow()` frames are saved). Internal rendering and actual visibility are separate: on Hyprland visibility is checked with `hyprctl -j layers` (a confirmed opaque full-output cover above the wallpaper yields FAIL; same-level or partial/translucent overlap is reported as a potential conflict or confirmed partial overlap without FAIL; missing or incomplete data yields `UNVERIFIED`), and with `--external-screenshots` additionally from two external `grim` captures; on Niri without `--external-screenshots` visibility stays `UNVERIFIED`. Full `--require-full` coverage requires confirmed visibility (`visibility_confirmed`) and is not granted from `grabWindow()` alone. The kit refuses to start on a foreign or ambiguous compositor environment: the active compositor is taken from a unique `XDG_CURRENT_DESKTOP` together with its own runtime marker (`HYPRLAND_INSTANCE_SIGNATURE`, `SWAYSOCK` or `NIRI_SOCKET`), while inherited markers from an outer nested session are ignored; conflicting or insufficient evidence yields `unknown` and a failed check instead of a false PASS. Reconnect coverage counts only the return of an output with the same name, not adding a different output. While it runs, the tester verifies that Aurora is visible on every monitor, temporarily changes output scale through compositor settings/commands to 125%, 150% and 175% with pauses, connects/disconnects/reconnects a second monitor, and puts the system to sleep and wakes it. The kit automatically saves results in `results/run-YYYYMMDD-HHMMSS-PID/`: `summary.json`, `report.md`, `events.jsonl`, `run.log`, `screenshots/` and `layers/` with `hyprctl -j layers` diagnostics (internal `grabWindow` frames by default; external `grim` only with `--external-screenshots`). It watches `QScreen` changes, recreates adapters after dismissal/hotplug, releases resources on monitor removal, detects sleep/wake by wall-clock versus monotonic time jump, and checks no double scaling (`output_scale == 1.0`, logical size equals `QScreen`).

Regression tests cover nested-session and conflicting compositor environments for Hyprland, Sway and Niri, strict same-name reconnect accounting, strict `--require-full` exit codes on interruption, opt-in external screenshots, `hyprctl -j layers` parsing, layer occlusion and the `UNVERIFIED` status (`python3 -m unittest discover -s tests -v`). The kit runner was validated under isolated Sway without touching the active desktop: Core manifest verification, separate internal render and visibility checks (`UNVERIFIED` without external captures and `PASS` with `--external-screenshots`), initial frame/motion checks, runtime 125/150/175% changes, adding/removing/reconnecting an output, resource release and result files all passed; actual sleep/wake detection requires a real suspend cycle and was not exercised in the isolated session. Live Hyprland/Niri runs remain outside this repository check.
