#!/usr/bin/env python3
"""Atomic Hermes↔Harness subagent queue with route/deadline isolation."""
from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, Optional

QUEUE_DIR = ".harness-subagents"
ID_PATTERN = re.compile(r"req-[A-Za-z0-9-]{1,64}")


@dataclass
class SubagentRequest:
    id: str
    type: Literal["explore", "general", "review"]
    task: str
    context: str = ""
    timeout_seconds: int | None = None
    route_id: str = ""
    deadline_epoch: float | None = None

    @staticmethod
    def create(
        type_: Literal["explore", "general", "review"],
        task: str,
        context: str = "",
        timeout_seconds: int | None = None,
        route_id: str = "",
        deadline_epoch: float | None = None,
    ) -> "SubagentRequest":
        return SubagentRequest(
            id=f"req-{uuid.uuid4().hex[:12]}",
            type=type_,
            task=task,
            context=context,
            timeout_seconds=timeout_seconds,
            route_id=route_id,
            deadline_epoch=deadline_epoch,
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)


@dataclass
class SubagentResponse:
    id: str
    status: Literal["completed", "failed"]
    result: str = ""
    error: Optional[str] = None
    route_id: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @staticmethod
    def from_json(data: str) -> "SubagentResponse":
        d = json.loads(data)
        return SubagentResponse(
            id=d["id"], status=d["status"], result=d.get("result", ""),
            error=d.get("error"), route_id=d.get("route_id", ""),
        )


def _validate_id(value: str) -> str:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ValueError(f"invalid subagent request id: {value!r}")
    return value


def _validate_request(d: dict) -> SubagentRequest:
    if not isinstance(d, dict):
        raise ValueError("request must be object")
    for field in ("id", "type", "task"):
        if field not in d:
            raise ValueError(f"Missing required field: {field}")
    _validate_id(d["id"])
    if d["type"] not in ("explore", "general", "review"):
        raise ValueError("Invalid type: explore, general or review required")
    if not isinstance(d["task"], str) or not d["task"].strip():
        raise ValueError("task must be non-empty string")
    context = d.get("context", "")
    if not isinstance(context, str):
        raise ValueError("context must be string")
    timeout = d.get("timeout_seconds")
    if timeout is not None and (not isinstance(timeout, int) or timeout <= 0):
        raise ValueError("Field 'timeout_seconds' must be positive int or null")
    deadline = d.get("deadline_epoch")
    if deadline is not None and not isinstance(deadline, (int, float)):
        raise ValueError("deadline_epoch must be number or null")
    return SubagentRequest(
        id=d["id"], type=d["type"], task=d["task"], context=context,
        timeout_seconds=timeout, route_id=str(d.get("route_id") or ""),
        deadline_epoch=deadline,
    )


def _validate_response(d: dict) -> SubagentResponse:
    if not isinstance(d, dict):
        raise ValueError("response must be object")
    for field in ("id", "status"):
        if field not in d:
            raise ValueError(f"Missing required field: {field}")
    _validate_id(d["id"])
    if d["status"] not in ("completed", "failed"):
        raise ValueError("Invalid status: completed or failed required")
    result = d.get("result", "")
    error = d.get("error")
    if not isinstance(result, str) or (error is not None and not isinstance(error, str)):
        raise ValueError("invalid response result/error")
    return SubagentResponse(
        id=d["id"], status=d["status"], result=result, error=error,
        route_id=str(d.get("route_id") or ""),
    )


def validate_request(d: dict) -> None:
    """Public compatibility wrapper used by tools/tests."""
    _validate_request(d)


def validate_response(d: dict) -> None:
    _validate_response(d)


def _queue(workspace: Path) -> Path:
    return workspace / QUEUE_DIR


def _atomic_json(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(payload + "\n", encoding="utf-8")
    os.replace(tmp, path)


def write_request(workspace: Path, request: SubagentRequest) -> None:
    _validate_id(request.id)
    _atomic_json(_queue(workspace) / request.id / "request.json", request.to_json())


def pending_requests(workspace: Path) -> list[SubagentRequest]:
    root = _queue(workspace)
    if not root.exists():
        return []
    requests = []
    for path in sorted(root.glob("req-*/request.json")):
        try:
            requests.append(_validate_request(json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, json.JSONDecodeError, ValueError):
            continue
    return requests


def read_request(workspace: Path, request_id: str = "") -> Optional[SubagentRequest]:
    if request_id:
        path = _queue(workspace) / _validate_id(request_id) / "request.json"
        if not path.exists():
            return None
        try:
            return _validate_request(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, ValueError):
            return None
    pending = pending_requests(workspace)
    return pending[0] if pending else None


def write_response(workspace: Path, response: SubagentResponse) -> None:
    _validate_id(response.id)
    _atomic_json(_queue(workspace) / response.id / "response.json", response.to_json())


def read_response(workspace: Path, request_id: str = "") -> Optional[SubagentResponse]:
    paths = (
        [_queue(workspace) / _validate_id(request_id) / "response.json"]
        if request_id else sorted(_queue(workspace).glob("req-*/response.json"))
    )
    for path in reversed(paths):
        if not path.exists():
            continue
        try:
            return _validate_response(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, ValueError):
            continue
    return None


def clear_request(workspace: Path, request_id: str = "") -> None:
    if request_id:
        (_queue(workspace) / _validate_id(request_id) / "request.json").unlink(missing_ok=True)
        return
    request = read_request(workspace)
    if request:
        clear_request(workspace, request.id)


def clear_response(workspace: Path, request_id: str = "") -> None:
    if request_id:
        (_queue(workspace) / _validate_id(request_id) / "response.json").unlink(missing_ok=True)
        return
    response = read_response(workspace)
    if response:
        clear_response(workspace, response.id)


SUBAGENT_HELPER_PY = r'''
import json, os, time, uuid
from pathlib import Path
WS = Path(os.environ.get("HARNESS_WORKSPACE", "/workspace"))
QUEUE = WS / ".harness-subagents"

def call_subagent(type_, task, context="", timeout=None):
    req_id = f"req-{uuid.uuid4().hex[:12]}"
    route_id = os.environ.get("HARNESS_ROUTE_ID", "")
    raw_deadline = os.environ.get("HARNESS_ROUTE_DEADLINE")
    deadline = float(raw_deadline) if raw_deadline else None
    if deadline and timeout is not None:
        deadline = min(deadline, time.time() + timeout)
    elif timeout is not None:
        deadline = time.time() + timeout
    folder = QUEUE / req_id
    folder.mkdir(parents=True, exist_ok=True)
    payload = {"id": req_id, "type": type_, "task": task, "context": context,
               "timeout_seconds": timeout, "route_id": route_id,
               "deadline_epoch": deadline}
    tmp = folder / "request.tmp"
    tmp.write_text(json.dumps(payload) + "\n")
    os.replace(tmp, folder / "request.json")
    response_path = folder / "response.json"
    while deadline is None or time.time() < deadline:
        if response_path.exists():
            response = json.loads(response_path.read_text())
            if response.get("id") == req_id and response.get("route_id", "") == route_id:
                response_path.unlink(missing_ok=True)
                return response
        time.sleep(0.5)
    return {"id": req_id, "route_id": route_id, "status": "failed",
            "error": "deadline waiting for subagent response"}
'''
