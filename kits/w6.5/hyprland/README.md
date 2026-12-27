# Coinpaper Wayland · W6.5 verification kit · Hyprland

Standalone live-check stand `w6.5-live-1` for an agreed Hyprland test session.
The kit creates its **own** Aurora surfaces (scope
`coinpaper-w3-live-hyprland-<screen>`) with the deterministic offline
BTC/USD 24H Coinbase fixture; it is not the installed application and does not
use real quotes, settings, tray or autostart. Do not run it together with an
installed Coinpaper Wayland on the same output.

## Contents

- `run-live-check.sh` — stand launcher;
- `coinpaper_wayland/` — engine, Layer Shell adapter, helper and `live_check`
  with the W6.4.1 fixes;
- `core/` — `v0.1.3`
  (`342db601c44a591bc9317e9e8f745d26db7d3727`) runtime exported from Git
  objects plus `core-manifest.json` (27 files);
- `core.lock` — Core `v0.1.3` pin and SHA-256 for every file;
- `fixtures/btc_24h.json` — deterministic fixture;
- `kit.json`, `manifest.json` — kit version/target/Core pin and SHA-256 of
  every kit file;
- `README.md`, `README.ru.md`.

## Integrity checks

At startup `live_check` verifies `kit.json` (`kit_version: w6.5-live-1`,
target, Core version, `engine.py` and fixture SHA-256), `manifest.json`
(exact file set, modes, sizes and SHA-256), `core.lock` and
`core/core-manifest.json` (`v0.1.3` tag/commit, 27-file set and SHA-256).
Any mismatch aborts before surfaces are created. Core Git-object
correspondence is checked at build time and by the separate verifier with
access to the Core repository (`export_core` checks the annotated tag,
`runtime.txt` and blob objects).

## Requirements and run

Requires a Hyprland session with `WAYLAND_DISPLAY`, Python 3 with
PySide6/Qt 6.12.1, `g++`, `pkg-config`, Qt 6 headers and `layer-shell-qt`; no
network is used. External `grim` captures require explicit
`--external-screenshots`.

```sh
unzip coinpaper-wayland-w6.5-hyprland-kit.zip
cd coinpaper-wayland-w6.5-hyprland-kit
./run-live-check.sh --duration 90
```

Use `--duration 90` for W6.5 M2 (175% scale); run only the stand while the
installed candidate is closed. Options: `--duration N`, `--duration 0` until
`Ctrl+C`, `--results-dir DIR`, `--require-full`, `--external-screenshots`.
Results are written to `results/run-YYYYMMDD-HHMMSS-PID/`: `summary.json`,
`report.md`, `run.log`, `events.jsonl`, optional `screenshots/` and
`layers/`.

## Checks

- Aurora startup with the fixture plus internal frames/motion per `QScreen`;
- `output_scale == 1.0` and logical-size matching;
- Hyprland visibility per W6.4.1: the own surface requires full geometry,
  `alpha > 0.01` and full coverage; global logical coordinates use
  `hyprctl -j monitors`; an opaque full-output upper layer gives `blocked`;
  same-level is only `potential_conflict`; a partial/translucent upper layer
  gives `confirmed_partial_overlap` without FAIL; transparent surfaces are
  ignored; incomplete data gives `UNVERIFIED`;
- optional external confirmation with two `grim` captures.

## Limitations

This kit verifies only the fixed-fixture stand with its own surfaces; the
installed app, real quotes, settings, tray and autostart are not checked.
Hardware runs are performed by the coordinator/owner in the agreed session;
physical DRM/hotplug/sleep and other scenarios are outside this check.
Historical W3 kits pinned to Core `v0.1.0` remain separate and are not
overwritten.
