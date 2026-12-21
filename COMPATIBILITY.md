# Coinpaper Wayland compatibility matrix

Release candidate `0.1.0-alpha.1` (2026-12-21). This matrix records only
checks that were actually performed; isolated checks use the repository's
temporary XDG profiles and never touch the active desktop.

## Tested environment

| Component | Tested environment |
|---|---|
| Python / PySide6 / Qt | Python 3.14.10, PySide6/Qt 6.12.1 |
| Layer Shell Qt | layer-shell-qt 6.8.3 (`libLayerShellQtInterface.so.6`) |
| Graphics in isolation | Mesa 26.3.1 `llvmpipe`, OpenGL 4.6 (software) |
| Compositor in isolation | Sway 1.12 headless/pixman, Qt QPA `wayland` |
| Core | `v0.1.1` (`ae8b8e7effbec711a03c431a464a0f8deeaec0cd`) |

## Binary kit requirements

The prebuilt binary kit targets Linux `x86_64`. Its native Layer Shell helper
requires the system `libQt6Core.so.6` to export the versioned symbol
`Qt_6.12` (Qt 6.12 ABI) and requires the system Layer Shell Qt library
`libLayerShellQtInterface.so.6`; W5.5 preflight rejects an incompatible system
before installation or update. These requirements do not replace the matrix
below, which records compositor checks.

## Hyprland, Sway and Niri

| Compositor | Hardware / real desktop checks | Isolated checks | Not performed / limitations |
|---|---|---|---|
| **Hyprland** | W3.1 accepted: two physical displays, HDMI disconnect/reconnect, 125/150/200% scaling, sleep/wake, `bottom` layer order and visibility via `hyprctl`. | Unit tests for compositor detection, autostart config format, layer visibility parsing and reconnect accounting. No Hyprland runtime in the sandbox (no `/dev/dri`; Aquamarine `CBackend::create()` fails). | 175% scaling; live W4 desktop session (settings window, tray, performance); live install/update/uninstall; real login autostart; physical GPU/desktop load for W4. |
| **Sway** | Not performed on physical hardware or a live desktop. | W2 Layer Shell output and click-through; W3 Sway 1.12 headless/pixman with 125/150/175% scaling, two virtual `1280x720` outputs, mixed scales, hotplug, simulated sleep, synthetic background coexistence; W4.1 scenes, W4.2 quotes/cache/clock, W4.4 app/settings/IPC, W4.6 autostart config, W4 load measurements in isolation; W5.2–W5.7 install/update/uninstall in isolated offscreen profiles. | Physical GPU/monitors, real suspend, real `swaybg`/other wallpaper daemon coexistence, real tray panel, live login autostart, full live W4/W5 desktop session. |
| **Niri** | Not performed. Niri is not installed on the test machine. | Only unit-level compositor detection, autostart format (`//` markers) and shared adapter-independent engine logic; no Niri session was run. | All runtime checks on Niri: Layer Shell output, scaling, hotplug, sleep/wake, W4 settings/tray/quotes, W5 install/update/uninstall, autostart. Treat Niri support as unverified in this alpha. |

## Other limitations relevant to compatibility

- Isolated checks were performed on one host and one Qt/LayerShellQt/Mesa
  combination; clean-machine and other-distribution verification remains
  future work.
- Physical GPU rendering, desktop/compositor load, battery/thermal behavior
  and 4K/high-refresh outputs were not measured.
- Live exchange feeds, long-running network recovery, real StatusNotifierItem
  panels and real login/reboot autostart were not verified.
- The prebuilt native Layer Shell helper matches the Qt 6/LayerShellQt ABI of
  the build host; W5.5 preflight rejects a kit that cannot be loaded by the
  selected Python before installation or update.
- The W5.1–W5.7 runtime/install checks are isolated; W3.1 is the only hardware
  verification on a physical desktop.

See [README.md](README.md) for the full W1–W5 history and
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for dependency notices.
