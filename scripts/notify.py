#!/usr/bin/env python3
"""work/notify: после work/agent dispatch core/publish.

Читает meta.json из artifact, иначе парсит run-name `agent <target> #<issue>`.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

# notify запускается как `python scripts/notify.py`: sys.path[0] — scripts/,
# а не корень репозитория. Без явного корня импорт progress падал ещё до
# main(), поэтому notify не успевал даже пометить агента failed.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.progress import MARKER, render, redact  # noqa: E402


def api(method: str, path: str, token: str, data: dict | None = None) -> dict | None:
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(
        f"https://api.github.com{path}",
        data=body,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "free-autonomy-harness",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            # Limit response size to 1MB to prevent memory issues
            payload = resp.read(1_000_000)
            return json.loads(payload) if payload else None
    except urllib.error.HTTPError as exc:
        # 404 on DELETE label is fine; other errors we log and swallow
        # so notify never crashes the failure path.
        if exc.code == 404 and method == "DELETE":
            return None
        err_body = exc.read().decode("utf-8", "replace")[:500]
        print(f"[notify] api {method} {path} failed: {exc.code} {err_body}", file=sys.stderr)
        return None
    except Exception as exc:  # noqa: BLE001
        print(f"[notify] api {method} {path} error: {exc}", file=sys.stderr)
        return None


def parse_run_name(name: str) -> tuple[str | None, int | None]:
    match = re.search(
        r"agent\s+([a-z0-9_-]+)\s+(?:#|issue-)(\d+)", name or "", re.IGNORECASE
    )
    if not match:
        return None, None
    return match.group(1), int(match.group(2))


def update_progress(
    token: str, repo: str, issue: int, stage: str, state: str, detail: str, url: str = ""
) -> None:
    try:
        bot = os.environ.get("HARNESS_BOT_LOGIN", "").strip() or "free-autonomy-harness-bot[bot]"
        comments: list[dict[str, Any]] = []
        page = 1
        max_pages = 10  # Limit to 10 pages to avoid excessive API calls
        while page <= max_pages:
            batch = api(
                "GET",
                f"/repos/{repo}/issues/{issue}/comments?per_page=100&page={page}",
                token,
            ) or []
            comments.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        if page > max_pages:
            print(f"[progress] Warning: reached max pages ({max_pages}), some comments may be missed", file=sys.stderr)
        progress: dict[str, Any] = {}
        comment_id: int | None = None
        for comment in reversed(comments):
            author = str((comment.get("user") or {}).get("login") or "")
            if bot and author != bot:
                continue
            body = str(comment.get("body") or "")
            if MARKER not in body:
                continue
            payload = body.split(MARKER, 1)[1].strip()
            if payload.startswith("```"):
                payload = payload.split("```")[1].strip()
            start, end = payload.find("{"), payload.rfind("}")
            if start >= 0 and end > start:
                try:
                    parsed = json.loads(payload[start : end + 1])
                    if isinstance(parsed, dict):
                        progress = parsed
                except json.JSONDecodeError:
                    pass
            comment_id = int(comment["id"])
            break
        server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
        run_url = (
            f"{server}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
            if os.environ.get("GITHUB_REPOSITORY")
            else ""
        )
        progress[stage] = {
            "state": state,
            "detail": redact(detail)[:300],
            "url": url or run_url,
        }
        rendered = render(progress)
        if comment_id is not None:
            api("PATCH", f"/repos/{repo}/issues/comments/{comment_id}", token, {"body": rendered})
        else:
            api("POST", f"/repos/{repo}/issues/{issue}/comments", token, {"body": rendered})
    except Exception as exc:  # noqa: BLE001
        print(f"[progress] cannot update issue: {exc}", file=sys.stderr)


def main() -> int:
    try:
        return _main()
    except Exception as exc:  # noqa: BLE001
        # Never crash notify: update progress to failed and return 0 so
        # the workflow shows green and core/publish can still be triggered manually.
        print(f"[notify] fatal: {type(exc).__name__}: {exc}", file=sys.stderr)
        # Best effort to mark agent as failed in issue.
        try:
            event_path = os.environ.get("GITHUB_EVENT_PATH")
            if event_path and Path(event_path).exists():
                event = json.loads(Path(event_path).read_text(encoding="utf-8"))
                run = event.get("workflow_run") or {}
                run_id = run.get("id")
                token = os.environ.get("GH_TOKEN", "").strip()
                core_repo = os.environ.get("CORE_REPO", "").strip()
                work_repo = os.environ.get("WORK_REPO", "").strip() or run.get("repository", {}).get("full_name", "")
                artifact_dir = Path(os.environ.get("ARTIFACT_DIR", "artifact"))
                target, issue = None, None
                meta_path = artifact_dir / "meta.json"
                if meta_path.exists():
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    target = str(meta.get("target") or "") or None
                    issue = int(meta["issue"]) if meta.get("issue") is not None else None
                if not target or not issue:
                    target, issue = parse_run_name(str(run.get("name") or ""))
                if target and issue and token and core_repo:
                    agent_url = str(run.get("html_url") or "")
                    detail = redact(f"{type(exc).__name__}: {exc}")[:300]
                    update_progress(token, core_repo, issue, "agent", "failed", detail, url=agent_url)
        except Exception:
            pass
        return 0


def _main() -> int:
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path or not Path(event_path).exists():
        print("error: GITHUB_EVENT_PATH is missing", file=sys.stderr)
        return 1
    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    run = event.get("workflow_run") or {}
    run_id = run.get("id")
    if not run_id:
        print("error: workflow_run.id is missing", file=sys.stderr)
        return 1

    token = os.environ.get("GH_TOKEN", "").strip()
    core_repo = os.environ.get("CORE_REPO", "").strip()
    work_repo = os.environ.get("WORK_REPO", "").strip() or run.get("repository", {}).get("full_name", "")
    if not token or not core_repo:
        print("error: GH_TOKEN and CORE_REPO are required", file=sys.stderr)
        return 1

    artifact_dir = Path(os.environ.get("ARTIFACT_DIR", "artifact"))
    target: str | None = None
    issue: int | None = None
    meta: dict | None = None
    meta_path = artifact_dir / "meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        target = str(meta.get("target") or "") or None
        issue = int(meta["issue"]) if meta.get("issue") is not None else None
    if not target or not issue:
        target, issue = parse_run_name(str(run.get("name") or ""))

    if not target or not issue:
        print(f"error: cannot determine target/issue from run {run_id}", file=sys.stderr)
        return 1

    # Ссылка именно на агента, а не на сам workflow_run notify.
    agent_url = str(run.get("html_url") or "")
    conclusion = str(run.get("conclusion") or "")
    failed = conclusion != "success" or (meta is not None and meta.get("status") != "success")
    if failed:
        reason = ""
        if meta:
            reason = str(meta.get("error") or "")
            for attempt in meta.get("attempts") or []:
                reason += f"\n{attempt.get('route')}: {attempt.get('error') or attempt.get('exit')}"
        detail = redact(f"work/agent завершился с `{conclusion or 'unknown'}`" + (
            f": {reason[:800]}" if reason else ""
        ))
        # Действие — изменение комментария: один живой progress-комментарий
        # обновляется на месте. Отдельный failure-комментарий каждый раз
        # создавал дубли и оставлял issue без внятного диагноза.
        api("DELETE", f"/repos/{core_repo}/issues/{issue}/labels/harness%3Aactive", token)
        api(
            "POST",
            f"/repos/{core_repo}/issues/{issue}/labels",
            token,
            {"labels": ["harness:failed"]},
        )
        update_progress(token, core_repo, issue, "agent", "failed", detail[:300], url=agent_url)
        print(f"agent failed, publish skipped: {detail}")
        return 0

    route = str((meta or {}).get("route") or "unknown")
    model = str((meta or {}).get("model") or "unknown")
    update_progress(
        token,
        core_repo,
        issue,
        "agent",
        "done",
        f"route={route}, model={model}, attempts={len((meta or {}).get('attempts') or [])}",
        url=agent_url,
    )
    update_progress(token, core_repo, issue, "patch", "done", "патч собран", url=agent_url)
    update_progress(
        token, core_repo, issue, "verify", "running", "guard и verify target", url=agent_url
    )

    ref = (api("GET", f"/repos/{core_repo}", token) or {}).get("default_branch", "main")
    api(
        "POST",
        f"/repos/{core_repo}/actions/workflows/publish.yml/dispatches",
        token,
        {
            "ref": ref,
            "inputs": {
                "target": target,
                "issue": str(issue),
                "run_id": str(run_id),
                "work_repo": work_repo,
            },
        },
    )
    print(f"dispatched publish: {target} #{issue} run={run_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
