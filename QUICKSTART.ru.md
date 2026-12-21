# Быстрый старт Coinpaper Wayland

Краткое руководство для релизного кандидата `0.1.0-alpha.1`. Это альфа: см.
[COMPATIBILITY.ru.md](COMPATIBILITY.ru.md) и ограничения ниже.

## Требования

- Linux с композитором Wayland (Hyprland, Sway или Niri; что именно
  проверялось — в матрице совместимости).
- Python 3 с PySide6/Qt 6 (проверено с Python 3.14.10 и PySide6/Qt 6.12.1) и
  системная библиотека Layer Shell Qt (`libLayerShellQtInterface.so.6`;
  проверено с 6.8.3).
- Рабочий стек OpenGL/Wayland (Mesa или драйвер производителя GPU).
- Для установки, обновления и удаления не нужны root, изменение системных
  пакетов или сеть.

## Проверка и установка

```sh
sha256sum -c coinpaper-wayland-install-0.1.0-alpha.1.zip.sha256
unzip coinpaper-wayland-install-0.1.0-alpha.1.zip -d /tmp/coinpaper-kit
/tmp/coinpaper-kit/coinpaper-wayland-0.1.0-alpha.1/install.sh
```

По умолчанию приложение ставится в `$XDG_DATA_HOME/coinpaper-wayland`
(`~/.local/share/coinpaper-wayland`) и создаёт ссылку запуска
`~/.local/bin/coinpaper-wayland`. Другой интерпретатор Python выбирается через
`./install.sh --python /path/to/python`; версия выводится командой
`./install.sh --version`. До изменений установщик проверяет комплект,
выбранный Python/PySide6/Qt и загружает нативный помощник Layer Shell из
комплекта.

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
coinpaper-wayland quit
/tmp/coinpaper-kit/coinpaper-wayland-0.1.0-alpha.1/install.sh --update
```

Обновление проверяет принадлежность установки и совместимость runtime до
изменения файлов, сохраняет настройки, кеш, конфигурации композиторов и
сторонние файлы и откатывается при сбое. Предыдущая установка
переиспользуется, если `--python` не выбирает другой интерпретатор.

## Удаление

Из распакованного комплекта:

```sh
/tmp/coinpaper-kit/coinpaper-wayland-0.1.0-alpha.1/uninstall.sh
# или: .../install.sh --uninstall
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
