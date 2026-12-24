# 02 · Дизайн-токены

Канонический источник — CSS-переменные `:root` в [`design/artifacts/variant-c.html`](../artifacts/variant-c.html). Машинно-читаемая версия — [`tokens.json`](tokens.json). Ниже — роли, значения и правила применения.

## 1. Тёмная тема (C, боевая)

### 1.1 Поверхности и линии

| Токен | HEX | Роль |
|---|---|---|
| `--bg-canvas` | `#1e1f22` | рабочая область: редактор, полоса контента, фон вкладок/ленты |
| `--bg-chrome` | `#2b2d30` | хром: тулбар, панели, заголовки панелей, рейлы, статус-бар, поповеры |
| `--bg-chrome-alt` | `#26282d` | вставки и поля: поле фильтра, группы в «Подробностях», карточка инспектора |
| `--divider-gap` | `#1e1f22` | 1px разделитель-«зазор» между полосами (тулбар↔боди, панель↔нижняя) |
| `--divider-line` | `#393b40` | 1px линии на хроме, границы полей, вертикальные разделители колонок |
| `--row-hover` | `#393b40` | hover строк/кнопок/плиток |
| `--row-selected` | `#43454a` | выбранная строка/элемент в нефокусированной панели |
| `--row-selected-focused` | `#1d2432` | выбранная строка/плитка в фокусе (файловый список, колонка) |
| `--scrollbar` | `#5b5d5f` | ползунок скроллбара (8px, overlay) |

### 1.2 Текст и иконки

| Токен | HEX | Роль |
|---|---|---|
| `--text-primary` | `#dfe1e5` | основной текст: имена, заголовки, значения |
| `--text-secondary` | `#9da0a8` | вторичный текст, подписи, неактивные вкладки |
| `--text-muted` | `#6f737a` | служебные подписи, meta, placeholder, footer поповера |
| `--icon-primary` | `#ced0d6` | иконки действий (16/20px) |
| `--icon-secondary` | `#6f737a` | второстепенные иконки, шевроны, disabled-иконки |
| `--text-code` (B) | `#bcbec3` | технические значения (в C используется `--mono` + `--text-secondary`) |

Правило: заголовки, имена и значения — primary; второй уровень (размер/дата/подписи) — secondary; третий (счётчики, подсказки, footer) — muted. Инверсный текст на акцентной заливке — `#ffffff`.

### 1.3 Акценты и семантика

| Токен | HEX | Роль |
|---|---|---|
| `--accent` | `#3574f0` | фокус-ринг, активная вкладка (3px подчёркивание), активный прогресс, зуммер, radio/checkbox |
| `--accent-soft` | `#25324d` | мягкая акцентная заливка (зарезервировано; в C почти не используется) |
| `--folder-blue` | `#4a88d8` | тело папки (контент, не акцент) |
| `--folder-blue-light` | `#7fb2ec` | верхняя часть/блик папки |
| `--error` | `#db5c5c` | ошибки, низкое свободное место на устройствах |
| `--warning` | `#f2c55c` | предупреждения |
| `--success` | `#57965c` | успех (готовые операции) |

### 1.4 Иерархия применения

1. `#1e1f22` — «глубокая» поверхность контента (редактор).
2. `#2b2d30` — «хром» вокруг контента (панели/тулбар).
3. `#26282d` — вставленные блоки/поля на хроме или контенте.
4. Разделения — `#393b40` и «зазорный» `#1e1f22`; никаких теней внутри окна.
5. Акцент — только состояние, не декор; папки — синий контент.

## 2. Светлая тема (боевая, переключается в настройках)

Источник — `design/artifacts/variant-b.html`, блок `html[data-theme="light"]`. В продукте реализована в `src/volna/themes/light.css`; тёмная остаётся темой по умолчанию (решение [product/light-theme-switch](../decisions/product/light-theme-switch.md)).

| Токен | HEX | Роль |
|---|---|---|
| `--bg-canvas` | `#ffffff` | редактор/контент |
| `--bg-chrome` | `#f7f8fa` | панели, заголовки, рейлы, статус-бар |
| `--bg-chrome-alt` | `#f2f3f5` | вставки, поля |
| `--divider-gap` | `#dfe1e5` | «зазорные» линии |
| `--divider-line` | `#ebecf0` | линии на хроме |
| `--text-primary` | `#000000` | основной текст |
| `--text-secondary` | `#6d707d` | вторичный |
| `--text-disabled` | `#a8adbd` | disabled; третий уровень текста (muted) |
| `--icon-primary` | `#6c707e` | иконки |
| `--icon-secondary` | `#818594` | второстепенные иконки |
| `--accent` | `#3574f0` | состояние |
| `--accent-soft` | `#e7effd` | мягкая заливка |
| `--row-selected` | `#dfe1e5` | выбранная строка (нефокус) |
| `--row-selected-focused` | `#e9eef9` | выбранная строка (фокус) |
| `--hover` | `#eceff1` | hover |
| `--scrollbar` | `#c4c4c4` | скроллбар |
| `--warning-text` | `#8a5c00` | текст предупреждений (журнал, подсказка пресета): `#e6a817` нечитаем на белом |
| `--error` / `--warning` / `--success` | `#db3b4b` / `#e6a817` / `#208a3c` | семантика |

В отличие от B, в C **шапка окна следует теме**: в светлой теме тулбар использует `--bg-chrome` (`#f7f8fa`), поле пути — `--bg-field` (`#ffffff`); в тёмной остаются `#2b2d30` и `#26282d`. Нейтральные глифы в светлой теме получают класс `volna-icon-on-light` и темнеют до `--icon-primary`; синяя папка `folder-filled` сохраняет свои цвета.

## 2.1. Темы приложения

С 2026-12-09 в настройках сорок четыре темы: пять собственных — тёмная и светлая (выше), «Терракота», «Терракота: лофт» и «Терракота: индиго» — и тридцать девять палитр по мотивам внешних тем (решение [product/theme-palettes](../decisions/product/theme-palettes.md)): тридцать пять Omarchy — Aquarelle, три Bauhaus, Bebop, Berserk 1997, Bellerophon, Bubblegum, Catch the Rainbow, три Cthulhu, Half-Life C.A.G.E.D., Clarity, City 783, Crème Brûlée, Darcula, Daft Punk, Darkula, Dionysus, Dracula, Dream Bureaucracy, Dream of the Red Chamber, Flat Dracula, Focus Light, Fuchsblau, Giants, TheGreek, Gruvbox Material, Gruvbox Lady, Hacker News, Haven, Hermarchy, Jade Crane Light и Kirisame — и четыре Catppuccin: Latte, Frappé, Macchiato, Mocha. В списке настроек темы разделены на группы «Тёмные» и «Светлые». Три терракотовые темы — собственные: внешнего источника у них нет. Заимствованные палитры — «по мотивам», а не побайтовый порт: у Omarchy-тем — терминальные ANSI-цвета и обои, у Catppuccin — 26 именованных цветов флейвора, у «Волны» — 36 ролей и только цвета. Общие правила раскладки: `background` → `--bg-canvas`, `dark_background`/`lighter_background` → `--bg-chrome`/`--bg-inset`, `foreground` → `--text-primary`, `selection` → `--row-selected`, `accent` → `--accent`, `red` → `--error`, `yellow` → `--warning-text`; hover, линии и поля достраиваются под роль и контраст (спека 08 §1). Фоновые изображения исходных тем не используются.

Свойства тем (метка, тип, источник) — не код, а записи `src/volna/themes/manifest.toml`; порядок записей задаёт порядок списка, `id` — и значение `settings.json`, и суффикс файла палитры ([product/theme-manifest](../decisions/product/theme-manifest.md)). Полные значения — в `src/volna/themes/<id>.css`; каждая запись обязана иметь файл палитры, а файл — определить ровно те 36 токенов, которые использует `theme.css` (проверяет `tests/test_theme.py`). Таблица ниже — идентификаторы, характерные цвета и источники; значения в CSS первичны.

| Тема | `theme` | Тип | Характер | Источник |
|---|---|---|---|---|
| Тёмная | `dark` | тёмная | C: графит, синий акцент | собственная |
| Светлая | `light` | светлая | B: белый, синий акцент | собственная |
| Терракота | `terracotta` | светлая | штукатурка `#f6efe4`, глина `#b5532f`, эспрессо `#2b2119` | собственная |
| Терракота: лофт | `terracotta-loft` | тёмная | кирпичный уголь `#1e1b19`, ржавая терракота `#d4703f`, сливки `#e9dfd1` | собственная |
| Терракота: индиго | `terracotta-indigo` | тёмная | индиго `#171c26`, тёплая глина `#d2744a`, костяной `#e9e1d6` | собственная |
| Aquarelle | `aquarelle` | светлая | бумага `#f1ece2`, slate `#2d3440`, синий `#48668b` | [itscallssh/omarchy-aquarelle-theme](https://github.com/itscallssh/omarchy-aquarelle-theme), Saman Shirdel |
| Bauhaus Dessau | `bauhaus-dessau` | светлая | крем `#ede6d6`, чернила `#16161a`, красный `#c8312c` | [elwoodradley/omarchy-bauhaus-dessau-theme](https://github.com/elwoodradley/omarchy-bauhaus-dessau-theme), Lucas Wood |
| Bauhaus Weimar | `bauhaus-weimar` | тёмная | чернила `#18181c`, крем `#ede6d6`, красный `#e04a3f` | [elwoodradley/omarchy-bauhaus-weimar-theme](https://github.com/elwoodradley/omarchy-bauhaus-weimar-theme), Lucas Wood |
| Bauhaus | `bauhaus` | тёмная | slate `#101318`, коралл `#e37b66`, песок `#e0a568` | [mwaltzer/omarchy-bauhaus-theme](https://github.com/mwaltzer/omarchy-bauhaus-theme), mcw |
| Bebop | `bebop` | тёмная | ночь `#12161e`, крем `#e3d5b8`, горчица `#e8a93a` | [dalejandrot/omarchy-bebop-theme](https://github.com/dalejandrot/omarchy-bebop-theme), dalejandrot |
| Berserk 1997 | `berserk-1997` | тёмная | уголь `#110f0d`, тан `#d3c9b0`, кровь `#c0402d` | [gustavohariel/omarchy-berserk-1997-theme](https://github.com/gustavohariel/omarchy-berserk-1997-theme), Gustavo Hariel |
| Bellerophon | `bellerophon` | тёмная | эгейский `#0b0d15`, мрамор `#dbc6b3`, голубой `#94a3ce` | [janooh37-hue/omarchy-bellerophon-theme](https://github.com/janooh37-hue/omarchy-bellerophon-theme), Ahmed Al Ali |
| Bubblegum | `bubblegum` | светлая | розовая бумага `#fff4f8`, слива `#4a2a4e`, ягода `#d6336c` | [peterholko/omarchy-bubblegum-theme](https://github.com/peterholko/omarchy-bubblegum-theme), Peter Holko |
| Catch the Rainbow | `catch-the-rainbow` | светлая | лаванда `#b8bfce`, индиго `#252e42`, синий `#2b477f` | [agriby-chaniago/omarchy-catch-the-rainbow-theme](https://github.com/agriby-chaniago/omarchy-catch-the-rainbow-theme), Agriby D. Chaniago |
| Cthulhu: Colour Out of Space | `cthulhu-colour-out-of-space` | тёмная | фиалковый мрак `#0e0a14`, дым `#dcd3e8`, цвет `#a97cf5` | [sonderbydk/omarchy-cthulhu-colour-out-of-space-theme](https://github.com/sonderbydk/omarchy-cthulhu-colour-out-of-space-theme), Peter Sønderby-Wagner |
| Cthulhu: Deep One | `cthulhu-deep-one` | тёмная | чёрная вода `#0a1210`, зелёный свет `#43d68c`, фиалка `#a06ee8` | [sonderbydk/omarchy-cthulhu-deep-one-theme](https://github.com/sonderbydk/omarchy-cthulhu-deep-one-theme), Peter Sønderby-Wagner |
| Cthulhu: R'lyeh | `cthulhu-rlyeh` | тёмная | абиссаль `#070d14`, циан `#3fb6d9`, камень `#1a2a44` | [sonderbydk/omarchy-cthulhu-rlyeh-theme](https://github.com/sonderbydk/omarchy-cthulhu-rlyeh-theme), Peter Sønderby-Wagner |
| Half-Life Caged | `half-life-caged` | тёмная | сажа `#12100c`, янтарь `#e85800`, предупреждение `#f0c040` | [AlxWolfenstein97/omarchy-half-life-caged-theme](https://github.com/AlxWolfenstein97/omarchy-half-life-caged-theme), Alex Wolfenstein |
| Catppuccin Latte | `catppuccin-latte` | светлая | латте `#eff1f5`, текст `#4c4f69`, mauve `#8839ef` | [catppuccin.com/palette](https://catppuccin.com/palette/), Catppuccin |
| Catppuccin Frappé | `catppuccin-frappe` | тёмная | frappé `#303446`, текст `#c6d0f5`, mauve `#ca9ee6` | [catppuccin.com/palette](https://catppuccin.com/palette/), Catppuccin |
| Catppuccin Macchiato | `catppuccin-macchiato` | тёмная | macchiato `#24273a`, текст `#cad3f5`, mauve `#c6a0f6` | [catppuccin.com/palette](https://catppuccin.com/palette/), Catppuccin |
| Catppuccin Mocha | `catppuccin-mocha` | тёмная | mocha `#1e1e2e`, текст `#cdd6f4`, mauve `#cba6f7` | [catppuccin.com/palette](https://catppuccin.com/palette/), Catppuccin |
| Clarity | `clarity` | светлая | тёплый off-white `#f2efe8`, near-black `#1c1b19`, teal `#1a5a70` | [88srzh/omarchy-clarity-theme](https://github.com/88srzh/omarchy-clarity-theme), srzh |
| City 783 | `city-783` | тёмная | графит `#181a1f`, красный `#ca3f37`, серебро `#b9bec6` | [OldJobobo/omarchy-city-783-theme](https://github.com/OldJobobo/omarchy-city-783-theme), OldJobobo |
| Crème Brûlée | `creme-brulee` | светлая | крем `#f7f4ed`, зелёный `#3f7347`, чернила `#2d332d` | [AdamIshbib/omarchy-creme-brulee-theme](https://github.com/AdamIshbib/omarchy-creme-brulee-theme), Adam Ishbib |
| Darcula | `darcula` | тёмная | уголь `#2b2b2b`, оранжевый `#ce7933`, голубой `#6897bb` | [noahljungberg/omarchy-darcula-theme](https://github.com/noahljungberg/omarchy-darcula-theme), Noah |
| Daft Punk | `daft-punk` | тёмная | почти чёрный `#0f0d10`, золото `#e2b857`, серебро `#c4d3e6` | [eliasib13/omarchy-daft-punk-theme](https://github.com/eliasib13/omarchy-daft-punk-theme), Eliasib García |
| Darkula | `darkula` | тёмная | ночь `#0a0e19`, циан `#8be9fd`, розовый `#ff79c6` | [sebday/omarchy-darkula-theme](https://github.com/sebday/omarchy-darkula-theme), Sebastien Day |
| Dionysus | `dionysus` | тёмная | slate `#282c34`, неон `#9cdef2`, nord-синий `#88c0d0` | [joeyvigil/omarchy-dionysus-theme](https://github.com/joeyvigil/omarchy-dionysus-theme), Joseph Vigil |
| Dracula | `dracula` | тёмная | уголь `#282a36`, циан `#8be9fd`, фиолет `#bd93f9` | [catlee/omarchy-dracula-theme](https://github.com/catlee/omarchy-dracula-theme), Chris AtLee |
| Dream Bureaucracy | `dream-bureaucracy` | светлая | пыльный беж `#e5ddcc`, чернила `#333432`, красный `#a5453a` | [leaflessbranch/omarchy-dream-bureaucracy-theme](https://github.com/leaflessbranch/omarchy-dream-bureaucracy-theme), Eddie |
| Dream of the Red Chamber | `dream-of-the-red-chamber` | светлая | бумага `#f8f1e3`, чернила `#342b27`, красный `#a7353a` | [beijingrong/omarchy-dream-of-the-red-chamber-theme](https://github.com/beijingrong/omarchy-dream-of-the-red-chamber-theme), beijingrong |
| Flat Dracula | `flat-dracula` | тёмная | уголь `#282a36`, фиолет `#bd93f9`, розовый `#ff79c6` | [OldJobobo/omarchy-flat-dracula-theme](https://github.com/OldJobobo/omarchy-flat-dracula-theme), OldJobobo |
| Focus Light | `focus-light` | светлая | белый `#ffffff`, синий `#005fb8`, серый `#3b3b3b` | [felipeazvedo/omarchy-focus-light-theme](https://github.com/felipeazvedo/omarchy-focus-light-theme), Felipe Azevedo |
| Fuchsblau | `fuchsblau` | тёмная | navy `#1a2234`, teal `#4dd6c8`, fuchsia `#f0a060` | [fuchsblau/omarchy-fuchsblau-theme](https://github.com/fuchsblau/omarchy-fuchsblau-theme), Matthias Nitsch |
| Giants | `giants` | тёмная | сепия `#27241f`, бронза `#a28277`, крем `#e1d5c2` | [dhh/omarchy-giants-theme](https://github.com/dhh/omarchy-giants-theme), David Heinemeier Hansson |
| TheGreek | `thegreek` | светлая | камень `#d0d0c8`, оранжевый `#b1441e`, чернила `#242424` | [HANCORE-linux/omarchy-thegreek-theme](https://github.com/HANCORE-linux/omarchy-thegreek-theme), HANCORE |
| Gruvbox Material | `gruvbox-material` | тёмная | `#282828`, оранжевый `#e78a4e`, крем `#d4be98` | [curbol/omarchy-gruvbox-material](https://github.com/curbol/omarchy-gruvbox-material), Curtis |
| Gruvbox Lady | `gruvbox-lady` | тёмная | `#1d2021`, крем `#d4be98`, `#ddc7a1` | [Sinnohman/omarchy-gruvbox-lady-theme](https://github.com/Sinnohman/omarchy-gruvbox-lady-theme), Sinnohman |
| Hacker News | `hacker-news` | светлая | newsprint `#f6f6ef`, оранжевый `#e34f00`, `#333333` | [xvvhang/omarchy-hacker-news-theme](https://github.com/xvvhang/omarchy-hacker-news-theme), Alec Xu |
| Haven | `haven` | светлая | минерал `#eee8da`, медь `#795334`, petroleum `#263d40` | [simoz/omarchy-haven-theme](https://github.com/simoz/omarchy-haven-theme), Simone Merli |
| Hermarchy | `hermarchy` | тёмная | `#08090a`, cyan `#61d6ff`, `#f1f1ec` | [archer-clawbot/omarchy-hermarchy-theme](https://github.com/archer-clawbot/omarchy-hermarchy-theme), Cody Schuldt |
| Jade Crane Light | `jade-crane-light` | светлая | `#f0efe6`, jade `#2f7a56`, `#1e3a2f` | [rafalyovson/omarchy-jade-crane-light-theme](https://github.com/rafalyovson/omarchy-jade-crane-light-theme), Rafa Lyóvson |
| Kirisame | `kirisame` | тёмная | `#232829`, mist blue `#85abbc`, `#dcd6d6` | [othavi0/omarchy-kirisame-theme](https://github.com/othavi0/omarchy-kirisame-theme), Othavio Quiliao |

Все источники — MIT, кроме C.A.G.E.D.: у него в README разрешающая заметка без SPDX-лицензии. Catppuccin-темы следуют стилевому гайду в ролях фона и текста: `Base` — холст, `Mantle`/`Crust` — вторичные панели, `Surface0/1/2` — поля, hover и выбранные строки, `Text`/`Subtext*` — текст, `Base` — текст на акценте. Сознательные отклонения: у «Волны» одна акцентная роль, поэтому ссылки и каретка берут `Mauve`, а выделение текста заливается акцентом вместо `Overlay2` 20–30 %; в Latte предупреждение — затемнённый `Yellow`, потому что `#df8e1d` на `Base` даёт 2.3:1, а гайд ставит читаемость выше. Светлые палитры несут фильтр нейтральных глифов: `#ced0d6` в SVG темнеет через `image.volna-icon-on-light` до иконного токена своей палитры; `folder-filled` сохраняет синие цвета контента. У тёмных фильтра нет. `Theme.is_dark` — не проверка на конкретную тему, а свойство палитры: от него зависят и фильтр, и `gtk-application-prefer-dark-theme`.

## 3. Палитра варианта A (справочно)

Эталон Dolphin для сверки контента; подробные значения — в [`design/reference/dolphin-spec.md`](../reference/dolphin-spec.md). Кратко: фон `#181616`, хром `#282727`, view `#0d0c0c`, текст `#d9dcd9/#a1a49f`, папки `#1e3545/#2d4f67`, steel-blue акцент `#455661`, salmon `#c4746e`. В C не используется (кроме синего семейства папок).

## 4. Типографика

**Ревизия 6:** шкала увеличена на 1px (13/12/11 → 14/13/12), имя элемента 12.5 → 13.5, заголовок карточки 16 → 17. Все размеры — CSS-переменные `--fs-*` в `:root`; при следующей ревизии менять только их, а не размеры по месту.

Значения в таблице — **база 100 % (компактная сетка)**. В продукте шкала масштабируется системным UI-кеглем: на 125 %-десктопе UI 17.5 / 16 / 15, item 17, card title 21 — см. §10.

| Стиль | Токен | Размер/высота | Вес | Семейство | Где |
|---|---|---|---|---|---|
| UI default | `--fs-body` | 14px / 1 | 400 | `--ui` (Inter, JetBrains Sans, system-ui) | имена, вкладки, кнопки, попапы, дерево |
| UI secondary | `--fs-meta` | 13px / 1–1.3 | 400 | `--ui` | подписи панелей, статус-бар, meta |
| UI caption | `--fs-caption` | 12px / 1.2 | 400 | `--ui` | footer поповера, placeholder, подписи секций/счётчики |
| Section title | `--fs-caption` | 12px / 1.2 | 600 | `--ui` | заголовки секций «Вид» (`letter-spacing:.02em`, title case) |
| Popover header | `--fs-body` | 14px / 1.2 | 600 | `--ui` | заголовок «Вид» |
| Panel/tool window title | `--fs-body` | 14px / 1 | 600 | `--ui` | «Места», «Сведения» |
| Item name (cols) | `--fs-item` | 13.5px / 1.25 | 400 | `--ui` | имя в 3-строчной ячейке |
| Details row | `--fs-item` | 13.5px / 1 | 400 | `--ui` | таблица «Подробности» |
| Icon tile name | `--fs-item` | 13.5px / 1.3 | 400 | `--ui` | «Значки», до 2 строк, `line-clamp:2` |
| Mono | `--fs-meta` / `--fs-body` | 13–14px / 1–1.3 | 400 | `--mono` (JetBrains Mono, ui-monospace) | размеры, даты, проценты, путь, device, счётчики |
| Dialog/card title | `--fs-title` | 17px / 1.3 | 600 | `--ui` | имя в инспекторе |

Правила:

- Никаких uppercase-заголовков; title case (`Режим просмотра`, `Группировка`).
- Один шрифт интерфейса на всё; mono только для чисел/технических значений.
- Не загружать внешние шрифты; использовать системный стек, веб-шрифты запрещены (self-contained артефакт).
- В продукте семейство и кегль наследуются от рабочего стола (см. §10); `--ui`-стек макета — это референс, а не захардкоженный шрифт приложения.
- Межстрочный интерфейс — 1 (плотно), многострочный текст/описания — 1.3–1.4.

## 5. Спейсинг, радиусы, границы

| Токен/правило | Значение |
|---|---|
| Базовая единица | 4px; допустимые шаги 2, 4, 6, 8, 10, 12, 14, 16 |
| Паддинг тулбара | 8px по бокам, gap 8px между группами |
| Паддинг поповера | 12px |
| Паддинг строки списка | 0 4–8px (высота 24px) |
| Радиус контролов | 4px |
| Радиус плиток/ячеек | 6px |
| Радиус вкладок-сегментов | 6px (контейнер), 4px (кнопка) |
| Радиус поповеров | 8px |
| Радиус окна | 8px (внешний, «сцена») |
| Границы | 1px везде; 2–3px только акцентное подчёркивание вкладки; 4px — прогресс/зум-трек |

### 5.1 Пресеты и диалог сохранения

| Элемент | Метрики |
|---|---|
| Поле выбора пресета | 28px высота, radius 4, фон `#1e1f22`, border `#393b40`; hover `#26282d` / border `#4d5057`; expanded — accent border |
| Кнопка сохранения | 28×28, radius 4, иконка 16, border `#393b40`, hover `#393b40`/`#4d5057` |
| Инлайн-список пресетов | строки 26px, check 16, radius 4, max-height ~230px с внутренним скроллом |
| Оверлей диалога | `position:absolute; inset:0; z-index:70; rgba(0,0,0,.45)` |
| Карточка диалога | ширина 380px, radius 8, padding 16, border `#393b40`, shadow `0 24px 70px rgba(0,0,0,.55)` |
| Поле имени | 28px высота, radius 4, фон `#1e1f22`, border `#393b40`, focus — accent border |
| Список существующих | строки 24px, padding 0 4, hover `#393b40` |
| Кнопки диалога | 32px, radius 4; «Отмена» — ghost с border, «Сохранить» — accent (disabled — opacity .5) |
| Действия в списке пресетов | кнопки 22×22, иконки 14, gap 2, radius 4; появляются на hover/`:focus-within`; hover `#393b40`; delete-hover — `#db5c5c` |
| Диалог удаления | карточка 380px, radius 8, overlay z-index 75; кнопка «Удалить» — filled `#db5c5c`, white; «Отмена» — ghost |

## 6. Иконки и графика

- Сетка 16×16 для действий/строк, 20×20 для рейлов, 14×14 для radio/checkbox-индикаторов.
- Стиль: контурные, скруглённые окончания, штрих 1.25–1.5px, `currentColor`.
- Папки: цветная двухтоновая графика (`--folder-blue`/`--folder-blue-light` + затемнение контура), размеры: 16px (строки), 40px (компактные колонки), 48px (обычные колонки), 48–72px (плитки «Значки»), 64px (карточка инспектора). По умолчанию папка — наш единственный насыщенный цветной глиф; настройка «Иконки папок → Иконки из системной темы» заменяет её иконкой каталога из системной темы иконок ([folder-icons](../decisions/view/folder-icons.md)). Состояние иконок не перекрашивается под контент. Навигация в хроме — дерево «Файлы» и строки «Мест» — рисует каталог нейтральным контурным `folder`, чтобы цветная папка оставалась признаком содержимого.
- Иконки типов файлов (`file_icons`, включено по умолчанию) приходят из системной темы иконок и бывают цветными: правило «папка — единственный насыщенный глиф» относится к хрому и папке, а не к файлам. В вариантах «Свои иконки» и «Иконки типов из системной темы» тип, для которого в системной теме нет именованной иконки (только generic), остаётся нашим нейтральным глифом — цвет и форма контента не должны быть единственным носителем информации о нём; вариант «Все иконки из системной темы» берёт и общую иконку ([file-type-icons](../decisions/view/file-type-icons.md)).
- Все остальные иконки — inline SVG (`<symbol>` + `<use>`), без внешних спрайтов и иконочных шрифтов.
- Статусные индикаторы (ошибка/успех) — точка/полоска, а не перекраска глифа.

## 7. Тени и глубина

Внутри окна теней нет. Тени допустимы только:

| Объект | Тень |
|---|---|
| Окно на «сцене» | `0 30px 90px rgba(0,0,0,.62), 0 6px 18px rgba(0,0,0,.45)` + внутренний контур `inset 0 0 0 1px #3b3e43` |
| Поповеры/меню | `0 2px 4px rgba(0,0,0,.45)` (view-pop; в GTK размытие тени становится полями поверхности поповера, поэтому для панели на кнопке тень не должна превышать зазор 4 px — см. 03 §11) / `0 8px 24px rgba(0,0,0,.45)` (меню) |
| Карточка «приложение закрыто» | `0 24px 70px rgba(0,0,0,.55)` |

## 8. Движение

| Свойство | Значение |
|---|---|
| Переходы состояний | `background-color 120ms ease`, `color 120ms ease`, `border-color 120ms ease` |
| Появление поповера | без анимации размера; мгновенно (или opacity ≤120ms) |
| Скролл/зум | мгновенно, без инерции (это данные, не декор) |
| Reduced motion | при `prefers-reduced-motion: reduce` отключить все transition (кроме мгновенного изменения цвета) |

Никаких hover-подъёмов, parallax, анимации панелей.

## 9. Масштаб контента

Единственная ось размера содержимого — «Значки» и «Столбцы»
([content-zoom-max](../decisions/view/content-zoom-max.md)). Плотной раскладки
(`is-compact`) больше нет: она была второй осью тех же метрик и сжимала ещё и
шрифты. Тринадцать фиксированных ступеней по 10 %; `zoom` в `settings.json` —
это сам процент, 50…200 (100 — эталонный размер).

| Метрика | 50 % | 100 % | 150 % | 200 % |
|---|---|---|---|---|
| Иконка плитки «Значки» | 30px | 60px | 90px | 120px |
| Иконка строки «Столбцов» | 24px | 48px | 72px | 96px |
| Бюджет имени колонки, символов | 14 | 28 | 42 | 56 |
| Строка «Подробностей» | 24px, 13.5px | 24px, 13.5px | 24px, 13.5px | 24px, 13.5px |
| Строка дерева (`p-row`) | 24px | 24px | 24px | 24px |
| Панели, полосы, хром | не меняются | не меняются | не меняются | не меняются |

Ширина плитки и колонки не пинуется к пикселям: плитка тянется по сетке
150–178 px, а колонка — по бюджету имени (28 символов при 100 %), поэтому обе
следуют за системным кеглем; на 200 % колонка занимает ≈ 568 px при 100 %-кегле.
Слайдер отмечает каждую ступень засечкой. «Подробности» масштаб не получают: таблица
читается колонками, а не размером иконок; слайдер в этом режиме неактивен.
Масштаб не меняет выравнивание колонок и строк и не ломает прокрутку.

## 10. Размеры интерфейса: масштаб следует за рабочим столом

Сетка интерфейса одна — компактная (100 %). Её масштаб задаёт системный UI-кегль: при эталонных 10 pt и 96 dpi приложение рисует компактную сетку (окно 1440×900), при 125 % — широкий пресет ×1.25 (окно 1800×1125; ориентир — `reference/pycharm.png`: строки дерева 24 → 30 px, хром 40 → 50 px). Кегль и семейство шрифта наследуются от системы, поэтому смена системного шрифта или DPI не оставляет интерфейс в стороне. Отдельного «широкого» набора правил нет: те же метрики, умноженные на масштаб.

Широкий и компактный ниже — референсные точки масштаба, а не жёстко выбранный дефолт: на 100 %-десктопе приложение компактное, на 125 % — широкое. Ручной оверрайд размера — будущая настройка; в макете пресеты по-прежнему включаются классом `is-wide` / `?size=compact`.

| Метрика | Широкий (125 %-десктоп) | Компактный (100 %-десктоп) |
|---|---|---|
| Масштаб UI | 125 % | 100 % |
| Целевое окно | 1800×1125 | 1440×900 |
| UI default / secondary / caption | 17.5 / 16 / 15 px | 14 / 13 / 12 px |
| Item name (колонки/подробности/плитки) | 17 px | 13.5 px |
| Заголовок карточки | 21 px | 17 px |
| Иконки действий / рейлов | 20 / 25 px | 16 / 20 px |
| Хром: тулбар, хедер-бэнд, табы, заголовки панелей | 50 px | 40 px |
| Верхний тулбар: кнопки меню/окна | 40 / 50 px | 32 / 40 px |
| Статус-бар | 35 px | 28 px |
| Рейл / кнопка рейла | 50 / 40 px | 40 / 32 px |
| Панели слева / справа | 350 / 375 px | 280 / 300 px |
| Строки: дерево, «Подробности» | 30 px | 24 px |
| Ячейка «Столбцов» / плитка (min-height) | 82 / 188 px | 66 / 150 px |
| Иконка папки в колонках / в плитке | 60 / 60–90 px | 48 / 48–72 px |
| Поповер «Вид» / диалог | 400 / 475 px | 320 / 380 px |

Правила:

- Базой вёрстки остаётся сетка 100 % (компактная); масштаб `s` берётся из системного UI-кегля (`s = системный кегль / эталон 10 pt при 96 dpi`). Пересчитывается вся геометрия, кроме 1px линий и радиусов: их не масштабируем, чтобы контролы не «разбухали» оптически.
- В реализации метрики CSS выражены в `em` относительно корневого кегля (14 px при 100 %, 17.5 px при 125 %), а пиксельная геометрия в Python — через `size.px()`. Второго набора правил под 125 % нет, поэтому 150 % и промежуточные масштабы работают без нового CSS.
- Смена масштаба не меняет состояние: режим, группировка, сортировка, выделение, фильтр, зум и прокрутка сохраняются.
- В макете (референс, не повторяет адаптивность продукта): класс `is-wide` на `#appWindow` включён по умолчанию, окно 1800×1125 задаётся через `--window-scale:1.25`; широкие значения — в блоке `.app-window.is-wide` (переопределяют `--fs-*` и метрики компонентов). Компактный режим: `variant-c.html?size=compact` (можно совмещать с `#view`, `#details`, …).
- Масштаб контента (§9) — независимая ось: он меняет только ячейки/плитки «Значков» и «Столбцов», а масштаб интерфейса — весь интерфейс. «Подробности» не участвуют ни в одном из двух.

## 11. Токены в CSS (фрагмент)

```css
:root{
  --bg-canvas:#1e1f22; --bg-chrome:#2b2d30; --bg-chrome-alt:#26282d;
  --divider-gap:#1e1f22; --divider-line:#393b40;
  --text-primary:#dfe1e5; --text-secondary:#9da0a8; --text-muted:#6f737a;
  --icon-primary:#ced0d6; --icon-secondary:#6f737a;
  --accent:#3574f0; --accent-soft:#25324d;
  --row-hover:#393b40; --row-selected:#43454a; --row-selected-focused:#1d2432;
  --scrollbar:#5b5d5f; --error:#db5c5c; --warning:#f2c55c; --success:#57965c;
  --folder-blue:#4a88d8; --folder-blue-light:#7fb2ec;
  --ui:'Inter','JetBrains Sans',system-ui,-apple-system,'Segoe UI',sans-serif;
  --mono:'JetBrains Mono',ui-monospace,'SF Mono',Menlo,Consolas,monospace;
  --fs-display:19px; --fs-title:17px; --fs-body:14px; --fs-item:13.5px;
  --fs-meta:13px; --fs-caption:12px;
  --left-w:280px; --right-w:300px; --col-w:236px; --icon-size:48px; --tile-icon:60px;
  --app-h:900px; --scale:1; --window-scale:1; --icon-scale:1;
}
```

Полный список дизайн-токенов — [`tokens.json`](tokens.json); боевые палитры всех сорока четырёх тем — `src/volna/themes/*.css`, значения палитр первичны в CSS. При реализации токены обязаны быть переменными, а не хардкодом по месту.
