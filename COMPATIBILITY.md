# Coinpaper Wayland compatibility matrix

Release candidate `0.1.0-alpha.2` (updated 2026-12-26). This matrix records only
checks that were actually performed; isolated checks use the repository's
temporary XDG profiles and never touch the active desktop. It separates the
previous hardware runs, the hardware check with the new Core and the isolated
verification of the final installation kit.

## Tested environment

| Component | Tested environment |
|---|---|
| Python / PySide6 / Qt | Python 3.14.10, PySide6/Qt 6.12.1 |
| Layer Shell Qt | layer-shell-qt 6.8.3 (`libLayerShellQtInterface.so.6`) |
| Graphics in isolation | Mesa 26.3.1 `llvmpipe`, OpenGL 4.6 (software) |
| Compositor in isolation | Sway 1.12 headless/pixman, Qt QPA `wayland` |
| Core | `v0.1.3` (`342db601c44a591bc9317e9e8f745d26db7d3727`) |

## Hardware verification (Hyprland, Intel i915)

Previous hardware runs:

- W3.1 on Core `v0.1.0` kits: two physical displays, HDMI
  disconnect/reconnect, 125/150/200% scaling, sleep/wake, `bottom` layer order
  and visibility via `hyprctl`.
- W5.8 / alpha1-01 on the Core `v0.1.1` candidate kit (`c0d0a22`): Hyprland on
  Intel i915, eDP-1 1920×1080 at 125% and HDMI-A-1 3840×2160 at 200%;
  independent scenes, assets and periods; real exchange quotes; a working
  StatusNotifierItem system tray icon and menu; saving settings for a paused
  monitor and applying them after resume; the autostart toggle was checked in
  an isolated `hyprland.lua` without a real login. After an HDMI reconnect the
  stored settings were restored, but the Coinpaper Omarchy layer covered
  Coinpaper Wayland on HDMI.

Hardware check with the new Core (Core commit `af48175` / stable `v0.1.2`,
Wayland commit `4af350c` runtime from Git, temporary profile, without
installation or the tray):

- Hyprland on Intel i915; laptop eDP-1 1920×1080 at 125% showing Blueprint
  ETH 7D and external HDMI-A-1 3840×2160 at 200% showing Landscape SOL 1H
  Moscow; independent scenes, currencies/assets and periods; real exchange
  quotes; compact floating settings
  window 369×253 on eDP-1 (Russian interface); saving a paused monitor showed
  the pause notice and the setting applied after resume; the Landscape 4K
  optimization produced 610 successful IPC requests without timeouts across
  the initial and final measurements, with a maximum registered latency of
  339.64 ms in the last run (median 0.94 ms, 95th percentile 1.44 ms after
  resume; 2 s pause, resume reply 4.28 ms, first ping 63.83 ms). These are IPC
  request timings, not frame-presentation latency.

Final installation kit and current candidate:

- The published `0.1.0-alpha.1` kit (`9f70608`) uses Core `v0.1.2` and was
  verified in isolation earlier. The `0.1.0-alpha.2` release candidate uses Core
  `v0.1.3` and was verified only in isolation: Core provenance (27 files),
  earlier full automated test suite, isolated W4.2 Sway checks, southern
  Landscape sky engine test, reproducible kit build/verification, clean
  install, update from `0.1.0-alpha.1` with settings preserved, rollback and
  uninstallation. No separate hardware run was performed with Core `v0.1.3` or
  the new kit; the hardware results above apply to the previously tested
  runtime tree and candidate.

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
| **Hyprland** | Previous runs: W3.1 on Core `v0.1.0` (two physical displays, HDMI reconnect, 125/150/200%, sleep/wake, layer order) and alpha1-01 on Core `v0.1.1` (Intel i915, eDP 1920×1080 @125%, HDMI 3840×2160 @200%, independent scenes/assets/periods, real quotes, tray, paused-monitor settings). New-Core check on `af48175`/`v0.1.2` with Wayland `4af350c`: Intel i915, laptop eDP 1920×1080 @125%, external HDMI 3840×2160 @200%, independent Blueprint ETH 7D / Landscape SOL 1H Moscow, real quotes, compact floating settings window, paused-monitor save applied after resume, 610 IPC requests without timeouts and maximum 339.64 ms in the last run. The final kit was not hardware-tested. | Unit tests for compositor detection, autostart config format, layer visibility parsing and reconnect accounting. No Hyprland runtime in the sandbox (no `/dev/dri`; Aquamarine `CBackend::create()` fails). | 175% scaling; simultaneous operation with Coinpaper Omarchy (wallpaper layers may overlap — use one wallpaper service at a time); real login/reboot with autostart; clean-machine/other-distribution checks; long-duration GPU/thermal/battery and IPC behavior beyond short runs; live tray panel was confirmed only in the previous hardware run, not with the new Core or final kit. |
| **Sway** | Not performed on physical hardware or a live desktop. | W2 Layer Shell output and click-through; W3 Sway 1.12 headless/pixman with 125/150/175% scaling, two virtual `1280x720` outputs, mixed scales, hotplug, simulated sleep, synthetic background coexistence; W4.1 scenes, W4.2 quotes/cache/clock, W4.4 app/settings/IPC, W4.6 autostart config, W4 load measurements in isolation; W5.2–W5.7 install/update/uninstall (historical pins), W5.11 Sway data/display checks with Core `v0.1.2` and current Core `v0.1.3` W4.2 Sway and southern-sky engine checks in isolated profiles. | Hardware check on physical displays/GPU, real suspend, real `swaybg`/other wallpaper daemon coexistence, real tray panel, live login autostart, full live W4/W5 desktop session. |
| **Niri** | Not performed. Niri is not installed on the test machine. | Only unit-level compositor detection, autostart format (`//` markers) and shared adapter-independent engine logic; no Niri session was run. | All runtime checks on Niri: Layer Shell output, scaling, hotplug, sleep/wake, W4 settings/tray/quotes, W5 install/update/uninstall, autostart. Treat Niri support as unverified in this alpha. |

## Other limitations relevant to compatibility

- Risk of mutual wallpaper overlap when Coinpaper Wayland and Coinpaper Omarchy
  run at the same time; use one wallpaper service at a time.
- No hardware verification of Niri or Sway; Sway is covered only by isolated
  headless/pixman checks and Niri only by unit/config logic.
- 175% scaling on Hyprland has not been verified on hardware (only in isolated
  Sway).
- A real login/reboot with autostart enabled has not been verified; only
  configuration writes and the settings-window toggle were checked in isolated
  profiles.
- The prebuilt native Layer Shell helper and Qt compatibility are limited to
  Linux `x86_64`, the `Qt_6.12` symbol in `libQt6Core.so.6` and
  `libLayerShellQtInterface.so.6`; W5.5 preflight loads the helper but does not
  create a Wayland surface or call its configure entry point, and other
  distributions or Qt/LayerShellQt versions remain unverified.
- The current candidate and previously published kit were verified only in
  isolation; clean-machine and other-distribution installation, long-running
  network recovery and long-duration desktop performance remain future work.
- The clock-skew hint appears in the no-quotes overlay only when no valid
  snapshot is shown; an already displayed quote keeps its graph and stale
  indication. Core detects skew only from HTTP `Date`/`Age` of received
  responses (HTTP 4xx/5xx and TLS failures provide no samples; missing `Age`
  counts as zero; concurrent waiters get the generic failure), without extra
  network requests. The release candidate `0.1.0-alpha.2` is local and untagged
  until publication is approved.

See [README.md](README.md) for the full W1–W5 history and
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for dependency notices.
