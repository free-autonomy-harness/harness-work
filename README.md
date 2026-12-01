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
- `scripts/preflight_once.py` — короткий `2+2` preflight NVIDIA перед каждым маршрутом; лимит 300 с, при неудаче маршрут пропускается без основного вызова.
- `scripts/run_chain.py` — fallback сохраняет накопленные правки и передаёт следующей модели ограниченный redacted handoff (`harness-state`, список файлов, хвост лога).
- `scripts/make_patch.sh` — патч из workspace без `.git`.
- `scripts/fetch_issue.py` — prompt из title/body issue, последнего state,
  точных ID моделей и команд verify; флаг `--verify-json` передаёт SECTION
  проверок из манифеста в промпт.
- `scripts/notify.py` — dispatch `core/publish`.
- `scripts/smoke_model.py` — smoke одного маршрута.

Локально:

```bash
bash tests/test_runner.sh
```

Секрет: `NVIDIA_API_KEY`. Для self-hosted runner с цепочкой длиннее шести часов
можно задать repo variable `HARNESS_AGENT_TIMEOUT_MINUTES`; на GitHub-hosted
`ubuntu-latest` один job всё равно ограничен 360 минутами.
