#!/usr/bin/env python3
"""Unified secret redaction for harness."""

from __future__ import annotations

import os
from typing import Any


def redact(text: str, *, extra_secrets: list[str] | None = None) -> str:
    """
    Redact secrets from text.

    Scans:
    1. Environment variables ending in _TOKEN, _KEY, _SECRET, _PRIVATE_KEY (len >= 8)
    2. Any extra secrets provided explicitly
    """
    result = text
    for name, value in os.environ.items():
        upper = name.upper()
        if upper.endswith(("_TOKEN", "_KEY", "_SECRET", "_PRIVATE_KEY")) and value and len(value) >= 8:
            result = result.replace(value, "***")
    if extra_secrets:
        for secret in extra_secrets:
            if secret and len(str(secret)) >= 4:
                result = result.replace(str(secret), "***")
    return result


def redact_env_only(text: str) -> str:
    """Redact only env-based secrets (no extra secrets)."""
    return redact(text, extra_secrets=None)


if __name__ == "__main__":
    import sys
    text = sys.stdin.read()
    print(redact(text))