# SPDX-License-Identifier: GPL-3.0-only
"""Strict newline-delimited JSON protocol between 02os-setup and 02os-setup-helper."""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

VALID_COMMANDS = frozenset({
    "probe",
    "preflight_resize",
    "validate_plan",
    "install",
    "dry_run",
})

VALID_EVENTS = frozenset({"stage", "log", "result"})

VALID_STAGES = (
    "prepare",
    "base",
    "desktop",
    "bootloader",
    "verify",
    "complete",
)

STAGE_LABELS = {
    "prepare": "Prepare disks",
    "base": "Base system",
    "desktop": "Desktop & apps",
    "bootloader": "Bootloader & splash",
    "verify": "Verify installation",
    "complete": "Complete",
}


class ProtocolError(ValueError):
    """Raised when an IPC request or event violates the line-JSON schema."""


def encode_request(command: str, payload: dict[str, Any] | None = None) -> str:
    """Serialize a client command as a single-line JSON string (with trailing LF)."""
    if command not in VALID_COMMANDS:
        raise ProtocolError(f"Unsupported IPC command: {command!r}")
    if payload is not None and not isinstance(payload, dict):
        raise ProtocolError("IPC request payload must be a JSON object")
    frame = {"command": command, "payload": payload or {}}
    return json.dumps(frame, separators=(",", ":"), ensure_ascii=False) + "\n"


def decode_request(raw_line: str) -> tuple[str, dict[str, Any]]:
    """Parse and validate a single newline-delimited JSON command frame."""
    line = raw_line.strip()
    if not line:
        raise ProtocolError("Empty IPC request line")
    try:
        obj = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ProtocolError(f"Malformed IPC JSON request: {exc}") from exc
    if not isinstance(obj, dict):
        raise ProtocolError("IPC request must be a JSON object")
    command = obj.get("command")
    if not isinstance(command, str) or command not in VALID_COMMANDS:
        raise ProtocolError(f"Invalid IPC command: {command!r}")
    payload = obj.get("payload", {})
    if not isinstance(payload, dict):
        raise ProtocolError("IPC payload must be a JSON object")
    return command, payload


def make_stage_event(stage: str, percent: int | float, message: str) -> dict[str, Any]:
    """Create a validated stage progress event."""
    if stage not in VALID_STAGES:
        raise ProtocolError(f"Invalid install stage: {stage!r}")
    clamped = max(0, min(100, int(round(percent))))
    return {
        "event": "stage",
        "stage": stage,
        "percent": clamped,
        "message": str(message),
    }


def make_log_event(line: str, stream: str = "stdout") -> dict[str, Any]:
    """Create a validated log line event."""
    if stream not in ("stdout", "stderr"):
        raise ProtocolError(f"Invalid log stream: {stream!r}")
    return {
        "event": "log",
        "stream": stream,
        "line": str(line).rstrip("\r\n"),
    }


def make_result_event(
    ok: bool,
    data: dict[str, Any] | None = None,
    error: str = "",
) -> dict[str, Any]:
    """Create a validated terminal result event."""
    return {
        "event": "result",
        "ok": bool(ok),
        "data": data if isinstance(data, dict) else {},
        "error": str(error or ""),
    }


def encode_event(event: dict[str, Any]) -> str:
    """Serialize and validate an event frame as single-line JSON."""
    kind = event.get("event")
    if kind not in VALID_EVENTS:
        raise ProtocolError(f"Invalid IPC event type: {kind!r}")
    return json.dumps(event, separators=(",", ":"), ensure_ascii=False) + "\n"


def decode_event(raw_line: str) -> dict[str, Any]:
    """Parse and validate a single newline-delimited JSON event frame."""
    line = raw_line.strip()
    if not line:
        raise ProtocolError("Empty IPC event line")
    try:
        obj = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ProtocolError(f"Malformed IPC JSON event: {exc}") from exc
    if not isinstance(obj, dict):
        raise ProtocolError("IPC event must be a JSON object")
    kind = obj.get("event")
    if kind not in VALID_EVENTS:
        raise ProtocolError(f"Unsupported IPC event: {kind!r}")
    if kind == "stage":
        if obj.get("stage") not in VALID_STAGES:
            raise ProtocolError(f"Unsupported stage: {obj.get('stage')!r}")
        pct = obj.get("percent")
        if not isinstance(pct, (int, float)) or not (0 <= pct <= 100):
            raise ProtocolError(f"Stage percent out of range: {pct!r}")
        obj.setdefault("message", "")
    elif kind == "log":
        if obj.get("stream") not in ("stdout", "stderr"):
            raise ProtocolError(f"Invalid stream: {obj.get('stream')!r}")
        obj.setdefault("line", "")
    elif kind == "result":
        if not isinstance(obj.get("ok"), bool):
            raise ProtocolError("Result event requires boolean 'ok'")
        if not isinstance(obj.get("data", {}), dict):
            raise ProtocolError("Result event 'data' must be an object")
        obj.setdefault("data", {})
        obj.setdefault("error", "")
    return obj


def emit_event(event: dict[str, Any], stream: TextIO | None = None) -> None:
    """Write and immediately flush a JSON event frame."""
    out = stream if stream is not None else sys.stdout
    out.write(encode_event(event))
    out.flush()
