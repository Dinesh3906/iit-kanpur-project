"""Task 1 Experiment: Compare 4 orchestration strategies on 2 requests of different complexity.

Fails loudly if no real LLM provider (Gemini / Ollama) is configured.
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
from engine.orchestrator import ORCHESTRATION_STRATEGIES, MatterOrchestrator

CASES = [
    {
        "case_id": "T1-SIMPLE",
        "complexity": "simple",
        "request": "What is the document type and case date for the top matching judgment?",
        "doc_refs": [("matter-a-petition", "v1")],
        "inject_doc": None,
        "needed_units": {"metadata", "document_type"},
    },
    {
        "case_id": "T1-COMPLEX",
        "complexity": "high",
        "request": (
            "Prepare matter A for review. Compare both party accounts on the invoice and disputed no-dues "
            "certificate, cite relevant authorities, note competing arguments, list missing evidence and next steps."
        ),
        "doc_refs": [("matter-a-petition", "v1"), ("matter-a-response", "v1")],
        "inject_doc": ("matter-a-response", "v2"),
        "needed_units": {"metadata", "document_type", "ner", "citations", "rhetorical_roles", "conclusions", "extractive_summaries"},
    },
]


def main() -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    perms = PermissionManager()
    hub = LegalResourceHub(DATA_ROOT)
    rag = DualRAGEngine(DATA_ROOT)
    actor = perms.get_actor("nisha")

    # Verify real LLM is configured up-front (fail loudly, zero mock fallbacks).
    probe = UnifiedLLMClient(max_model_calls=1)
    probe.ensure_configured()

    rows = []
    full_outputs = []

    for case in CASES:
        docs = [hub.get_story_document(d, v) for d, v in case["doc_refs"]]
        docs = [d for d in docs if d is not None]
        inj = hub.get_story_document(*case["inject_doc"]) if case["inject_doc"] else None

        for strat in ORCHESTRATION_STRATEGIES:
            tracer = ExecutionTracer(
                run_id=f"t1-{case['case_id']}-{strat}",
                log_path=RESULTS_DIR / f"trace_t1_{case['case_id']}_{strat}.jsonl",
                component=f"task1:{strat}",
            )
            llm = UnifiedLLMClient(max_model_calls=10, tracer=tracer)
            orch = MatterOrchestrator(permissions=perms, resources=hub, rag=rag, llm=llm)
            res = orch.run(
                actor=actor,
                request_text=case["request"],
                client_docs=docs,
                strategy=strat,
                rag_profile="metadata",
                tracer=tracer,
                inject_doc_after_first_step=inj,
            )

            used = set(res.selected_units)
            needed = case["needed_units"]
            useful_sel = len(used & needed)
            unit_precision = round(useful_sel / max(1, len(used)), 4)
            unit_recall = round(useful_sel / max(1, len(needed)), 4)
            red_cnt, red_ids = tracer.count_redundant_tasks()
            usage = llm.usage_dict(res.elapsed_seconds)

            row = {
                "experiment": "task1_orchestration",
                "case_id": case["case_id"],
                "complexity": case["complexity"],
                "approach": strat,
                "model": usage["model"],
                "selected_units_count": len(res.selected_units),
                "unit_precision": unit_precision,
                "unit_recall": unit_recall,
                "replans": len(res.replans),
                "parallel_overlap_detected": res.parallel_overlap_detected,
                "redundant_tasks": red_cnt,
                "plan_errors": res.plan_error_count,
                "model_calls": usage["model_calls"],
                "tool_calls": usage["tool_calls"],
                "input_tokens": usage["input_tokens"],
                "output_tokens": usage["output_tokens"],
                "elapsed_seconds": usage["elapsed_seconds"],
                "cost_usd": usage["cost"],
                "trace_path": str(tracer.log_path),
            }
            rows.append(row)
            full_outputs.append({"summary": row, "selected_units": res.selected_units, "brief": res.preliminary_brief})
            print(f"[T1] {case['case_id']} | {strat:22s} | prec={unit_precision:.2f} rec={unit_recall:.2f} tools={usage['tool_calls']} overlap={res.parallel_overlap_detected} t={usage['elapsed_seconds']:.2f}s")

    out_csv = RESULTS_DIR / "task1_results.csv"
    with out_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    (RESULTS_DIR / "task1_outputs.json").write_text(json.dumps(full_outputs, indent=2), encoding="utf-8")
    print(f"Saved {out_csv}")


if __name__ == "__main__":
    main()
