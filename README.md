# Coinpaper Wayland

[По-русски](README.ru.md) · [Design and milestones](PLAN.md)

Planned live wallpapers for Hyprland, Sway and Niri. The W1 offscreen prototype is implemented; W2–W5 and Layer Shell output are still planned.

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

Verified on this machine in the sandbox: Qt 6.12.1, Qt Quick `GraphicsApi.OpenGL` via `xcb` in Xvfb, OpenGL 4.6 Compatibility Profile on Mesa 26.3.1 `llvmpipe` (software, 256-bit). Plain `QT_QPA_PLATFORM=offscreen` selects the Qt Quick Software backend, where `ShaderEffect` animation is not rendered, so the check rejects it. Physical GPU rendering, a live desktop session, a Wayland compositor, a Layer Shell surface, the real output-scale/DPI path and a GNOME adapter were not tested; those belong to W2 onward and the separate GNOME evaluation. Scale is applied by the engine as a scene transform, not as a compositor output scale.
