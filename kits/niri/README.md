# Coinpaper Wayland · live W3 verification kit · Niri

Standalone kit for an agreed live check of the Aurora wallpaper layer in a Niri test session. The kit does not start itself, install packages or change Niri settings, system wallpaper, autostart or user services. During the check it maps Layer Shell `bottom` layers and saves results to `results/`; resources are released on exit.

## Contents

- `run-live-check.sh` — check launcher.
- `coinpaper_wayland/` — engine, Layer Shell adapter, native helper `native/layershell_helper.cpp` and the live-check runner.
- `core/` — Coinpaper Core v0.1.0 runtime export from Git objects of commit `923214f2616c45e850d37b888d596a8f38abae88` plus `core-manifest.json`. Every file is SHA-256 verified at startup; Core is not edited.
- `fixtures/btc_24h.json` — deterministic offline BTC/USD 24H Coinbase fixture.
- `kit.json` — kit version and build metadata.

## Live session requirements

- Niri session with a working Wayland display (`WAYLAND_DISPLAY`); use an agreed test session or profile.
- Python 3 with PySide6/Qt Quick 6.12.1, `g++`, `pkg-config`, Qt 6 headers and `layer-shell-qt`.
- Internal `QQuickWindow::grabWindow()` frames are used by default and do not capture other windows. External `grim` screenshots are enabled only explicitly with `--external-screenshots`.
- Read-only `niri msg --json outputs` and `niri --version` are used for output information; no settings are changed. If the command format differs in your Niri version, raw output is saved and scale is estimated from `QScreen`/Qt DPR (and an external screenshot with `--external-screenshots`).
- Niri layer order is not queried by this kit: without `--external-screenshots` actual wallpaper visibility stays `UNVERIFIED` and does not count toward full coverage.
- No network is used.

The kit refuses to run when the detected compositor does not match its Niri target; a foreign compositor is recorded as a failed check. The active compositor is determined from `XDG_CURRENT_DESKTOP` and its runtime marker (`HYPRLAND_INSTANCE_SIGNATURE`, `SWAYSOCK` or `NIRI_SOCKET`); an inherited marker from an outer nested session is ignored when `XDG_CURRENT_DESKTOP` uniquely identifies the active compositor and its marker is present. A contradictory environment (several recognised compositors, missing marker for the indicated compositor, an unrecognised desktop, or several markers without an unambiguous `XDG_CURRENT_DESKTOP`) yields `unknown` and a failed check instead of a false PASS.

The first run builds the LayerShellQt helper into `.local/coinpaper-wayland/` inside the kit directory. No system packages are installed.

## Running

1. Use the agreed test session/profile. Close private windows and notifications: `grim` screenshots may contain screen contents. Do not run the kit on a production session without agreement.
2. Extract the archive to a writable directory (results and `.local/` are written there) and enter it:

```sh
unzip coinpaper-wayland-w3-niri-kit.zip
cd coinpaper-wayland-w3-niri-kit
./run-live-check.sh --duration 300
```

Useful options: `--duration 300` sets observation time in seconds (default 180); `--duration 0` waits until `Ctrl+C`; `--results-dir DIR` selects the results directory; `--require-full` returns exit code 2 when coverage is incomplete (including interruption by `Ctrl+C`); `--external-screenshots` explicitly allows `grim` compositor captures (may include other windows; by default only internal `grabWindow` frames are saved).

3. While it runs (usually 3–5 minutes):
   - confirm Aurora is visible on every monitor; the first frame is saved automatically;
   - temporarily change the output scale using normal Niri settings/commands to 125%, 150% and 175%, pausing 3–4 seconds after each change (the kit does not change scale itself); restore the original scale afterwards if desired;
   - connect a second monitor (if available), wait for Aurora, disconnect it and reconnect it with 3–4 second pauses;
   - suspend the system normally and wake it; wait 5–10 seconds after wake;
   - finish by timer or `Ctrl+C`; results are saved on `Ctrl+C` too.

4. Results are saved automatically in `results/run-YYYYMMDD-HHMMSS-NNN/`:
   - `summary.json` — full checks, events and coverage;
   - `report.md` — concise report;
   - `run.log`, `events.jsonl` — log and events;
   - `screenshots/` — screen captures (source recorded in the report).

Exit codes: `0` — all executed checks passed (and full coverage with `--require-full`); `1` — a check failed; `2` — checks passed but required coverage was not observed with `--require-full`. Share the `results/` folder locally with the coordinator; do not publish it if it contains personal data.

## Checks

- Aurora BTC/USD/24H startup using the Core v0.1.0 fixture without network;
- for every `QScreen`: `bottom` layer creation, engine logical size matching the screen, `output_scale == 1.0` (no double scaling), non-empty internal frame and motion at constant price (`render`/`render:motion`);
- actual wallpaper visibility separate from internal rendering (`visibility`): on Niri without `--external-screenshots` it is marked `UNVERIFIED`; with explicit `--external-screenshots` it is additionally confirmed by two external `grim` captures; occlusion or missing data never yields a false PASS;
- output scale/geometry changes: re-synchronization, scale estimate from Niri output information/Qt DPR (and external screenshot with `--external-screenshots`), coverage of 125%, 150%, 175%;
- simultaneous multi-monitor: separate engine and adapter per screen;
- monitor disconnect/reconnect: dismissed layer, adapter close, `QQuickView` destruction after deferred deletion, signal cleanup and new adapter creation; reconnect counts only when an output with the same name returns, adding a different output does not count as reconnect;
- sleep/wake: wall-clock vs monotonic jump detection and frame/motion verification after wake;
- final release of all screen resources and absence of critical QML/shader messages;
- full `--require-full` coverage requires confirmed visibility (`visibility_confirmed`) and is not granted from `grabWindow()` alone.

## Limitations

- Live Niri and Hyprland runs were not executed in the developer sandbox: the Niri binary is absent and there is no `/dev/dri`/dmabuf parent; the active desktop was not used. The kit was validated in isolated Sway; hardware testing is coordinated by the coordinator with the user.
- The kit does not change scale, monitor configuration, wallpaper or system settings. Scale, monitor and sleep events are triggered by the tester.
- Sleep/wake detection relies on wall-clock versus monotonic time; if a VM or clock setup does not produce that jump, `coverage.sleep_wake_observed` stays `false`.
- External `grim` captures are enabled only by `--external-screenshots` and may include private windows. By default only internal layer frames are saved; results stay local.
- Focus and input interception were verified separately in W2 in isolated Sway; this kit focuses on W3. The `bottom` layer sits above the system `background` regardless of surface creation order and below normal windows; the standard level is supported by Hyprland, Sway and Niri, but live Niri verification remains for the coordinator and user.
