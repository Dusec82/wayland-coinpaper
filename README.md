# Coinpaper Wayland

[По-русски](README.ru.md) · [Design and milestones](PLAN.md)

Planned live wallpapers for Hyprland, Sway and Niri. W1 offscreen rendering, W2 isolated Layer Shell output and W3 Sway scaling/monitor checks are implemented. Hyprland and Niri verification, W4–W5 and production desktop integration remain open.

The first prototype uses Coinpaper Core v0.1.0, Aurora and offline market fixtures. The same renderer must support offscreen output and a Layer Shell adapter. A future GNOME Shell adapter should reuse it unchanged.

## W1 offscreen prototype

The adapter-independent `RenderEngine` loads Core `Stage.qml` directly and receives the scene, normalized quote data, time, logical size and output scale. It exposes a Qt Quick render surface to display adapters and supports resize, pause, resume and release. The W1 `OffscreenAdapter` uses that surface only for the isolated check.

- Core source: Coinpaper Core tag `v0.1.0`, commit `923214f2616c45e850d37b888d596a8f38abae88`. The check verifies the annotated tag and full commit, then exports the files listed in `runtime.txt` from Git objects into a temporary directory. Core files are not copied into this repository and are not edited.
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

The `LayerShellAdapter` attaches the unchanged `RenderEngine` surface to a Wayland background layer through a small native LayerShellQt helper. The helper maps the `QQuickView` window with:

- layer `background`, anchors on all four edges and exclusive zone `-1`;
- keyboard interactivity `none` and `activateOnShow` disabled;
- `Qt::WindowTransparentForInput`, which makes Qt Wayland send an empty `wl_surface` input region (click-through);
- engine logical size synchronized to the screen while Qt applies the output device pixel ratio; the engine receives scale `1.0` to avoid double scaling.

The helper is built on demand from `coinpaper_wayland/native/layershell_helper.cpp` into the ignored `.local/coinpaper-wayland/` directory using `g++`, `pkg-config`, Qt 6 development headers and `layer-shell-qt`. No system packages are modified.

### Reproducible W2 check

Requirements: the W1 requirements plus `sway`, `swaymsg`, `grim`, `foot`, `wtype`, `xvfb-run`, `g++`, `pkg-config`, Qt 6 and `layer-shell-qt` development files. From the repository root:

```sh
./tools/check-w2.sh
```

The check creates a private temporary `XDG_RUNTIME_DIR` and isolated config/cache/data directories, starts one headless Sway (`WLR_BACKENDS=headless`, `WLR_RENDERER=pixman`) with a single `1280x720` output at scale `2` (logical `640x360`), connects Qt through `QT_QPA_PLATFORM=wayland` and software OpenGL, and stops Sway and probes on exit. It verifies:

- the same Aurora/BTC/24H fixture and unchanged `engine.py` (SHA-256 compared between adapters) through the Layer Shell adapter;
- a focused `foot` window keeps focus and receives `wtype` keyboard input while the layer is mapped;
- background layer `0`, anchors `15`, exclusive zone `-1`, keyboard interactivity `none` and an empty `wl_surface` input region in the Wayland protocol log;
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

- coexistence with an already-running background layer service: the previous wallpaper is visible, Aurora maps above it while the service stays alive, the previous wallpaper is restored after Aurora exits, and the baseline returns after the previous service exits;
- fractional scaling at 125% (`1280x720 -> 1024x576`), 150% (`1920x1080 -> 1280x720`) and 175% (`1680x840 -> 960x480`), including animation motion at 125%;
- mixed scales and independent per-screen settings: Aurora at 125% and Zen at 150% on two simultaneous outputs, with pausing the second screen leaving the first animating;
- disconnecting the second output: the layer is dismissed, `QQuickView` is destroyed, the screen subscription is cleared and the primary output stays intact;
- reconnecting a new output at 175% and changing its scale to 150%, with the new adapter bound to the new `QScreen` and synchronized to logical geometry;
- removing the primary screen: the default adapter rebinds its `geometryChanged` subscription to the surviving screen and releases cleanly;
- simulated sleep/return with a Sway output `power off`/`power on` cycle plus engine pause/resume, restoring the frame and resuming motion;
- unchanged isolated Sway background config sentinel and no Qt/QML messages.

### W3 verified conditions and limitations

Verified in the sandbox: Sway 1.12 headless/pixman, Qt 6.12.1 Wayland/OpenGL (`llvmpipe`). With fractional Sway scales 1.25, 1.5 and 1.75, Qt 6.12 reports `QScreen.devicePixelRatio() == 2.0` while the Sway logical rect is `physical / scale`; the adapter keeps engine `output_scale == 1.0` and the captured compositor frame equals the physical output mode, avoiding double scaling.

Hyprland 0.57.2 and Niri are **not verified**. The Niri binary is not installed and system package installation is not permitted. Isolated Hyprland starts in this sandbox fail with `CBackend::create() failed!` because Aquamarine needs a DRM/GBM allocator or a dmabuf-capable parent, while the sandbox has no `/dev/dri` and Sway's GLES2 renderer also fails without a DRM fd. The active desktop session was not used. Coexistence was tested against an isolated synthetic background layer service, not a real `swaybg`/`hyprpaper`/`swww` daemon (none are installed). Physical monitors/GPU, real system suspend/VRAM loss and W4–W5 remain unverified.

## Standalone live-verification kits (Hyprland and Niri)

Ready-to-run archives for coordinated hardware testing can be built from this repository:

```sh
python3 tools/build-w3-kits.py
```

The build verifies Core `v0.1.0` (`923214f...`) and writes locally ignored archives to `dist/`:

- `dist/coinpaper-wayland-w3-hyprland-kit.zip`
- `dist/coinpaper-wayland-w3-niri-kit.zip`
- `dist/coinpaper-wayland-w3-kits.sha256`

Each archive is standalone and contains the Core runtime export with `core-manifest.json` (every file is SHA-256 checked by the runner), the engine, Layer Shell adapter, native helper source, deterministic fixture, `run-live-check.sh`, `kit.json` and bilingual instructions (`README.ru.md`, `README.md`). The native helper is compiled into `.local/` inside the extracted kit; no system packages or settings are changed. Instructions are also available in the repository at `kits/hyprland/README.ru.md` and `kits/niri/README.ru.md`.

Extract the needed kit into a writable directory in the agreed test session, then run:

```sh
./run-live-check.sh --duration 300
```

Useful options: `--duration 0` until `Ctrl+C`; `--results-dir DIR`; `--require-full` (exit code 2 if required W3 coverage is incomplete, including interruption by `Ctrl+C`); `--external-screenshots` (explicit opt-in for `grim` compositor captures, which may contain other windows; by default only internal `QQuickView::grabWindow()` frames are saved). The kit refuses to start on a foreign or ambiguous compositor environment: the active compositor is taken from a unique `XDG_CURRENT_DESKTOP` together with its own runtime marker (`HYPRLAND_INSTANCE_SIGNATURE`, `SWAYSOCK` or `NIRI_SOCKET`), while inherited markers from an outer nested session are ignored; conflicting or insufficient evidence yields `unknown` and a failed check instead of a false PASS. Reconnect coverage counts only the return of an output with the same name, not adding a different output. While it runs, the tester verifies that Aurora is visible on every monitor, temporarily changes output scale through compositor settings/commands to 125%, 150% and 175% with pauses, connects/disconnects/reconnects a second monitor, and puts the system to sleep and wakes it. The kit automatically saves results in `results/run-YYYYMMDD-HHMMSS-PID/`: `summary.json`, `report.md`, `events.jsonl`, `run.log` and `screenshots/` (internal `grabWindow` frames by default; external `grim` only with `--external-screenshots`). It watches `QScreen` changes, recreates adapters after dismissal/hotplug, releases resources on monitor removal, detects sleep/wake by wall-clock versus monotonic time jump, and checks no double scaling (`output_scale == 1.0`, logical size equals `QScreen`).

Regression tests cover nested-session and conflicting compositor environments for Hyprland, Sway and Niri, strict same-name reconnect accounting, strict `--require-full` exit codes on interruption, and opt-in external screenshots (`python3 -m unittest discover -s tests -v`). The kit runner was validated under isolated Sway without touching the active desktop: Core manifest verification, initial frame/motion checks, runtime 125/150/175% changes, adding/removing/reconnecting an output, resource release and result files all passed; actual sleep/wake detection requires a real suspend cycle and was not exercised in the isolated session. Live Hyprland/Niri runs remain for the coordinator and user.
