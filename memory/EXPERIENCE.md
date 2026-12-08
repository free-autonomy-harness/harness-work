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
