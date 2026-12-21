# Быстрый старт Coinpaper Wayland

Краткое руководство для релизного кандидата `0.1.0-alpha.1`. Это альфа: см.
[COMPATIBILITY.ru.md](COMPATIBILITY.ru.md) и ограничения ниже.

## Требования

- Linux с композитором Wayland (Hyprland, Sway или Niri; что именно
  проверялось — в матрице совместимости).
- **Архитектура бинарного комплекта:** Linux `x86_64` (на эту архитектуру
  рассчитаны архив и заранее собранный нативный помощник Layer Shell).
- **Символ ABI Qt:** системная библиотека `libQt6Core.so.6` должна содержать
  версионированный символ `Qt_6.12` (ABI Qt 6.12); также должна присутствовать
  системная библиотека Layer Shell Qt (`libLayerShellQtInterface.so.6`).
  Предварительная проверка установщика отклоняет несовместимую систему до
  изменения файлов.
- Python 3 с PySide6/Qt 6 (проверено с Python 3.14.10 и PySide6/Qt 6.12.1);
  Layer Shell Qt проверялся с 6.8.3.
- Рабочий стек OpenGL/Wayland (Mesa или драйвер производителя GPU).
- Для установки, обновления и удаления не нужны root, изменение системных
  пакетов или сеть.

## Проверка и установка

```sh
set -eu
kit=$(mktemp -d)
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.1.zip.sha256
unzip coinpaper-wayland-install-0.1.0-alpha.1.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0-alpha.1/install.sh"
```

При `set -eu` ошибка `sha256sum -c` или `unzip` немедленно останавливает
команды до запуска установщика. `mktemp -d` создаёт уникальный временный
каталог для этой распаковки.

По умолчанию приложение ставится в `$XDG_DATA_HOME/coinpaper-wayland`
(`~/.local/share/coinpaper-wayland`) и создаёт ссылку запуска
`~/.local/bin/coinpaper-wayland`. Другой интерпретатор Python выбирается через
`"$kit/coinpaper-wayland-0.1.0-alpha.1/install.sh" --python
/path/to/python`; версия выводится командой
`"$kit/coinpaper-wayland-0.1.0-alpha.1/install.sh" --version`. До изменений
установщик проверяет комплект, выбранный Python/PySide6/Qt и загружает
нативный помощник Layer Shell из комплекта.

## Запуск и управление

```sh
coinpaper-wayland run
coinpaper-wayland status
coinpaper-wayland settings
coinpaper-wayland pause
coinpaper-wayland resume
coinpaper-wayland quit
```

`run` по умолчанию использует адаптер Layer Shell и встроенный Core. Если
`~/.local/bin` отсутствует в `PATH`, запускайте
`~/.local/bin/coinpaper-wayland` напрямую или добавьте каталог в `PATH`.

Настройки хранятся в `$XDG_CONFIG_HOME/coinpaper-wayland/settings.json`,
кеш котировок — в `$XDG_CACHE_HOME/coinpaper-wayland`. Необязательный трей
появляется при наличии наблюдателя StatusNotifierItem; `--no-tray` отключает
его. Автозапуск выключен по умолчанию и включается в окне настроек только для
определённого композитора.

## Обновление

Закройте работающее приложение, проверьте и распакуйте новый комплект, затем
выполните:

```sh
set -eu
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.1.zip.sha256
kit=$(mktemp -d)
unzip coinpaper-wayland-install-0.1.0-alpha.1.zip -d "$kit"
coinpaper-wayland quit || true
"$kit/coinpaper-wayland-0.1.0-alpha.1/install.sh" --update
```

Проверка контрольной суммы и распаковка должны завершиться успешно до
закрытия приложения и начала обновления; при `set -eu` любая ошибка
останавливает сценарий.

Обновление проверяет принадлежность установки и совместимость runtime до
изменения файлов, сохраняет настройки, кеш, конфигурации композиторов и
сторонние файлы и откатывается при сбое. Предыдущая установка
переиспользуется, если `--python` не выбирает другой интерпретатор.

## Удаление

Из распакованного комплекта:

```sh
set -eu
kit=$(mktemp -d)
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.1.zip.sha256
unzip coinpaper-wayland-install-0.1.0-alpha.1.zip -d "$kit"
"$kit/coinpaper-wayland-0.1.0-alpha.1/uninstall.sh"
# или: "$kit/coinpaper-wayland-0.1.0-alpha.1/install.sh" --uninstall
```

Удаляются только принадлежащие manifest Coinpaper файлы с совпадающими
хешами. Управляемые блоки автозапуска в конфигурациях Hyprland/Sway/Niri
удаляются без изменения пользовательских строк и посторонних файлов.
Настройки, кеш котировок, изменённые и сторонние файлы сохраняются и
сообщаются; повторный запуск безопасен.

## Ограничения и диагностика

- Niri не проверялся в сеансе Niri; Sway проверялся только в изоляции;
  аппаратные проверки Hyprland покрывают только W3.1. См.
  [COMPATIBILITY.ru.md](COMPATIBILITY.ru.md).
- При ошибке установки или обновления прочитайте диагностику: в ней указаны
  выбранный Python, версии PySide6/Qt и отсутствующая библиотека, символ или
  путь помощника. При неудачном preflight/обновлении действующая установка
  остаётся нетронутой.
- Лицензии и уведомления: [LICENSE](LICENSE),
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Изменения и известные ограничения: [CHANGELOG.ru.md](CHANGELOG.ru.md),
[RELEASE_NOTES.ru.md](RELEASE_NOTES.ru.md).
