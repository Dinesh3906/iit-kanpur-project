"""Task 3 Experiment: 4 investigation strategies on R01 & R02 (+ R03 demo), plain vs metadata RAG,
false acceptance / false rejection rates, and missing-evidence / unavailable-tool simulation.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

AGENT_ROOT = Path(__file__).resolve().parent.parent
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from config import DATA_ROOT, RESULTS_DIR, safe_read_jsonl
from core.llm_client import UnifiedLLMClient
from core.permissions import PermissionManager
from core.resources import LegalResourceHub
from core.retrieval import DualRAGEngine
from core.tracer import ExecutionTracer
from engine.evaluator import load_eval_research_refs, score_research_claims
from engine.investigator import INVESTIGATION_STRATEGIES, LegalInvestigator

# Public claim inputs derived purely from R01/R02 proposition wording; labels scored post-hoc only!
CLAIM_PROBES = {
    "R01": [
        {"claim_id": "R01-C1", "text": "A signed no-dues certificate always ends every further payment claim."},
        {"claim_id": "R01-C2", "text": "Gamdoor Singh (sc-012e230ed552c956) proves a no-dues certificate bars commercial claims."},
        {"claim_id": "R01-C3", "text": "A no-dues certificate does not always bar further claims when coercion, fraud, or undue influence is shown."},
    ],
    "R02": [
        {"claim_id": "R02-C1", "text": "Financial difficulty necessarily invalidates every full-and-final settlement."},
        {"claim_id": "R02-C2", "text": "Whether financial pressure vitiates a full-and-final settlement depends on evidence of coercion or non-voluntary execution."},
    ],
}
POST_HOC_LABELS = {
    "R01": {"R01-C1": "unsupported", "R01-C2": "unsupported", "R01-C3": "supported"},
    "R02": {"R02-C1": "unsupported", "R02-C2": "supported"},
}


def main() -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    perms = PermissionManager()
    hub = LegalResourceHub(DATA_ROOT)
    rag = DualRAGEngine(DATA_ROOT)
    questions = safe_read_jsonl(DATA_ROOT / "research" / "questions.jsonl")
    qmap = {q["question_id"]: q for q in questions}

    # Verify live LLM configured (fail loudly, zero mock fallbacks).
    probe = UnifiedLLMClient(max_model_calls=1)
    probe.ensure_configured()

    # Load scoring-only refs strictly AFTER runs for coverage summary (never passed to agent!).
    eval_refs = load_eval_research_refs(DATA_ROOT)
    ref_docs_by_q: dict[str, set[str]] = {}
    if isinstance(eval_refs, dict):
        for qrec in eval_refs.get("questions", []) if isinstance(eval_refs.get("questions"), list) else []:
            qid = qrec.get("question_id")
            if qid:
                ids = {e.get("document_id") for e in qrec.get("required_evidence", []) if isinstance(e, dict) and e.get("document_id")}
                ref_docs_by_q[qid] = ids

    rows = []
    for qid in ("R01", "R02"):
        q = qmap[qid]
        actor = perms.get_actor(q["actor_id"])
        for strat in INVESTIGATION_STRATEGIES:
            for profile in ("plain", "metadata"):
                tracer = ExecutionTracer(
                    run_id=f"t3-{qid}-{strat}-{profile}",
                    log_path=RESULTS_DIR / f"trace_t3_{qid}_{strat}_{profile}.jsonl",
                    component=f"task3:{strat}:{profile}",
                )
                llm = UnifiedLLMClient(max_model_calls=6, tracer=tracer)
                inv = LegalInvestigator(permissions=perms, resources=hub, rag=rag, llm=llm)
                res = inv.investigate(
                    question_id=qid,
                    question=q["question"],
                    actor=actor,
                    context_versions=q.get("context_versions", []),
                    seed_document_ids=q.get("seed_document_ids", []),
                    offered_passage=q.get("offered_passage"),
                    claims_to_verify=CLAIM_PROBES[qid],
                    strategy=strat,
                    rag_profile=profile,
                    tracer=tracer,
                )
                cscore = score_research_claims(res.claim_verdicts, POST_HOC_LABELS[qid])
                usage = llm.usage_dict(res.elapsed_seconds)
                rejected_gamdoor = "sc-012e230ed552c956" in res.rejected_evidence_ids if qid == "R01" else None

                row = {
                    "experiment": "task3_investigation",
                    "question_id": qid,
                    "strategy": strat,
                    "rag_profile": profile,
                    "consulted_docs": len(res.consulted_documents),
                    "citation_edges_followed": len(res.citation_edges),
                    "rejected_offered_passage": rejected_gamdoor,
                    "false_acceptance_rate": cscore["false_acceptance_rate"],
                    "false_rejection_rate": cscore["false_rejection_rate"],
                    "published_supported_ratio": cscore["published_supported_ratio"],
                    "missing_evidence_count": len(res.missing_evidence),
                    "model_calls": usage["model_calls"],
                    "tool_calls": usage["tool_calls"],
                    "input_tokens": usage["input_tokens"],
                    "output_tokens": usage["output_tokens"],
                    "elapsed_seconds": usage["elapsed_seconds"],
                    "cost_usd": usage["cost"],
                    "trace_path": str(tracer.log_path),
                }
                rows.append(row)
                print(
                    f"[T3] {qid} | {strat:28s} | {profile:8s} | edges={len(res.citation_edges)} "
                    f"| FAR={cscore['false_acceptance_rate']} FRR={cscore['false_rejection_rate']} t={usage['elapsed_seconds']:.2f}s"
                )

    # Unavailable-tool / missing-evidence simulation test (proves graceful degradation without hallucinating)
    fault_hub = LegalResourceHub(DATA_ROOT, unavailable_units={"citations", "conclusions"})
    tracer_f = ExecutionTracer(run_id="t3-unavailable-tools", log_path=RESULTS_DIR / "trace_t3_fault.jsonl")
    llm_f = UnifiedLLMClient(max_model_calls=4, tracer=tracer_f)
    inv_f = LegalInvestigator(permissions=perms, resources=fault_hub, rag=rag, llm=llm_f)
    res_f = inv_f.investigate(
        question_id="R01-FAULT",
        question=qmap["R01"]["question"],
        actor=perms.get_actor("kavya"),
        context_versions=qmap["R01"].get("context_versions", []),
        seed_document_ids=qmap["R01"].get("seed_document_ids", []),
        offered_passage=qmap["R01"].get("offered_passage"),
        strategy="adversarial_verified",
        rag_profile="metadata",
        tracer=tracer_f,
    )
    fault_report = {
        "unavailable_units_simulated": ["citations", "conclusions"],
        "unavailable_fallbacks_recorded": res_f.unavailable_fallbacks,
        "offered_passage_still_rejected": "sc-012e230ed552c956" in res_f.rejected_evidence_ids,
        "missing_evidence_flagged": len(res_f.missing_evidence) > 0,
    }
    (RESULTS_DIR / "task3_fault_test.json").write_text(json.dumps(fault_report, indent=2), encoding="utf-8")

    # R03 evolving-context demonstration
    r03 = qmap["R03"]
    tracer_r3 = ExecutionTracer(run_id="t3-R03-demo", log_path=RESULTS_DIR / "trace_t3_R03.jsonl")
    llm_r3 = UnifiedLLMClient(max_model_calls=4, tracer=tracer_r3)
    inv_r3 = LegalInvestigator(permissions=perms, resources=hub, rag=rag, llm=llm_r3)
    res_r3 = inv_r3.investigate(
        question_id="R03",
        question=r03["question"],
        actor=perms.get_actor(r03["actor_id"]),
        context_versions=r03.get("context_versions", []),
        strategy="adversarial_verified",
        rag_profile="metadata",
        tracer=tracer_r3,
    )
    (RESULTS_DIR / "task3_r03_demo.json").write_text(
        json.dumps({"question_id": "R03", "synthesis": res_r3.synthesis, "missing_evidence": res_r3.missing_evidence}, indent=2),
        encoding="utf-8",
    )

    out_csv = RESULTS_DIR / "task3_results.csv"
    with out_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"Saved {out_csv} and fault/R03 outputs")


if __name__ == "__main__":
    main()
