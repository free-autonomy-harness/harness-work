# harness-work

Hermes worker: получает issue, запускает модель, отдаёт патч artifact-ом.

- `scripts/run_agent.sh` / `run_chain.py` — Docker + model chain + fallback.
- `scripts/model_chain.json` — три маршрута.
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

Секрет: `NVIDIA_API_KEY`.
