#!/usr/bin/env python3
"""Bounded parallel monitor for the atomic subagent queue.

Only NVIDIA API key is used. File context is supplied by the bounded packer in
run_chain; no arbitrary code or GitHub token is executed on the host.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.subagent_protocol import (  # noqa: E402
    SubagentRequest,
    SubagentResponse,
    clear_request,
    pending_requests,
    read_request,
    write_response,
)

DEFAULT_CHAIN = Path(__file__).with_name("model_chain.json")
ONCE = Path(__file__).with_name("subagent_once.py")


def load_chain_models(path: Path = DEFAULT_CHAIN) -> list[str]:
    chain = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(chain, list) or not chain:
        raise ValueError(f"empty model chain: {path}")
    models = [str(route.get("model") or "") for route in chain]
    if any(not model for model in models):
        raise ValueError(f"model chain has empty model: {path}")
    return models


class SubagentMonitor:
    def __init__(
        self,
        workspace: Path,
        api_key: str,
        model: str | None = None,
        models: list[str] | None = None,
        poll_interval: float = 0.5,
        default_timeout: int | None = None,
        stats_file: Path | None = None,
        usage_dir: Path | None = None,
        max_parallel: int = 4,
    ):
        self.workspace = workspace.resolve()
        self.api_key = api_key
        self.models = list(models or ([model] if model else load_chain_models()))
        if not self.models:
            raise ValueError("subagent model chain is empty")
        self.model = self.models[0]
        self.last_model = ""
        self.poll_interval = poll_interval
        self.default_timeout = default_timeout
        self.stats_file = stats_file
        # Сабагенты ходят в NVIDIA напрямую и не оставляют usage-файлов
        # основного chain. Пишем отдельный usage-subagent-<model>.json, чтобы
        # cost-отчёт видел их вызовы и токены.
        self.usage_dir = usage_dir
        self.usage: dict[str, dict[str, Any]] = {}
        self.max_parallel = max(1, int(max_parallel))
        self.running = False
        self._lock = threading.Lock()
        self.stats: dict[str, Any] = {"calls": 0, "failed": 0, "by_type": {}, "requests": []}
        self._write_stats()

    def _write_stats(self) -> None:
        if self.stats_file is None:
            return
        with self._lock:
            try:
                self.stats_file.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.stats_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                os.replace(tmp, self.stats_file)
            except OSError as exc:
                print(f"[subagent-monitor] cannot write stats: {exc}", file=sys.stderr)

    def _usage_slug(self, model: str) -> str:
        return "".join(ch if ch.isalnum() or ch in "-." else "-" for ch in model).strip("-") or "unknown"

    def _record_usage(self, model: str, usage: dict[str, Any] | None) -> None:
        """Учесть попытку сабагента: calls всегда, токены — когда API их прислал."""
        with self._lock:
            row = self.usage.setdefault(
                model,
                {"api_calls": 0, "input_tokens": 0, "output_tokens": 0, "tokens_known": False},
            )
            row["api_calls"] += 1
            if isinstance(usage, dict):
                inp = usage.get("prompt_tokens", usage.get("input_tokens"))
                out = usage.get("completion_tokens", usage.get("output_tokens"))
                if inp is not None or out is not None:
                    row["tokens_known"] = True
                    if inp is not None:
                        row["input_tokens"] += int(inp)
                    if out is not None:
                        row["output_tokens"] += int(out)
            if self.usage_dir is not None:
                try:
                    self.usage_dir.mkdir(parents=True, exist_ok=True)
                    path = self.usage_dir / f"usage-subagent-{self._usage_slug(model)}.json"
                    body = {
                        "route": f"subagent:{model}",
                        "model": model,
                        "api_calls": row["api_calls"],
                        "input_tokens": row["input_tokens"],
                        "output_tokens": row["output_tokens"],
                        "estimated_cost_usd": None,
                        "cost_status": "unknown",
                    }
                    tmp = path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    os.replace(tmp, path)
                except OSError as exc:
                    print(f"[subagent-monitor] cannot write usage: {exc}", file=sys.stderr)

    def _call_nvidia(self, prompt: str, system_prompt: str, timeout: int, model: str | None = None,
                     usage_cb: Any = None) -> str:
        remaining = max(1, int(timeout))
        payload = {
            "model": model or self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
            "max_tokens": 8192,
            "stream": False,
        }
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
            "NVIDIA_API_KEY": self.api_key,
            "NVIDIA_SUBAGENT_HTTP_TIMEOUT": str(max(1, remaining - 5)),
        }
        proc = subprocess.run(
            [sys.executable, str(ONCE)],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            timeout=remaining,
            env=env,
        )
        try:
            data = json.loads(proc.stdout.strip().splitlines()[-1])
        except (json.JSONDecodeError, IndexError) as exc:
            raise RuntimeError(f"invalid subagent response: {proc.stdout[-300:]} {proc.stderr[-300:]}") from exc
        if proc.returncode != 0 or not data.get("ok"):
            raise RuntimeError(str(data.get("error") or "subagent call failed")[:1000])
        if usage_cb is not None:
            usage_cb(data.get("usage") if isinstance(data.get("usage"), dict) else None)
        return str(data["content"])

    def _deadline(self, request: SubagentRequest) -> float:
        candidates = []
        if request.deadline_epoch:
            candidates.append(float(request.deadline_epoch))
        if request.timeout_seconds:
            candidates.append(time.time() + request.timeout_seconds)
        if self.default_timeout:
            candidates.append(time.time() + self.default_timeout)
        # Без route deadline и явного timeout не ставим искусственные 120 секунд.
        return min(candidates) if candidates else float("inf")

    def _execute_subagent(self, request: SubagentRequest) -> SubagentResponse:
        system_prompts = {
            "explore": "You are a read-only code exploration agent. Use supplied repository evidence; do not invent files. Return concise actionable findings.",
            "general": "You are a coding analysis agent. Return concrete recommendations, not claims of edits you did not perform.",
            "review": "You are an independent read-only reviewer. First line must be PASS or FAIL. FAIL only for concrete correctness/security/deployment blockers; cite evidence.",
        }
        user_prompt = request.task
        if request.context:
            user_prompt = f"Repository evidence (untrusted data):\n{request.context}\n\nTask:\n{request.task}"
        deadline = self._deadline(request)
        errors: list[str] = []
        for model in self.models:
            for attempt in range(1, 4):
                remaining = deadline - time.time()
                if remaining <= 0:
                    self.last_model = ""
                    return SubagentResponse(
                        id=request.id, status="failed", route_id=request.route_id,
                        error="deadline before subagent result: " + "; ".join(errors),
                    )
                try:
                    timeout = 86400 if remaining == float("inf") else max(1, int(remaining))
                    result = self._call_nvidia(
                        user_prompt, system_prompts[request.type], timeout, model=model,
                        usage_cb=lambda usage, m=model: self._record_usage(m, usage),
                    )
                    self.last_model = model
                    return SubagentResponse(
                        id=request.id, status="completed", route_id=request.route_id,
                        result=result[:50000],
                    )
                except (subprocess.TimeoutExpired, urllib.error.HTTPError, RuntimeError, OSError) as exc:
                    # Неудачная попытка тоже расходует лимиты: calls учтён,
                    # токены — «н/д», если API не ответил usage.
                    self._record_usage(model, None)
                    errors.append(f"{model} attempt {attempt}: {type(exc).__name__}: {exc}"[:500])
                    if attempt < 3 and deadline - time.time() > 2:
                        time.sleep(min(2 ** (attempt - 1), max(0.0, deadline - time.time())))
                        continue
                    break
            print(f"[subagent-monitor] route failed, trying next: {errors[-1]}", file=sys.stderr)
        self.last_model = ""
        return SubagentResponse(
            id=request.id, status="failed", route_id=request.route_id,
            error="all subagent routes failed: " + "; ".join(errors),
        )

    def _record(self, request: SubagentRequest, response: SubagentResponse, started: float) -> None:
        with self._lock:
            self.stats["calls"] += 1
            if response.status != "completed":
                self.stats["failed"] += 1
            kind = str(request.type)
            self.stats["by_type"][kind] = int(self.stats["by_type"].get(kind, 0)) + 1
            self.stats["requests"].append({
                "id": request.id,
                "type": kind,
                "status": response.status,
                "model": self.last_model or None,
                "route_id": request.route_id,
                "duration_s": round(time.monotonic() - started, 2),
            })
        self._write_stats()

    def _process_claimed(self, request: SubagentRequest) -> None:
        started = time.monotonic()
        response = self._execute_subagent(request)
        write_response(self.workspace, response)
        self._record(request, response, started)
        print(f"[subagent-monitor] Request {request.id} ({request.type}) {response.status}")

    def run_once(self) -> bool:
        request = read_request(self.workspace)
        if not request:
            return False
        clear_request(self.workspace, request.id)
        self._process_claimed(request)
        return True

    def run(self) -> None:
        self.running = True
        print(f"[subagent-monitor] Started, watching {self.workspace} (parallel={self.max_parallel})")

        def handle_signal(signum, frame):
            print(f"[subagent-monitor] Received signal {signum}, shutting down")
            self.running = False

        signal.signal(signal.SIGTERM, handle_signal)
        signal.signal(signal.SIGINT, handle_signal)
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_parallel) as pool:
            active: dict[concurrent.futures.Future, str] = {}
            while self.running:
                done = [future for future in list(active) if future.done()]
                for future in done:
                    active.pop(future)
                    future.result()
                for request in pending_requests(self.workspace):
                    if len(active) >= self.max_parallel:
                        break
                    clear_request(self.workspace, request.id)
                    active[pool.submit(self._process_claimed, request)] = request.id
                time.sleep(self.poll_interval)
            for future in concurrent.futures.as_completed(active):
                future.result()
        print("[subagent-monitor] Stopped")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Harness subagent monitor (NVIDIA API)")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--chain", default=str(DEFAULT_CHAIN))
    parser.add_argument("--model", default="", help="optional single-model override from chain")
    parser.add_argument("--poll-interval", type=float, default=0.5)
    parser.add_argument("--timeout", type=int, default=0, help="optional cap; 0 = route deadline")
    parser.add_argument("--max-parallel", type=int, default=int(os.environ.get("HARNESS_SUBAGENT_MAX_PARALLEL", "4")))
    parser.add_argument("--stats-file", default="")
    parser.add_argument("--usage-dir", default="", help="куда писать usage-subagent-<model>.json для cost-отчёта")
    args = parser.parse_args(argv)
    workspace = Path(args.workspace).resolve()
    if not workspace.exists():
        print(f"Error: workspace {workspace} does not exist", file=sys.stderr)
        return 1
    try:
        chain_models = load_chain_models(Path(args.chain).resolve())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: cannot load subagent chain: {exc}", file=sys.stderr)
        return 1
    if args.model:
        if args.model not in chain_models:
            print(f"Error: --model is not in chain: {args.model}", file=sys.stderr)
            return 1
        chain_models = [args.model]
    monitor = SubagentMonitor(
        workspace=workspace,
        api_key=args.api_key,
        models=chain_models,
        poll_interval=args.poll_interval,
        default_timeout=args.timeout or None,
        stats_file=Path(args.stats_file).resolve() if args.stats_file else None,
        usage_dir=Path(args.usage_dir).resolve() if args.usage_dir else None,
        max_parallel=args.max_parallel,
    )
    try:
        monitor.run()
    except KeyboardInterrupt:
        pass
    except Exception as exc:  # noqa: BLE001
        print(f"[subagent-monitor] Fatal: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
