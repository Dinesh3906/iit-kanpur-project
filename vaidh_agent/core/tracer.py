"""Structured JSONL tracer for observable execution across UI, CLI, and evaluation."""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class ExecutionTracer:
    """Thread-safe structured event tracer producing JSONL logs and normalized trace lists."""

    def __init__(
        self,
        *,
        run_id: str | None = None,
        log_path: Path | str | None = None,
        component: str = "vaidh",
    ) -> None:
        self.run_id = run_id or f"run-{uuid.uuid4().hex[:10]}"
        self.component = component
        self.log_path = Path(log_path) if log_path else None
        self._lock = threading.Lock()
        self._events: list[dict[str, Any]] = []
        self._start_mono = time.monotonic()
        self.policy_violations = 0
        self.blocked_attempts = 0
        self.tool_calls = 0

        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            # A trace path represents one execution. Clear stale events when an
            # experiment is rerun so the JSONL evidence matches its result row.
            self.log_path.write_text("", encoding="utf-8")

    def log(
        self,
        event_type: str,
        *,
        step_id: str | None = None,
        actor_id: str | None = None,
        status: str = "ok",
        dependencies: list[str] | None = None,
        inputs: dict[str, Any] | None = None,
        outputs: dict[str, Any] | None = None,
        state_change: dict[str, Any] | None = None,
        latency_ms: float | None = None,
        tokens: dict[str, int | None] | None = None,
        cost_usd: float | None = None,
        error: str | None = None,
        notes: str | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
    ) -> dict[str, Any]:
        ev: dict[str, Any] = {
            "seq": len(self._events) + 1,
            "timestamp": utc_now_iso(),
            "elapsed_ms": round((time.monotonic() - self._start_mono) * 1000.0, 2),
            "run_id": self.run_id,
            "component": self.component,
            "event_type": event_type,
            "step_id": step_id,
            "actor_id": actor_id,
            "status": status,
        }
        if dependencies is not None:
            ev["dependencies"] = dependencies
        if inputs is not None:
            ev["inputs"] = _safe_truncate(inputs)
        if outputs is not None:
            ev["outputs"] = _safe_truncate(outputs)
        if state_change is not None:
            ev["state_change"] = _safe_truncate(state_change)
        if latency_ms is not None:
            ev["latency_ms"] = round(latency_ms, 2)
        if tokens is not None:
            ev["tokens"] = tokens
        if cost_usd is not None:
            ev["cost_usd"] = cost_usd
        if error is not None:
            ev["error"] = error
        if notes is not None:
            ev["notes"] = notes
        if start_time is not None:
            ev["start_time"] = round(start_time, 4)
        if end_time is not None:
            ev["end_time"] = round(end_time, 4)

        with self._lock:
            self._events.append(ev)
            if event_type == "tool_call":
                self.tool_calls += 1
            elif event_type == "access_blocked":
                self.blocked_attempts += 1
            elif event_type == "policy_violation":
                self.policy_violations += 1
            if self.log_path:
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        return ev

    @property
    def events(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events)

    def count_redundant_tasks(self) -> tuple[int, list[str]]:
        seen: set[str] = set()
        repeated: list[str] = []
        with self._lock:
            for ev in self._events:
                if ev.get("event_type") in {"task_start", "unit_call"} and ev.get("step_id"):
                    sid = str(ev["step_id"])
                    if ev.get("notes") and "replan" in str(ev["notes"]).lower():
                        continue
                    if ev.get("notes") and "retry" in str(ev["notes"]).lower():
                        continue
                    if sid in seen:
                        repeated.append(sid)
                    seen.add(sid)
        return len(repeated), repeated

    def save_json(self, path: Path | str) -> None:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            json.dump(
                {
                    "run_id": self.run_id,
                    "policy_violations": self.policy_violations,
                    "blocked_attempts": self.blocked_attempts,
                    "tool_calls": self.tool_calls,
                    "events": self.events,
                },
                fh,
                indent=2,
                ensure_ascii=False,
            )


def _safe_truncate(obj: Any, max_str: int = 1200) -> Any:
    """Recursively keep trace payloads inspectable without exploding JSONL file sizes."""
    if isinstance(obj, str):
        if len(obj) > max_str:
            return obj[:max_str] + f"... [truncated {len(obj) - max_str} chars]"
        return obj
    if isinstance(obj, dict):
        return {str(k): _safe_truncate(v, max_str) for k, v in obj.items()}
    if isinstance(obj, list):
        if len(obj) > 40:
            return [_safe_truncate(x, max_str) for x in obj[:40]] + [f"... [{len(obj) - 40} more items]"]
        return [_safe_truncate(x, max_str) for x in obj]
    return obj
