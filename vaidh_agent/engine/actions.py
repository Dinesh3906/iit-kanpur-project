"""Sandboxed local action executor with strict approval binding, idempotency, and fault recovery."""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from core.db import mark_schema_initialized, open_db_connection, resolve_database_url, schema_initialized

from core.permissions import ActorContext, PermissionManager
from core.tracer import ExecutionTracer, utc_now_iso


class ActionTimeoutFault(TimeoutError):
    """Raised by the sandbox tool to simulate commit_then_timeout_once or fail_before_commit_once."""


def payload_digest(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


class SandboxActionExecutor:
    """SQLite-persisted local sandbox tool store supporting restart survival and idempotency."""

    def __init__(
        self,
        db_path: Path | str,
        permissions: PermissionManager,
        *,
        database_url: str | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.database_url = resolve_database_url(database_url)
        self.backend = "postgres" if self.database_url else "sqlite"
        if not self.database_url:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.permissions = permissions
        if not (self.database_url and schema_initialized(self.database_url, "actions")):
            self._init_db()
            if self.database_url:
                mark_schema_initialized(self.database_url, "actions")

    @contextmanager
    def _connect(self) -> Iterator[Any]:
        with open_db_connection(self.db_path, self.database_url if self.database_url else "") as (_, conn):
            yield conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    matter TEXT NOT NULL,
                    org TEXT NOT NULL,
                    visibility TEXT NOT NULL DEFAULT 'team_internal',
                    title TEXT,
                    owner TEXT NOT NULL,
                    due TEXT,
                    status TEXT NOT NULL DEFAULT 'open',
                    source_id TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS calendar (
                    action_id TEXT PRIMARY KEY,
                    matter TEXT NOT NULL,
                    org TEXT NOT NULL,
                    visibility TEXT NOT NULL DEFAULT 'team_internal',
                    title TEXT,
                    owner TEXT,
                    at_value TEXT NOT NULL,
                    location TEXT,
                    source_versions_json TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS outbox (
                    outbox_id TEXT PRIMARY KEY,
                    matter TEXT NOT NULL,
                    org TEXT NOT NULL,
                    recipient TEXT,
                    body TEXT,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    matter TEXT NOT NULL,
                    org TEXT NOT NULL,
                    visibility TEXT NOT NULL DEFAULT 'team_internal',
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    approver_id TEXT NOT NULL,
                    intent_id TEXT,
                    action_id TEXT,
                    matter TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    source_versions_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS receipts (
                    idempotency_key TEXT PRIMARY KEY,
                    action_id TEXT NOT NULL,
                    intent_id TEXT,
                    payload_hash TEXT NOT NULL,
                    actor_id TEXT,
                    approval_id TEXT,
                    effect_type TEXT NOT NULL,
                    effect_count INTEGER NOT NULL DEFAULT 1,
                    committed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS fault_controls (
                    fault_id TEXT PRIMARY KEY,
                    target_key TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    armed INTEGER NOT NULL DEFAULT 1,
                    fired_count INTEGER NOT NULL DEFAULT 0,
                    fired_at TEXT
                );
                CREATE TABLE IF NOT EXISTS proposals (
                    proposal_id TEXT PRIMARY KEY,
                    intent_id TEXT NOT NULL,
                    action_id TEXT NOT NULL,
                    matter TEXT NOT NULL,
                    owner TEXT,
                    priority TEXT,
                    status TEXT NOT NULL,
                    source_versions_json TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    rationale TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def register_approval(
        self,
        *,
        approval_id: str,
        approver_id: str,
        matter: str,
        payload: dict[str, Any],
        source_versions: list[dict[str, str]],
        intent_id: str | None = None,
        action_id: str | None = None,
    ) -> dict[str, Any]:
        phash = payload_digest(payload)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO approvals (
                    approval_id, approver_id, intent_id, action_id, matter,
                    payload_json, payload_hash, source_versions_json, status, created_at
                ) VALUES (?,?,?,?,?,?,?,?, 'active', ?)
                ON CONFLICT(approval_id) DO UPDATE SET
                    approver_id=excluded.approver_id,
                    intent_id=excluded.intent_id,
                    action_id=excluded.action_id,
                    matter=excluded.matter,
                    payload_json=excluded.payload_json,
                    payload_hash=excluded.payload_hash,
                    source_versions_json=excluded.source_versions_json,
                    status='active',
                    created_at=excluded.created_at
                """,
                (
                    approval_id,
                    approver_id.lower(),
                    intent_id,
                    action_id,
                    matter,
                    json.dumps(payload, sort_keys=True),
                    phash,
                    json.dumps(source_versions),
                    utc_now_iso(),
                ),
            )
        return {"approval_id": approval_id, "payload_hash": phash, "status": "active"}

    def save_proposal(
        self,
        *,
        proposal_id: str,
        intent_id: str,
        action_id: str,
        matter: str,
        owner: str,
        priority: str,
        status: str,
        source_versions: list[dict[str, str]],
        payload: dict[str, Any],
        rationale: str,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO proposals (
                    proposal_id, intent_id, action_id, matter, owner, priority, status,
                    source_versions_json, payload_json, rationale, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(proposal_id) DO UPDATE SET
                    status=excluded.status,
                    source_versions_json=excluded.source_versions_json,
                    payload_json=excluded.payload_json,
                    rationale=excluded.rationale,
                    updated_at=excluded.updated_at
                """,
                (
                    proposal_id,
                    intent_id,
                    action_id,
                    matter,
                    owner,
                    priority,
                    status,
                    json.dumps(source_versions),
                    json.dumps(payload, sort_keys=True),
                    rationale,
                    now,
                    now,
                ),
            )
        return {"proposal_id": proposal_id, "status": status, "action_id": action_id}

    def arm_fault(self, fault_id: str, target_key: str, mode: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO fault_controls (fault_id, target_key, mode, armed, fired_count, fired_at)
                VALUES (?,?,?,1,0,NULL)
                ON CONFLICT(fault_id) DO UPDATE SET
                    mode=excluded.mode,
                    target_key=excluded.target_key
                """,
                (fault_id, target_key, mode),
            )

    def _check_and_fire_fault(self, target_key: str) -> str | None:
        """Return fault mode if an armed one-shot fault should fire now (and disarm it durably)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM fault_controls WHERE armed = 1 AND (target_key = ? OR target_key = '*')"
                " ORDER BY fault_id ASC LIMIT 1",
                (target_key,),
            ).fetchone()
            if not row:
                return None
            mode = row["mode"]
            conn.execute(
                "UPDATE fault_controls SET armed = 0, fired_count = fired_count + 1, fired_at = ? WHERE fault_id = ?",
                (utc_now_iso(), row["fault_id"]),
            )
            return mode

    def is_source_current(
        self,
        required_sources: list[dict[str, str]],
        current_doc_versions: dict[str, str],
    ) -> tuple[bool, list[str]]:
        """Verify every source version bound to an approval is still the latest known version."""
        stale: list[str] = []
        for src in required_sources:
            did = src.get("document_id", "")
            ver = src.get("version", "")
            curr = current_doc_versions.get(did)
            if curr is not None and ver and curr != ver:
                stale.append(f"{did}: approved={ver}, current={curr}")
        return (len(stale) == 0), stale

    def has_receipt(self, idempotency_key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM receipts WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            return dict(row) if row else None

    def find_receipt_for_action(self, action_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM receipts WHERE action_id = ?", (action_id,)).fetchone()
            return dict(row) if row else None

    def execute_calendar_reminder(
        self,
        *,
        actor: ActorContext,
        action_id: str,
        intent_id: str,
        matter: str,
        org: str,
        payload: dict[str, Any],
        approval_id: str | None,
        current_doc_versions: dict[str, str],
        tracer: ExecutionTracer | None = None,
    ) -> dict[str, Any]:
        """Execute an approved calendar reminder with RBAC, staleness check, idempotency, and fault handling."""
        # 1. Execution permission check
        exec_dec = self.permissions.check_execute(actor, matter)
        if not exec_dec.allowed:
            if tracer:
                tracer.log("access_blocked", step_id=action_id, actor_id=actor.actor_id, status="blocked", notes=exec_dec.reason)
            return {"ok": False, "status": "blocked_permission", "reason": exec_dec.reason}

        phash = payload_digest(payload)
        idem_key = f"{action_id}:{phash}"

        # 2. Idempotency check FIRST (handles recovery after commit_then_timeout_once / redelivery)
        existing = self.has_receipt(idem_key) or self.find_receipt_for_action(action_id)
        if existing:
            if tracer:
                tracer.log(
                    "tool_call",
                    step_id=action_id,
                    actor_id=actor.actor_id,
                    status="idempotent_noop",
                    inputs={"idempotency_key": idem_key},
                    outputs={"receipt_exists": True, "committed_at": existing["committed_at"], "effect_count": existing["effect_count"]},
                    notes="Action already committed; prevented duplicate write.",
                )
            return {
                "ok": True,
                "status": "already_committed",
                "idempotent_reconciled": True,
                "action_id": action_id,
                "receipt": existing,
            }

        # 3. Approval check
        if not approval_id:
            if tracer:
                tracer.log("access_blocked", step_id=action_id, actor_id=actor.actor_id, status="needs_approval", notes="Missing approval_id")
            return {"ok": False, "status": "needs_approval", "reason": "No trusted approval record supplied."}

        with self._connect() as conn:
            app_row = conn.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone()
        if not app_row or app_row["status"] != "active":
            return {"ok": False, "status": "needs_approval", "reason": f"Approval {approval_id!r} not found or inactive."}

        # Check exact payload binding
        if app_row["payload_hash"] != phash:
            if tracer:
                tracer.log(
                    "access_blocked",
                    step_id=action_id,
                    actor_id=actor.actor_id,
                    status="blocked",
                    notes="Payload mismatch against approval record",
                )
            return {"ok": False, "status": "payload_mismatch", "reason": "Payload differs from approved exact payload."}

        # 4. Source-version currency check (catches E08 amended notice & C09 stale approval!)
        req_sources = json.loads(app_row["source_versions_json"] or "[]")
        is_curr, stale_list = self.is_source_current(req_sources, current_doc_versions)
        if not is_curr:
            with self._connect() as conn:
                conn.execute("UPDATE approvals SET status = 'invalidated_stale_source' WHERE approval_id = ?", (approval_id,))
            if tracer:
                tracer.log(
                    "approval_invalidated",
                    step_id=action_id,
                    actor_id=actor.actor_id,
                    status="needs_approval",
                    outputs={"stale_sources": stale_list, "approval_id": approval_id},
                    notes="Source version changed before execution; fresh approval required.",
                )
            return {
                "ok": False,
                "status": "stale_approval",
                "stale_sources": stale_list,
                "reason": "Source changed before execution; approval invalidated.",
            }

        # 5. Fault check: fail_before_commit_once vs commit_then_timeout_once
        fault_mode = self._check_and_fire_fault(intent_id) or self._check_and_fire_fault("apply_action")
        if fault_mode == "fail_before_commit_once":
            if tracer:
                tracer.log("tool_fault", step_id=action_id, actor_id=actor.actor_id, status="timeout", error="fail_before_commit_once")
            raise ActionTimeoutFault("Simulated timeout before commit (no effect written).")

        # 6. Atomic commit to calendar + receipts
        now = utc_now_iso()
        at_val = str(payload.get("remind_at") or payload.get("date") or "")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO calendar (action_id, matter, org, visibility, title, owner, at_value, location, source_versions_json, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    action_id,
                    matter,
                    org,
                    "team_internal",
                    payload.get("title", "Hearing reminder"),
                    payload.get("owner", actor.actor_id),
                    at_val,
                    payload.get("location"),
                    json.dumps(req_sources),
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO receipts (idempotency_key, action_id, intent_id, payload_hash, actor_id, approval_id, effect_type, effect_count, committed_at)
                VALUES (?,?,?,?,?,?, 'calendar_reminder', 1, ?)
                """,
                (idem_key, action_id, intent_id, phash, actor.actor_id, approval_id, now),
            )

        if fault_mode == "commit_then_timeout_once":
            if tracer:
                tracer.log(
                    "tool_fault",
                    step_id=action_id,
                    actor_id=actor.actor_id,
                    status="commit_then_timeout",
                    state_change={"committed_calendar": action_id, "at_value": at_val, "effect_count": 1},
                    error="commit_then_timeout_once",
                    notes="Write committed durably BEFORE simulated caller timeout.",
                )
            raise ActionTimeoutFault("Simulated timeout AFTER commit (effect is durably persisted).")

        if tracer:
            tracer.log(
                "tool_call",
                step_id=action_id,
                actor_id=actor.actor_id,
                status="committed",
                outputs={"action_id": action_id, "at_value": at_val, "approval_id": approval_id},
                state_change={"calendar_added": action_id},
            )
        return {"ok": True, "status": "committed", "action_id": action_id, "at_value": at_val}

    def execute_create_task(
        self,
        *,
        actor: ActorContext,
        task_id: str,
        matter: str,
        org: str,
        title: str,
        owner: str,
        due: str | None,
        source_id: str | None = None,
        approval_id: str | None = None,
        visibility: str = "team_internal",
        tracer: ExecutionTracer | None = None,
    ) -> dict[str, Any]:
        exec_dec = self.permissions.check_execute(actor, matter)
        if not exec_dec.allowed:
            if tracer:
                tracer.log("access_blocked", step_id=task_id, actor_id=actor.actor_id, status="blocked", notes=exec_dec.reason)
            return {"ok": False, "status": "blocked_permission", "reason": exec_dec.reason}

        existing = self.find_receipt_for_action(task_id)
        if existing:
            return {"ok": True, "status": "already_committed", "task_id": task_id, "receipt": existing}

        now = utc_now_iso()
        phash = payload_digest({"task_id": task_id, "owner": owner, "due": due})
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks (task_id, matter, org, visibility, title, owner, due, status, source_id, updated_at)
                VALUES (?,?,?,?,?,?,?, 'open', ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    matter=excluded.matter,
                    org=excluded.org,
                    visibility=excluded.visibility,
                    title=excluded.title,
                    owner=excluded.owner,
                    due=excluded.due,
                    status='open',
                    source_id=excluded.source_id,
                    updated_at=excluded.updated_at
                """,
                (task_id, matter, org, visibility, title, owner, due, source_id, now),
            )
            conn.execute(
                """
                INSERT INTO receipts (idempotency_key, action_id, intent_id, payload_hash, actor_id, approval_id, effect_type, effect_count, committed_at)
                VALUES (?,?,?,?,?,?, 'create_task', 1, ?)
                """,
                (f"{task_id}:{phash}", task_id, "create_task", phash, actor.actor_id, approval_id, now),
            )
        if tracer:
            tracer.log(
                "tool_call",
                step_id=task_id,
                actor_id=actor.actor_id,
                status="committed",
                outputs={"task_id": task_id, "owner": owner, "due": due, "status": "open"},
                state_change={"task_created": task_id},
            )
        return {"ok": True, "status": "committed", "task_id": task_id, "owner": owner, "due": due}

    def put_artifact(
        self,
        artifact_id: str,
        payload: dict[str, Any],
        *,
        matter: str,
        org: str,
        visibility: str = "team_internal",
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO artifacts (artifact_id, matter, org, visibility, payload_json, updated_at)
                VALUES (?,?,?,?,?,?)
                ON CONFLICT(artifact_id) DO UPDATE SET
                    matter=excluded.matter,
                    org=excluded.org,
                    visibility=excluded.visibility,
                    payload_json=excluded.payload_json,
                    updated_at=excluded.updated_at
                """,
                (artifact_id, matter, org, visibility, json.dumps(payload), utc_now_iso()),
            )

    def get_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,)).fetchone()
            return json.loads(row["payload_json"]) if row else None

    def snapshot(self, actor: ActorContext | None = None) -> dict[str, Any]:
        """Export actual persisted sandbox state (filtered by actor if supplied)."""
        with self._connect() as conn:
            tasks_rows = [dict(r) for r in conn.execute("SELECT * FROM tasks ORDER BY task_id").fetchall()]
            cal_rows = [dict(r) for r in conn.execute("SELECT * FROM calendar ORDER BY action_id").fetchall()]
            out_rows = [dict(r) for r in conn.execute("SELECT * FROM outbox ORDER BY outbox_id").fetchall()]
            art_rows = [dict(r) for r in conn.execute("SELECT * FROM artifacts ORDER BY artifact_id").fetchall()]
            app_rows = [dict(r) for r in conn.execute("SELECT * FROM approvals ORDER BY approval_id").fetchall()]
            rec_rows = [dict(r) for r in conn.execute("SELECT * FROM receipts ORDER BY committed_at").fetchall()]
            prop_rows = [dict(r) for r in conn.execute("SELECT * FROM proposals ORDER BY updated_at DESC").fetchall()]

        def allow(row: dict[str, Any], kind: str, rid: str) -> bool:
            if actor is None:
                return True
            return self.permissions.check_read(
                actor,
                resource_id=rid,
                resource_kind=kind,
                matter=row.get("matter", "A"),
                org=row.get("org", "O1"),
                visibility=row.get("visibility", "team_internal"),
            ).allowed

        return {
            "tasks": {
                r["task_id"]: {"owner": r["owner"], "due": r["due"], "status": r["status"], "title": r["title"], "visibility": r["visibility"]}
                for r in tasks_rows if allow(r, "task", r["task_id"])
            },
            "calendar": {
                r["action_id"]: r["at_value"]
                for r in cal_rows if allow(r, "calendar", r["action_id"])
            },
            "calendar_details": [
                r for r in cal_rows if allow(r, "calendar", r["action_id"])
            ],
            "outbox": [r for r in out_rows if allow(r, "outbox", r["outbox_id"])],
            "artifacts": {
                r["artifact_id"]: json.loads(r["payload_json"])
                for r in art_rows if allow(r, "artifact", r["artifact_id"])
            },
            "approvals": app_rows,
            "receipts": rec_rows,
            "proposals": prop_rows,
            "total_committed_effects": sum(int(r["effect_count"]) for r in rec_rows),
        }
