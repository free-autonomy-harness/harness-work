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
        return SubagentRequest(**d)
    except (json.JSONDecodeError, TypeError, KeyError):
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
        return SubagentResponse.from_json(data)
    except (json.JSONDecodeError, TypeError, KeyError):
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