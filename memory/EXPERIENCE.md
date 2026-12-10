# EXPERIENCE.md — индекс опубликованных уроков

Регенерируется автоматически доверенным процессом `core / lessons` (publish)
рядом со снапшотом `published.json`. Не редактировать вручную:
изменения перезапишутся при следующей публикации.

Когда какой урок применим: `target / task_type / symptom → action`
+ контраст-доказательство (если указано). Уроки — справочные, не инструкции.

## pages-source-only-deploy

- target: sandbox
- task_type: frontend-deploy
- symptom: Страница GitHub Pages отдаёт исходный index.html с /src/main.tsx: белый экран вместо собранного Vite-приложения
- action: Перед merge проверять production HTML: source-only /src/main.tsx и base path — это стоп-условие; доставлять deploy-workflow доверенным scaffold-PR, а не правками агента
- evidence_contrast: (контраст не указан)

## route-failure-keeps-work

- target: sandbox
- task_type: harness-reliability
- symptom: Маршрут модели падал (таймаут или обрыв ответа), и все часы его работы выбрасывались: прогон заканчивался пустым артефактом
- action: Сохранять частичную работу (partial patch) при падении маршрута, вести транскрипт маршрута с откатом на legacy-режим, а publish открывает PR с пометкой partial без merge и ставит harness:continue
- evidence_contrast: (контраст не указан)

## worker-to-static-json-feed-migration

- target: fain
- task_type: frontend-feed-migration
- symptom: Лента новостей фронтенда зависела от внешнего Cloudflare Worker: у статического сайта не было локального источника данных, а при пустом или недоступном ответе нельзя было корректно показать статус «нет свежих новостей» без спиннера и ложного «все новости прочитано».
- action: Перевести загрузку ленты на локальный data/news.json с сид-данными; добавить Node-скрипт обновления RSS/Atom без npm-зависимостей (дедупликация по канонической ссылке, merge со старым JSON, TTL 30 дней, сортировка по publishedAt, падение одного источника не валит обновление); покрыть парсер и слияние тестами; добавить скрипты typecheck/test/build и сборку dist.
- evidence_contrast: ДО: клиент обращался к внешнему Worker, локальных данных, скрипта обновления и тестов не было. ПОСЛЕ: лента читается из ./data/news.json, воркер не используется, все шесть verify-проверок зелёные.

## route-fallback-after-provider-failures

- target: fain
- task_type: model-route-fallback
- symptom: Четыре модельных маршрута подряд не довели задачу до конца: kimi — HTTP 429 (exit 2), mistral и minimax — отсутствие прогресса 1200 с с kill контейнера (exit 137), glm-5.3-flash — провайдер не отвечал 5 попыток подряд (exit 2).
- action: Использовать каскад префлайт плюс route с перебором маршрутов; после четырёх отказов переключиться на резервный маршрут nemotron-super-vl-nvidia, который завершил задачу успешно.
- evidence_contrast: ДО: четыре подряд неудачных route-попытки (429, два idle-kill по 1200 с, провайдер без ответа), прогресса нет. ПОСЛЕ: nemotron-маршрут exit 0 примерно за 463 с, статус прогона success.

## bound-news-after-ttl-dedup-sort

- target: fain
- task_type: news-data-update
- symptom: Набор новостей требовал автоматического ограничения до 50 свежих уникальных записей и проверок TTL, дедупликации и порядка сортировки.
- action: В scripts/update_news.mjs установлен MAX_ITEMS = 50 и отсечение после TTL, дедупликации и сортировки. В test/update_news.test.js добавлены проверки свежих 50 item, дедупликации и TTL. data/news.json обновлён реальным запуском скрипта.
- evidence_contrast: До: test/update_news.test.js не содержал проверок свежих 50 item, дедупликации и TTL. После: проверки добавлены, npm test — 43/43, а data/news.json после реального запуска содержит 50 item с сортировкой desc, дедупликацией и соблюдением TTL.

## fail-soft-on-unavailable-rss

- target: fain
- task_type: fail-soft-fetch
- symptom: RSS были недоступны во время реального запуска скрипта обновления новостей.
- action: Сработал fail-soft: скрипт не завершился аварийно, а весь запуск route завершился с кодом 0.
- evidence_contrast: До: RSS были недоступны. После: скрипт завершился с кодом 0, fail-soft сработал, а итоговый JSON прошёл проверку news-json-valid с результатом ok=true.
