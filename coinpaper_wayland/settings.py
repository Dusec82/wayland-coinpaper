"""Persistent per-monitor settings for the Wayland edition."""

from __future__ import annotations

import json
import copy
import os
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .core import load_core_cities, load_core_quotes
from .engine import validate_scene

CONFIG_DIR_NAME = "coinpaper-wayland"
SETTINGS_FILENAME = "settings.json"
SETTINGS_VERSION = 1
LANGUAGES = ("auto", "ru", "en")


class SettingsError(ValueError):
    """Raised when settings cannot be validated or persisted."""


class SettingsRollbackError(SettingsError):
    """Raised when applying failed and restoring the previous state failed."""

    def __init__(
        self, apply_error: BaseException, rollback_errors: list[str]
    ) -> None:
        self.apply_error = apply_error
        self.rollback_errors = list(rollback_errors)
        super().__init__(
            f"{apply_error}; rollback failed: "
            + "; ".join(self.rollback_errors)
        )


def default_config_dir(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    config_home = env.get("XDG_CONFIG_HOME", "").strip()
    if config_home and Path(config_home).is_absolute():
        base = Path(config_home)
    else:
        home = env.get("HOME", "").strip()
        base = Path(home) / ".config" if home else Path.home() / ".config"
    return base / CONFIG_DIR_NAME


def default_settings_path(env: dict[str, str] | None = None) -> Path:
    return default_config_dir(env) / SETTINGS_FILENAME


def resolve_ui_language(
    language: str, env: dict[str, str] | None = None
) -> str:
    if language in ("ru", "en"):
        return language
    env = os.environ if env is None else env
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = env.get(key, "").strip().lower()
        if value:
            return "ru" if value.startswith("ru") else "en"
    return "en"


@dataclass(frozen=True)
class MonitorSettings:
    scene: str = "Aurora"
    symbol: str = "BTC"
    period: str = "24H"
    city: str = "Moscow"

    def to_dict(self) -> dict[str, str]:
        return {
            "scene": self.scene,
            "symbol": self.symbol,
            "period": self.period,
            "city": self.city,
        }


@dataclass
class Settings:
    defaults: MonitorSettings = field(default_factory=MonitorSettings)
    monitors: dict[str, MonitorSettings] = field(default_factory=dict)
    language: str = "auto"
    autostart: bool = False

    def for_monitor(self, name: str) -> MonitorSettings:
        return self.monitors.get(name, self.defaults)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": SETTINGS_VERSION,
            "language": self.language,
            "autostart": self.autostart,
            "defaults": self.defaults.to_dict(),
            "monitors": {
                name: value.to_dict()
                for name, value in sorted(self.monitors.items())
            },
        }


def _valid_monitor_name(name: Any) -> bool:
    return (
        isinstance(name, str)
        and bool(name)
        and all(ord(char) >= 32 and ord(char) != 127 for char in name)
    )


class SettingsStore:
    """Validate, resolve cities and atomically persist Wayland settings."""

    def __init__(
        self,
        core_dir: Path,
        *,
        path: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self._core_dir = Path(core_dir)
        self._quotes = load_core_quotes(self._core_dir)
        self._cities = load_core_cities(self._core_dir)
        self._path = (
            Path(path) if path is not None else default_settings_path(env)
        )
        self._env = dict(os.environ if env is None else env)
        self._city_cache: dict[str, dict[str, Any]] = {}

    @property
    def path(self) -> Path:
        return self._path

    @property
    def env(self) -> dict[str, str]:
        return dict(self._env)

    @property
    def symbols(self) -> tuple[str, ...]:
        return tuple(self._quotes.ASSETS)

    @property
    def periods(self) -> tuple[str, ...]:
        return tuple(self._quotes.WINDOWS)

    def resolve_city(self, text: str) -> dict[str, Any]:
        if not isinstance(text, str):
            raise SettingsError("city must be a string")
        cleaned = text.strip()
        key = self._cities.normalize(cleaned)
        if not key:
            raise SettingsError("city must not be empty")
        cached = self._city_cache.get(key)
        if cached is not None:
            return dict(cached)
        try:
            with closing(
                sqlite3.connect(
                    self._cities.DATABASE.as_uri() + "?mode=ro", uri=True
                )
            ) as database:
                database.row_factory = sqlite3.Row
                row = database.execute(
                    """
                    SELECT c.id, c.name, c.country, c.region, c.lat, c.lon,
                           c.timezone, c.climate
                    FROM names JOIN cities AS c ON c.id = names.city
                    WHERE names.key = ?
                    ORDER BY c.population DESC, c.id LIMIT 1
                    """,
                    (key,),
                ).fetchone()
        except sqlite3.Error as error:
            raise SettingsError(f"cannot read city index: {error}") from error
        if row is None:
            raise SettingsError(f"city not found in offline index: {cleaned}")
        record = dict(row)
        self._city_cache[key] = record
        return dict(record)

    def _normalize_monitor(
        self, monitor: MonitorSettings, where: str
    ) -> MonitorSettings:
        if not isinstance(monitor, MonitorSettings):
            raise SettingsError(f"{where} must be a monitor settings object")
        try:
            scene = validate_scene(monitor.scene)
        except ValueError as error:
            raise SettingsError(f"{where}: {error}") from error
        if monitor.symbol not in self._quotes.ASSETS:
            raise SettingsError(
                f"{where}: unsupported symbol {monitor.symbol!r}"
            )
        if monitor.period not in self._quotes.WINDOWS:
            raise SettingsError(
                f"{where}: unsupported period {monitor.period!r}"
            )
        city = self.resolve_city(monitor.city)["name"]
        return MonitorSettings(
            scene=scene,
            symbol=monitor.symbol,
            period=monitor.period,
            city=city,
        )

    def normalize(self, settings: Settings) -> Settings:
        if not isinstance(settings, Settings):
            raise SettingsError("settings must be a Settings object")
        if settings.language not in LANGUAGES:
            raise SettingsError(f"unsupported language {settings.language!r}")
        if not isinstance(settings.autostart, bool):
            raise SettingsError("autostart must be a boolean")
        defaults = self._normalize_monitor(settings.defaults, "defaults")
        monitors: dict[str, MonitorSettings] = {}
        if not isinstance(settings.monitors, dict):
            raise SettingsError("monitors must be an object")
        for name, monitor in settings.monitors.items():
            if not _valid_monitor_name(name):
                raise SettingsError(f"invalid monitor name {name!r}")
            monitors[name] = self._normalize_monitor(
                monitor, f"monitor {name}"
            )
        return Settings(
            defaults=defaults,
            monitors=monitors,
            language=settings.language,
            autostart=settings.autostart,
        )

    def _parse_monitor(
        self,
        raw: Any,
        base: MonitorSettings,
        where: str,
    ) -> MonitorSettings:
        if raw is None:
            return self._normalize_monitor(base, where)
        if not isinstance(raw, dict):
            raise SettingsError(f"{where} must be an object")
        allowed = {"scene", "symbol", "period", "city"}
        unknown = set(raw) - allowed
        if unknown:
            raise SettingsError(
                f"{where}: unknown fields {sorted(unknown)}"
            )
        values = base.to_dict()
        for key, value in raw.items():
            if not isinstance(value, str):
                raise SettingsError(f"{where}.{key} must be a string")
            values[key] = value
        return self._normalize_monitor(MonitorSettings(**values), where)

    def load(self) -> Settings:
        if not self._path.is_file():
            return self.normalize(Settings())
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise SettingsError(f"cannot read settings: {error}") from error
        if not isinstance(data, dict):
            raise SettingsError("settings file must contain an object")
        allowed = {"version", "language", "autostart", "defaults", "monitors"}
        unknown = set(data) - allowed
        if unknown:
            raise SettingsError(f"unknown settings fields {sorted(unknown)}")
        version = data.get("version", SETTINGS_VERSION)
        if isinstance(version, bool) or version != SETTINGS_VERSION:
            raise SettingsError(f"unsupported settings version {version!r}")
        language = data.get("language", "auto")
        if language not in LANGUAGES:
            raise SettingsError(f"unsupported language {language!r}")
        autostart = data.get("autostart", False)
        if not isinstance(autostart, bool):
            raise SettingsError("autostart must be a boolean")
        defaults = self._parse_monitor(
            data.get("defaults"), MonitorSettings(), "defaults"
        )
        raw_monitors = data.get("monitors", {})
        if not isinstance(raw_monitors, dict):
            raise SettingsError("monitors must be an object")
        monitors: dict[str, MonitorSettings] = {}
        for name, raw in raw_monitors.items():
            if not _valid_monitor_name(name):
                raise SettingsError(f"invalid monitor name {name!r}")
            monitors[name] = self._parse_monitor(
                raw, defaults, f"monitor {name}"
            )
        return Settings(
            defaults=defaults,
            monitors=monitors,
            language=language,
            autostart=autostart,
        )

    def save(self, settings: Settings) -> Settings:
        normalized = self.normalize(settings)
        self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".settings-",
            suffix=".json",
            dir=self._path.parent,
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(
                    normalized.to_dict(),
                    stream,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, self._path)
        finally:
            temporary.unlink(missing_ok=True)
        return normalized


class SettingsController:
    """Load, save and live-apply monitor settings to a DisplaySession."""

    def __init__(self, store: SettingsStore, session: Any = None) -> None:
        self.store = store
        self.session = session
        self.last_rollback_errors: list[str] = []

    def active_monitors(self) -> list[str]:
        if self.session is None:
            return []
        return list(self.session.active_names())

    def _apply_normalized(self, normalized: Settings) -> None:
        if self.session is None:
            return
        defaults = normalized.defaults
        self.session.set_defaults(
            scene=defaults.scene,
            symbol=defaults.symbol,
            period=defaults.period,
            city=self.store.resolve_city(defaults.city),
        )
        names = set(normalized.monitors) | set(self.session.active_names())
        for name in sorted(names):
            monitor = normalized.for_monitor(name)
            self.session.configure_monitor(
                name,
                scene=monitor.scene,
                symbol=monitor.symbol,
                period=monitor.period,
                city=self.store.resolve_city(monitor.city),
            )

    def _snapshot_session(
        self, normalized: Settings
    ) -> tuple[str, Any] | None:
        if self.session is None:
            return None
        snapshot = getattr(self.session, "settings_snapshot", None)
        if callable(snapshot):
            return ("full", snapshot())
        names = set(normalized.monitors) | set(self.session.active_names())
        previous: dict[str, dict[str, Any]] = {}
        for name in names:
            try:
                previous[name] = {
                    "scene": self.session.selection(name),
                    "symbol": self.session.asset(name),
                    "period": self.session.period(name),
                    "city": copy.deepcopy(self.session.city(name)),
                }
            except Exception:
                continue
        if previous:
            return ("partial", previous)
        return None

    def _restore_session(
        self, snapshot: tuple[str, Any] | None
    ) -> list[str]:
        if snapshot is None or self.session is None:
            return []
        kind, data = snapshot
        if kind == "full":
            restore = getattr(self.session, "restore_settings_state", None)
            if callable(restore):
                try:
                    restore(data)
                except Exception as error:
                    details = getattr(error, "errors", None)
                    if isinstance(details, list) and details:
                        return [str(item) for item in details]
                    return [str(error)]
            return []
        errors: list[str] = []
        for name, values in data.items():
            try:
                self.session.configure_monitor(name, **values)
            except Exception as error:
                errors.append(f"{name}: {error}")
        return errors

    def apply(self, settings: Settings) -> Settings:
        normalized = self.store.normalize(settings)
        self.last_rollback_errors = []
        if self.session is None:
            return normalized
        snapshot = self._snapshot_session(normalized)
        try:
            self._apply_normalized(normalized)
        except Exception as apply_error:
            rollback_errors = self._restore_session(snapshot)
            if rollback_errors:
                self.last_rollback_errors = rollback_errors
                raise SettingsRollbackError(
                    apply_error, rollback_errors
                ) from apply_error
            raise
        return normalized

    def save(self, settings: Settings) -> Settings:
        normalized = self.store.normalize(settings)
        self.last_rollback_errors = []
        if self.session is None:
            return self.store.save(normalized)
        snapshot = self._snapshot_session(normalized)
        try:
            self._apply_normalized(normalized)
            saved = self.store.save(normalized)
        except Exception as apply_error:
            rollback_errors = self._restore_session(snapshot)
            if rollback_errors:
                self.last_rollback_errors = rollback_errors
                raise SettingsRollbackError(
                    apply_error, rollback_errors
                ) from apply_error
            raise
        return saved
