"""P5.1: несколько NVIDIA API-ключей — распределение прогонов по слотам.

Один ключ = один раннер. Прогон получает ровно один ключ на весь прогон;
ключ выбирается детерминированно по номеру issue (``issue % N``), поэтому
разные issue уходят на разные ключи, а повторный запуск той же issue —
на тот же ключ.

Источники ключей (в порядке приоритета):

1. Нумерованные секреты ``NVIDIA_API_KEY_1..N`` (читаются с 1, остановка
   на первом пропуске — дыра в нумерации не превращается в слот).
2. Одиночный ``NVIDIA_API_KEY`` (обратная совместимость: один ключ =
   один слот, поведение прежнее).

CI (work/agent) кладёт в окружение ``HARNESS_KEY_SLOT`` (и ``HARNESS_KEY_SLOTS``) —
слот, вычисленный тем же правилом (``issue % HARNESS_KEY_SLOTS``, 0 → N):
run_chain доверяет ему и не пересчитывает. Без ``HARNESS_KEY_SLOT`` слот
считается локально из доступных ключей.

Смешение ключей внутри прогона недопустимо: выбор делается один раз в
начале (``apply_key_slot`` из ``run_chain``), дальше весь прогон (preflight,
контейнеры маршрутов, сабагенты, монитор) видит только ``NVIDIA_API_KEY``.
"""
from __future__ import annotations

import os
from typing import Mapping

KEY_PREFIX = "NVIDIA_API_KEY_"
SINGLE_KEY = "NVIDIA_API_KEY"
SLOT_ENV = "HARNESS_KEY_SLOT"
SLOTS_ENV = "HARNESS_KEY_SLOTS"
DEFAULT_SLOTS = 1


def _numbered_keys(env: Mapping[str, str]) -> dict[int, str]:
    keys: dict[int, str] = {}
    index = 1
    while True:
        value = (env.get(f"{KEY_PREFIX}{index}") or "").strip()
        if not value:
            break
        keys[index] = value
        index += 1
    return keys


def available_keys(env: Mapping[str, str] | None = None) -> dict[int, str]:
    """Пронумерованные ключи, иначе одиночный; {} если ключей нет."""
    env = os.environ if env is None else env
    numbered = _numbered_keys(env)
    if numbered:
        return numbered
    single = (env.get(SINGLE_KEY) or "").strip()
    return {1: single} if single else {}


def slot_count(env: Mapping[str, str] | None = None) -> int:
    """Число слотов = число настроенных ключей; минимум 1."""
    return max(DEFAULT_SLOTS, len(available_keys(env)))


def slot_for_issue(issue: int, slots: int) -> int:
    """Слот 1..N для issue: issue % N, где 0 → N. Детерминированно."""
    issue = int(issue)
    slots = int(slots)
    if slots < 1:
        raise ValueError("slots must be >= 1")
    if issue < 0:
        raise ValueError("issue must be >= 0")
    return issue % slots or slots


def apply_key_slot(issue: int, env: Mapping[str, str] | None = None) -> dict:
    """Выбрать ключ для issue и положить его в ``NVIDIA_API_KEY``.

    Слот: ``HARNESS_KEY_SLOT`` из окружения (CI), иначе ``issue % N`` по
    числу доступных ключей. Мутирует переданный env (по умолчанию
    ``os.environ``): дальше весь прогон видит только выбранный ключ.
    Возвращает описание выбора (без самого ключа — его нельзя печатать и
    класть в артефакты).
    """
    target = os.environ if env is None else env  # type: ignore[assignment]
    numbered = _numbered_keys(target)
    keys = numbered or (
        {1: (target.get(SINGLE_KEY) or "").strip()}
        if (target.get(SINGLE_KEY) or "").strip()
        else {}
    )
    total = len(keys)
    forced = (target.get(SLOT_ENV) or "").strip()
    if forced.isdigit() and int(forced) >= 1:
        slot = int(forced)
    elif total:
        slot = slot_for_issue(issue, total)
    else:
        slot = slot_for_issue(issue, DEFAULT_SLOTS)
    if total:
        key = keys[(slot - 1) % total + 1]
        target[SINGLE_KEY] = key
    else:
        key = None
    slots_report = (target.get(SLOTS_ENV) or "").strip()
    if not numbered and slots_report.isdigit() and int(slots_report) >= 1:
        reported = int(slots_report)
    else:
        reported = max(total, DEFAULT_SLOTS)
    return {
        "slot": slot,
        "slots": reported,
        "configured": bool(key),
        "source": "numbered" if numbered else ("single" if key else "none"),
    }
