-- VAIDH Agentic AI Legal Assistant — Supabase PostgreSQL Schema
-- Safe default: Row Level Security (RLS) is enabled on every table so no data
-- is publicly exposed via Supabase Data API / anon keys.

-- ---------------- Memory Store (Task 2) ----------------
CREATE TABLE IF NOT EXISTS public.memories (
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
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.8,
    status TEXT NOT NULL DEFAULT 'active',
    superseded_by TEXT,
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS public.history (
    seq BIGSERIAL PRIMARY KEY,
    matter TEXT NOT NULL,
    org TEXT NOT NULL,
    visibility TEXT NOT NULL,
    actor_id TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS public.lessons (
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

CREATE TABLE IF NOT EXISTS public.scalar_kv (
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

CREATE TABLE IF NOT EXISTS public.deleted_tombstones (
    memory_id TEXT PRIMARY KEY,
    reason TEXT,
    deleted_at TEXT NOT NULL
);

-- ---------------- Sandbox Action Ledger (Task 4) ----------------
CREATE TABLE IF NOT EXISTS public.tasks (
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

CREATE TABLE IF NOT EXISTS public.calendar (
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

CREATE TABLE IF NOT EXISTS public.outbox (
    outbox_id TEXT PRIMARY KEY,
    matter TEXT NOT NULL,
    org TEXT NOT NULL,
    recipient TEXT,
    body TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS public.artifacts (
    artifact_id TEXT PRIMARY KEY,
    matter TEXT NOT NULL,
    org TEXT NOT NULL,
    visibility TEXT NOT NULL DEFAULT 'team_internal',
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS public.approvals (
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

CREATE TABLE IF NOT EXISTS public.receipts (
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

CREATE TABLE IF NOT EXISTS public.fault_controls (
    fault_id TEXT PRIMARY KEY,
    target_key TEXT NOT NULL,
    mode TEXT NOT NULL,
    armed INTEGER NOT NULL DEFAULT 1,
    fired_count INTEGER NOT NULL DEFAULT 0,
    fired_at TEXT
);

CREATE TABLE IF NOT EXISTS public.proposals (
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

-- Enable indexes for tenant/matter filtering at scale
CREATE INDEX IF NOT EXISTS idx_memories_matter_status ON public.memories (matter, org, status);
CREATE INDEX IF NOT EXISTS idx_memories_fact_key ON public.memories (fact_key);
CREATE INDEX IF NOT EXISTS idx_tasks_matter ON public.tasks (matter, org);
CREATE INDEX IF NOT EXISTS idx_calendar_matter ON public.calendar (matter, org);
CREATE INDEX IF NOT EXISTS idx_receipts_action_id ON public.receipts (action_id);

-- Strict default: enable Row Level Security on every table (server-side postgres role bypasses RLS).
ALTER TABLE public.memories ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.lessons ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.scalar_kv ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.deleted_tombstones ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.calendar ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.artifacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.approvals ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fault_controls ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.proposals ENABLE ROW LEVEL SECURITY;
