#!/usr/bin/env python3
"""Один bounded NVIDIA subagent call; запускается отдельным процессом."""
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
        token = os.environ["NVIDIA_API_KEY"].strip()
        timeout = int(os.environ.get("NVIDIA_SUBAGENT_HTTP_TIMEOUT", "110"))
        req = urllib.request.Request(
            API_URL,
            data=json.dumps(payload).encode(),
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(2_000_000))
        content = data["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("empty model output")
        # usage нужен cost-отчёту: без него вызовы сабагентов вообще не
        # попадали в стоимость прогона (живой дефект fain#25).
        result: dict[str, object] = {"ok": True, "content": content}
        usage = data.get("usage")
        if isinstance(usage, dict):
            result["usage"] = usage
        if isinstance(payload.get("model"), str):
            result["model"] = payload["model"]
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:1000]
        print(json.dumps({"ok": False, "error": f"NVIDIA API {exc.code}: {body}"}))
        return 1
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
