---
id: "core/order-threshold"
title: "Сходящийся порядок + порог"
date: "2026-11-15"
status: "accepted"
area: "core"
aliases: ["D22"]
amends: []
amended_by: []
supersedes: []
superseded_by: []
related: ["design/spec/09-core-architecture.md"]
---

# Сходящийся порядок + порог

- **Решение:** до `STREAMING_THRESHOLD = 50_000` — один полный `readdir+stat+sort`; выше — потоковое схождение (батчи копятся, полный `list.sort()` по троттлу, timsort адаптивен).
- **Следствие:** порядок гарантирован с первого кадра на обычных каталогах, UI отзывчив на огромных; статус «Сканирование…» честный.
- **Отклонено:** всегда полная сортировка до показа (держит «Сканирование…» на 100k+); `bisect.insort` на каждый элемент (O(n²) сдвигов).
