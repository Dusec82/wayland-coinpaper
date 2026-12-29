# Coinpaper Wayland quick start

**Release candidate `0.1.0-beta.3` is built on stable Core `v0.1.6` (`155ed0278b6289bfc83183378c2a1c4f5e9f75db`). The public beta.2 tag `v0.1.0-beta.2` (`113b824`) remains unchanged on Core `v0.1.5`; its historical verification is preserved below.**

This is a short guide for the `0.1.0-beta.3` release candidate: see
[COMPATIBILITY.md](COMPATIBILITY.md) and the limitations below.

The `0.1.0-beta.3` candidate bundles stable Core `v0.1.6`
(`155ed0278b6289bfc83183378c2a1c4f5e9f75db`); public beta.2 (`09a7d1d` is
beta.1; `113b824` is beta.2) remains on Core `v0.1.5`. Beta.3 builds on public
beta.2, keeps all beta.2 features and fixes, adds no new application features,
and has passed isolated software/kit checks: Core provenance/export for all 27
files, unchanged W3 `v0.1.0`, all five scene switches, pause/resume, pause color
snap, crisp Aurora regression, a moonlit-night Landscape probe, deterministic
kit build/verification, clean install, update from public beta.2 with settings
preserved and uninstall. **No physical hardware verification or 4K CPU/DRM
measurement has been performed for beta.3/Core `v0.1.6`.** The public beta.2
hardware verification below is historical Core `v0.1.5` evidence and does not
qualify beta.3.

## Requirements and beta.1-approved scope

- Linux `x86_64` with a Wayland compositor. Approved beta.1 scope: Omarchy /
  Arch Linux is the primary environment, Hyprland the primary compositor, Sway
  preliminary and Niri experimental. Fedora 45 and openSUSE Tumbleweed are
  deferred until separate checks. Beta.3 adds no new features; its physical
  hardware qualification is still pending, and historical Sway/Niri evidence is
  not beta.2 or beta.3 hardware qualification.
- **Qt ABI symbol:** the system `libQt6Core.so.6` must provide the versioned
  symbol `Qt_6.12` (Qt 6.12 ABI); the system Layer Shell Qt library
  (`libLayerShellQtInterface.so.6`) must also be present. The installer
  preflight rejects an incompatible system before changing files.
- Python 3 with PySide6/Qt 6 (tested with Python 3.14.10 and PySide6/Qt
  6.12.1); Layer Shell Qt was tested with 6.8.3 (W6.5) and 6.8.4 (clean Arch
  container).
- A working OpenGL/Wayland stack (Mesa or a vendor GPU driver).
- No root, system package modification or network connection is required for
  installation, update or uninstallation.

The beta.3 candidate bundles stable Core `v0.1.6`
(`155ed0278b6289bfc83183378c2a1c4f5e9f75db`). Relative to public beta.2 (Core
`v0.1.5`), it includes the Core 0.1.6 Landscape night-scene updates and Sky
moon/cloud interaction: only `Landscape.js`, `Sky.js` and `scripts/quotes.py`
changed (`User-Agent: Coinpaper-Core/0.1.6`); the runtime list, both shader
binaries, QML files and public interfaces are unchanged. `core.lock` records
the current 27-file runtime; no new runtime dependencies were added. The
release retains the W6.4.1 Hyprland visibility fixes and the settings-window
fix `5249824`: the exit button shows Close/Закрыть after a successful save and
Cancel/Отмена when new changes appear; viewing a monitor that inherits defaults
does not create an override.

Historical beta.2 verification (Core `v0.1.5`; not beta.3 qualification): the
`0.1.0-beta.2` build from commit `07d1a36` (release commit `09a7d1d`/`113b824`)
was verified in an isolated profile and updated from public beta.1; both ZIP
checksums matched, settings were preserved and four host configuration
checksums stayed unchanged. With a real BTC/USD 24H quote, visual checks
confirmed Aurora at 125% on eDP-1 1920×1080 (motion, data, crisp edges without
stripes, tray icon) and correct display at 187.5%; all five scenes (Aurora,
Landscape for Moscow, Terminal, Blueprint, Zen); the settings window with a
Landscape graph, Russian language and default Aurora; pause with price/graph
retained and glowing motion stopped; resumed motion; clean quit; return of the
standard Aurora BTC 1H wallpaper and removal of the test tray icon. The test
installation was removed while preserving profile settings and cache. A
supplementary nested Hyprland check showed a clean 175% first frame at 1344×756
with crisp edges and halo; the repeat scale-transition trial was invalid and is
not counted. Physical 175%, Sway, Niri and 4K were not hardware-verified for
beta.2.

Historical beta.1 verification (Core `v0.1.3`; not beta.2 or beta.3
qualification): the public `0.1.0-beta.1` build from commit `07d1a36` was
verified in an active Omarchy/Hyprland session (eDP-1 1920×1080 at 125%, one
screen, separate profile) and in a clean Arch `x86_64` rootless Podman container
(Python 3.14.10, Qt/PySide6 6.12.1, Layer Shell Qt 6.8.4, Mesa 26.3.3 llvmpipe
via Xvfb/xcb, window API OpenGL); the container is not a live Wayland session.
W6.5 M1–M5 on candidate `a38d462` and stands `bc01b66` remains a separate
historical basis on Core `v0.1.3`. Independent Core 0.1.5 verification checked
the nested Hyprland 175% -> 100% -> 175% sequence: deviation at the former strip
boundaries was 0 on both 175% passes and up to 0.5 at the left boundary at
100%, with no visible seam in any case (nested virtual output, not physical
DRM).

When no valid quote is available and Core exits with code 3 (at least two
exchange HTTP clocks agree within a minute and indicate a system-time offset of
at least five minutes), the overlay messages and hint are localized (`LOADING
QUOTES...` / `ЗАГРУЗКА КОТИРОВОК...`, `NO QUOTES AVAILABLE` / `НЕТ КОТИРОВОК`,
`CHECK THE SYSTEM DATE AND TIME` / `ПРОВЕРЬТЕ ДАТУ И ВРЕМЯ НА КОМПЬЮТЕРЕ`);
correct the system date/time and the next refresh recovers normally.

## Verify and install

```sh
set -eu
kit=$(mktemp -d)
sha256sum -c coinpaper-wayland-install-0.1.0-beta.3.zip.sha256
unzip coinpaper-wayland-install-0.1.0-beta.3.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0-beta.3/install.sh"
```

With `set -eu`, a failed `sha256sum -c` or `unzip` stops the commands
immediately, before the installer runs. `mktemp -d` creates a unique temporary
directory for this extraction.

By default the application is installed into
`$XDG_DATA_HOME/coinpaper-wayland` (`~/.local/share/coinpaper-wayland`) and a
launcher symlink is created at `~/.local/bin/coinpaper-wayland`. Select another
Python interpreter with
`"$kit/coinpaper-wayland-0.1.0-beta.3/install.sh" --python /path/to/python`;
print the version with `"$kit/coinpaper-wayland-0.1.0-beta.3/install.sh"
--version`. The installer verifies the kit, checks the selected
Python/PySide6/Qt and loads the kit's native Layer Shell helper before making
changes.

## Run and control

`run` uses the Layer Shell adapter and bundled Core by default and stays in
the foreground, occupying its terminal until the application exits. Start it
in a first terminal:

```sh
"$HOME/.local/bin/coinpaper-wayland" run
```

While it is running, use a second terminal for independent control commands.
The explicit `"$HOME/.local/bin/coinpaper-wayland"` path works even when
`~/.local/bin` is not in `PATH`; if the directory is in `PATH`, plain
`coinpaper-wayland` is equivalent.

```sh
"$HOME/.local/bin/coinpaper-wayland" status
"$HOME/.local/bin/coinpaper-wayland" settings
"$HOME/.local/bin/coinpaper-wayland" pause
"$HOME/.local/bin/coinpaper-wayland" resume
"$HOME/.local/bin/coinpaper-wayland" quit
```

Settings are stored in `$XDG_CONFIG_HOME/coinpaper-wayland/settings.json`;
quotes are cached in `$XDG_CACHE_HOME/coinpaper-wayland`. The optional tray
appears when a StatusNotifierItem watcher is available; `--no-tray` disables
it. Autostart is off by default and can be enabled in the settings window only
for the detected compositor.

## Update

First verify and extract the new kit; this block does not stop or update the
application yet:

```sh
set -eu
kit=$(mktemp -d)
sha256sum -c coinpaper-wayland-install-0.1.0-beta.3.zip.sha256
unzip coinpaper-wayland-install-0.1.0-beta.3.zip -d "$kit"
```

If the application is running, stop it from another terminal and wait until
the process has exited before continuing. If it is not running, skip the quit
command:

```sh
"$HOME/.local/bin/coinpaper-wayland" quit
```

Only after the application has exited, run the update from the extraction
terminal. Both update and uninstallation use the same installation lock and
must not run concurrently:

```sh
set -eu
"$kit/coinpaper-wayland-0.1.0-beta.3/install.sh" --update
```

The checksum and extraction must succeed before the application is stopped or
the update starts; `set -eu` stops either block on a failure.

The update checks kit integrity, installation ownership and runtime
compatibility before replacing installed application files. A preflight
failure leaves the current installation untouched. If a failure happens after
file replacement begins, the installer attempts automatic rollback, but
rollback can be incomplete in exceptional cases (for example an I/O error or
concurrent modification); restoration is not unconditional. The previous
installation is reused unless `--python` selects another interpreter. Updating
from public `0.1.0-beta.2` preserves settings, is covered by the release
checks and was exercised in the beta.3 isolated update check (the beta.2
hardware check updated from beta.1). If the update or rollback reports an error, preserve the complete
diagnostic output and do not manually delete installation or user data.

## Uninstall

First verify and extract the kit without stopping the application in the same
block:

```sh
set -eu
kit=$(mktemp -d)
sha256sum -c coinpaper-wayland-install-0.1.0-beta.3.zip.sha256
unzip coinpaper-wayland-install-0.1.0-beta.3.zip -d "$kit"
```

If the application is running, stop it from another terminal and wait until
the process has exited:

```sh
"$HOME/.local/bin/coinpaper-wayland" quit
```

Only after it has exited, remove the installation from the extracted kit:

```sh
set -eu
"$kit/coinpaper-wayland-0.1.0-beta.3/uninstall.sh"
# or: "$kit/coinpaper-wayland-0.1.0-beta.3/install.sh" --uninstall
```

Uninstallation uses the same lock as update and must not run concurrently with
it. Only files owned by the Coinpaper manifest and matching their hashes are
removed. Managed autostart blocks in Hyprland/Sway/Niri configs are removed
without changing user lines or unrelated files. Settings, quote cache,
modified or foreign files are preserved and reported; a repeated run is safe.
A preflight failure leaves the installation untouched; if a later uninstall or
rollback reports an error, preserve the complete diagnostics and do not delete
installation or user data manually.

## Limitations and troubleshooting

- Use one live wallpaper engine per screen. Coinpaper Wayland and
  Coinpaper Live/Omarchy or another `bottom`/`top`/`overlay` wallpaper service
  may overlap if run together; Coinpaper does not stop or reconfigure foreign
  services.
- Hardware verification of the `0.1.0-beta.3` candidate (Core `v0.1.6`) has
  not been performed, and no new 4K CPU/DRM measurement is available for Core
  `v0.1.6`. Public beta.2 hardware verification (Core `v0.1.5`) covered
  Omarchy/Hyprland on laptop eDP-1 1920×1080 at 125% and 187.5% with a real
  BTC/USD 24H quote, all five scenes, tray/settings, pause/resume, clean quit and
  wallpaper return, plus an isolated-profile update from public beta.1.
  Physical 175%, Sway, Niri and 4K were not hardware-verified for beta.2 or
  beta.3, and historical beta.1/W6.5 results do not qualify beta.2 or beta.3
  for them.
- Hyprland is primary for historical beta.1/beta.2 evidence; the beta.1 build
  was checked in an active Omarchy/Hyprland profile on eDP-1 at 125% (single
  screen). Physical 175% on DRM, real display-manager login/reboot with
  autostart and physical dual-monitor reconnect/sleep were not re-run; nested
  M2/M3 and earlier physical runs cover narrower scopes and do not qualify
  beta.2 or beta.3. The beta.2 physical check used eDP-1 at 125% and 187.5% and
  did not verify real login/reboot autostart, dual-monitor reconnect/sleep or
  long soak; beta.3/Core 0.1.6 has had no physical hardware check yet.
- Core 0.1.5 removed the EdgeFade Canvas overhead measured in 0.1.4, but no new
  hardware 4K CPU/DRM measurement for 0.1.5 or 0.1.6 is available. The
  supplementary beta.2 nested Hyprland 175% first-frame check (1344×756) showed
  crisp edges and halo; the repeat scale-transition trial was invalid and is
  not counted, and physical 175% was not verified for beta.2 or beta.3.
  Public beta.1/beta.2 artifacts and historical R2/R3/W6.5 hardware evidence
  remain on Core `v0.1.3`/`v0.1.5` as applicable; beta.3/Core `v0.1.6` has had
  no physical hardware check yet.
- Sway is preliminary for historical beta.1 evidence: nested runtime only; no
  physical DRM/hotplug/sleep, tray, real login autostart or automatic layer
  visibility. Neither beta.2 nor beta.3 has Sway hardware verification.
- Niri is experimental for historical beta.1 evidence: only the fixed-fixture
  stand was tested; the installed application, settings, tray, autostart and
  real quotes were not verified. Automatic visibility is `UNVERIFIED`, the
  first visual run showed an empty window before the second-run confirmation,
  and `complete=false`. Neither beta.2 nor beta.3 has Niri hardware verification.
- M2/M5 were targeted `complete=false` runs; some results rely on visual
  confirmation rather than automated captures.
- The clean Arch container check is historical beta.1 evidence and uses
  software OpenGL via Xvfb/xcb; it is not a live Wayland session. Live output
  was verified separately in the active Omarchy/Hyprland profile.
- Fedora 45 and openSUSE Tumbleweed are deferred to separate checks; stock
  Fedora 44, Debian 13, Ubuntu 24.04/26.04, GNOME Workstation, ARM64 and mixed
  pip PySide6/system LayerShellQt setups are unsupported by this binary kit.
- Native Layer Shell helper compatibility is limited to Linux `x86_64`, the
  `Qt_6.12` symbol in `libQt6Core.so.6` and
  `libLayerShellQtInterface.so.6`; preflight loads the helper but does not
  create a live Wayland surface. See [COMPATIBILITY.md](COMPATIBILITY.md).
- If installation, update or uninstallation fails, read the diagnostic: it
  names the selected Python, PySide6/Qt versions and the missing library,
  symbol or helper path. A preflight failure leaves the current installation
  untouched; if a later stage fails, automatic rollback is attempted but can
  be incomplete in exceptional cases, so preserve the full diagnostic output
  and do not delete data manually.
- Licensing and dependency notices: [LICENSE](LICENSE),
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Changes and known limitations: [CHANGELOG.md](CHANGELOG.md),
  [RELEASE_NOTES.md](RELEASE_NOTES.md).
