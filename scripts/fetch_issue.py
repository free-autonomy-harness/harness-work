#!/usr/bin/env python3
"""Fetch issue из core и собрать prompt для Hermes (только title + body)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

import structured_memory
from issue_summary import strip_run_summary


TRUE_VALUES = {"1", "true", "yes", "on"}
PLAYBOOK_PATH = Path(__file__).resolve().parents[1] / "memory" / "playbook.md"


def env_flag(name: str) -> bool:
    """Прочитать булев флаг окружения в едином для memory-режимов формате."""
    return os.environ.get(name, "").lower() in TRUE_VALUES


def load_playbook(path: Path) -> tuple[str, str]:
    """Вернуть SHA-256 исходного файла и его непустой UTF-8 текст."""
    raw = path.read_bytes()
    text = raw.decode("utf-8").strip()
    if not text:
        raise ValueError("playbook must be non-empty UTF-8 text")
    return hashlib.sha256(raw).hexdigest(), text


def api_get(path: str, token: str) -> dict:
    req = urllib.request.Request(
        f"https://api.github.com{path}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "free-autonomy-harness",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def render(template: str, values: dict[str, object]) -> str:
    out = template
    for key, value in values.items():
        out = out.replace("{{" + key + "}}", str(value))
    return out


STATE_MARKER = "<!-- harness-state v1 -->"


def load_state(token: str, repo: str, issue: int, bot_login: str = "") -> dict | None:
    """Последнее состояние многошаговой задачи из комментария бота."""
    comments: list[dict] = []
    for page in range(1, 11):
        batch = api_get(
            f"/repos/{repo}/issues/{issue}/comments?per_page=100&page={page}", token
        )
        comments.extend(batch)
        if len(batch) < 100:
            break
    for comment in reversed(comments):
        author = str((comment.get("user") or {}).get("login") or "")
        # Состояние может задавать только бот: чужой комментарий с маркером
        # не должен управлять планом и счётчиком итераций.
        if bot_login and author != bot_login:
            continue
        body = str(comment.get("body") or "")
        if STATE_MARKER not in body:
            continue
        payload = body.split(STATE_MARKER, 1)[1].strip()
        if payload.startswith("```"):
            parts = payload.split("```")
            if len(parts) >= 3:
                payload = parts[1].strip()
        start, end = payload.find("{"), payload.rfind("}")
        if start >= 0 and end > start:
            payload = payload[start : end + 1]
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def known_models() -> str:
    """Точные ID моделей, которые реально разрешены в model_chain.json."""
    path = Path(__file__).with_name("model_chain.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    lines = []
    for route in data:
        lines.append(
            f"- `{route['model']}` (маршрут `{route['name']}`, провайдер {route['provider']})"
        )
    return "\n".join(lines)


# Подсказки по профилям verify: эти проверки генерируются в core по
# фактическому содержимому target, поэтому агент не увидит их в манифесте.
# Без подсказки агент сдаёт патч, который падает на publish (живой баг
# lab issue-16: vitest без coverage-провайдера).
PROFILE_HINTS: dict[str, list[str]] = {
    "node-app": [
        "Профиль `node-app` проверяется в core до PR и внешним verifier-ом,",
        "поэтому в коммите обязаны быть:",
        "- lockfile (`package-lock.json`) в корне — иначе `npm ci` невозможен;",
        "- scripts `typecheck`, `test` (или `test:coverage`) и `build`;",
        "- unit-coverage: core запускает `npm run test:coverage` ИЛИ "
        "`npm test -- --coverage` — для vitest добавь devDependency "
        "`@vitest/coverage-v8`, иначе проверка падает (MISSING DEPENDENCY);",
        "- внешний `external/verify`: devDependency `@playwright/test` и "
        "trusted browser smoke против `vite preview` под base path "
        "`/<repo>/` — production HTML без `/src/main.tsx`, корректные MIME, "
        "без console/page/network errors.",
    ],
    "static-site": [
        "Профиль `static-site` проверяется в core до PR и внешним verifier-ом:",
        "- `npm ci` НЕ требуется: node-зависимости сайту не нужны, добавление "
        "deps проблему не решает;",
        "- нужна входная HTML-страница в корне (например `index.html`) и "
        "непустые локальные ссылки/ассеты — битая ссылка валит проверку;",
        "- внешний `external/verify` проверяет структуру и ссылки, а после "
        "деплоя — HTTP-ответ опубликованной страницы (браузерный smoke не "
        "требуется).",
    ],
}
# Историческое имя профиля (`node-vite`) — тот же node-app.
PROFILE_HINTS["node-vite"] = PROFILE_HINTS["node-app"]


def verify_checks(raw: str) -> str:
    """Команды, которые харнес реально выполнит до публикации патча.

    Формат входа: JSON-список проверок манифеста (старый формат) либо
    объект ``{"checks": [...], "profiles": [...]}`` от `core/dispatch` —
    тогда после списка добавляются подсказки профилей.
    """
    if not raw.strip():
        return "(для этого target проверок в манифесте нет)"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return "(не удалось прочитать список проверок)"
    if isinstance(data, list):
        checks, profiles = data, []
    elif isinstance(data, dict):
        checks = data.get("checks")
        profiles = data.get("profiles") or []
    else:
        return "(не удалось прочитать список проверок)"
    lines: list[str] = []
    if isinstance(checks, list):
        lines = [
            f"- `{item.get('name', 'check')}`: `{item.get('run', '')}`"
            for item in checks
            if isinstance(item, dict)
        ]
    if isinstance(profiles, list):
        for profile in profiles:
            hint = PROFILE_HINTS.get(str(profile).strip())
            if hint:
                if lines:
                    lines.append("")
                lines.extend(hint)
    if not lines:
        return "(для этого target проверок в манифесте нет)"
    return "\n".join(lines)


def memory_context(
    *,
    target: str,
    issue: int,
    title: str,
    body: str,
) -> tuple[str, dict[str, object]]:
    """Собрать static playbook и retrieval без изменения baseline prompt.

    Playbook не зависит от snapshot. Shadow без ENABLED только наполняет отчёт;
    при явно включённом ENABLED секции в prompt разрешены, как и прежде.
    """
    enabled = env_flag("HARNESS_MEMORY_ENABLED")
    shadow = env_flag("HARNESS_MEMORY_SHADOW")
    playbook = env_flag("HARNESS_MEMORY_PLAYBOOK")
    strict = env_flag("HARNESS_MEMORY_STRICT")
    report: dict[str, object] = {
        "enabled": enabled,
        "shadow": shadow,
        "playbook": playbook,
        "playbook_sha256": "",
        "lesson_ids": [],
        "snapshot_sha256": "",
        "filtered": {},
        "error": None,
    }
    if not enabled and not shadow and not playbook:
        return "", report

    sections: list[str] = []
    if playbook:
        path = Path(os.environ.get("HARNESS_MEMORY_PLAYBOOK_PATH") or PLAYBOOK_PATH)
        try:
            digest, text = load_playbook(path)
            report["playbook_sha256"] = digest
            if enabled or not shadow:
                sections.append(
                    "\n\n## Playbook (общие правила работы)\n\n" + text + "\n"
                )
        except (OSError, ValueError) as exc:
            report["error"] = f"{type(exc).__name__}: {exc}"
            if strict:
                raise

    if enabled or shadow:
        path = Path(
            os.environ.get("HARNESS_MEMORY_SNAPSHOT")
            or Path(__file__).resolve().parents[1] / "memory" / "published.json"
        )
        try:
            digest, lessons = structured_memory.load_snapshot(path)
            filtered: dict[str, object] = {}
            selected = structured_memory.retrieve(
                lessons,
                target=target,
                title=title,
                body=body,
                task_type=os.environ.get("HARNESS_MEMORY_TASK_TYPE", "general"),
                language=os.environ.get("HARNESS_MEMORY_LANGUAGE", ""),
                exclude_issue=issue,
                report=filtered,
            )
            report["filtered"] = filtered
            report["lesson_ids"] = [item["id"] for item in selected]
            report["snapshot_sha256"] = digest
            if enabled:
                sections.append(
                    "\n\n## Structured memory (reference only)\n\n"
                    + structured_memory.render(selected)
                    + "\n"
                )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            message = f"{type(exc).__name__}: {exc}"
            previous = report["error"]
            report["error"] = f"{previous}; {message}" if previous else message
            if strict:
                raise
    return "".join(sections), report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="owner/harness-core")
    parser.add_argument("--issue", required=True, type=int)
    parser.add_argument("--target", required=True)
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--template", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--verify-json", default="", help="JSON-список проверок target")
    args = parser.parse_args(argv)

    token = os.environ.get("GH_TOKEN", "").strip()
    if not token:
        print("error: GH_TOKEN is not set", file=sys.stderr)
        return 1

    issue = api_get(f"/repos/{args.repo}/issues/{args.issue}", token)
    raw_body = str(issue.get("body") or "")
    # Сводка прошлого прогона (блок между harness-summary маркерами, который
    # core дописывает в тело issue) — это состояние прогона, а не постановка
    # задачи: в `## Task` prompt'а она попадать не должна (живой факт 2026-12:
    # issues 18-23 harness-core). Незакрытый блок (обрыв прогона) вырезаем
    # вместе с хвостом.
    task_body = strip_run_summary(raw_body)
    if not task_body.strip():
        print(
            f"error: issue {args.repo}#{args.issue}: тело пусто после вырезания "
            "run-сводки (harness-summary) — постановка задачи отсутствует; "
            "проверьте тело issue в GitHub",
            file=sys.stderr,
        )
        return 1
    memory_section, memory_report = memory_context(
        target=args.target,
        issue=args.issue,
        title=str(issue.get("title") or ""),
        body=task_body,
    )
    # GET /user недоступен installation token GitHub App (403).
    bot_login = os.environ.get("HARNESS_BOT_LOGIN", "").strip() or "free-autonomy-harness-bot[bot]"
    state = load_state(token, args.repo, args.issue, bot_login=bot_login)
    try:
        iteration = int(state.get("iteration", 0) or 1) + 1 if state else 1
    except (TypeError, ValueError):
        iteration = 1
    template = Path(args.template).read_text(encoding="utf-8")
    prompt = render(
        template,
        {
            "TARGET": args.target,
            "BASE_SHA": args.base_sha,
            "ISSUE": args.issue,
            "ITERATION": iteration,
            # Реальный лимит продолжений из того же env, что и в core
            # (MAX_ITERATIONS): хардкод "/ 7" в шаблоне вводил агента в заблуждение.
            "MAX_ITERATIONS": os.environ.get("HARNESS_MAX_CONTINUES_PER_ISSUE", "30"),
            "STATE": (
                json.dumps(state, indent=2, ensure_ascii=False)
                if state
                else "(нет предыдущего состояния — это первый прогон)"
            ),
            "TITLE": issue.get("title", ""),
            "BODY": task_body,
            "KNOWN_MODELS": known_models(),
            "VERIFY_CHECKS": verify_checks(args.verify_json),
            "MEMORY_SECTION": memory_section,
        },
    )
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
    (out_dir / "memory.json").write_text(
        json.dumps(memory_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    # В issue.json — сырое тело (снимок для meta.json:issue_body): core
    # (ab_report) при сверке пар вырезает run-сводку сам, поэтому отдавать
    # ему уже очищенное тело нельзя.
    (out_dir / "issue.json").write_text(
        json.dumps(
            {
                "number": issue.get("number"),
                "title": issue.get("title"),
                "body": raw_body,
                "labels": [x["name"] for x in issue.get("labels", [])],
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"prompt written: {out_dir / 'prompt.txt'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
