# harness-work

Hermes worker: получает issue, запускает модель, отдаёт патч artifact-ом.

- `scripts/run_agent.sh` / `run_chain.py` — Docker + model chain + fallback.
- `scripts/model_chain.json` — единый список для основного агента и сабагентов:
  1. `moonshotai/kimi-k3.1-pro` — Kimi K3.1 Pro, 7200 с;
  2. `mistralai/mistral-large-4-1t-a52b` — Mistral Large 4, 5400 с;
  3. `z-ai/glm-5.3-flash` — GLM 5.3 Flash, 3600 с;
  4. `minimaxai/minimax-m3.1-flash` — MiniMax M3.1 Flash, 3600 с;
  5. `nvidia/nemotron-3.5-super-vl-120b-a12b` — Nemotron 3.5 Super VL 120B A12B, 3600 с.
  Сабагенты используют тот же порядок fallback, но таймаут каждого запроса берут из `SubagentRequest.timeout_seconds`.
- `scripts/preflight_once.py` — короткий `2+2` preflight NVIDIA перед каждым маршрутом; лимит по умолчанию 300 с (`PREFLIGHT_TIMEOUT_SECONDS`), при неудаче маршрут пропускается без основного вызова.
- `scripts/run_chain.py` — fallback сохраняет накопленные правки и передаёт следующей модели ограниченный redacted handoff (`harness-state`, список файлов, хвост лога).
- `scripts/make_patch.sh` — патч из workspace без `.git`.
- `scripts/fetch_issue.py` — prompt из title/body issue, последнего state,
  точных ID моделей и команд verify; флаг `--verify-json` передаёт SECTION
  проверок из манифеста в промпт.
- `scripts/notify.py` — dispatch `core/publish`; публикует structured route diagnostics и ledger текущего run.
- `scripts/smoke_model.py` — smoke одного маршрута: `--preflight`, обычный Hermes-вызов или `--deep`.

## Диагностика и секреты

- Все пять маршрутов используют один секрет `NVIDIA_API_KEY` (`key_env` в `model_chain.json`). Ключ передаётся только в контейнер своего маршрута через env-file `0600`; файл удаляется после вызова.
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

## Structured memory (shadow, read-only)

- `scripts/structured_memory.py` — read-only retrieval из versioned snapshot
  `memory/published.json` (snapshots публикует отдельный доверенный процесс;
  здесь нет записи и online learning). Schema + quarantine + forbidden-pattern
  checks, lexical/BM25 retrieval, максимум 3 урока, ограниченный token budget,
  namespace target+task+language.
- По умолчанию выключено: без `HARNESS_MEMORY_ENABLED=true` `fetch_issue.py`
  не читает snapshot и prompt остаётся byte-identical baseline. При включении
  в prompt добавляется секция «Structured memory (reference only)», а отчёт
  выборки — в `memory.json` artifact-а.
- В уроках запрещены raw CoT, секреты, environment, полные логи и патчи.

Локально:

```bash
bash tests/test_runner.sh
```

Секрет: `NVIDIA_API_KEY`. Для self-hosted runner с цепочкой длиннее шести часов
можно задать repo variable `HARNESS_AGENT_TIMEOUT_MINUTES`; на GitHub-hosted
`ubuntu-latest` один job всё равно ограничен 360 минутами.
