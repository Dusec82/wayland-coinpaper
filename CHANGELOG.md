# Changelog

All notable changes to Coinpaper Wayland are recorded here. Versions follow
semantic versioning; this is the initial pre-release (`0.1.0-alpha.1`) local
release candidate. The bundled Core pin is stated separately for each release.

## 0.1.0-alpha.1 - 2026-12-21

Initial local release candidate of the Coinpaper Wayland live wallpaper
edition. It is not yet published or tagged.

### Added

- Wayland wallpaper edition built on the adapter-independent `RenderEngine`
  and the five Coinpaper Core scenes: Aurora, Landscape, Zen, Terminal and
  Blueprint.
- Per-monitor selection of scene, asset (BTC/ETH/SOL), period
  (1H/24H/7D/30D) and city, with persistent XDG settings and a bilingual
  settings window.
- Shared quote channels with XDG cache, background refresh, network recovery,
  stale-data marking and wall-clock ticking.
- Single-process application with IPC controls (`run`, `settings`, `pause`,
  `resume`, `toggle-pause`, `status`, `ping`, `close-settings`, `quit`),
  optional StatusNotifierItem tray and opt-in compositor autostart.
- Layer Shell presentation on the `bottom` layer through a small native
  helper, with click-through input handling, per-screen geometry and explicit
  helper preparation.
- Reproducible standalone installation kit for Core `v0.1.1` with user-level
  install, transactional update and rollback, safe uninstallation, runtime
  dependency compatibility preflight, bundled Core provenance verification and
  bilingual documentation.
- MIT project license, third-party/dependency notices, release notes, user
  quick-start guides and a compatibility matrix.

### Changed

- The release kit version is now `0.1.0-alpha.1`; the archive is
  `coinpaper-wayland-install-0.1.0-alpha.1.zip` with a separate `.sha256`.
- The bundled Core remains pinned to stable `v0.1.1`
  (`ae8b8e7effbec711a03c431a464a0f8deeaec0cd`). Accepted W3 live kits remain
  pinned to `v0.1.0`.

### Verified

- Isolated W1–W2 checks in Xvfb and Sway headless/pixman with software OpenGL.
- W3 Sway scaling, multi-output, hotplug, simulated sleep and synthetic
  background coexistence; W3.1 Hyprland hardware check on two physical
  displays (HDMI reconnect, 125/150/200% scaling, sleep/wake, layer order).
- W4 features and load measurements in isolation; W5.1–W5.7 targeted
  installation, update, rollback, uninstall, licensing and release-kit checks.
- Deterministic rebuild of the release ZIP and SHA-256 verification; targeted
  install, update from the previous kit and uninstall checks in isolated
  `bwrap` profiles.

### Limitations

- Niri was not verified in a real or isolated Niri session.
- Sway was verified in isolated headless sessions only, not on physical
  hardware; Hyprland W3.1 hardware checks did not cover W4 live features,
  the tray, autostart login or 175% scaling.
- Physical GPU rendering/desktop performance, clean-machine/other-distribution
  installation, live exchange feeds, live tray panels and real login autostart
  remain unverified. See [COMPATIBILITY.md](COMPATIBILITY.md) and the Known
  limitations section in the README.
