---
id: "core/virtualization"
title: "Виртуализация на GTK"
date: "2026-11-15"
status: "accepted"
area: "core"
aliases: ["D25"]
amends: []
amended_by: []
supersedes: []
superseded_by: []
related: ["design/spec/09-core-architecture.md"]
---

# Виртуализация на GTK

- **Решение:** виртуализацию обеспечивает `Gtk.ListView`/`GridView`; изменения модели сливаются батчами через `Gio.ListStore.splice()`, фильтр — `Gtk.FilterListModel`.
- **Следствие:** виджеты создаются только для видимой области; нет ручного «отправить на отрисовку» сотен тысяч строк.
- **Отклонено:** собственная виртуализация/вручную управляемые списки виджетов.
