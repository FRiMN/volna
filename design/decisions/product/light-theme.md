---
id: "product/light-theme"
title: "Светлая тема не входит в C"
date: "2026-11-13"
status: "superseded"
area: "product"
aliases: ["D15"]
amends: []
amended_by: []
supersedes: []
superseded_by: ["product/light-theme-switch"]
related: []
---

# Светлая тема не входит в C

Статус: заменено решением [product/light-theme-switch](light-theme-switch.md).

- **Контекст:** B реализует light (тёмный тулбар + светлые панели).
- **Решение:** C — только тёмная; light-токены зафиксированы в спеке как референс для будущего.
- **Следствие:** не смешиваем две темы в одном макете; light внедрять отдельным этапом по B.
