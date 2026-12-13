---
id: "platform/panel-extraction"
title: "Левая и нижняя панели — отдельные модули, окно их только размещает"
date: "2026-12-14"
status: "accepted"
area: "platform"
aliases: []
amends: ["platform/window-decomposition"]
amended_by: []
supersedes: []
superseded_by: []
related: ["design/decisions/platform/window-decomposition.md", "design/decisions/panels/panel-sizes.md", "design/decisions/panels/panel-visibility.md", "design/decisions/panels/active-section.md", "design/decisions/panels/header-actions.md", "design/decisions/panels/devices-live-update.md"]
---

# Левая и нижняя панели — отдельные модули, окно их только размещает

- **Контекст:** после [выноса очереди удаления](delete-queue-extraction.md) в `MainWindow` оставались 1939 строк, из которых 361 — две панели: левая (23 метода и сборка стека секций с шапкой, 25 полей) и нижняя (14 методов, 14 полей). Обе держали в окне собственный `Gtk.Revealer`, `PanelSplitter`, кнопки шапки и правила видимости. Левая панель к тому же управляла `tab.hold_reflow()` активной вкладки, то есть раскладкой редактора. Тесты обращались к 66 ручкам вида `window._left_stack`, `window._bottom_toggle`, `window._sections`.
- **Решение:** `left_panel.py` и `bottom_panel.py` — два модуля с общей границей: панель владеет своим виджетом, шапкой, сплиттером, revealer'ом и правилами; окно размещает `widget`, `header_widget` и `splitter` в раскладке и читает `open`, `section`, `width`, `height` для `PanelState`. Левая панель получает узкий `LeftPanelHost` (`active_tab`, `navigate`, `note`) и не знает про список вкладок и статус-бар: `hold_reflow`/`release_reflow` идут через `active_tab()`, а строка журнала сети пишется в переданный `Journal`. Рейл остаётся хромом окна и передаётся панели через `attach_rail`; дальше панель сама сообщает рейлу активную секцию и видимость. Нижняя панель протокола не требует: её состояние окно только читает. `volna.sections` и `volna.sections_base` остаются как есть — это контракт секций, а не окна.
- **Следствие:** из `MainWindow` ушли 37 методов и 39 полей; `window.py` сократился с 1939 до 1400 строк, в конструкторе появились `self._left` и `self._bottom`. Ручки тестов переехали на `window._left.*` и `window._bottom.*`; `_file_delete_dialog` и `_start_delete` к этому моменту уже были на `window._deletes.*`. Поведение не меняется: полный прогон — 1834 passed. У левой панели появился `reflow_tab` как наблюдаемое свойство вместо поля окна.
- **Отклонено:** один модуль `panels.py` на обе панели (разные жизненные циклы и разные хосты, общий файл снова стал бы местом склейки); вынести заодно рейл (он уже отдельный виджет и нужен окну как триггер корзины); оставить шапку левой панели в окне (шапка и панель обязаны менять ширину вместе, а тест на это ловит расхождение); общий `PanelHost` для обеих панелей (у нижней нет ни одного метода хоста).
- **Обратимость:** в обе стороны. Вынос — перемещение кода с теми же зависимостями; формат `settings.json` и поведение не меняются, откат — вернуть методы в `window.py`. Запись нужна, потому что меняется карта модулей и контракт между окном и панелями.
