#!/usr/bin/env python3
"""Harness subagent monitor: runs alongside Hermes, executes subagent requests via NVIDIA API.

This monitor polls for `harness-subagent-request.json` in the workspace,
executes the requested task using the same NVIDIA model (Nemotron 3 Ultra)
that Hermes uses, and writes the response to `harness-subagent-response.json`.

Runs in GitHub Actions runner (outside container), has access to NVIDIA_API_KEY.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

# Add parent to path for imports (script-mode: sys.path[0] is scripts/)
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.subagent_protocol import (  # noqa: E402
    SubagentRequest,
    SubagentResponse,
    clear_request,
    clear_response,
    read_request,
    write_response,
)


NVIDIA_API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"


class SubagentMonitor:
    def __init__(
        self,
        workspace: Path,
        api_key: str,
        model: str = DEFAULT_MODEL,
        poll_interval: float = 0.5,
        default_timeout: int = 120,
        stats_file: Path | None = None,
    ):
        self.workspace = workspace.resolve()
        self.api_key = api_key
        self.model = model
        self.poll_interval = poll_interval
        self.default_timeout = default_timeout
        self.running = False
        # Счётчик вызовов за итерацию. Уходит в артефакт, оттуда — в
        # отчёт-комментарий issue. Никаких текстов задач/секретов не пишем.
        self.stats_file = stats_file
        self.stats: dict[str, Any] = {
            "calls": 0,
            "failed": 0,
            "by_type": {},
            "requests": [],
        }
        self._write_stats()

    def _write_stats(self) -> None:
        if self.stats_file is None:
            return
        try:
            self.stats_file.parent.mkdir(parents=True, exist_ok=True)
            self.stats_file.write_text(
                json.dumps(self.stats, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            print(f"[subagent-monitor] cannot write stats: {exc}", file=sys.stderr)

    def _call_nvidia(self, prompt: str, system_prompt: str, timeout: int) -> str:
        """Call NVIDIA chat completions API with retry logic."""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
            "max_tokens": 8192,
            "stream": False,
        }

        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            NVIDIA_API_URL,
            data=data,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )

        # Retry configuration: max 3 attempts, exponential backoff (1s, 2s, 4s)
        max_attempts = 3
        base_delay = 1.0
        retryable_codes = {429, 500, 502, 503, 504}

        for attempt in range(1, max_attempts + 1):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    result = json.loads(resp.read().decode("utf-8"))
                    return result["choices"][0]["message"]["content"]
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", "replace")[:2000]
                if e.code in retryable_codes and attempt < max_attempts:
                    delay = base_delay * (2 ** (attempt - 1))
                    print(
                        f"[subagent-monitor] NVIDIA API {e.code}, retry {attempt}/{max_attempts} in {delay:.0f}s: {err_body[:200]}",
                        file=sys.stderr,
                    )
                    time.sleep(delay)
                    continue
                raise
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < max_attempts:
                    delay = base_delay * (2 ** (attempt - 1))
                    print(
                        f"[subagent-monitor] Network error: {e}, retry {attempt}/{max_attempts} in {delay:.0f}s",
                        file=sys.stderr,
                    )
                    time.sleep(delay)
                    continue
                raise

        # Should not reach here
        raise RuntimeError("Unexpected retry loop exit")

    def _execute_subagent(self, request: SubagentRequest) -> SubagentResponse:
        """Execute a subagent request via NVIDIA API."""
        # System prompts per agent type
        system_prompts = {
            "explore": (
                "You are a fast code exploration agent. "
                "Given a task and context, explore the codebase and return "
                "concise, actionable findings. Focus on file paths, symbols, "
                "patterns, and concrete answers. No fluff."
            ),
            "general": (
                "You are a general-purpose coding agent. "
                "Given a task and context, perform the requested work and return "
                "complete results. You can analyze, refactor, write code, "
                "debug, and verify. Be thorough but concise."
            ),
        }

        system_prompt = system_prompts.get(request.type, system_prompts["general"])

        # Build user prompt with context
        user_prompt = request.task
        if request.context:
            user_prompt = f"Context:\n{request.context}\n\nTask:\n{request.task}"

        # Add workspace hint for explore
        if request.type == "explore":
            user_prompt += f"\n\nWorkspace root: {self.workspace}"

        try:
            result_text = self._call_nvidia(
                prompt=user_prompt,
                system_prompt=system_prompt,
                timeout=request.timeout_seconds,
            )

            return SubagentResponse(
                id=request.id,
                status="completed",
                result=result_text[:50000],  # cap response size
            )
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", "replace")[:2000]
            return SubagentResponse(
                id=request.id,
                status="failed",
                error=f"NVIDIA API {e.code}: {err_body}",
            )
        except Exception as e:  # noqa: BLE001
            return SubagentResponse(
                id=request.id,
                status="failed",
                error=f"{type(e).__name__}: {e}",
            )

    def run_once(self) -> bool:
        """Process one request if available. Returns True if request was processed."""
        request = read_request(self.workspace)
        if not request:
            return False

        print(f"[subagent-monitor] Processing request {request.id} ({request.type}): {request.task[:80]}")
        started = time.monotonic()

        # Clear request file so Hermes knows we picked it up
        clear_request(self.workspace)

        # Execute
        response = self._execute_subagent(request)

        # Write response
        write_response(self.workspace, response)

        kind = str(request.type)
        self.stats["calls"] += 1
        if response.status != "completed":
            self.stats["failed"] += 1
        by_type = self.stats["by_type"]
        by_type[kind] = int(by_type.get(kind, 0)) + 1
        self.stats["requests"].append(
            {
                "id": request.id,
                "type": kind,
                "status": response.status,
                "duration_s": round(time.monotonic() - started, 2),
            }
        )
        self._write_stats()

        status = "✓" if response.status == "completed" else "✗"
        print(f"[subagent-monitor] Request {request.id} {status}")
        return True

    def run(self) -> None:
        """Main loop."""
        self.running = True
        print(f"[subagent-monitor] Started, watching {self.workspace} (model: {self.model})")

        def handle_signal(signum, frame):
            print(f"[subagent-monitor] Received signal {signum}, shutting down")
            self.running = False

        signal.signal(signal.SIGTERM, handle_signal)
        signal.signal(signal.SIGINT, handle_signal)

        while self.running:
            try:
                self.run_once()
            except Exception as e:  # noqa: BLE001
                print(f"[subagent-monitor] Error: {e}", file=sys.stderr)
            time.sleep(self.poll_interval)

        print("[subagent-monitor] Stopped")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Harness subagent monitor (NVIDIA API)")
    parser.add_argument("--workspace", required=True, help="Workspace directory to watch")
    parser.add_argument("--api-key", required=True, help="NVIDIA API key")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="NVIDIA model to use")
    parser.add_argument("--poll-interval", type=float, default=0.5, help="Poll interval in seconds")
    parser.add_argument("--timeout", type=int, default=120, help="Default subagent timeout")
    parser.add_argument(
        "--stats-file",
        default="",
        help="куда писать счётчик вызовов (попадает в артефакт и отчёт issue)",
    )
    args = parser.parse_args(argv)

    workspace = Path(args.workspace).resolve()
    if not workspace.exists():
        print(f"Error: workspace {workspace} does not exist", file=sys.stderr)
        return 1

    monitor = SubagentMonitor(
        workspace=workspace,
        api_key=args.api_key,
        model=args.model,
        poll_interval=args.poll_interval,
        default_timeout=args.timeout,
        stats_file=Path(args.stats_file).resolve() if args.stats_file else None,
    )

    try:
        monitor.run()
    except KeyboardInterrupt:
        pass
    except Exception as e:  # noqa: BLE001
        print(f"[subagent-monitor] Fatal: {e}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
