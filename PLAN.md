# Coinpaper Wayland design and milestones

## Component boundaries

Support Hyprland, Sway and Niri independently of Omarchy, Plasma and Quickshell. The first prototype must allow a future GNOME Shell adapter to reuse the renderer. The extension itself is out of scope.

- [Coinpaper Core](https://github.com/Dusec82/coinpaper-core) owns scenes, shaders, quotes and astronomy. The current runtime pin is `v0.1.1-alpha.3` against `3505e9d0f90d9f2d4ef51b6b15a54b395db25bc6`; accepted W3 kits remain pinned to `v0.1.0` (`923214f2616c45e850d37b888d596a8f38abae88`) for reproducibility. Verify the tag and full SHA; export runtime.txt files from Git objects and keep them intact. See Demo.qml, tests/Preview.qml and tests/gallery.py for sample inputs.
- The renderer owns timing, Stage.qml and animation. It accepts scene settings, data, time, size and scale. Support resize, pause, resume and shutdown. Expose frames or a render target without requiring CPU readback on every frame.
- The output adapter owns display discovery, lifecycle and presentation. Keep compositor and Layer Shell dependencies here. Adding another adapter must leave Core and the renderer unchanged.
- The edition owns its preferences and cache, bundles a verified Core and has an independent version.

## Milestones and acceptance criteria

### W1. Offscreen prototype

Run Aurora with deterministic BTC/USD 24H fixtures and controlled time, offline without Layer Shell. One repeatable check should verify clean QML and shader loading, nonblank frames, motion at a fixed price, dimensions after resize and scale changes, pause, resume and clean shutdown. Compare an animated region away from labels and clocks with a tolerance for rendering noise. Record the Qt version, graphics backend and actual test conditions.

### W2. Layer Shell output

Present the same Aurora on a background surface on one display in an isolated session. Repeat the W1 checks with identical inputs and an unchanged renderer. Verify that wallpaper does not take input or focus. Exiting must remove the surface and preserve desktop background settings. Compare both adapters.

### W3. Compositors and displays

Verify Hyprland, Sway and Niri separately. Record versions, resolutions, scales and outcomes. Check independent settings, mixed scaling, display hotplug, suspend, resume and resource cleanup. Distinguish simulations from physical tests.

### W4. Edition features

Support five scenes, BTC/ETH/SOL, 1H/24H/7D/30D and city settings. Share feeds by asset and range. Check cache and network recovery. Add settings, tray controls, a fallback without a tray and optional autostart. Measure resource use during animation, pause and dual display operation.

### W5. Distribution

Pin Core in core.lock and verify provenance and licenses. Check standalone installation, upgrades preserving settings, rollback and removal in a test profile. Document dependencies and limitations in both languages. Evaluate GNOME frame transport separately. A working GNOME extension is not a Wayland release prerequisite.
