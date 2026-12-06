---
id: "core/python-core"
title: "Ядро на Python, Rust — точечно после бенчмарка"
date: "2026-11-15"
status: "accepted"
area: "core"
aliases: ["D21"]
amends: []
amended_by: []
supersedes: []
superseded_by: []
related: ["design/spec/09-core-architecture.md"]
---

# Ядро на Python, Rust — точечно после бенчмарка

- **Контекст:** нужно перечислять каталоги до сотен тысяч записей; рассматривался Rust.
- **Решение:** ядро на чистом Python (`os.scandir`/`os.stat` — это и так C/ядро; `stat`-фаза параллелится пулом потоков, т.к. `os.stat` отпускает GIL). Rust добавляется только за узким контрактом `stat_batch` (PyO3) и только если бенчмарк на 100k+ покажет выигрыш.
- **Следствие:** нет toolchain/сборки/FFI-границы на старте; escape hatch зафиксирован, слои выше не меняются.
- **Отклонено:** сразу Rust-ядро (PyO3) и Rust-демон + IPC — до измерения достаточности (AGENTS R-EXPERIMENT, R-ENOUGH).
