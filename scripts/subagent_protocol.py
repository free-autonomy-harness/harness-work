#!/usr/bin/env python3
"""Harness subagent protocol: schema and utilities for Hermes↔Harness subagent communication.

Hermes writes requests to `harness-subagent-request.json` in workspace.
Harness monitor picks them up, executes OpenCode subagents, writes responses.
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Literal, Optional

REQUEST_FILE = "harness-subagent-request.json"
RESPONSE_FILE = "harness-subagent-response.json"


# --- Strict schema validation ---

def validate_request(d: dict) -> None:
    """Validate SubagentRequest schema. Raises ValueError on invalid data."""
    required = {"id": str, "type": str, "task": str}
    for field, typ in required.items():
        if field not in d:
            raise ValueError(f"Missing required field: {field}")
        if not isinstance(d[field], typ):
            raise ValueError(f"Field '{field}' must be {typ.__name__}, got {type(d[field]).__name__}")
    
    if d["type"] not in ("explore", "general"):
        raise ValueError(f"Invalid type: {d['type']}. Must be 'explore' or 'general'")
    
    if "context" in d and not isinstance(d["context"], str):
        raise ValueError("Field 'context' must be string")
    
    if "timeout_seconds" in d:
        if not isinstance(d["timeout_seconds"], int) or d["timeout_seconds"] <= 0:
            raise ValueError("Field 'timeout_seconds' must be positive int")


def validate_response(d: dict) -> None:
    """Validate SubagentResponse schema. Raises ValueError on invalid data."""
    required = {"id": str, "status": str}
    for field, typ in required.items():
        if field not in d:
            raise ValueError(f"Missing required field: {field}")
        if not isinstance(d[field], typ):
            raise ValueError(f"Field '{field}' must be {typ.__name__}, got {type(d[field]).__name__}")
    
    if d["status"] not in ("completed", "failed"):
        raise ValueError(f"Invalid status: {d['status']}. Must be 'completed' or 'failed'")
    
    if "result" in d and not isinstance(d["result"], str):
        raise ValueError("Field 'result' must be string")
    
    if "error" in d and d["error"] is not None and not isinstance(d["error"], str):
        raise ValueError("Field 'error' must be string or null")


@dataclass
class SubagentRequest:
    id: str
    type: Literal["explore", "general"]
    task: str
    context: str = ""
    timeout_seconds: int = 120

    @staticmethod
    def create(type_: Literal["explore", "general"], task: str, context: str = "", timeout_seconds: int = 120) -> "SubagentRequest":
        return SubagentRequest(
            id=f"req-{uuid.uuid4().hex[:8]}",
            type=type_,
            task=task,
            context=context,
            timeout_seconds=timeout_seconds,
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)


@dataclass
class SubagentResponse:
    id: str
    status: Literal["completed", "failed"]
    result: str = ""
    error: Optional[str] = None

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @staticmethod
    def from_json(data: str) -> "SubagentResponse":
        d = json.loads(data)
        return SubagentResponse(
            id=d["id"],
            status=d["status"],
            result=d.get("result", ""),
            error=d.get("error"),
        )


def _validate_request(d: dict[str, Any]) -> SubagentRequest:
    """Validate request schema strictly."""
    required_fields = {"id", "type", "task"}
    missing = required_fields - set(d.keys())
    if missing:
        raise ValueError(f"Missing required fields: {missing}")

    # Validate type
    req_type = d.get("type")
    if req_type not in ("explore", "general"):
        raise ValueError(f"Invalid type: {req_type!r}, must be 'explore' or 'general'")

    # Validate timeout_seconds
    timeout = d.get("timeout_seconds", 120)
    if not isinstance(timeout, int) or timeout <= 0:
        raise ValueError(f"timeout_seconds must be positive int, got {timeout!r}")

    # Validate task is non-empty string
    task = d.get("task")
    if not isinstance(task, str) or not task.strip():
        raise ValueError("task must be non-empty string")

    # Validate context is string
    context = d.get("context", "")
    if not isinstance(context, str):
        raise ValueError("context must be string")

    return SubagentRequest(
        id=d["id"],
        type=req_type,
        task=task,
        context=context,
        timeout_seconds=timeout,
    )


def _validate_response(d: dict[str, Any]) -> SubagentResponse:
    """Validate response schema strictly."""
    required_fields = {"id", "status"}
    missing = required_fields - set(d.keys())
    if missing:
        raise ValueError(f"Missing required fields: {missing}")

    status = d.get("status")
    if status not in ("completed", "failed"):
        raise ValueError(f"Invalid status: {status!r}, must be 'completed' or 'failed'")

    result = d.get("result", "")
    if not isinstance(result, str):
        raise ValueError("result must be string")

    error = d.get("error")
    if error is not None and not isinstance(error, str):
        raise ValueError("error must be string or null")

    return SubagentResponse(
        id=d["id"],
        status=status,
        result=result,
        error=error,
    )


def write_request(workspace: Path, request: SubagentRequest) -> None:
    """Hermes calls this to submit a subagent request."""
    (workspace / REQUEST_FILE).write_text(request.to_json() + "\n", encoding="utf-8")


def read_request(workspace: Path) -> Optional[SubagentRequest]:
    """Monitor reads this to get the next request."""
    path = workspace / REQUEST_FILE
    if not path.exists():
        return None
    try:
        data = path.read_text(encoding="utf-8").strip()
        if not data:
            return None
        d = json.loads(data)
        return _validate_request(d)
    except (json.JSONDecodeError, TypeError, KeyError, ValueError) as e:
        print(f"[subagent-protocol] Invalid request: {e}", file=os.sys.stderr)
        return None


def write_response(workspace: Path, response: SubagentResponse) -> None:
    """Monitor writes response here."""
    (workspace / RESPONSE_FILE).write_text(response.to_json() + "\n", encoding="utf-8")


def read_response(workspace: Path) -> Optional[SubagentResponse]:
    """Hermes reads response from here."""
    path = workspace / RESPONSE_FILE
    if not path.exists():
        return None
    try:
        data = path.read_text(encoding="utf-8").strip()
        if not data:
            return None
        return _validate_response(json.loads(data))
    except (json.JSONDecodeError, TypeError, KeyError, ValueError) as e:
        print(f"[subagent-protocol] Invalid response: {e}", file=os.sys.stderr)
        return None


def clear_request(workspace: Path) -> None:
    """Monitor clears request after picking it up."""
    (workspace / REQUEST_FILE).unlink(missing_ok=True)


def clear_response(workspace: Path) -> None:
    """Hermes clears response after reading."""
    (workspace / RESPONSE_FILE).unlink(missing_ok=True)


# --- Helper for Hermes (can be imported in prompt-generated code) ---

SUBAGENT_HELPER_PY = '''
import json
import os
import sys
from pathlib import Path

WORKSPACE = Path(os.environ.get("HARNESS_WORKSPACE", "/workspace"))
REQUEST_FILE = WORKSPACE / "harness-subagent-request.json"
RESPONSE_FILE = WORKSPACE / "harness-subagent-response.json"

def call_subagent(type_: str, task: str, context: str = "", timeout: int = 120) -> dict:
    """Call a harness subagent and wait for response.
    
    Usage from Hermes:
        result = call_subagent("explore", "Find all React components", "Need to refactor ChatWindow")
        print(result["result"])
    """
    import uuid
    req_id = f"req-{uuid.uuid4().hex[:8]}"
    request = {
        "id": req_id,
        "type": type_,
        "task": task,
        "context": context,
        "timeout_seconds": timeout,
    }
    REQUEST_FILE.write_text(json.dumps(request) + "\\n")
    
    # Wait for response (polling)
    import time
    for _ in range(timeout * 2):  # poll every 0.5s
        if RESPONSE_FILE.exists():
            response = json.loads(RESPONSE_FILE.read_text())
            RESPONSE_FILE.unlink(missing_ok=True)
            return response
        time.sleep(0.5)
    
    return {"id": req_id, "status": "failed", "error": "timeout waiting for subagent response"}
'''


if __name__ == "__main__":
    # Demo
    req = SubagentRequest.create("explore", "Find all .tsx files", "Refactoring task")
    print("Request:", req.to_json())
    resp = SubagentResponse(id=req.id, status="completed", result="Found 5 files: ...")
    print("Response:", resp.to_json())
