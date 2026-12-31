# Third-party components and dependencies

Coinpaper Wayland is licensed under the MIT License; see [`LICENSE`](LICENSE).
This file lists third-party components included in the installation kit and
external dependencies that are required by the application but are not
redistributed in the kit.

## Components included in the installation kit

### Coinpaper Core v0.1.6

The bundle under `core/` is Coinpaper Core tag `v0.1.6`, commit
`155ed0278b6289bfc83183378c2a1c4f5e9f75db`.

- License: MIT (`core/LICENSE`).
- Origin and modifications: `core/ORIGIN.md`.
- Runtime composition and SHA-256 hashes: `core.lock` and `manifest.json`.
- Included scenes and supporting code: Aurora, Landscape, Zen, Terminal and
  Blueprint QML/JS files, shaders, market helpers, city lookup and tools.

### Geographic and climate data in Coinpaper Core

- [GeoNames](https://www.geonames.org/) geographical data, licensed under
  [Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/).
  The modified SQLite extract in `core/data/cities.db` is derived from
  `cities15000.zip` and `admin1CodesASCII.txt`; details are in
  `core/data/NOTICE.md`.
- Climate classes adapted from Beck et al. (2023), *High-resolution (1 km)
  Köppen-Geiger maps for 1901–2099 based on constrained CMIP6 projections*,
  Scientific Data 10, 724, <https://doi.org/10.1038/s41597-023-02549-6>,
  dataset <https://doi.org/10.6084/m9.figshare.21789074>, licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); details are in
  `core/data/NOTICE.md`.

### SunCalc 2.1.4

SunCalc 2.1.4 by Volodymyr Agafonkin (`core/data/SunCalc.mjs`) is bundled
under the BSD 2-Clause license. Copyright (c) 2026, Volodymyr Agafonkin; all
rights reserved. The complete license text and conditions are in
`core/data/SunCalc-LICENSE.txt`.

### Native Layer Shell helper

The prebuilt `.local/coinpaper-wayland/liblayershell_helper_<digest>.so` in the
kit is compiled from the project's own
`coinpaper_wayland/native/layershell_helper.cpp` (MIT; source included in the
kit). It dynamically links against the system Layer Shell Qt and Qt 6 shared
libraries listed below; no Qt or Layer Shell Qt binaries are bundled by this
project.

The experimental universal kit ships two builds of the same MIT-licensed
helper under the x86_64 and aarch64 subdirectories. Only the matching build is
installed. The separate libraries used to prepare CI runners are excluded from
the application ZIP. The same runtime dependencies and licenses apply.

## External runtime dependencies (not included in the kit)

The installer runs with the selected Python interpreter. The application
requires the following system or interpreter-provided components; their
licenses and source distributions are governed by the installed packages and
upstream projects:

- **Python 3** — PSF-2.0 (tested with Python 3.14.10).
- **PySide6 / shiboken6 / Qt for Python** — LGPL-3.0-only, GPL-2.0-only or
  GPL-3.0-only (see the installed package metadata; tested with 6.12.1).
- **Qt 6** — Qt libraries used include QtCore, QtGui, QtQml, QtQuick,
  QtWidgets, QtWaylandClient and their dependencies; distributed under
  LGPL-3.0-only / GPL-3.0-only / commercial terms (some modules have other
  terms; see the distribution package metadata; tested with 6.12.1).
- **Layer Shell Qt** (`libLayerShellQtInterface.so.6`, package
  `layer-shell-qt`) — tested with 6.8.3; the tested distribution package
  declares GPL-2.0-or-later and LGPL-2.0-or-later.
- **Wayland and graphics stack** — including `libwayland-client`,
  Qt6WaylandClient, `xkbcommon`, OpenGL/EGL (`libGL`/`libEGL`), Mesa or the
  vendor graphics driver, and text/font libraries such as fontconfig,
  FreeType and HarfBuzz. These are provided by the operating system; their
  licenses follow the installed packages and drivers.
- **Desktop services** — a Wayland compositor for Layer Shell output, and
  optionally a StatusNotifierItem watcher/panel over DBus for the system tray.

No binaries of these external dependencies are redistributed in this
archive. Keep the license notices supplied by your operating system or Python
environment for these components.

## Development and check-only dependencies

The following tools are needed only to run repository checks, rebuild the
native helper or rebuild the optional city index; they are not required by
the installed application and are not included in the kit:

- Git, a C++ compiler (`g++` or `CXX`), `pkg-config`, Qt 6 and Layer Shell Qt
  development headers;
- Xvfb, Mesa software OpenGL, Sway, `swaymsg`, `grim`, `foot`, `wtype`,
  `dbus-run-session` and other test harness tools;
- Pillow, only when rebuilding `core/data/cities.db` from the source datasets
  described in `core/data/NOTICE.md`.
