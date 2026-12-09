# harness-work

Hermes worker: получает issue, запускает модель, отдаёт патч artifact-ом.

- `scripts/run_agent.sh` / `run_chain.py` — Docker + model chain + fallback.
- `scripts/model_chain.json` — единый список для основного агента и сабагентов;
  у каждого маршрута сейчас `timeout_seconds: 3900`:
  1. `moonshotai/kimi-k3.1-pro` — Kimi K3.1 Pro;
  2. `mistralai/mistral-large-4-1t-a52b` — Mistral Large 4;
  3. `z-ai/glm-5.3-flash` — GLM 5.3 Flash;
  4. `minimaxai/minimax-m3.1-flash` — MiniMax M3.1 Flash;
  5. `nvidia/nemotron-3.5-super-vl-120b-a12b` — Nemotron 3.5 Super VL 120B A12B.
  Сабагенты используют тот же порядок fallback, но таймаут каждого запроса берут из `SubagentRequest.timeout_seconds`. Общий бюджет цепочки — `HARNESS_CHAIN_BUDGET_SECONDS=20400` (340 мин), с запасом до лимита GitHub job 360 мин.
- `scripts/preflight_once.py` — короткий `2+2` preflight NVIDIA перед каждым маршрутом; лимит по умолчанию 300 с (`PREFLIGHT_TIMEOUT_SECONDS`), при неудаче маршрут пропускается без основного вызова.
- `scripts/run_chain.py` — fallback сохраняет накопленные правки и передаёт следующей модели ограниченный redacted handoff (`harness-state`, список файлов, хвост лога).
- `scripts/make_patch.sh` — патч из workspace без `.git`.
- `scripts/fetch_issue.py` — prompt из title/body issue, последнего state,
  точных ID моделей и команд verify; флаг `--verify-json` передаёт SECTION
  проверок из манифеста в промпт.
- `scripts/notify.py` — dispatch `core/publish`; публикует structured route diagnostics и ledger текущего run.
- `scripts/smoke_model.py` — smoke одного маршрута: `--preflight`, обычный Hermes-вызов или `--deep`.

## Диагностика и секреты

- По умолчанию все пять маршрутов используют один секрет `NVIDIA_API_KEY` (`key_env` в `model_chain.json`). Ключ передаётся только в контейнер своего маршрута через env-file `0600`; файл удаляется после вызова.
- **P5.1 — несколько ключей.** На каждый ключ заводится секрет `NVIDIA_API_KEY_1..N` (в `harness-work`, org-secret или repo secret), в обоих репозиториях ставится variable `HARNESS_KEY_SLOTS=N` (по умолчанию `1`). Прогон получает ровно один ключ на весь прогон; ключ выбирается детерминированно: `slot = issue % N` (0 → N), поэтому разные issue уходят на разные ключи, а повтор той же issue — на тот же. `core/dispatch` передаёт `key_slot` в `work / agent` и не запускает больше N прогонов одновременно; в `agent.yml` concurrency-группа `work-agent-slot-K` пропускает не больше одного прогона на слот (итого ≤ N параллельных). Одиночная переменная `NVIDIA_API_KEY` без нумерованных секретов — старое поведение, один слот. Если нумерованного секрета для слота нет, job падает обратно на одиночный `NVIDIA_API_KEY`. Ключи друг друга не видят: в env job попадает только ключ своего слота.
- Для локальных прогонов `run_chain.py` сам выбирает ключ из `NVIDIA_API_KEY_1..N` по номеру issue (детерминированно); с одиночным `NVIDIA_API_KEY` поведение прежнее. Слот пишется в `meta.json` (`key_slot`) для диагностики.
- `egress-allowlist.sh` не печатает полную команду Hermes и `-z <prompt>`: в egress-лог попадают только provider/model, число аргументов и имена флагов. Логи маршрутов и handoff проходят `redact`.
- При ошибке `notify.py` читает `meta.attempts` и `usage-<route>.json`: route/model/kind, exit, duration, `failure`, `api_calls`, completed/failed/partial и `turn_exit_reason`. В progress/state попадает structured цепочка вида `kimi: HTTP 429 после 52 calls / 4223 s → mistral: success / 840 s`, а не сырой хвост stderr с возможным обрывком prompt. Старый или отсутствующий `meta.json` не роняет notify; `run_id`, `work_run_url` и `publish_run_url` всегда относятся к текущему run ledger.
- `work / check-models` вызывает только быстрый `smoke_model.py --preflight` (API `2+2`, по умолчанию 300 с, override `HERMES_SMOKE_TIMEOUT_SECONDS`) и не проверяет file tools. Ручной `python3 scripts/smoke_model.py --route <route> --deep` запускает Hermes в Docker: модель читает `README.md`, создаёт `harness-smoke.txt`, читает его повторно, после чего host-side verify проверяет точный marker. Обычный запуск без `--preflight`/`--deep` остаётся коротким текстовым Hermes smoke.

## Сабагенты: обязательные explore/review, atomic queue, route deadline

- До основного вызова harness сам запускает read-only **explore**, после
  изменений — независимый **review** итогового diff; оба обязательны, finish
  без них блокируется. Их результаты приходят в prompt/handoff.
- Дополнительные вызовы идут через atomic queue `.harness-subagents/<id>/`
  (запись tmp + rename, уникальные id, request/response namespace): модель
  пишет `request.json`, монитор отвечает `response.json` с тем же `id` и
  `route_id`. Ответы прошлых routes не принимаются (stale response), прочитанный
  response удаляется; чужие каталоги не перезаписываются.
- Нет искусственного лимита 120 с: `timeout_seconds: null` означает оставшееся
  время текущего main route (`HARNESS_ROUTE_DEADLINE`); retries/fallback делят
  тот же deadline, при его исчерпании модель возвращает partial result и пишет
  его в `harness-state.json` для следующей модели.
- `scripts/subagent_once.py` — один bounded NVIDIA call отдельным процессом
  (`NVIDIA_SUBAGENT_HTTP_TIMEOUT`, по умолчанию 110 с). Монитор запускается с
  `--max-parallel "${HARNESS_SUBAGENT_MAX_PARALLEL:-4}"`; общее число
  последовательных вызовов не ограничено.
- Docker запускается с `--init` — убирает warning о PID 1.

## Память агента: shadow / baseline / playbook / retrieved

- `scripts/structured_memory.py` — read-only retrieval из versioned snapshot
  `memory/published.json` (snapshots публикует отдельный доверенный процесс;
  здесь нет записи и online learning). Schema + quarantine + forbidden-pattern
  checks, lexical/BM25 retrieval, максимум 3 урока, ограниченный token budget,
  namespace target+task+language. В уроках запрещены raw CoT, секреты,
  environment, полные логи и патчи.
- Обычная очередь работает в **shadow**: `fetch_issue.py` читает snapshot и
  пишет выборку в `memory.json`, но prompt остаётся byte-identical baseline.
  `HARNESS_MEMORY_ENABLED=true` включается только после живого A/B-решения.
- `memory/playbook.md` — статические правила для второго экспериментального
  режима; `HARNESS_MEMORY_PLAYBOOK=true` добавляет секцию
  `## Playbook (общие правила работы)` перед structured memory. В отчёт идут
  `playbook` и `playbook_sha256`.
- Ручной `work / agent` принимает `memory_mode=shadow|baseline|playbook|retrieved`.
  `baseline` отключает все чтения памяти; `playbook` выключает shadow, иначе
  правила попали бы только в отчёт, а не в prompt. `core/dispatch` этот input
  не передаёт, поэтому рабочая очередь остаётся в shadow.
- `HARNESS_MEMORY_STRICT=true` превращает битый snapshot/playbook в ошибку;
  без него используется fail-soft с причиной в `memory.json`.

## P5.5: английский промпт, русский ответ

- `scripts/prompt.en.md` — английская версия системного промпта: инструкции
  агента на английском, требование отвечать **на русском** (финальный отчёт,
  комментарии в issue, документация, поля `harness-state.json`). Тело issue
  вставляется как есть: русский текст ишью — это данные, а не инструкции,
  поэтому он не переводится.
- Переключатель — env-флаг `EN_PROMPT_RU_RESPONSE` (default **off**). При off
  используется прежний `scripts/prompt.md`, и baseline-промпт остаётся
  байт-в-байт прежним (регрессия в `tests/test_en_prompt_ru_response.py`).
  При on `fetch_issue.py` берёт соседний `*.en.md`; отсутствие EN-шаблона —
  ошибка, а не тихий откат на RU.
- Язык промпта распространяется на динамические куски: список моделей
  (`known_models`), подсказки профилей verify (`verify_checks`), заголовок
  секции playbook и хендофф между маршрутами (`run_chain.prompt_with_handoff`).
- Ручной A/B (методика P1.3): у `work / agent` есть input
  `en_prompt_ru_response` (`off`/`on`, default `off`). `core/dispatch` этот
  input не передаёт, поэтому обычная очередь остаётся в baseline-режиме.
- Отчёт прогона (`memory.json`) содержит `prompt_language` (`ru`/`en`) и
  `en_prompt_ru_response` — по нему A/B-отчёт core может отличить EN-прогон
  от RU-baseline.

## P5.2: градация сложности 1–6 → минимально достаточная модель

- `scripts/complexity.py` — детерминированная оценка сложности задачи
  (`estimate_complexity`) и выбор цепочки под уровень (`graded_chain`).
  Уровень = лейбл `complexity:N` (1..6) на issue, а без него — эвристика
  по title+body: объём текста, число упомянутых файлов, «сложные» маркеры
  (refactor, integration, security, data-migration, concurrency,
  architecture) против «простых» (rename, typo, docs, small fix). Разбор
  (слова/файлы/маркеры) пишется в `out/complexity.json` всегда — shadow-
  данные, чтобы калибровать пороги по живым прогонам A/B, а не по ощущениям.
- Лестница способностей (`MODEL_CAPABILITY_LEVELS`): 1 → nemotron,
  2 → inkling, 3 → mistral, 4 → minimax, 5 → glm, 6 → kimi (уровень 6 =
  самая сложная задача = самая способная модель). Цепочка уровня N стартует
  с модели уровня N и при падении идёт только к БОЛЕЕ способным (N+1…6):
  слабые модели на сложной задаче сознательно не тратятся. Уровень 6 —
  цепочка из одного маршрута (kimi): более способных нет.
- Применение выключено по умолчанию (обратная совместимость): `run_chain.py`
  без `--complexity` использует обычный `model_chain.json` без изменений.
  Включение — `HARNESS_COMPLEXITY_GRADING=1` (vars репозитория или input
  `complexity_grading=on` у `work / agent` для ручного A/B); `run_agent.sh`
  тогда передаёт `run_chain.py --complexity N` из `out/complexity.json`.
  Файла нет или флаг off — цепочка прежняя. Битый лейбл (`complexity:9`) —
  громкая ошибка `fetch_issue`, а не тихий откат к эвристике.
- При активной градации `meta.json` содержит `complexity_level`; регрессии —
  в `tests/test_complexity.py`.

## Тестирующий юзер и cost

- `work / test-user` — отдельный vision-ревьюер живого проекта: скриншоты
  desktop/mobile + требования issue/SPEC → `done|continue|new_tasks`, полный
  отчёт на учредительном issue и короткая сводка в дневнике. Повтор идентичного
  полного отчёта не публикуется; дневник дедуплицируется по проекту и дате.
- `work / cost-report` — по существующему run_id скачивает artifact и
  приклеивает usage в state-комментарий, не меняя очередь или патчи.

Локально:

```bash
bash tests/test_runner.sh
```

Секрет: `NVIDIA_API_KEY` (или набор `NVIDIA_API_KEY_1..N` + variable `HARNESS_KEY_SLOTS=N` — см. «Диагностика и секреты»). Для self-hosted runner с цепочкой длиннее шести часов
можно задать repo variable `HARNESS_AGENT_TIMEOUT_MINUTES`; на GitHub-hosted
`ubuntu-latest` один job всё равно ограничен 360 минутами.
