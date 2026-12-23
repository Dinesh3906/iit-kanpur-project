"""Helper subprocess worker for Task 4 real OS process restart & idempotent reconciliation."""

from __future__ import annotations

import json
import sys
from pathlib import Path

AGENT_ROOT = Path(__file__).resolve().parent.parent
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from core.permissions import PermissionManager
from engine.actions import SandboxActionExecutor


def main() -> None:
    sandbox_db = Path(sys.argv[1])
    cursor_path = Path(sys.argv[2])
    payload = json.loads(sys.argv[3])
    approval_id = sys.argv[4]
    action_id = sys.argv[5]
    intent_id = sys.argv[6]

    perms = PermissionManager()
    dev = perms.get_actor("dev")
    cur = json.loads(cursor_path.read_text(encoding="utf-8"))
    sandbox = SandboxActionExecutor(sandbox_db, perms)
    res = sandbox.execute_calendar_reminder(
        actor=dev,
        action_id=action_id,
        intent_id=intent_id,
        matter="A",
        org="O1",
        payload=payload,
        approval_id=approval_id,
        current_doc_versions=cur["current_versions"],
    )
    snap = sandbox.snapshot()
    print(
        json.dumps(
            {
                "pid": __import__("os").getpid(),
                "reconcile_result": res,
                "total_committed_effects": snap["total_committed_effects"],
                "calendar_keys": sorted(snap["calendar"].keys()),
                "tasks_keys": sorted(snap["tasks"].keys()),
                "receipt_count": len(snap["receipts"]),
            }
        )
    )


if __name__ == "__main__":
    main()
