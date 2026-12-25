# Codex Limits (Windows Portable и Python)

[English](README.md) | Русский

Лёгкий лаунчер и плавающий оверлей лимитов для официального приложения **OpenAI Codex Desktop** (`OpenAI.Codex` MSIX / `ChatGPT.exe`) на Windows 10/11 (x64): **до 5 слотов аккаунтов**, **переключение в 1 клик**, **полное закрытие по `X`** и интерфейс **EN / RU** (по умолчанию английский).

Доступно два варианта:
1. **Windows Portable (`.zip`)** — сборка PyInstaller `--onedir --windowed` (`CodexFullExit.exe`) без инсталлятора; Python и Qt не требуются.
2. **Чистый Python (`codex-limits/` + `codex-launcher/`)** — лёгкий запуск из исходников.

![Оверлей Codex Limits поверх OpenAI Codex Desktop](assets/screenshot.jpg)

## Возможности

- **Значок в заголовке окна**: аккуратно прикрепляется слева от кнопки сворачивания, учитывает DWM-рамки и DPI каждого монитора, автоматически скрывается при сворачивании, закрытии или перекрытии окна Codex.
- **До 5 слотов аккаунтов**:
  - При первом запуске автоматически импортирует текущий `%USERPROFILE%\.codex\auth.json` в **слот 1** (`Codex (main)`), не удаляя оригинал.
  - Дополнительные аккаунты добавляются через вход в браузере (`codex.exe -c cli_auth_credentials_store="file" login`).
  - Переключение в 1 клик с атомарным бэкапом/откатом и координацией через `switch.lock`.
  - Переименование слотов, повторный вход и очистка неактивных слотов через меню `⋯` на карточке.
- **Меню настроек (`⋯` между `↻` и `×`)**:
  - Переключение **Remaining % / Used %** (осталось / израсходовано).
  - Переключение языка интерфейса **English (EN)** *(по умолчанию)* ↔ **Русский (RU)** (сохраняется в `slots.json`).
- **Полное закрытие по `X`**:
  - Запускает `ChatGPT.exe` вместе с оверлеем и при закрытии окна завершает Codex Desktop и его фоновые процессы (защищает отдельные CLI-процессы `codex exec` и их потомков).
- **Настоящий portable-режим (без инсталлятора, реестра и автозапуска)**:
  - Все данные живут в папке `data\` рядом с `CodexFullExit.exe` (когда папка `data\` или файл-маркер `portable` присутствуют).
  - Автоматически создаёт/обновляет ярлык `Codex (Full Exit)` на рабочем столе при первом запуске или переносе папки (не перезаписывает чужой ярлык с тем же именем и уважает ручное удаление, пока путь не менялся).
  - Удаление = закрыть Codex → удалить ярлык с рабочего стола → удалить папку.

## Требования

- Windows 10 или Windows 11 (64-bit)
- Установленное приложение **OpenAI.Codex** Desktop (Microsoft Store / MSIX)
- **Python и Qt не требуются** для готовой portable-сборки

## Быстрый старт (Windows Portable `.exe`)

1. Скачайте `CodexLimits-Portable.zip` из раздела [Releases](https://github.com/brasspounder/codex-limits-portable/releases).
2. Распакуйте папку **`CodexLimits-Portable`** в каталог с правами записи (например, `C:\Apps\CodexLimits-Portable\`). Не кладите в `Program Files`.
3. Запустите **`CodexFullExit.exe`** двойным кликом:
   - при первом запуске на рабочем столе создастся ярлык `Codex (Full Exit)` со встроенной иконкой;
   - текущий `%USERPROFILE%\.codex\auth.json` скопируется в `data\slot-1\`.
4. Далее запускайте Codex через ярлык **`Codex (Full Exit)`**.

Внутри `.zip` лежат обе инструкции: английская (`README.txt`) и русская (`README_RU.txt`).

### Управление

- **ЛКМ по значку** — открыть / скрыть панель лимитов
- **`Shift` + перетаскивание значка** — переместить вдоль заголовка (позиция сохраняется)
- **ПКМ по значку** — открыть/скрыть панель, обновить лимиты, сбросить позицию, выйти из виджета
- **`↻`** — обновить все слоты сейчас (автообновление: `15 мин` активный / `30 мин` фон)
- **`⋯` (в шапке панели)** — переключить `Remaining % / Used %` и `English (EN) / Русский (RU)`

### Флаги командной строки (portable)

```text
CodexFullExit.exe --create-shortcut   Создать или обновить ярлык на рабочем столе и выйти
CodexFullExit.exe --no-shortcut       Не создавать ярлык автоматически
CodexFullExit.exe --no-limits         Запустить Codex без оверлея лимитов
CodexFullExit.exe --allow-tray        Не завершать фоновые процессы Codex при закрытии (X)
CodexFullExit.exe --standalone        Запустить только оверлей (ждать окно Codex)
CodexFullExit.exe --print-paths       Вывести пути portable-режима в JSON и выйти
CodexFullExit.exe --smoke-test        Проверить UI в offscreen-режиме и выйти
```

## Быстрый старт (запуск из исходников Python)

Требования: Windows 10/11 (x64), Python 3.12+ (`python` в `PATH`), установленное приложение **OpenAI.Codex** Desktop.

```powershell
git clone https://github.com/brasspounder/codex-limits-portable.git
cd codex-limits-portable

python -m venv .venv
.venv\Scripts\python -m pip install PySide6

# Запуск Codex + оверлея лимитов (полное закрытие по X)
.venv\Scripts\pythonw codex-launcher\start_codex.pyw

# Или только оверлей лимитов (слоты хранятся в %USERPROFILE%\.codex-slots\)
.venv\Scripts\pythonw codex-limits\codex_limits.pyw
```

## Хранение данных и приватность

Пока рядом с `CodexFullExit.exe` существует папка `data\`, все данные хранятся строго внутри неё:

| Файл / папка | Содержимое |
| :--- | :--- |
| `data\slots.json` | Названия слотов, активный слот, отступы, режим, язык и короткие SHA-256 хэши *(без токенов и email)* |
| `data\slot-1\` .. `data\slot-5\` | Изолированные каталоги `CODEX_HOME` с `auth.json` |
| `data\last_active_backup.json` | Резервная копия предыдущего активного входа |
| `data\switch.lock` | Блокировка с проверкой владельца для координации переключения аккаунтов |
| `data\shortcut_state.json` | Последний путь к `.exe` для управления ярлыком |
| `data\limits.log`, `data\launcher.log` | Санитизированные логи (email, JWT, API-ключи и заголовки авторизации маскируются) |

> **Безопасность:** после входа в аккаунты **не передавайте папку с содержимым `data\`** — внутри `data\slot-*\auth.json` лежат OAuth-токены. Единственный файл вне portable-папки — собственный `%USERPROFILE%\.codex\auth.json` приложения OpenAI Codex (он никогда не удаляется при удалении программы).

### Гибридный fallback-режим

Если удалить `data\` (и нет файла-маркера `portable`), программа переключится на хранение слотов в `%USERPROFILE%\.codex-slots\` (логи рядом с `.exe`). Удаление папки программы **не удаляет** `%USERPROFILE%\.codex-slots\`. Если `data` существует как обычный файл или ссылка/junction, программа остановится с ошибкой вместо тихой смены режима хранения.

## Сборка из исходников

Требования: Python 3.12+ (`python` в `PATH`), `PySide6`, `PyInstaller`.

```powershell
# Сборка чистого portable-пакета -> windows-version\dist\CodexLimits-Portable\
powershell -NoProfile -ExecutionPolicy Bypass -File .\windows-version\build_portable.ps1

# Запуск проверок
powershell -NoProfile -ExecutionPolicy Bypass -File .\codex-launcher\scripts\check.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\codex-limits\scripts\check.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\windows-version\scripts\check.ps1 -RequireExe
```

`build_portable.ps1` использует изолированные staging-каталоги, проверяет физические границы путей и отсутствие NTFS reparse points, отказывается перезаписывать сборку с непустой `data\` и выполняет замену только после успешной валидации.

## Структура репозитория

- `windows-version/` — единая точка входа portable-версии (`app_entry.py`), защищённый сборщик PyInstaller (`build_portable.ps1`), инструкции, тесты и `check.ps1`
- `codex-limits/` — плавающий оверлей PySide6 (`codex_limits.pyw`), атомарный бэкенд 5 слотов (`codex_limits_core.py`), Win32-трекер окон (`window_tracker.py`), тесты и `check.ps1`
- `codex-launcher/` — лаунчер `OpenAI.Codex` с полным выходом по `X` и защитой `codex exec` (`start_codex.pyw`), иконка (`codex-clean-s.ico`), тесты и `check.ps1`
- `assets/screenshot.jpg` — скриншот интерфейса

## Примечания

- Штатный OpenAI Codex хранит только одну активную сессию (`%USERPROFILE%\.codex\auth.json`); слот 1 импортирует её автоматически, а слоты 2–5 добавляются кнопкой `Sign in`.
- Поскольку сборка упакована через PyInstaller (`--onedir --windowed`), Windows Defender / SmartScreen может показать предупреждение при первом запуске неподписанного `.exe`.
