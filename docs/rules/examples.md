# Правила: примеры и координаты

AGENTS.md держит правило в нескольких фразах. Здесь — история, числа и места в коде: то, что объясняет правило, но в каждой сессии не нужно. Открывай по ссылке из правила.

## R-DEGRADE

### Два адресата записи

Журнал — пользовательская лента, а не копия лога разработчика: сообщение короткое и по-русски, техническая причина — в `detail` ([journal/model.py:3–6](../../src/volna/journal/model.py#L3-L6)). Поэтому одного `_LOG.warning` мало: пользователь, у которого плитка осталась без превью, должен прочитать причину, а не гадать ([thumbnails/service.py:22–25](../../src/volna/thumbnails/service.py#L22-L25)). Причина видна в подсказке записи журнала ([journal_panel.py:798–799](../../src/volna/journal_panel.py#L798-L799)).

Разработчику тот же отказ даёт строку в лог ([thumbnails/service.py:987](../../src/volna/thumbnails/service.py#L987)), так что запись идёт в оба места. Лог сам по себе покрыт R-LOGS; R-DEGRADE требует второго адресата.

### Класс, а не случай

Одна запись отвечает на вопрос «почему у этого файла нет превью», набор записей — «какие причины вообще бывают». В проекте это уже сработало: пока отказы не пошли в журнал, «превью не для всех файлов» не объяснялось ничем; после стали видны классы — нет декодера, повреждённый файл, сбой видео.

### Пределы

След не должен стать второй аварией, поэтому записи ограничены:

- один раз на объект и его версию: ключ `(путь, mtime)` в множестве `_reported` ([thumbnails/service.py:993–1004](../../src/volna/thumbnails/service.py#L993-L1004));
- `_REPORT_LIMIT = 50` записей за сессию ([thumbnails/service.py:81](../../src/volna/thumbnails/service.py#L81)); на 51-м отказе — одна сводная запись «Ошибок превью больше предела», дальше только лог ([thumbnails/service.py:998–1013](../../src/volna/thumbnails/service.py#L998-L1013));
- состояние — раз за сессию: переполненная очередь ([thumbnails/service.py:1022–1038](../../src/volna/thumbnails/service.py#L1022-L1038)) и недоступный кэш ([thumbnails/service.py:1040–1058](../../src/volna/thumbnails/service.py#L1040-L1058));
- недоступный сам журнал — тоже одна запись на сессию, иначе полный диск превращает каждый отказ в запись, которая не пишется ([journal/model.py:79–81](../../src/volna/journal/model.py#L79-L81)).

### Проверка

Критерий приёмки: сделай каталог общего кэша недоступным для записи и положи в каталог битый файл — приложение работает, в журнале две записи: «Превью не сохраняются в кэш» с причиной в `detail` и «Не удалось создать превью: <имя>». Отдельного лог-файла у приложения нет: причина отказа видна пользователю в журнале, а отказ самого журнала даёт запись «Журнал не сохраняется на диск» ([journal/model.py:143–155](../../src/volna/journal/model.py#L143-L155)).

## R-REBIND

**Жизненный цикл столбца.** `ColumnFactory.setup` создаёт `Column` один раз, `bind` только назначает группу и по флагу `volna_map_connected` подключает `map` один раз ([column_factory.py:47–63](../../src/volna/views/column_factory.py#L47-L63)).

**Токен отложенного заполнения.** `_schedule_fill` увеличивает `volna_fill_token` и ставит idle; `_fill_if_visible` сверяет токен и выходит, если он устарел ([column_factory.py:89–97](../../src/volna/views/column_factory.py#L89-L97)). Без токена заполнение, заказанное для прежнего элемента, дорисовалось бы поверх нового.

**Состояние при отличии.** `ColumnRow.bind` меняет ширину имени и число строк только при смене `zoom` и `full_names`, текст — только если он другой ([column_row.py:122–140](../../src/volna/views/column_row.py#L122-L140)).

**Разовое декодирование.** Глиф декодируется один раз и лежит в `_TEXTURES` по `(имя, размер)`; `set_from_file` стоил бы 0.13 мс на каждый bind ([glyph.py:43–46](../../src/volna/glyph.py#L43-L46)).

**Освобождение.** `unbind` убирает строку из `_bound_rows` ([files_panel.py:514–519](../../src/volna/files_panel.py#L514-L519)); переиспользованная строка отменяет тикет превью, который больше не нужен ([service.py:9–11](../../src/volna/thumbnails/service.py#L9-L11)).

**Проверка.** `test_expanding_a_big_directory_does_not_rebind_every_row_many_times` ([test_files_panel.py:564](../../tests/test_files_panel.py#L564)): раскрытие каталога не перебиндивает список; бюджет — меньше 6 bind на элемент ([test_files_panel.py:601](../../tests/test_files_panel.py#L601)).

## R-GTK-AFFORDANCE

**Стрелка дерева.** В «Файлах» twisty — обычная кнопка с глифом `icon("down", px(12))` ([files_panel.py:350–363](../../src/volna/files_panel.py#L350-L363)): `Gtk.TreeExpander` берёт иконку из правила `expander`, в Breeze его нет, а на hover пишет `gtk_widget_compute_point` critical. Тот же довод в CSS ([theme.css:723–726](../../src/volna/theme.css#L723-L726)).

**Шеврон селекта.** У поля «Тема» поставленный глиф вместо `pan-down-symbolic` ([theme.css:2148–2151](../../src/volna/theme.css#L2148-L2151)); в коде — `icon("down", px(16), dim=True)` ([settings_window.py:87](../../src/volna/settings_window.py#L87)).

**Закреплённый источник.** Радиокнопки гасят тему через `-gtk-icon-source: none` ([theme.css:1541–1561](../../src/volna/theme.css#L1541-L1561)).

**Проверка.** Запустить окно на Breeze: стрелка и шеврон на месте, в stderr нет `gtk_widget_compute_point` critical. Автоматического теста нет, проверка ручная.

## R-GTK-FACTORY

**Обработчики — в setup.** `ColumnFactory.setup` создаёт столбец, `bind` не вешает обработчиков на каждый показ ([column_factory.py:47–63](../../src/volna/views/column_factory.py#L47-L63)).

**Tooltip.** `set_tooltip_text()` в bind создаёт объект доступности на каждую строку: 500 детей провели 2.8 с в bind 178 видимых строк. Поэтому `set_has_tooltip(True)` и `query-tooltip` ([files_panel.py:397–402](../../src/volna/files_panel.py#L397-L402)).

**Видимая полоса.** `mapped` не значит «на экране»: `ListView` материализует пул. Столбец заполняется, только если его границы пересекают видимую полосу ([column_widget.py:94–110](../../src/volna/views/column_widget.py#L94-L110)); пустой столбец получает одну измерительную строку, иначе у него нет ширины ([column_widget.py:124–133](../../src/volna/views/column_widget.py#L124-L133)).

**Проверка.** Тот же тест, что у R-REBIND: бюджет `bind` — меньше 6 на элемент ([test_files_panel.py:601](../../tests/test_files_panel.py#L601)).

## R-GTK-PALETTE

**Порог.** `_delta_e` — CIE76, пол `3.0` ([test_theme.py:74–76](../../tests/test_theme.py#L74-L76)); тест гоняет `hover` и `selected` по `bg_canvas`, `bg_chrome`, `bg_field` для каждой темы ([test_theme.py:132–147](../../tests/test_theme.py#L132-L147)).

**История.** В `602f66e` поля перевели на Surface 0, туда же уехал `hover`: строка меню совпала с фоном поповера, и подсветка исчезла. `hover` подняли на Surface 1, `selected` — на Surface 2, линии — на Surface 1.

**Без цвета.** Фокус — контур акцента с контрастом 3:1 к каждой поверхности ([test_theme.py:150–163](../../tests/test_theme.py#L150-L163)).

**Проверка.** `uv run pytest tests/test_theme.py`.

## R-GTK-GEOMETRY

**Слот задаёт размер.** Превью приходит квадратной текстурой ровно размера слота ([preview.py:20–26](../../src/volna/views/preview.py#L20-L26), [service.py:249–257](../../src/volna/thumbnails/service.py#L249-L257)); плитка кладёт её в `Gtk.Image` с `pixel_size`, а не в `Gtk.Picture`.

**Почему.** `Gtk.Picture` сообщает натуральный размер текстуры: превью 128×72 внутри плитки 60 px растянуло её с 129 до 141 px и сдвинуло имена всего ряда (замер 2026-12-10, [preview.py:21–26](../../src/volna/views/preview.py#L21-L26)).

**Проверка.** `measure()` плитки с превью и без совпадает: `test_a_folder_preview_keeps_the_tile_size` ([test_thumbnails_service.py:963–992](../../tests/test_thumbnails_service.py#L963-L992)) и `test_a_preview_keeps_the_tile_size` ([test_thumbnails_service.py:1099–1127](../../tests/test_thumbnails_service.py#L1099-L1127)).

## R-GTK-TESTS

**Фикстура.** `conftest.py` поднимает приватный Xvfb, ставит `DISPLAY`, `GDK_BACKEND=x11` и `GSK_RENDERER=cairo` ([conftest.py:40–49](../../tests/conftest.py#L40-L49)).

**Skip и fail.** Без дисплея локально `pytest.skip`, в CI `pytest.fail`: пропущенный прогон «looks green while checking nothing» ([conftest.py:28–37](../../tests/conftest.py#L28-L37)).

**xdist.** Дисплей выбирается под блокировкой, иначе два воркера берут один номер ([conftest.py:77–81](../../tests/conftest.py#L77-L81)); XGetImage и XTest работают по реальному окну ([conftest.py:140–211](../../tests/conftest.py#L140-L211), [conftest.py:320](../../tests/conftest.py#L320)).

**Проверка.** `uv run pytest -q`; без Xvfb — `Xephyr :99` и временный раннер в `.tmp/`, этот прогон отделять в отчёте.

Координаты сверены с кодом 2026-12-12. Точечный прогон целевых тестов — `tests/test_theme.py`, `test_a_folder_preview_keeps_the_tile_size`, `test_a_preview_keeps_the_tile_size`, `test_expanding_a_big_directory_does_not_rebind_every_row_many_times` — 295 passed за 10,8 с; приложение вручную не запускалось.
