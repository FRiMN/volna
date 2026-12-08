# Как вкладка «Волны» рисует три режима {#tab-render}

Вкладка не рисует файлы напрямую: сканер и `DirModel` отдают упорядоченные `Entry`, вкладка один раз превращает их в `Section` с готовыми `ListingItem`, и только активный режим раскладывает секции в GTK-виджеты. Режимы отличаются **единицей виртуализации**: строка в «Подробностях», плитка или полоса в «Значках», колонка в «Столбцах».

- Общий путь один: [DirectoryTab._refresh](source:tab) → [_sections()](source:tab) → `ListingView.render()` активного режима.
- «Подробности» держат в `Gtk.ColumnView` строки, а заголовок группы — такой же элемент store, как файл.
- «Значки» выбирают `Gtk.GridView` для плоского списка или `Gtk.ListView` с полосами `TileBand` для групп.
- «Столбцы» держат горизонтальный `Gtk.ListView`, где элемент — целая колонка, а число строк в ней задаёт высота полосы.

@answer scope="Волна · GTK 4.14 · X11/Xvfb · текущая ветка PR #42"
@meta locale=ru

@source tab title="DirectoryTab: refresh и sections" path=src/volna/tab.py
@source details title="DetailsView: render и колонки" path=src/volna/views/details.py
@source icons title="IconsView: render, bands и bind" path=src/volna/views/icons.py
@source columns title="ColumnsView: capacity, chunks и bind" path=src/volna/views/columns.py
@source glyph title="glyph.texture: кеш текстур" path=src/volna/glyph.py

## Общий конвейер: от dirent до виджета {#pipeline}

`DirectoryTab` не знает о GTK-виджетах конкретного режима: он получает события модели, в idle собирает `Section` и вызывает `render()` только активного view. Остальные views очищаются при переключении.

Дальше каждый режим сам решает, что положить в `Gio.ListStore` и какую фабрику повесить на `Gtk.ListView`/`GridView`/`ColumnView`. GTK создаёт виджеты один раз и переиспользует их на `bind`, поэтому прокрутка платит за содержимое, а не за создание дерева.[tab.py](source:tab)

@workflow id=tab-pipeline title="Путь данных вкладки"
| lane source | Источник |
| lane view | Представление |
| scan | Scanner | external | source |
| model | DirModel | backend | source |
| sections | Section[] | backend | view |
| render | view.render | backend | view |
| widgets | GTK store + bind | frontend | view |
| scan > model | dirent/stat |
| model > sections | порядок |
| sections > render | активный режим |
| render > widgets | splice + bind |

@steps id=pipeline-steps
| scan | Scanner | Читает каталог партиями: `dirent` даёт имя и тип, `statx` — размер и mtime. | tab-pipeline | scan |
| model | DirModel | Держит `Entry[]` в порядке сортировки и публикует события об изменениях. | tab-pipeline | model |
| sections | Section[] | По событию модель будит idle-refresh; `_sections()` группирует записи и форматирует `ListingItem`. | tab-pipeline | sections |
| render | view.render | Активный режим заменяет свой store; неактивные views при переключении очищаются. | tab-pipeline | render |
| widgets | GTK store + bind | Модель и фабрика решают, что станет строкой, плиткой или колонкой; `bind` обновляет виджет. | tab-pipeline | widgets |

## «Подробности»: одна строка — один элемент {#details}

`DetailsView.render()` раскладывает секции в плоский список `GObject`: перед элементами группы кладётся `GroupRow`, а при `collapsed` элементы не добавляются. Всё это уходит в один `Gio.ListStore`, поэтому `Gtk.ColumnView` остаётся одной таблицей с общим заголовком и общими ширинами колонок.

Имя рисует своя `_NameCell`: для `ListingItem` — иконка, имя, размер и дата, для `GroupRow` — полоса на всю ширину с подписью и счётчиком. Числовые колонки «Размер» и «Дата» имеют фиксированную ширину; на строке группы они пустые, но хранят ключ группы для контекстного меню.[details.py](source:details)

Колонки не пересоздаются при прокрутке: `ColumnView` виртуализирует строки и переиспользует ячейки, а `bind` переключает содержимое `_NameCell` между записью и полосой. Заголовок группы — не отдельный виджет над таблицей, а элемент того же store, поэтому он участвует в сортировке/скролле и не ломает ширины колонок.

@workflow id=details-render title="Рендер «Подробностей»"
| sections | Section[] | backend |
| rows | GroupRow + item | backend |
| colview | ColumnView | frontend |
| name | NameCell | frontend |
| numeric | Size + Date | frontend |
| sections > rows | captions + items |
| rows > colview | один store |
| colview > name | «Имя» |
| colview > numeric | две колонки |

## «Значки»: сетка или полосы {#icons}

`IconsView.render()` сначала выбирает форму. Если включены «Показывать имена целиком» или в секциях есть заголовки, рисуются полосы: `_build_rows()` делает `HeaderRow` и режет элементы на `TileRow` по `_columns_for(ширина)`, а `TileBand` вручную раскладывает плитки.

Иначе используется плоский `Gtk.GridView`: его `max_columns` теперь равно числу видимых колонок, а не 64, поэтому пул не раздувается.

В обоих случаях плитки переиспользуются, а иконки берутся из кеша `(глиф, размер)`.[icons.py](source:icons)[glyph.py](source:glyph)

У полос есть важная деталь: `Gtk.ListView` перепривязывает больше строк, чем видно. Поэтому `_bind_row` запоминает строку и переиспользует полосу, а текст и иконки заполняет при `map` — только для видимых строк.

При изменении ширины `_IconsListView` сообщает её, вкладка в idle пере-нарезает полосы и сохраняет позицию чтения.[icons.py](source:icons)

@workflow id=icons-render title="Выбор формы в «Значках»"
| sections | Section[] | backend |
| bands | Нужны полосы? | backend |
| grid | GridView | frontend |
| list | ListView + bands | frontend |
| sections > bands | |
| bands > grid | нет |
| bands > list | да |

@callout level=note title="Почему полосы не пересоздаются"
`TileBand` освобождает плитки при уходе из рутованного дерева и при `destroy`; пока строка живёт в пуле `ListView`, полоса и плитки остаются. Это убирает создание виджетов и `GestureClick` на каждом bind — жест читает текущий `volna_item`.[icons.py](source:icons)

## «Столбцы»: одна колонка — один элемент {#columns}

`ColumnsView.render()` считает, сколько строк помещается в высоту полосы: `_capacity()` измеряет строку, заголовок и запас вокруг колонки. Затем `_chunks()` режет каждую секцию на `ColumnGroup`: у первой колонки секции есть подпись, у продолжений — пустая полоса той же высоты.

Модель — `Gio.ListStore` из `ColumnGroup`, а `Gtk.ListView` горизонтальный: виртуализируются целые колонки, строки внутри колонки строятся напрямую.[columns.py](source:columns)

Колонка — это `Gtk.Box` с подписью и `rows_box`; строки и подпись переиспользуются между bind-ами, а содержимое заполняется при `map` только для видимых колонок. При изменении высоты (панель, ресайз) capacity-проверка ждёт, пока раскладка успокоится, и делает re-chunk; при горизонтальном колесе обе оси двигают `hadjustment`, потому что листинг течёт слева направо.[columns.py](source:columns)

@workflow id=columns-render title="Рендер «Столбцов»"
| sections | Section[] | backend |
| capacity | _capacity() | backend |
| chunks | ColumnGroup[] | backend |
| list | Горизонтальный ListView | frontend |
| column | Колонка | frontend |
| sections > capacity | |
| capacity > chunks | |
| chunks > list | модель |
| list > column | элемент |

## Чем режимы отличаются {#compare}

| Критерий | Подробности | Значки | Столбцы |
| --- | --- | --- | --- |
| Единица виртуализации | строка | плитка или полоса | колонка |
| GTK-виджет | `Gtk.ColumnView` | `Gtk.GridView` / `Gtk.ListView` | горизонтальный `Gtk.ListView` |
| Что задаёт раскладку | ширины колонок | ширина полосы | высота полосы |
| Заголовок группы | `GroupRow` в store | `HeaderRow` в store | подпись первой колонки |
| Ленивое заполнение | нет | при `map` для полос | при `map` для колонок |
| Прокрутка | вертикальная | вертикальная | горизонтальная, колесо по любой оси |
