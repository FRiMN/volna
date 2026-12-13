---
id: "platform/delete-queue-extraction"
title: "Очередь удаления живёт в delete_actions.py"
date: "2026-12-14"
status: "accepted"
area: "platform"
aliases: []
amends: ["platform/window-decomposition"]
amended_by: []
supersedes: []
superseded_by: []
related: ["design/decisions/platform/window-decomposition.md", "design/decisions/files/context-menu-delete.md", "design/decisions/panels/operations.md"]
---

# Очередь удаления живёт в delete_actions.py

- **Контекст:** [window-decomposition](window-decomposition.md) назвала очередь удаления следующим шагом после девяти вынесенных модулей. В `MainWindow` она занимала семь методов со 168 строками (строки 722–888) и пять полей: `_delete_queue`, `_file_job`, `_file_note`, `_deleter`, `_file_delete_dialog`. Очередь завязана только на книгу операций, журнал, вкладки и корзину, но держала в окне собственный фоновый поток, `GLib.idle_add`-обвязку и диалог подтверждения безвозвратного удаления. Тесты обращались к `_start_delete` и `_file_delete_dialog` как к ручкам окна.
- **Решение:** `delete_actions.py` содержит `DeleteActions` с протоколом `DeleteHost`. Модуль владеет очередью `_DeleteRequest`, признаком идущей работы, итоговой заметкой, диалогом `FileDeleteDialog` и потоком `volna-delete`. Окно реализует `DeleteHost` (`closing`, `update_status`, `active_tab`, `tabs`, `trash_changed`) и оставляет себе политику статуса: `_update_active_status` спрашивает `self._deletes.busy` и `self._deletes.take_note()`, а решение, какие вкладки забывают удалённые записи, приходит через `tabs()`. Модуль не знает про статус-бар и навигацию.
- **Следствие:** из `MainWindow` ушли 7 методов, 5 полей и датакласс `_DeleteRequest`; `window.py` сократился с 2119 до 1939 строк, в конструкторе появился `self._deletes`. Ручки тестов переехали на `window._deletes.start` и `window._deletes.dialog`. Поведение не меняется: полный прогон — 1834 passed. `WindowServices.deleter` остался в окне: его передаёт композиционный корень, а `main.py` не менялся.
- **Отклонено:** оставить диалог подтверждения в окне (диалог существует только ради этой операции, и его `on_confirm` замыкается на `start`); вынести вместе с очередью статус-бар (текст «Удаление…» и порядок приоритетов между удалением, корзиной и томом — политика окна); общий `OperationsHost` на тома, корзину и удаление (разные наборы методов, общий протокол был бы шире каждого из них).
- **Обратимость:** в обе стороны. Вынос — перемещение кода с теми же зависимостями; формат `settings.json` и поведение не меняются, откат — вернуть методы в `window.py`. Запись нужна, потому что меняется карта модулей и контракт между окном и операцией удаления.
