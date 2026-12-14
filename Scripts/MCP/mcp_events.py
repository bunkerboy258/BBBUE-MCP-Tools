"""Short-lived, redacted MCP activity events for the local dashboard."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import re
import secrets
import threading


_KINDS = {
    "start", "complete", "queued", "blocked", "error",
    "step_start", "step_complete", "step_blocked", "step_error",
    "batch_start", "batch_complete", "batch_blocked", "batch_error",
}
_SAFE_CODE = re.compile(r"^[A-Z0-9_]{1,48}$")
_SAFE_NAME = re.compile(r"[^A-Za-z0-9_.:-]+")
_SAFE_PROJECT = re.compile(r"^[A-Za-z0-9_-]{1,48}$")


class McpEventJournal:
    """One bounded event source shared by the MCP service's project gateways."""

    def __init__(self, capacity: int = 2000):
        if type(capacity) is not int or capacity < 1:
            raise ValueError("EVENT_CAPACITY")
        self.capacity = capacity
        self.epoch = secrets.token_hex(8)
        self.sequence = 0
        self.events = deque(maxlen=capacity)
        self.changed = threading.Condition(threading.RLock())

    @staticmethod
    def _text(value, limit):
        value = " ".join(str(value or "").split())
        return value[:limit]

    def append(self, *, project, source, task, tool, kind, code=None,
               duration_ms=None, batch=None, step=None):
        if kind not in _KINDS:
            kind = "error"
            code = "EVENT_KIND_INVALID"
        name = _SAFE_NAME.sub("_", self._text(tool, 80)).strip("_.:-") or "unknown"
        project_value = str(project or "")
        if not _SAFE_PROJECT.fullmatch(project_value):
            project_value = re.split(r"[/\\]+", project_value.rstrip("/\\"))[-1]
            project_value = _SAFE_NAME.sub("_", project_value).strip("_.:-")[:48] or "project"
        safe_code = str(code) if code is not None else None
        if safe_code is not None and not _SAFE_CODE.fullmatch(safe_code):
            safe_code = "OPERATION_FAILED"
        duration = None
        if type(duration_ms) in {int, float}:
            duration = max(0, min(86_400_000, int(duration_ms)))
        step_value = None
        if isinstance(step, tuple) and len(step) == 2 and all(type(x) is int and x >= 0 for x in step):
            step_value = {"index": step[0], "total": step[1]}
        elif isinstance(step, int) and step >= 0:
            step_value = {"index": step, "total": None}
        with self.changed:
            self.sequence += 1
            event = {
                "seq": self.sequence,
                "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "project": project_value,
                "source": source if source in {"ai", "panel"} else "system",
                "task": self._text(task, 20),
                "tool": name,
                "kind": kind,
            }
            if safe_code:
                event["code"] = safe_code
            if duration is not None:
                event["duration_ms"] = duration
            if isinstance(batch, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", batch):
                event["batch"] = batch
            if step_value is not None:
                event["step"] = step_value
            self.events.append(event)
            self.changed.notify_all()
            return dict(event)

    def read(self, after: int = 0, limit: int = 100, include_system: bool = False, project: str | None = None) -> dict:
        if type(after) is not int or after < 0:
            raise ValueError("EVENT_CURSOR")
        if type(limit) is not int or limit < 1:
            raise ValueError("EVENT_LIMIT")
        limit = min(limit, 500)
        with self.changed:
            first = self.events[0]["seq"] if self.events else self.sequence + 1
            gap = after > 0 and after < first - 1
            rows = [dict(row) for row in self.events
                    if row["seq"] > after
                    and (include_system or row["source"] != "system")
                    and (project is None or row["project"] == project)]
            if len(rows) > limit:
                gap = True
                rows = rows[-limit:]
            return {
                "schema": "ue-mcp-events/v1",
                "epoch": self.epoch,
                "cursor": self.sequence,
                "gap": gap,
                "events": rows,
            }
