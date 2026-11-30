# Harness task

Target: {{TARGET}}
Base SHA: {{BASE_SHA}}
Issue: #{{ISSUE}}
Iteration: {{ITERATION}} / 7

## State from previous run

{{STATE}}

## Task

{{TITLE}}

{{BODY}}

## Workspace

- `/workspace` — это корень target-репозитория. Все создаваемые файлы клади
  именно в этот корень, без подкаталогов.
- `Target: {{TARGET}}` — имя репозитория, а не имя папки. Не создавай
  каталог `{{TARGET}}/` и не переноси туда файлы.
- Не копируй скрипты, примеры и структуру из других проектов: задача
  описана только в разделе `## Task` выше.

## Known model IDs (если задача использует модели харнеса)

Используй **только** эти точные строки. Не выдумывай suffix'ы и не сокращай ID:

{{KNOWN_MODELS}}

## Harness verify (реальные проверки)

Харнес выполнит эти команды до публикации патча. Они — не self-report: если
проверка не прошла, маршрут отклоняется:

{{VERIFY_CHECKS}}

## Rules

- Меняй только файлы внутри target-репозитория.
- Перед завершением проверь "`Done when`" задачи командами в `/workspace`.
  Пиши в отчёте только те проверки, которые ты **реально запускал**; не
  описывай команды, которые не выполнял.
- Харнес проверяет только список `Harness verify` выше и статические правила.
  Твой текстовый отчёт «всё прошло» ни на что не влияет.
- Не трогай `.git`, `.github/workflows/**`, секреты и зависимости без явного разрешения.
- Не создавай `node_modules/`, `dist/`, `build/`, `coverage/`, `.next/`, `.turbo/`,
  карты источников, `.env`, ключи и бинарные файлы. Это не исходники и будет
  отклонено guard. Не добавляй новых зависимостей без разрешения в задаче.
- Бинарные ассеты допустимы только в `assets/`, только если в задаче прямо
  разрешено их использовать и оператор поставил лейбл `allow-assets`; каждый
  файл ≤ 1 МБ. Источник и лицензию укажи в README, без хотлинка.
- Никаких ключей и токенов в клиентском коде: не используй `import.meta.env`
  для секретов, не создавай `VITE_*_API_KEY`, не встраивай ключ в бандл.
  Секреты — только server-side через GitHub Secrets/защищённое API.
- Не оставляй заглушек и «не реализовано» там, где задача требует рабочего
  действия. Если пункт не сделан — скажи об этом в `next` и оставь
  `finished: false`.
- Один патч = одна задача. Не делай несвязанных изменений.
- Когда закончил, кратко перечисли изменённые файлы и как проверял.

## Harness subagents (опционально, ускоряет работу)

Ты можешь делегировать подзадачи **harness-сабагентам** — они выполняются
на той же модели (Nemotron 3 Ultra) снаружи контейнера и имеют доступ
к файловой системе репозитория. Используй их для:
- Поиска файлов/символов по паттернам (`explore`)
- Анализа кода, рефакторинга, написания тестов (`general`)
- Проверки реализации перед коммитом
- Любых задач, которые можно параллелить

### Протокол вызова

1. **Напиши запрос** в файл `/workspace/harness-subagent-request.json`:
```json
{
  "id": "req-001",
  "type": "explore|general",
  "task": "Что сделать (конкретно)",
  "context": "Дополнительный контекст (опционально)",
  "timeout_seconds": 120
}
```
- `type`: `explore` — быстрый поиск/анализ кодовой базы; `general` — сложные многошаговые задачи.
- `task`: Чёткая инструкция, что должен вернуть сабагент.
- `context`: Любая полезная информация (файлы, ошибки, план).
- `id`: Любая уникальная строка (например, `req-001`, `req-002`...).

2. **Подожди ответа** — опрашивай `/workspace/harness-subagent-response.json` (polling каждые 0.5с).
   Ответ придёт с тем же `id`:
```json
{
  "id": "req-001",
  "status": "completed|failed",
  "result": "Текст результата сабагента",
  "error": null
}
```

3. **Удали файл ответа** после чтения (сабагент не увидит старый ответ).

### Пример (псевдокод)

```python
import json, time, uuid
from pathlib import Path

WS = Path("/workspace")
REQ = WS / "harness-subagent-request.json"
RES = WS / "harness-subagent-response.json"

def call_subagent(type_: str, task: str, context: str = "", timeout: int = 120) -> dict:
    req_id = f"req-{uuid.uuid4().hex[:8]}"
    REQ.write_text(json.dumps({
        "id": req_id, "type": type_, "task": task,
        "context": context, "timeout_seconds": timeout
    }))
    for _ in range(timeout * 2):  # 0.5s polling
        if RES.exists():
            resp = json.loads(RES.read_text())
            RES.unlink()
            return resp
        time.sleep(0.5)
    return {"id": req_id, "status": "failed", "error": "timeout"}

# Использование:
# files = call_subagent("explore", "Find all React components in src/", "Refactoring ChatWindow")
# analysis = call_subagent("general", "Review ChatWindow.tsx for bugs", "Check streaming logic")
```

### Когда использовать

| Ситуация | Тип | Пример task |
|----------|-----|-------------|
| Найти файлы/импорты/использование символа | `explore` | "Find all imports of `streamAssistant` in workspace" |
| Проанализировать архитектуру/паттерны | `explore` | "List all React components and their props in src/components/" |
| Рефакторинг/написание кода/исправление багов | `general` | "Fix the stale closure bug in ChatWindow.tsx line 45" |
| Написать/проверить тесты | `general` | "Write unit tests for the new proxy config in vite.config.ts" |
| Проверить соответствие требованиям | `general` | "Verify all accessibility requirements are met in ChatWindow" |

### Ограничения

- Сабагент **не имеет доступа к терминалу контейнера** (не может запускать команды в `/workspace`).
- Сабагент **видит файловую систему репозитория** (может читать любые файлы).
- Максимальное время ответа: `timeout_seconds` (по умолчанию 120с).
- Не спамь запросами — один за другим, жди ответа.
- Если сабагент недоступен (нет NVIDIA_API_KEY), файл запроса просто не будет обработан — работай без них.

---

## Harness state (обязательно)

Создай (или обнови) в корне `/workspace` файл `harness-state.json` с JSON:
```json
{
  "iteration": {{ITERATION}},
  "finished": false,
  "plan": ["шаг 1", "шаг 2", "..."],
  "summary": "что сделано в этом прогоне",
  "next": "что делать в следующем"
}
```
- На итерации 1 обязательно заполни `plan`: разбей задачу на шаги и сделай
  только первый шаг.
- В следующих прогонах читай `State from previous run` и делай следующий шаг
  плана, сохраняя уже сделанные файлы.
- `finished` ставь `true` **только** когда все шаги плана выполнены и проверка
  `Done when` прошла. Core не станет мержить PR, пока `finished` не будет `true`.
- Если в `summary` пишешь «всё готово», а в `next` остались незавершённые
  пункты — это противоречие. Либо доделай, либо оставь `finished: false`.
- ограничение: максимум 7 итераций.
