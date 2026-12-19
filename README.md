# Coinpaper Wayland

[По-русски](README.ru.md) · [Design and milestones](PLAN.md)

Planned live wallpapers for Hyprland, Sway and Niri. The W1 offscreen prototype and W2 isolated Layer Shell output are implemented; W3–W5 and production desktop integration are still planned.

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

Verified in the sandbox: Qt 6.12.1, Qt Quick `GraphicsApi.OpenGL` on Wayland via isolated Sway 1.12 headless/pixman, Mesa `llvmpipe` software rendering, output `1280x720 @2` (`640x360` logical), runtime changes to `960x540 @2` and `960x540 @1`. The headless Sway session has no `swaybg` and no real desktop wallpaper setting; preservation is checked by an unchanged isolated config sentinel and restored baseline. Pointer click-through is verified by the empty Wayland input region; the headless seat has no physical pointer device, so physical pointer injection was not tested. Hyprland, Niri, physical monitors/GPU, a live desktop session, GNOME Shell and W3 are not tested.
