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

## static-site-instead-of-worker

- target: fain
- task_type: frontend-deploy
- symptom: Сайт ленты новостей зависит от Cloudflare Worker: без VPN/внешнего рантайма лента не открывается и не обновляется
- action: Держать данные ленты в data/news.json в репозитории и читать её статически; обновление — скриптом update_news.mjs через PR; Pages публикует собранный сайт, а не исходники
- evidence_contrast: До: js/main.js ссылался на workers.dev — сайт зависел от внешнего рантайма; после: живая страница отвечает 200, лента читается из ./data/news.json без внешних зависимостей

## spec-snapshot-branch-reset

- target: sandbox
- task_type: harness-reliability
- symptom: SPEC PR конфликтует с main (mergeable_state=dirty), снимок требований не доезжает в проект
- action: Перед записью SPEC.md пересобирать ветку harness/spec-N от актуального base (force-update ref), чтобы PR был одно-коммитным; комментарий о merge писать по факту, а не по запросу
- evidence_contrast: До: harness-sandbox#15 — mergeable_state=dirty, снимок потерян, комментарий врал про надзор от SPEC; после: ветка пересобирается от base, PR одно-коммитный, комментарий зависит от факта merge
