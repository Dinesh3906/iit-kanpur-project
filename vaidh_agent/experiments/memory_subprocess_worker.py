"""Helper subprocess worker for Task 2 cross-process memory restart verification."""

from __future__ import annotations

import json
import sys
from pathlib import Path

AGENT_ROOT = Path(__file__).resolve().parent.parent
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from core.permissions import PermissionManager
from engine.memory import PersistentMemoryStore


def main() -> None:
    db_path = Path(sys.argv[1])
    actor_id = sys.argv[2]
    strategy = sys.argv[3]
    query = sys.argv[4]

    perms = PermissionManager()
    actor = perms.get_actor(actor_id)
    store = PersistentMemoryStore(db_path, perms, strategy=strategy, database_url="")
    rows, blocked = store.list_all_for_actor(actor, include_superseded=False)
    ctx = store.build_context(actor, query, strategy_override=strategy)
    tombstones = store.list_tombstones()

    out = {
        "pid": __import__("os").getpid(),
        "actor_id": actor_id,
        "strategy": strategy,
        "active_memory_ids": [r["memory_id"] for r in rows],
        "blocked_memory_ids": blocked,
        "tombstoned_ids": [t["memory_id"] for t in tombstones],
        "context_text": ctx.context_text,
        "original_tokens": ctx.original_tokens,
        "compressed_tokens": ctx.compressed_tokens,
        "compression_ratio": ctx.compression_ratio,
        "dropped_count": ctx.dropped_count,
        "lessons_used": [l["lesson_id"] for l in ctx.lessons_used],
        "warnings": ctx.warnings,
    }
    print(json.dumps(out))


if __name__ == "__main__":
    main()
