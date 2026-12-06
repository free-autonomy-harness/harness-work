#!/usr/bin/env python3
"""Resolve the repository scope for ``actions/create-github-app-token``.

Печатает в stdout comma-separated список **имён** репозиториев (без owner),
которому токен получит доступ. Вызывается work/agent workflow ДО
``actions/create-github-app-token``; результат передаётся в
``steps.resolve.outputs.repositories``.

Валидация (любой сбой -> сообщение в stderr и exit 2):
  * формат ``owner/name`` по regex ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$;
  * owner совпадает с ``--owner`` (если он передан) — иначе exit 2;
  * пустые значения отклоняются;
  * репозитории из immune-list (по умолчанию harness-verify и
    manage-settings) отклоняются — токен агента не должен получать
    доступ к слою проверки.

Список дедуплицируется (target == issue -> одна запись), порядок:
сначала target, затем issue. Наружу отдаются имена без owner: action
``create-github-app-token`` с параметром ``owner`` ожидает именно имена —
``owner/name`` он превращает в ``/repos/<owner>/<owner>%2F<name>/installation``
(живой баг: все dispatch'и work/agent падали с 404, run 47694918907). Пустые элементы immune-list — тоже exit 2
(fail-closed: immune-фильтр нельзя тихо выключить).
"""
from __future__ import annotations

import argparse
import re
import sys
from typing import NoReturn

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
DEFAULT_IMMUNE_LIST = (
    "free-autonomy-harness/harness-verify,free-autonomy-harness/manage-settings"
)


def fail(message: str) -> NoReturn:
    print(f"resolve_token_repos: {message}", file=sys.stderr)
    raise SystemExit(2)


def parse_repo(value: str | None, flag: str) -> str:
    repo = (value or "").strip()
    if not repo:
        fail(f"{flag} is empty (expected 'owner/name')")
    if not REPO_RE.match(repo):
        fail(f"{flag} {repo!r} is not in 'owner/name' format (^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$)")
    return repo


def parse_immune_list(raw: str) -> list[str]:
    entries: list[str] = []
    for item in (raw or "").split(","):
        item = item.strip()
        if not item:
            fail("--immune-list contains an empty entry (refusing to run without the immune filter)")
        if not REPO_RE.match(item):
            fail(f"--immune-list entry {item!r} is not in 'owner/name' format")
        entries.append(item.lower())
    return entries


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Resolve comma-separated repository scope for create-github-app-token.",
    )
    parser.add_argument("--target-repo", required=True, help="owner/name целевого репозитория")
    parser.add_argument("--issue-repo", required=True, help="owner/name репозитория, где живут issues")
    parser.add_argument(
        "--owner",
        default="",
        help="ожидаемый owner (github.repository_owner); при несовпадении — exit 2",
    )
    parser.add_argument(
        "--immune-list",
        default=DEFAULT_IMMUNE_LIST,
        help="comma-separated список immune-репозиториев (default: %(default)s)",
    )
    args = parser.parse_args()

    immune = set(parse_immune_list(args.immune_list))
    owner = (args.owner or "").strip().lower()

    repos: list[str] = []
    seen: set[str] = set()
    for flag, value in (("--target-repo", args.target_repo), ("--issue-repo", args.issue_repo)):
        repo = parse_repo(value, flag)
        if repo.lower() in immune:
            fail(f"{flag} {repo!r} is an immune repository and cannot be granted to the agent token")
        repo_owner, name = repo.split("/", 1)
        if owner and repo_owner.lower() != owner:
            fail(
                f"{flag} {repo!r} belongs to {repo_owner!r}, expected owner {args.owner!r}"
            )
        key = repo.lower()
        if key in seen:
            continue  # дедупликация target == issue
        seen.add(key)
        # create-github-app-token с `owner:` ждёт имена без owner.
        repos.append(name)

    print(",".join(repos))
    return 0


if __name__ == "__main__":
    sys.exit(main())
