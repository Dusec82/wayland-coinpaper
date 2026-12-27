"""Bilingual settings window for per-monitor Wayland wallpaper options."""

from __future__ import annotations

import argparse
import copy
import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .autostart import (
    AutostartError,
    AutostartManager,
    default_launch_command,
)
from .core import (
    CoreExportError,
    bundled_core_dir,
    export_core,
    verify_selected_bundled_core,
)
from .engine import SCENES
from .settings import (
    LANGUAGES,
    MonitorSettings,
    Settings,
    SettingsController,
    SettingsError,
    SettingsStore,
    resolve_ui_language,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_NO_MONITOR = object()

TEXT = {
    "en": {
        "title": "Coinpaper Wayland settings",
        "monitor": "Monitor:",
        "default_monitor": "Default (new monitors)",
        "scene": "Scene:",
        "symbol": "Asset:",
        "period": "Period:",
        "city": "City:",
        "language": "Language:",
        "pause": "Pause monitor:",
        "pause_all": "Pause all:",
        "autostart": "Start at login:",
        "language_auto": "Auto",
        "language_ru": "Russian",
        "language_en": "English",
        "save": "Save",
        "cancel": "Cancel",
        "close": "Close",
        "saved": "Settings saved",
        "saved_paused": (
            "Settings saved; changes for a paused monitor will take "
            "effect after resume."
        ),
        "paused": "Monitor paused",
        "resumed": "Monitor resumed",
        "city_not_found": "City not found in the offline index",
        "error": "Settings error: ",
    },
    "ru": {
        "title": "Настройки Coinpaper Wayland",
        "monitor": "Монитор:",
        "default_monitor": "По умолчанию (новые мониторы)",
        "scene": "Сцена:",
        "symbol": "Актив:",
        "period": "Диапазон:",
        "city": "Город:",
        "language": "Язык:",
        "pause": "Пауза монитора:",
        "pause_all": "Пауза всех мониторов:",
        "autostart": "Автозапуск при входе:",
        "language_auto": "Авто",
        "language_ru": "Русский",
        "language_en": "English",
        "save": "Сохранить",
        "cancel": "Отмена",
        "close": "Закрыть",
        "saved": "Настройки сохранены",
        "saved_paused": (
            "Настройки сохранены; изменения для приостановленного "
            "монитора вступят в силу после возобновления."
        ),
        "paused": "Монитор поставлен на паузу",
        "resumed": "Монитор возобновлён",
        "city_not_found": "Город не найден в локальном справочнике",
        "error": "Ошибка настроек: ",
    },
}


class SettingsWindow(QWidget):
    """Small Qt Widgets window editing defaults and per-monitor settings."""

    saved = Signal(object)

    def __init__(
        self,
        store: SettingsStore,
        *,
        controller: SettingsController | None = None,
        monitor_provider: Callable[[], list[str]] | None = None,
        settings: Settings | None = None,
        runtime: Any = None,
        autostart: AutostartManager | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._controller = controller
        self._monitor_provider = monitor_provider
        self._runtime = runtime
        self._autostart = autostart
        self._autostart_baseline = False
        self._extra_monitors: set[str] = set()
        self._runtime_listener = self._on_runtime_state_changed
        self._labels: dict[str, QLabel] = {}
        self._current_monitor: Any = _NO_MONITOR
        self._status_kind: str | None = None
        self._status_detail = ""
        self._initial_error: str | None = None
        try:
            self._settings = (
                store.normalize(settings)
                if settings is not None
                else store.load()
            )
        except SettingsError as error:
            self._settings = Settings()
            self._initial_error = str(error)
        self._working = copy.deepcopy(self._settings)

        self.setObjectName("coinpaperSettingsWindow")
        self.setWindowTitle("Coinpaper Wayland")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(4)
        layout.addLayout(form)

        self.monitor_combo = QComboBox()
        self.monitor_combo.setObjectName("monitorCombo")
        self._add_form_row(form, "monitor", self.monitor_combo)

        self.scene_combo = QComboBox()
        self.scene_combo.setObjectName("sceneCombo")
        self.scene_combo.addItems(list(SCENES))
        self._add_form_row(form, "scene", self.scene_combo)

        self.symbol_combo = QComboBox()
        self.symbol_combo.setObjectName("symbolCombo")
        self.symbol_combo.addItems(list(store.symbols))
        self._add_form_row(form, "symbol", self.symbol_combo)

        self.period_combo = QComboBox()
        self.period_combo.setObjectName("periodCombo")
        self.period_combo.addItems(list(store.periods))
        self._add_form_row(form, "period", self.period_combo)

        self.city_edit = QLineEdit()
        self.city_edit.setObjectName("cityEdit")
        self._add_form_row(form, "city", self.city_edit)

        self.language_combo = QComboBox()
        self.language_combo.setObjectName("languageCombo")
        for value in LANGUAGES:
            self.language_combo.addItem(value, value)
        self._add_form_row(form, "language", self.language_combo)

        self.pause_check = QCheckBox()
        self.pause_check.setObjectName("pauseCheck")
        self._add_form_row(form, "pause", self.pause_check)

        self.pause_all_check = QCheckBox()
        self.pause_all_check.setObjectName("pauseAllCheck")
        self._add_form_row(form, "pause_all", self.pause_all_check)

        self.autostart_check = QCheckBox()
        self.autostart_check.setObjectName("autostartCheck")
        self._add_form_row(form, "autostart", self.autostart_check)
        self._sync_autostart_checkbox()

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(6)
        self.save_button = QPushButton()
        self.save_button.setObjectName("saveButton")
        self.cancel_button = QPushButton()
        self.cancel_button.setObjectName("cancelButton")
        buttons.addStretch(1)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)

        self.status_label = QLabel("")
        self.status_label.setObjectName("statusLabel")
        self.status_label.setWordWrap(True)
        self.status_label.setMaximumWidth(300)
        self.status_label.setVisible(False)
        layout.addWidget(self.status_label)

        self.scene_combo.currentTextChanged.connect(self._update_city_enabled)
        self.scene_combo.currentTextChanged.connect(self._on_form_changed)
        self.symbol_combo.currentTextChanged.connect(self._on_form_changed)
        self.period_combo.currentTextChanged.connect(self._on_form_changed)
        self.city_edit.textChanged.connect(self._on_form_changed)
        self.monitor_combo.currentIndexChanged.connect(
            self._on_monitor_changed
        )
        self.language_combo.currentIndexChanged.connect(
            self._on_language_changed
        )
        self.pause_check.toggled.connect(self._on_pause_toggled)
        self.pause_all_check.toggled.connect(self._on_pause_all_toggled)
        self.autostart_check.toggled.connect(self._on_form_changed)
        self.save_button.clicked.connect(self.save_settings)
        self.cancel_button.clicked.connect(self.close)

        index = self.language_combo.findData(self._settings.language)
        self.language_combo.blockSignals(True)
        self.language_combo.setCurrentIndex(max(0, index))
        self.language_combo.blockSignals(False)
        self._refresh_language_texts()
        self._refresh_monitors(None)
        if self._runtime is not None:
            add_listener = getattr(
                self._runtime, "add_state_listener", None
            )
            if callable(add_listener):
                add_listener(self._runtime_listener)
                self.destroyed.connect(self._detach_runtime_listener)
        if self._initial_error is not None:
            self._set_status("error", self._initial_error)

    def _add_form_row(self, form, key: str, widget) -> None:
        label = QLabel()
        label.setObjectName(f"{key}Label")
        self._labels[key] = label
        form.addRow(label, widget)

    def _t(self, key: str) -> str:
        language = resolve_ui_language(
            self.language_combo.currentData() or "auto", os.environ
        )
        return TEXT[language][key]

    def _autostart_manager(self) -> AutostartManager:
        manager = self._autostart
        if manager is None:
            manager = AutostartManager(env=self._store.env)
            self._autostart = manager
        return manager

    def _sync_autostart_checkbox(
        self, fallback: bool | None = None
    ) -> None:
        try:
            enabled = bool(self._autostart_manager().is_enabled())
        except (AutostartError, OSError, ValueError):
            enabled = (
                bool(self._settings.autostart)
                if fallback is None
                else fallback
            )
        self.autostart_check.blockSignals(True)
        self.autostart_check.setChecked(enabled)
        self.autostart_check.blockSignals(False)
        self._autostart_baseline = bool(self.autostart_check.isChecked())

    def _refresh_language_texts(self) -> None:
        self.setWindowTitle(self._t("title"))
        for key, label in self._labels.items():
            label.setText(self._t(key))
        self.save_button.setText(self._t("save"))
        self._update_action_button_text()
        for index, value in enumerate(LANGUAGES):
            self.language_combo.setItemText(index, self._t(f"language_{value}"))
        self._refresh_monitor_labels()
        self._update_city_enabled()
        self._render_status()

    def _form_monitor_settings(self) -> MonitorSettings:
        return MonitorSettings(
            scene=self.scene_combo.currentText(),
            symbol=self.symbol_combo.currentText(),
            period=self.period_combo.currentText(),
            city=self.city_edit.text().strip(),
        )

    def _draft_settings(self) -> Settings:
        draft = copy.deepcopy(self._working)
        if self._current_monitor is not _NO_MONITOR:
            monitor = self._form_monitor_settings()
            if self._current_monitor is None:
                draft.defaults = monitor
            else:
                name = str(self._current_monitor)
                if name in self._settings.monitors:
                    draft.monitors[name] = monitor
                elif monitor != draft.defaults:
                    draft.monitors[name] = monitor
                else:
                    draft.monitors.pop(name, None)
        for name in list(draft.monitors):
            if (
                name not in self._settings.monitors
                and draft.monitors[name] == draft.defaults
            ):
                del draft.monitors[name]
        draft.language = self.language_combo.currentData() or "auto"
        draft.autostart = bool(self.autostart_check.isChecked())
        return draft

    def _has_unsaved_changes(self) -> bool:
        baseline = copy.deepcopy(self._settings)
        baseline.autostart = self._autostart_baseline
        return self._draft_settings() != baseline

    def _update_action_button_text(self) -> None:
        key = "cancel" if self._has_unsaved_changes() else "close"
        self.cancel_button.setText(self._t(key))

    def _on_form_changed(self, *_args) -> None:
        self._update_action_button_text()

    def _set_status(self, kind: str | None, detail: str = "") -> None:
        self._status_kind = kind
        self._status_detail = detail
        self._render_status()

    def _render_status(self) -> None:
        kind = self._status_kind
        if kind is None:
            text = ""
        elif kind == "error":
            text = self._t("error") + self._status_detail
        elif kind in ("saved", "saved_paused", "paused", "resumed"):
            text = self._t(kind)
        else:
            text = self._status_detail
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))
        layout = self.layout()
        if layout is not None:
            layout.activate()

    def _affected_monitors(
        self, previous: Settings, current: Settings
    ) -> set[str]:
        names = set(previous.monitors) | set(current.monitors)
        if self._controller is not None:
            active = getattr(
                self._controller, "active_monitors", None
            )
            if callable(active):
                try:
                    names.update(str(name) for name in active())
                except Exception:
                    pass
        session = getattr(self._controller, "session", None)
        if session is None:
            session = getattr(self._runtime, "session", None)
        active_names = getattr(session, "active_names", None)
        if callable(active_names):
            try:
                names.update(
                    str(name) for name in active_names()
                )
            except Exception:
                pass
        if self._monitor_provider is not None:
            try:
                names.update(
                    str(name)
                    for name in self._monitor_provider()
                )
            except Exception:
                pass
        if isinstance(self._current_monitor, str):
            names.add(self._current_monitor)
        return {
            name
            for name in names
            if previous.for_monitor(name)
            != current.for_monitor(name)
        }

    def _has_paused_monitor(
        self, names: set[str] | None = None
    ) -> bool:
        runtime = self._runtime
        if runtime is None:
            return False
        if names is None:
            names = self._affected_monitors(
                self._settings, self._working
            )
        is_paused = getattr(runtime, "is_paused", None)
        if callable(is_paused):
            for name in names:
                try:
                    if is_paused(name):
                        return True
                except Exception:
                    continue
        return False

    def _refresh_monitor_labels(self) -> None:
        current = self.monitor_combo.currentData()
        self.monitor_combo.blockSignals(True)
        self.monitor_combo.clear()
        self.monitor_combo.addItem(self._t("default_monitor"), None)
        names = set(self._working.monitors)
        names.update(self._extra_monitors)
        if self._controller is not None:
            names.update(self._controller.active_monitors())
        if self._monitor_provider is not None:
            names.update(self._monitor_provider())
        for name in sorted(names):
            self.monitor_combo.addItem(name, name)
        self.monitor_combo.setCurrentIndex(
            self._monitor_index(current)
        )
        self.monitor_combo.blockSignals(False)

    def _refresh_monitors(self, select: str | None) -> None:
        self._refresh_monitor_labels()
        self.monitor_combo.setCurrentIndex(self._monitor_index(select))
        self._current_monitor = self.monitor_combo.currentData()
        self._load_current()

    def _monitor_index(self, name: str | None) -> int:
        if name is None:
            return 0
        index = self.monitor_combo.findData(name)
        return index if index >= 0 else 0

    def _on_monitor_changed(self, *_args) -> None:
        new_monitor = self.monitor_combo.currentData()
        if self._current_monitor is not _NO_MONITOR:
            self._commit_fields()
        self._current_monitor = new_monitor
        self._load_current()

    def _on_language_changed(self, *_args) -> None:
        self._working.language = self.language_combo.currentData() or "auto"
        self._refresh_language_texts()

    def _update_city_enabled(self, *_args) -> None:
        enabled = self.scene_combo.currentText() == "Landscape"
        self.city_edit.setEnabled(enabled)
        if "city" in self._labels:
            self._labels["city"].setEnabled(enabled)

    def _update_pause_enabled(self) -> None:
        has_runtime = self._runtime is not None
        enabled = (
            has_runtime
            and self._current_monitor is not None
            and self._current_monitor is not _NO_MONITOR
        )
        self.pause_check.setEnabled(enabled)
        if "pause" in self._labels:
            self._labels["pause"].setEnabled(enabled)
        self.pause_check.blockSignals(True)
        self.pause_check.setChecked(
            bool(
                enabled
                and self._runtime is not None
                and self._runtime.is_paused(str(self._current_monitor))
            )
        )
        self.pause_check.blockSignals(False)
        self.pause_all_check.setEnabled(has_runtime)
        if "pause_all" in self._labels:
            self._labels["pause_all"].setEnabled(has_runtime)
        self.pause_all_check.blockSignals(True)
        self.pause_all_check.setChecked(
            bool(has_runtime and self._runtime.default_paused)
        )
        self.pause_all_check.blockSignals(False)

    def _on_runtime_state_changed(self) -> None:
        # Update only runtime pause controls; keep unsaved form edits intact.
        self._update_pause_enabled()

    def _detach_runtime_listener(self, *_args) -> None:
        runtime = self._runtime
        if runtime is None:
            return
        remove_listener = getattr(runtime, "remove_state_listener", None)
        if callable(remove_listener):
            try:
                remove_listener(self._runtime_listener)
            except Exception:
                pass

    def closeEvent(self, event) -> None:
        self._detach_runtime_listener()
        super().closeEvent(event)

    def _on_pause_toggled(self, checked: bool) -> None:
        if (
            self._runtime is None
            or self._current_monitor is None
            or self._current_monitor is _NO_MONITOR
        ):
            return
        try:
            self._runtime.set_paused(str(self._current_monitor), checked)
        except Exception as error:
            self._set_status("error", str(error))
            return
        self._set_status("paused" if checked else "resumed")
        self._update_pause_enabled()

    def _on_pause_all_toggled(self, checked: bool) -> None:
        if self._runtime is None:
            return
        try:
            if checked:
                self._runtime.pause_all()
            else:
                self._runtime.resume_all()
        except Exception as error:
            self._set_status("error", str(error))
            return
        self._set_status("paused" if checked else "resumed")
        self._update_pause_enabled()

    def _current_settings(self) -> MonitorSettings:
        if self._current_monitor is None:
            return self._working.defaults
        return self._working.for_monitor(self._current_monitor)

    def _load_current(self) -> None:
        monitor = self._current_settings()
        for combo, value in (
            (self.scene_combo, monitor.scene),
            (self.symbol_combo, monitor.symbol),
            (self.period_combo, monitor.period),
        ):
            combo.blockSignals(True)
            index = combo.findText(value)
            combo.setCurrentIndex(max(0, index))
            combo.blockSignals(False)
        self.city_edit.blockSignals(True)
        self.city_edit.setText(monitor.city)
        self.city_edit.blockSignals(False)
        self._update_city_enabled()
        self._update_pause_enabled()
        self._update_action_button_text()

    def _commit_fields(self) -> None:
        if self._current_monitor is _NO_MONITOR:
            return
        monitor = self._form_monitor_settings()
        if self._current_monitor is None:
            self._working.defaults = monitor
            for name in list(self._working.monitors):
                if (
                    name not in self._settings.monitors
                    and self._working.monitors[name] == monitor
                ):
                    del self._working.monitors[name]
        else:
            name = str(self._current_monitor)
            if name in self._settings.monitors:
                self._working.monitors[name] = monitor
            elif monitor != self._working.defaults:
                self._working.monitors[name] = monitor
            else:
                self._working.monitors.pop(name, None)

    def select_monitor(self, name: str | None) -> None:
        index = self._monitor_index(name)
        if name is not None and index == 0:
            found = self.monitor_combo.findData(name)
            if found < 0:
                self._extra_monitors.add(str(name))
                self._refresh_monitors(str(name))
                return
        self.monitor_combo.setCurrentIndex(index)

    def save_settings(self) -> bool:
        self._commit_fields()
        self._working.language = self.language_combo.currentData() or "auto"
        new_autostart = bool(self.autostart_check.isChecked())
        self._working.autostart = new_autostart
        try:
            self._store.normalize(self._working)
        except SettingsError as error:
            self._set_status("error", str(error))
            self._update_action_button_text()
            return False
        autostart_change = None
        try:
            manager = self._autostart_manager()
            if new_autostart != manager.is_enabled():
                autostart_change = manager.set_enabled_change(
                    new_autostart
                )
        except (AutostartError, OSError, ValueError) as error:
            self._set_status("error", str(error))
            self._sync_autostart_checkbox()
            self._update_action_button_text()
            return False
        try:
            if self._controller is not None:
                normalized = self._controller.save(self._working)
            else:
                normalized = self._store.save(self._working)
        except (SettingsError, OSError, RuntimeError) as error:
            rollback_error: Exception | None = None
            if autostart_change is not None:
                try:
                    autostart_change.restore()
                except Exception as rollback:
                    rollback_error = rollback
            message = str(error)
            if rollback_error is not None:
                message += (
                    "; autostart rollback failed: "
                    + str(rollback_error)
                )
            self._set_status("error", message)
            self._sync_autostart_checkbox()
            self._update_action_button_text()
            return False
        affected_monitors = self._affected_monitors(
            self._settings, normalized
        )
        paused_affected = self._has_paused_monitor(
            affected_monitors
        )
        selected = self._current_monitor
        self._settings = normalized
        self._working = copy.deepcopy(normalized)
        self._sync_autostart_checkbox(
            fallback=bool(normalized.autostart)
        )
        self._refresh_monitors(
            selected if isinstance(selected, str) else None
        )
        self._set_status(
            "saved_paused"
            if paused_affected
            else "saved"
        )
        self._update_action_button_text()
        self.saved.emit(normalized)
        return True


def _run_window(
    core_dir: Path,
    settings_path: Path | None,
    autostart: AutostartManager | None = None,
) -> int:
    application = QApplication.instance() or QApplication(sys.argv[:1])
    application.setApplicationName("coinpaper-wayland")
    application.setDesktopFileName("coinpaper-wayland")
    store = SettingsStore(core_dir, path=settings_path)
    controller = SettingsController(store)
    window = SettingsWindow(
        store, controller=controller, autostart=autostart
    )
    window.show()
    return application.exec()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--core-dir",
        type=Path,
        default=None,
        help="path to an exported Core runtime directory",
    )
    parser.add_argument(
        "--core-repo",
        type=Path,
        default=None,
        help="Core Git repository used when --core-dir is omitted",
    )
    parser.add_argument(
        "--settings",
        type=Path,
        default=None,
        help="override settings.json path",
    )
    args = parser.parse_args(argv)
    try:
        core_dir_arg: Path | None = None
        core_repo_arg: Path | None = None
        if args.core_dir is not None:
            core_dir_arg = verify_selected_bundled_core(
                Path(args.core_dir), PROJECT_ROOT
            )
        elif args.core_repo is not None:
            core_repo_arg = Path(args.core_repo)
        else:
            bundled = bundled_core_dir(PROJECT_ROOT)
            if bundled is not None:
                core_dir_arg = bundled
            else:
                core_repo_arg = PROJECT_ROOT.parent / "coinpaper-core"
        launch = default_launch_command(
            env=os.environ,
            project_root=PROJECT_ROOT,
            core_dir=core_dir_arg,
            core_repo=core_repo_arg,
            settings_path=args.settings,
        )
        autostart = AutostartManager(
            env=os.environ, launch_command=launch
        )
        if core_dir_arg is not None:
            return _run_window(
                core_dir_arg, args.settings, autostart=autostart
            )
        assert core_repo_arg is not None
        with tempfile.TemporaryDirectory(prefix="coinpaper-settings-core-") as tmp:
            core_dir = export_core(core_repo_arg, Path(tmp) / "core")
            return _run_window(
                core_dir, args.settings, autostart=autostart
            )
    except (CoreExportError, OSError, RuntimeError, SettingsError) as error:
        print(f"settings: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
