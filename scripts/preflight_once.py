#!/usr/bin/env python3
"""Один preflight-вызов NVIDIA без retry.

Используется run_chain как изолированный процесс: внешний `timeout` даёт
жёсткий лимит 300 секунд, а не «таймаут на каждый сетевой блок». Токен
передаётся только через environment, payload — через stdin.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict) or not payload.get("model"):
            raise ValueError("payload must be an object with model")
        token = os.environ.get("NVIDIA_API_KEY", "").strip()
        if not token:
            raise RuntimeError("NVIDIA_API_KEY is not set")
        timeout = int(os.environ.get("NVIDIA_PREFLIGHT_HTTP_TIMEOUT", "290"))
        req = urllib.request.Request(
            API_URL,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(1_000_000)
        data = json.loads(raw)
        choice = ((data.get("choices") or [{}])[0].get("message") or {})
        content = choice.get("content")
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("empty model output")
        print(json.dumps({"ok": True, "error": None}))
        return 0
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:1000]
        # Токен не печатаем: HTTP-тело NVIDIA не содержит его, но страховка
        # на уровне родителя всё равно делает redact.
        print(json.dumps({"ok": False, "error": f"NVIDIA API {exc.code}: {body}"}))
        return 1
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
