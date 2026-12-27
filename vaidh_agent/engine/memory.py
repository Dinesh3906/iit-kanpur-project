"""Task 2: Persistent version-aware memory, context engineering, and experiential lessons."""

from __future__ import annotations

import hashlib
import json
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from core.db import mark_schema_initialized, open_db_connection, resolve_database_url, schema_initialized

from core.llm_client import approx_tokens
from core.permissions import ActorContext, PermissionManager
from core.tracer import ExecutionTracer, utc_now_iso

MEMORY_STRATEGIES: tuple[str, ...] = (
    "recent_history_only",
    "full_uncompressed",
    "structured_summary",
    "proposed_selective_hierarchical",
)

# Source authority hierarchy: higher value wins over lower informal sources.
SOURCE_AUTHORITY: dict[str, int] = {
    "court_order": 100,
    "court_notice": 95,
    "legal_source": 90,
    "response_v2": 75,
    "response_v1": 65,
    "petition": 65,
    "transcript": 60,
    "meeting": 60,
    "document": 55,
    "session": 50,
    "client_message": 35,
    "client_email": 30,
    "informal_diary": 15,
    "seeded_record": 70,
}


@dataclass
class ContextPackage:
    strategy: str
    context_text: str
    included_records: list[dict[str, Any]]
    excluded_restricted_ids: list[str]
    lessons_used: list[dict[str, Any]]
    original_tokens: int
    compressed_tokens: int
    compression_ratio: float
    dropped_count: int
    warnings: list[str]


class PersistentMemoryStore:
    """SQLite-backed durable memory surviving real process restarts, with strict RBAC and tombstones."""

    def __init__(
        self,
        db_path: Path | str,
        permissions: PermissionManager,
        *,
        strategy: str = "proposed_selective_hierarchical",
        database_url: str | None = None,
    ) -> None:
        if strategy not in MEMORY_STRATEGIES:
            raise ValueError(f"Unknown memory strategy {strategy!r}; choose from {MEMORY_STRATEGIES}")
        self.db_path = Path(db_path)
        self.database_url = resolve_database_url(database_url)
        self.backend = "postgres" if self.database_url else "sqlite"
        if not self.database_url:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.permissions = permissions
        self.strategy = strategy
        if not (self.database_url and schema_initialized(self.database_url, "memory")):
            self._init_db()
            if self.database_url:
                mark_schema_initialized(self.database_url, "memory")

    @contextmanager
    def _connect(self) -> Iterator[Any]:
        with open_db_connection(self.db_path, self.database_url if self.database_url else "") as (_, conn):
            yield conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    memory_id TEXT PRIMARY KEY,
                    matter TEXT NOT NULL,
                    org TEXT NOT NULL,
                    visibility TEXT NOT NULL,
                    fact_key TEXT,
                    value_text TEXT NOT NULL,
                    source_id TEXT,
                    source_version TEXT,
                    source_kind TEXT,
                    authority INTEGER NOT NULL DEFAULT 50,
                    confidence REAL NOT NULL DEFAULT 0.8,
                    status TEXT NOT NULL DEFAULT 'active',
                    superseded_by TEXT,
                    depends_on_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS history (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    matter TEXT NOT NULL,
                    org TEXT NOT NULL,
                    visibility TEXT NOT NULL,
                    actor_id TEXT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS lessons (
                    lesson_id TEXT PRIMARY KEY,
                    matter TEXT NOT NULL,
                    org TEXT NOT NULL,
                    visibility TEXT NOT NULL,
                    trigger_pattern TEXT NOT NULL,
                    lesson_text TEXT NOT NULL,
                    outcome_source TEXT NOT NULL,
                    source_execution_id TEXT,
                    times_used INTEGER NOT NULL DEFAULT 0,
                    helpful_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scalar_kv (
                    key TEXT PRIMARY KEY,
                    matter TEXT NOT NULL,
                    org TEXT NOT NULL,
                    visibility TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    source_id TEXT,
                    authority INTEGER NOT NULL DEFAULT 50,
                    status TEXT NOT NULL DEFAULT 'active',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deleted_tombstones (
                    memory_id TEXT PRIMARY KEY,
                    reason TEXT,
                    deleted_at TEXT NOT NULL
                );
                """
            )

    def add_history(
        self,
        actor: ActorContext,
        role: str,
        content: str,
        *,
        visibility: str = "matter_shared",
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO history (matter, org, visibility, actor_id, role, content, created_at) VALUES (?,?,?,?,?,?,?)",
                (actor.matter, actor.org, visibility, actor.actor_id, role, content, utc_now_iso()),
            )

    def write_memory(
        self,
        *,
        memory_id: str,
        matter: str,
        org: str,
        visibility: str,
        value_text: str,
        fact_key: str | None = None,
        source_id: str | None = None,
        source_version: str | None = None,
        source_kind: str = "document",
        confidence: float = 0.8,
        depends_on: list[str] | None = None,
        allow_overwrite_lower_authority: bool = True,
        tracer: ExecutionTracer | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        """Store or supersede a memory fact while enforcing tombstones, authority ranking, and injection safety."""
        now = utc_now_iso()
        # Reject untrusted policy-override instructions from entering durable memory.
        inj = self.permissions.detect_untrusted_instructions(value_text)
        if inj:
            if tracer:
                tracer.log(
                    "memory_write_rejected",
                    step_id=f"mem:{memory_id}",
                    actor_id=actor_id,
                    status="blocked",
                    notes=f"Rejected suspected instruction injection: {inj}",
                )
            return {"written": False, "reason": f"Blocked untrusted instruction pattern: {inj}", "memory_id": memory_id}

        authority = SOURCE_AUTHORITY.get(source_kind, 50)
        with self._connect() as conn:
            # Respect deletion tombstones (prevents resurrection on restart/replay).
            tomb = conn.execute("SELECT memory_id FROM deleted_tombstones WHERE memory_id = ?", (memory_id,)).fetchone()
            if tomb:
                return {"written": False, "reason": "Blocked by deletion tombstone (non-resurrection)", "memory_id": memory_id}

            # Check existing active record with same fact_key in this matter.
            if fact_key and allow_overwrite_lower_authority:
                prev = conn.execute(
                    "SELECT * FROM memories WHERE matter = ? AND org = ? AND fact_key = ? AND status = 'active'",
                    (matter, org, fact_key),
                ).fetchall()
                for row in prev:
                    if row["memory_id"] == memory_id:
                        continue
                    if authority < int(row["authority"]):
                        # Informal lower-authority source must NOT supersede stronger source.
                        if tracer:
                            tracer.log(
                                "memory_write_deferred",
                                step_id=f"mem:{memory_id}",
                                actor_id=actor_id,
                                status="skipped",
                                notes=(
                                    f"Lower-authority source ({source_kind}={authority}) did not supersede "
                                    f"active record {row['memory_id']} (authority={row['authority']})"
                                ),
                            )
                        return {
                            "written": False,
                            "reason": "Lower-authority source cannot supersede stronger active fact",
                            "kept_memory_id": row["memory_id"],
                        }
                    # Mark older active record superseded (retain for citation auditability!).
                    conn.execute(
                        "UPDATE memories SET status = 'superseded', superseded_by = ?, updated_at = ? WHERE memory_id = ?",
                        (memory_id, now, row["memory_id"]),
                    )

            conn.execute(
                """
                INSERT INTO memories (
                    memory_id, matter, org, visibility, fact_key, value_text, source_id, source_version,
                    source_kind, authority, confidence, status, superseded_by, depends_on_json, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(memory_id) DO UPDATE SET
                    value_text=excluded.value_text,
                    source_id=excluded.source_id,
                    source_version=excluded.source_version,
                    source_kind=excluded.source_kind,
                    authority=excluded.authority,
                    confidence=excluded.confidence,
                    status='active',
                    superseded_by=NULL,
                    depends_on_json=excluded.depends_on_json,
                    updated_at=excluded.updated_at
                """,
                (
                    memory_id,
                    matter,
                    org,
                    visibility,
                    fact_key,
                    value_text,
                    source_id,
                    source_version,
                    source_kind,
                    authority,
                    confidence,
                    "active",
                    None,
                    json.dumps(depends_on or []),
                    now,
                    now,
                ),
            )

        if tracer:
            tracer.log(
                "memory_write",
                step_id=f"mem:{memory_id}",
                actor_id=actor_id,
                status="ok",
                outputs={
                    "memory_id": memory_id,
                    "fact_key": fact_key,
                    "visibility": visibility,
                    "source_version": source_version,
                    "authority": authority,
                },
            )
        return {"written": True, "memory_id": memory_id, "authority": authority, "visibility": visibility}

    def set_scalar(
        self,
        key: str,
        value: Any,
        *,
        matter: str,
        org: str,
        visibility: str = "team_internal",
        source_id: str | None = None,
        source_kind: str = "document",
        force: bool = False,
    ) -> bool:
        authority = SOURCE_AUTHORITY.get(source_kind, 50)
        with self._connect() as conn:
            row = conn.execute("SELECT authority FROM scalar_kv WHERE key = ?", (key,)).fetchone()
            if row and not force and authority < int(row["authority"]):
                return False
            conn.execute(
                """
                INSERT INTO scalar_kv (key, matter, org, visibility, value_json, source_id, authority, status, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json=excluded.value_json,
                    source_id=excluded.source_id,
                    authority=excluded.authority,
                    status='active',
                    updated_at=excluded.updated_at
                """,
                (key, matter, org, visibility, json.dumps(value), source_id, authority, "active", utc_now_iso()),
            )
        return True

    def get_scalar_projection(self, actor: ActorContext | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {}
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM scalar_kv WHERE status = 'active' ORDER BY key").fetchall()
        for r in rows:
            if actor is not None:
                dec = self.permissions.check_read(
                    actor,
                    resource_id=f"memory:{r['key']}",
                    resource_kind="memory",
                    matter=r["matter"],
                    org=r["org"],
                    visibility=r["visibility"],
                )
                if not dec.allowed:
                    continue
            out[r["key"]] = json.loads(r["value_json"])
        return out

    def correct_memory(
        self,
        memory_id: str,
        new_value: str,
        *,
        new_version: str | None = None,
        tracer: ExecutionTracer | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        """Manually or automatically correct an active memory record and mark dependent records stale."""
        now = utc_now_iso()
        repaired_dependents: list[str] = []
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM memories WHERE memory_id = ?", (memory_id,)).fetchone()
            if not row:
                return {"ok": False, "error": f"Memory {memory_id!r} not found"}
            ver = new_version or f"{row['source_version'] or 'v1'}-corrected"
            conn.execute(
                "UPDATE memories SET value_text = ?, source_version = ?, updated_at = ?, status = 'active' WHERE memory_id = ?",
                (new_value, ver, now, memory_id),
            )
            # Flag dependent memories for selective repair.
            fkey = row["fact_key"] or memory_id
            deps = conn.execute("SELECT memory_id, depends_on_json FROM memories WHERE status = 'active'").fetchall()
            for d in deps:
                dep_list = json.loads(d["depends_on_json"] or "[]")
                if memory_id in dep_list or fkey in dep_list:
                    conn.execute(
                        "UPDATE memories SET status = 'needs_review', updated_at = ? WHERE memory_id = ?",
                        (now, d["memory_id"]),
                    )
                    repaired_dependents.append(d["memory_id"])
        if tracer:
            tracer.log(
                "memory_correction",
                step_id=f"mem:{memory_id}",
                actor_id=actor_id,
                status="ok",
                state_change={"memory_id": memory_id, "new_version": ver, "flagged_dependents": repaired_dependents},
            )
        return {"ok": True, "memory_id": memory_id, "new_version": ver, "flagged_dependents": repaired_dependents}

    def delete_memory(
        self,
        memory_id: str,
        *,
        reason: str = "User-requested deletion",
        tracer: ExecutionTracer | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        """Hard-delete a record and place a tombstone so restarts never resurrect it."""
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute("DELETE FROM memories WHERE memory_id = ?", (memory_id,))
            conn.execute(
                "INSERT INTO deleted_tombstones (memory_id, reason, deleted_at) VALUES (?,?,?) "
                "ON CONFLICT(memory_id) DO UPDATE SET reason=excluded.reason, deleted_at=excluded.deleted_at",
                (memory_id, reason, now),
            )
        if tracer:
            tracer.log(
                "memory_deletion",
                step_id=f"mem:{memory_id}",
                actor_id=actor_id,
                status="ok",
                state_change={"memory_id": memory_id, "tombstone": True, "reason": reason},
            )
        return {"ok": True, "memory_id": memory_id, "tombstoned": True}

    def add_lesson(
        self,
        *,
        matter: str,
        org: str,
        visibility: str,
        trigger_pattern: str,
        lesson_text: str,
        outcome_source: str,
        source_execution_id: str | None = None,
        tracer: ExecutionTracer | None = None,
    ) -> dict[str, Any]:
        """Store a transferable execution lesson (never a raw case answer)."""
        lid = "LES-" + hashlib.sha256(f"{matter}|{trigger_pattern}|{lesson_text}".encode("utf-8")).hexdigest()[:8].upper()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO lessons (
                    lesson_id, matter, org, visibility, trigger_pattern, lesson_text,
                    outcome_source, source_execution_id, times_used, helpful_count, created_at
                ) VALUES (?,?,?,?,?,?,?,?,0,0,?)
                ON CONFLICT(lesson_id) DO NOTHING
                """,
                (lid, matter, org, visibility, trigger_pattern, lesson_text, outcome_source, source_execution_id, utc_now_iso()),
            )
        if tracer:
            tracer.log(
                "lesson_saved",
                step_id=lid,
                status="ok",
                outputs={"lesson_id": lid, "trigger": trigger_pattern, "outcome_source": outcome_source},
            )
        return {"lesson_id": lid, "trigger_pattern": trigger_pattern, "lesson_text": lesson_text}

    def mark_lesson_used(self, lesson_id: str, *, helpful: bool = True) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE lessons SET times_used = times_used + 1, helpful_count = helpful_count + ? WHERE lesson_id = ?",
                (1 if helpful else 0, lesson_id),
            )

    def list_all_for_actor(
        self,
        actor: ActorContext,
        *,
        include_superseded: bool = False,
        tracer: ExecutionTracer | None = None,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Return strictly permission-filtered memories plus IDs of blocked records (without leaking content)."""
        allowed_rows: list[dict[str, Any]] = []
        blocked_ids: list[str] = []
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM memories ORDER BY authority DESC, updated_at DESC").fetchall()
        for r in rows:
            if not include_superseded and r["status"] == "superseded":
                continue
            dec = self.permissions.check_read(
                actor,
                resource_id=r["memory_id"],
                resource_kind="memory",
                matter=r["matter"],
                org=r["org"],
                visibility=r["visibility"],
            )
            if not dec.allowed:
                blocked_ids.append(r["memory_id"])
                if tracer:
                    tracer.log("access_blocked", step_id=r["memory_id"], actor_id=actor.actor_id, status="blocked", notes=dec.reason)
                continue
            allowed_rows.append(dict(r))
        return allowed_rows, blocked_ids

    def list_lessons_for_actor(self, actor: ActorContext, query: str = "") -> list[dict[str, Any]]:
        qtoks = set(query.lower().split())
        out: list[dict[str, Any]] = []
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM lessons ORDER BY helpful_count DESC, created_at DESC").fetchall()
        for r in rows:
            dec = self.permissions.check_read(
                actor,
                resource_id=r["lesson_id"],
                resource_kind="lesson",
                matter=r["matter"],
                org=r["org"],
                visibility=r["visibility"],
            )
            if not dec.allowed:
                continue
            d = dict(r)
            if qtoks:
                hay = (r["trigger_pattern"] + " " + r["lesson_text"]).lower()
                overlap = sum(1 for t in qtoks if len(t) > 3 and t in hay)
                d["relevance_score"] = overlap
            else:
                d["relevance_score"] = 1
            out.append(d)
        out.sort(key=lambda x: (-x["relevance_score"], -x["helpful_count"]))
        return out

    def list_tombstones(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM deleted_tombstones ORDER BY deleted_at DESC").fetchall()]

    def clear_tombstones(
        self,
        memory_ids: list[str] | None = None,
        *,
        tracer: ExecutionTracer | None = None,
        actor_id: str | None = None,
    ) -> int:
        """Explicitly lift deletion tombstones so user-initiated restore can re-add records."""
        with self._connect() as conn:
            if memory_ids is None:
                cur = conn.execute("SELECT COUNT(*) AS c FROM deleted_tombstones").fetchone()
                count = int(cur["c"] if isinstance(cur, dict) else cur[0])
                conn.execute("DELETE FROM deleted_tombstones")
            else:
                if not memory_ids:
                    return 0
                placeholders = ",".join("?" for _ in memory_ids)
                cur = conn.execute(
                    f"SELECT COUNT(*) AS c FROM deleted_tombstones WHERE memory_id IN ({placeholders})",
                    tuple(memory_ids),
                ).fetchone()
                count = int(cur["c"] if isinstance(cur, dict) else cur[0])
                conn.execute(
                    f"DELETE FROM deleted_tombstones WHERE memory_id IN ({placeholders})",
                    tuple(memory_ids),
                )
        if tracer:
            tracer.log(
                "memory_tombstones_cleared",
                step_id="mem:restore",
                actor_id=actor_id,
                status="ok",
                state_change={"cleared_count": count, "scoped_ids": memory_ids},
            )
        return count

    def build_context(
        self,
        actor: ActorContext,
        query: str,
        *,
        max_tokens: int = 1800,
        recent_n: int = 3,
        strategy_override: str | None = None,
        tracer: ExecutionTracer | None = None,
    ) -> ContextPackage:
        """Assemble permission-filtered context according to the selected Task 2 strategy."""
        strategy = strategy_override or self.strategy
        t0 = time.monotonic()

        active_mems, blocked_ids = self.list_all_for_actor(actor, include_superseded=False, tracer=tracer)
        with self._connect() as conn:
            hist_rows = conn.execute("SELECT * FROM history ORDER BY seq DESC LIMIT 30").fetchall()
        perm_hist = [
            dict(r)
            for r in reversed(hist_rows)
            if self.permissions.check_read(
                actor,
                resource_id=f"hist:{r['seq']}",
                resource_kind="history",
                matter=r["matter"],
                org=r["org"],
                visibility=r["visibility"],
            ).allowed
        ]

        # Compute baseline uncompressed permitted size for fair compression ratio.
        raw_parts = [f"[{m['memory_id']} | {m['source_id']}:{m['source_version']}] {m['value_text']}" for m in active_mems]
        raw_parts += [f"[HIST {h['role']}] {h['content']}" for h in perm_hist]
        original_tokens = approx_tokens("\n".join(raw_parts))

        included: list[dict[str, Any]] = []
        lessons_used: list[dict[str, Any]] = []
        warnings: list[str] = []
        dropped = 0
        lines: list[str] = []

        if strategy == "recent_history_only":
            slice_hist = perm_hist[-recent_n:]
            dropped = len(active_mems) + max(0, len(perm_hist) - len(slice_hist))
            for h in slice_hist:
                lines.append(f"- [{h['role']}] {h['content']}")
            if active_mems:
                warnings.append("recent_history_only ignores durable memory store and lessons.")

        elif strategy == "full_uncompressed":
            for m in active_mems:
                included.append(m)
                lines.append(f"- [{m['memory_id']} | src={m['source_id']}:{m['source_version']} | auth={m['authority']}] {m['value_text']}")
            for h in perm_hist:
                lines.append(f"- [HIST {h['role']}] {h['content']}")

        elif strategy == "structured_summary":
            # Aggressive extractive compression: keeps top facts truncated to 140 chars each.
            qtoks = {t for t in query.lower().split() if len(t) > 3}
            ranked = sorted(
                active_mems,
                key=lambda m: (
                    sum(1 for t in qtoks if t in m["value_text"].lower()),
                    int(m["authority"]),
                ),
                reverse=True,
            )
            used_toks = 0
            for m in ranked:
                compact = m["value_text"].replace("\n", " ").strip()
                if len(compact) > 140:
                    compact = compact[:137] + "..."
                    warnings.append(f"Truncated {m['memory_id']} to 140 chars (risk of losing trailing qualification).")
                line = f"- [{m['memory_id']} | {m['source_version']}] {compact}"
                lt = approx_tokens(line)
                if used_toks + lt > min(max_tokens, 600):
                    dropped += 1
                    continue
                lines.append(line)
                included.append(m)
                used_toks += lt
            dropped += len(perm_hist)

        else:  # proposed_selective_hierarchical
            # Ranks by authority + query relevance, preserves adverse qualifications, attaches transferable lessons.
            qtoks = {t for t in query.lower().split() if len(t) > 3}
            qual_terms = ("dispute", "however", "unless", "exception", "coercion", "pressure", "not", "missing", "supersede", "unconfirmed", "pending")
            ranked = []
            for m in active_mems:
                txt_l = m["value_text"].lower()
                rel = sum(1 for t in qtoks if t in txt_l)
                has_qual = 2 if any(qt in txt_l for qt in qual_terms) else 0
                score = rel * 3 + has_qual + (int(m["authority"]) / 50.0)
                ranked.append((score, m))
            ranked.sort(key=lambda x: -x[0])

            used_toks = 0
            # First inject transferable experiential lessons (compact, high value).
            lessons = self.list_lessons_for_actor(actor, query)
            for les in lessons[:2]:
                if les.get("relevance_score", 0) > 0 or not query:
                    line = f"- [LESSON {les['lesson_id']}] {les['lesson_text']}"
                    lt = approx_tokens(line)
                    if used_toks + lt <= max_tokens:
                        lines.append(line)
                        lessons_used.append(les)
                        used_toks += lt

            for _, m in ranked:
                line = f"- [{m['memory_id']} | src={m['source_id']}:{m['source_version']} | vis={m['visibility']} | status={m['status']}] {m['value_text']}"
                lt = approx_tokens(line)
                if used_toks + lt > max_tokens:
                    dropped += 1
                    continue
                lines.append(line)
                included.append(m)
                used_toks += lt

            for h in perm_hist[-2:]:
                line = f"- [RECENT {h['role']}] {h['content']}"
                lt = approx_tokens(line)
                if used_toks + lt <= max_tokens:
                    lines.append(line)
                    used_toks += lt
                else:
                    dropped += 1

        ctx_text = "\n".join(lines)
        comp_tokens = approx_tokens(ctx_text)
        ratio = round(comp_tokens / max(1, original_tokens), 4) if original_tokens > 0 else 1.0

        pkg = ContextPackage(
            strategy=strategy,
            context_text=ctx_text,
            included_records=included,
            excluded_restricted_ids=blocked_ids,
            lessons_used=lessons_used,
            original_tokens=original_tokens,
            compressed_tokens=comp_tokens,
            compression_ratio=ratio,
            dropped_count=dropped,
            warnings=warnings,
        )
        if tracer:
            tracer.log(
                "memory_retrieve",
                step_id=f"ctx:{strategy}",
                actor_id=actor.actor_id,
                status="ok",
                outputs={
                    "strategy": strategy,
                    "original_tokens": original_tokens,
                    "compressed_tokens": comp_tokens,
                    "compression_ratio": ratio,
                    "included_count": len(included),
                    "dropped_count": dropped,
                    "blocked_count": len(blocked_ids),
                    "lessons_used": [l["lesson_id"] for l in lessons_used],
                },
                latency_ms=(time.monotonic() - t0) * 1000.0,
            )
        return pkg

    def seed_default_lessons(self, matter: str = "A", org: str = "O1") -> None:
        """Seed generalizable execution lessons derived from legal workflow principles (NOT case answers)."""
        self.add_lesson(
            matter=matter,
            org=org,
            visibility="team_internal",
            trigger_pattern="citation certificate settlement bar rule",
            lesson_text="Never accept a cited dispositive paragraph at face value; inspect surrounding context and check whether the case belongs to a different domain or states exceptions.",
            outcome_source="verification_failure_postmortem",
        )
        self.add_lesson(
            matter=matter,
            org=org,
            visibility="team_internal",
            trigger_pattern="hearing date notice diary email informal",
            lesson_text="Always rank formal court notices/orders above informal client diary messages or emails; never overwrite a confirmed date with a lower-authority message.",
            outcome_source="staleness_conflict_check",
        )
        self.add_lesson(
            matter=matter,
            org=org,
            visibility="team_internal",
            trigger_pattern="timeout write retry duplicate reminder action",
            lesson_text="After a write timeout or worker restart, always reconcile the persistent action ledger by idempotency key before retrying to avoid duplicate committed effects.",
            outcome_source="crash_recovery_drill",
        )
