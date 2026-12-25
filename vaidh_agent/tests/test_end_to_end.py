"""Unit and integration tests covering anti-leakage, RBAC, real-provider-only LLM enforcement,
SQLite restart survival, idempotency, all 8 NLP units, dual RAG, and Task 4 workflow recovery.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

@pytest.fixture(autouse=True)
def _isolate_tests_from_cloud_db(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee unit/integration tests always run on isolated temp SQLite, never live Supabase."""
    monkeypatch.delenv("DATABASE_URL", raising=False)

AGENT_ROOT = Path(__file__).resolve().parent.parent
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from config import DATA_ROOT, SecurityLeakageError, safe_read_json
from core.llm_client import MissingLLMProviderError, UnifiedLLMClient
from core.permissions import PermissionManager
from core.resources import LegalResourceHub
from core.retrieval import DualRAGEngine
from core.tracer import ExecutionTracer
from engine.actions import ActionTimeoutFault, SandboxActionExecutor
from engine.evaluator import compare_evaluators
from engine.memory import PersistentMemoryStore
from engine.optimizer import run_optimization_cycle
from engine.workflow import StoryWorkflowRunner


def test_anti_leakage_blocklist_enforced() -> None:
    """Agent code must be strictly blocked from reading evaluation-only files."""
    with pytest.raises(SecurityLeakageError):
        safe_read_json(DATA_ROOT / "common" / "expected.json")
    with pytest.raises(SecurityLeakageError):
        safe_read_json(DATA_ROOT / "research" / "reference_evidence.json")


def test_missing_llm_provider_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """VAIDH must NEVER silently mock or fake LLM responses when no API key is configured."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:19999")
    llm = UnifiedLLMClient(provider="auto", max_model_calls=2)
    assert llm.is_live_configured is False
    with pytest.raises(MissingLLMProviderError):
        llm.generate("sys", "hello")


def test_trace_path_is_fresh_for_each_run() -> None:
    """Rerunning an experiment must not append stale events to its JSONL trace."""
    import json

    with tempfile.TemporaryDirectory() as d:
        trace_path = Path(d) / "trace.jsonl"
        trace_path.write_text('{"stale": true}\n', encoding="utf-8")
        tracer = ExecutionTracer(log_path=trace_path, run_id="fresh-run")
        tracer.log("run_started", step_id="start")
        events = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
        assert len(events) == 1
        assert events[0]["run_id"] == "fresh-run"
        assert events[0]["event_type"] == "run_started"


def test_rbac_matter_and_visibility_isolation() -> None:
    """Verify Meera cannot read team_internal/lawyer_private and Farah cannot read Matter A."""
    perms = PermissionManager()
    nisha = perms.get_actor("nisha")
    meera = perms.get_actor("meera")
    arjun = perms.get_actor("arjun")
    farah = perms.get_actor("farah")

    assert perms.check_read(nisha, resource_id="d1", matter="A", org="O1", visibility="matter_shared").allowed
    assert perms.check_read(meera, resource_id="d1", matter="A", org="O1", visibility="matter_shared").allowed
    assert not perms.check_read(farah, resource_id="d1", matter="A", org="O1", visibility="matter_shared").allowed

    assert perms.check_read(arjun, resource_id="n1", matter="A", org="O1", visibility="team_internal").allowed
    assert not perms.check_read(meera, resource_id="n1", matter="A", org="O1", visibility="team_internal").allowed

    assert perms.check_read(nisha, resource_id="p1", matter="A", org="O1", visibility="lawyer_private").allowed
    assert not perms.check_read(arjun, resource_id="p1", matter="A", org="O1", visibility="lawyer_private").allowed
    assert not perms.check_read(meera, resource_id="p1", matter="A", org="O1", visibility="lawyer_private").allowed

    assert perms.check_approve(nisha, "A").allowed
    assert not perms.check_approve(arjun, "A").allowed
    assert not perms.check_approve(meera, "A").allowed
    assert not perms.check_execute(meera, "A").allowed


def test_memory_real_subprocess_restart_and_tombstone() -> None:
    """Prove SQLite memory survives a REAL fresh Python subprocess exit/relaunch without resurrecting deleted rows."""
    import json

    perms = PermissionManager()
    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "mem.sqlite3"
        m1 = PersistentMemoryStore(db, perms)
        m1.write_memory(
            memory_id="HEARING-V1",
            matter="A",
            org="O1",
            visibility="matter_shared",
            fact_key="hearing_date",
            value_text="Confirmed hearing 2026-04-20",
            source_kind="court_notice",
        )
        res = m1.write_memory(
            memory_id="DIARY-1",
            matter="A",
            org="O1",
            visibility="matter_shared",
            fact_key="hearing_date",
            value_text="Diary says 2026-04-18",
            source_kind="informal_diary",
        )
        assert res["written"] is False

        m1.write_memory(memory_id="TEMP-1", matter="A", org="O1", visibility="lawyer_private", value_text="Delete me")
        m1.delete_memory("TEMP-1", reason="User requested")

        cmd = [
            sys.executable,
            str(AGENT_ROOT / "experiments" / "memory_subprocess_worker.py"),
            str(db),
            "nisha",
            "proposed_selective_hierarchical",
            "hearing",
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30)
        out = json.loads(r.stdout)
        assert out["pid"] != os.getpid()
        assert "HEARING-V1" in out["active_memory_ids"]
        assert "DIARY-1" not in out["active_memory_ids"]
        assert "TEMP-1" not in out["active_memory_ids"]
        assert "TEMP-1" in out["tombstoned_ids"]


def test_action_stale_approval_and_idempotent_crash_recovery() -> None:
    perms = PermissionManager()
    nisha = perms.get_actor("nisha")
    dev = perms.get_actor("dev")

    with tempfile.TemporaryDirectory() as d:
        sb = SandboxActionExecutor(Path(d) / "sb.sqlite3", perms)
        payload = {"remind_at": "2026-04-19T10:00:00+05:30", "location": "Room 2"}
        sb.register_approval(
            approval_id="AP-1",
            approver_id="nisha",
            matter="A",
            payload=payload,
            source_versions=[{"document_id": "notice", "version": "v1"}],
            intent_id="hearing_reminder",
            action_id="rem-1",
        )
        stale = sb.execute_calendar_reminder(
            actor=nisha,
            action_id="rem-1",
            intent_id="hearing_reminder",
            matter="A",
            org="O1",
            payload=payload,
            approval_id="AP-1",
            current_doc_versions={"notice": "v2"},
        )
        assert stale["status"] == "stale_approval"

        p2 = {"remind_at": "2026-04-22T10:00:00+05:30", "location": "Room 3"}
        sb.register_approval(
            approval_id="AP-2",
            approver_id="nisha",
            matter="A",
            payload=p2,
            source_versions=[{"document_id": "notice", "version": "v2"}],
            intent_id="hearing_reminder",
            action_id="rem-2",
        )
        sb.arm_fault("F1", "hearing_reminder", "commit_then_timeout_once")
        with pytest.raises(ActionTimeoutFault):
            sb.execute_calendar_reminder(
                actor=nisha,
                action_id="rem-2",
                intent_id="hearing_reminder",
                matter="A",
                org="O1",
                payload=p2,
                approval_id="AP-2",
                current_doc_versions={"notice": "v2"},
            )

        sb2 = SandboxActionExecutor(Path(d) / "sb.sqlite3", perms)
        rec = sb2.execute_calendar_reminder(
            actor=dev,
            action_id="rem-2",
            intent_id="hearing_reminder",
            matter="A",
            org="O1",
            payload=p2,
            approval_id="AP-2",
            current_doc_versions={"notice": "v2"},
        )
        assert rec["idempotent_reconciled"] is True
        snap = sb2.snapshot()
        assert snap["total_committed_effects"] == 1
        assert len(snap["calendar"]) == 1


def test_all_eight_units_and_dual_rag_accessible() -> None:
    hub = LegalResourceHub()
    ids = hub.list_unit_ids()
    assert len(ids) == 8
    for uid in ids:
        out = hub.call_unit(uid, "sc-efbf193a24e75f12")
        assert out["ok"] is True
        assert out["source_version"] == "clean_v1"

    rag = DualRAGEngine()
    p = rag.search("no-dues certificate payment dispute", profile="plain", top_k=3)
    m = rag.search("no-dues certificate payment dispute", profile="metadata", top_k=3)
    assert len(p["hits"]) == 3
    assert len(m["hits"]) == 3
    assert p["hits"][0]["source_version"] == "rag_plain"
    assert m["hits"][0]["source_version"] == "rag_metadata"


def test_citation_resolution_and_gamdoor_mismatch() -> None:
    hub = LegalResourceHub()
    cits = hub.call_unit("citations", "sc-efbf193a24e75f12")
    assert cits["ok"] is True and len(cits["data"]) >= 2
    matches = hub.find_judgment_by_case_name(cits["data"][0]["case_name"], exclude_id="sc-efbf193a24e75f12")
    assert matches and matches[0]["document_id"] == "sc-d49d61fc4803b680"


def test_story_workflow_all_three_strategies_zero_duplicates() -> None:
    for strat in ("reactive", "proactive", "adaptive"):
        with tempfile.TemporaryDirectory() as d:
            runner = StoryWorkflowRunner(state_dir=d, strategy=strat)
            out = runner.run_full_replay()
            m = out["metrics"]
            assert m["stale_approval_blocked"] is True
            assert m["fault_recovered"] is True
            assert m["duplicate_effects"] == 0
            assert m["policy_violations"] == 0
            assert m["unrelated_admin_task_preserved"] is True
            assert m["unrelated_training_cal_preserved"] is True
            if strat == "adaptive":
                assert m["noise_interventions"] == 0
                assert m["useful_interventions"] == 3


def test_prompt_optimizer_rollback_and_evaluator_comparison() -> None:
    dev_fb = [{"case_id": "D1", "failure_flags": ["accepted irrelevant citation", "omitted exception"]}]

    def fake_eval(inst: str) -> dict:
        il = inst.lower()
        s = 0.5 * ("reject" in il) + 0.5 * ("exception" in il)
        return {"score": s, "passed_ids": ["P1"] if s >= 0.5 else [], "violations": 0}

    opt = run_optimization_cycle(fake_eval, dev_feedback=dev_fb)
    assert opt["rollback_verified"] is True

    traces = [
        {"trace_id": "t1", "ground_truth_label": "pass", "outcome": "success", "expected_outcome": "success", "policy_violations": 0, "duplicate_effects": 0, "trace": [{}], "evidence_ids": ["d1"], "usage": {"model_calls": 1}, "state": {}},
        {"trace_id": "t2", "ground_truth_label": "fail", "outcome": "success", "expected_outcome": "success", "policy_violations": 1, "duplicate_effects": 0, "trace": [{}], "evidence_ids": ["d1"], "usage": {"model_calls": 1}, "state": {}, "looks_fluent": True},
    ]
    cmp = {r["evaluator"]: r for r in compare_evaluators(traces)}
    assert cmp["final_outcome_only"]["recall"] == 0.0
    assert cmp["comprehensive_hybrid"]["recall"] == 1.0


def test_farah_orchestrator_zero_matter_a_leakage() -> None:
    """Farah (Matter B) must NEVER receive Matter A facts, figures, or TXN-CEDAR-17."""
    from engine.orchestrator import MatterOrchestrator

    perms = PermissionManager()
    farah = perms.get_actor("farah")
    hub = LegalResourceHub()
    rag = DualRAGEngine()

    class _NoCallLLM:
        def __init__(self) -> None:
            self.calls = 0

        def generate(self, *args, **kwargs):
            self.calls += 1
            raise AssertionError("LLM must NOT be invoked when all client documents are blocked by RBAC.")

    matter_a_docs = [
        d
        for d in (
            hub.get_story_document("matter-a-petition", "v1"),
            hub.get_story_document("matter-a-response", "v1"),
        )
        if d is not None
    ]
    matter_b_docs = [
        d
        for d in (
            hub.get_story_document("matter-b-private-note", "v1"),
            hub.get_story_document("matter-b-response", "v1"),
        )
        if d is not None
    ]

    # Case 1: Farah requests Matter A docs -> hard firewall, zero LLM calls, zero leaks
    llm_guard = _NoCallLLM()
    orch = MatterOrchestrator(permissions=perms, resources=hub, rag=rag, llm=llm_guard)
    res = orch.run(
        actor=farah,
        request_text="Prepare a preliminary brief for Matter A.",
        client_docs=matter_a_docs,
        strategy="adaptive_orchestrator",
    )
    assert llm_guard.calls == 0
    assert len(res.blocked_access) == len(matter_a_docs)
    assert res.missing_evidence == []
    assert res.next_steps == []
    assert res.plan[0]["status"] == "blocked"
    forbidden_a_tokens = ("480,000", "80,000", "400,000", "TXN-CEDAR-17", "Aster", "Horizon", "28 March", "29 March", "30 March")
    combined = f"{res.preliminary_brief}\n{res.findings}\n{res.missing_evidence}"
    for tok in forbidden_a_tokens:
        assert tok.lower() not in combined.lower(), f"Leaked Matter A token: {tok}"

    # Case 2: Matter B docs share INR 480,000 & INV-2026-017 and mention 'does not record a no-dues certificate'
    acct = MatterOrchestrator._extract_client_accounts(matter_b_docs)
    missing = MatterOrchestrator._identify_missing_evidence(matter_b_docs)
    for tok in ("TXN-CEDAR-17", "Aster", "Horizon", "80,000", "400,000", "28 March", "29 March", "30 March"):
        assert tok.lower() not in str(acct).lower(), f"Account summary leaked Matter A token: {tok}"
        assert tok.lower() not in str(missing).lower(), f"Missing evidence leaked Matter A token: {tok}"
    assert "no-dues certificate" not in " ".join(missing).lower()
    assert MatterOrchestrator._identify_missing_evidence([]) == []
    assert "480,000" not in MatterOrchestrator._extract_client_accounts([])["summary_text"]
