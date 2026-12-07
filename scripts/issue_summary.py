#!/usr/bin/env python3
"""Run-сводка харнеса в теле issue: маркеры и вырезание блока.

Харнес (core/scripts/common.py: render_issue_summary/upsert_issue_summary)
дописывает в тело issue между маркерами `<!-- harness-summary v1 -->` и
`<!-- /harness-summary -->` состояние текущего прогона: итерацию, «Завершено»,
счётчик сабагентов, «Следующий шаг», «План». Это состояние прогона, а не
постановка задачи: везде, где из тела issue достаётся задача (prompt
work/scripts/fetch_issue.py, SPEC и требования тестирующего юзера), блок
должен вырезаться. Живой факт 2026-12: у retrieved-прогонов (issues 18-23
harness-core) сводка прошлого прогона попадала в `## Task` prompt'а как
часть постановки.

Сырое тело там, где оно нужно как снимок (issue.json → meta.json:issue_body),
остаётся нетронутым: core (core/scripts/ab_report.py) вырезает сводку сам при
сверке пар прогонов.
"""
from __future__ import annotations

SUMMARY_START = "<!-- harness-summary v1 -->"
SUMMARY_END = "<!-- /harness-summary -->"


def strip_run_summary(body: str) -> str:
    """Вернуть постановку задачи: тело issue без блоков run-сводки.

    - Закрытый блок `START…END` вырезается целиком, сколько бы их ни было;
      на стыке остаётся один пустой абзац, края нормализуются.
    - Незакрытый блок (обрыв прогона между записью маркеров) считается
      сводкой целиком: вырезается хвост от START до конца тела.
    - Идемпотентно: повторный вызов на уже чистом тексте не меняет его.
    """
    text = str(body or "")
    while True:
        start = text.find(SUMMARY_START)
        if start < 0:
            break
        end = text.find(SUMMARY_END, start)
        if end < 0:
            text = text[:start]
            break
        text = (
            text[:start].rstrip()
            + "\n\n"
            + text[end + len(SUMMARY_END) :].lstrip("\n")
        )
    return text.strip()
