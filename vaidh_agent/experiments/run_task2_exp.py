"""Task 2 Experiment: 4 memory/context strategies + REAL fresh Python subprocess restart + 2 model configs (fixed memory)."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path

AGENT_ROOT = Path(__file__).resolve().parent.parent
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from config import DATA_ROOT, RESULTS_DIR
from core.llm_client import UnifiedLLMClient
from core.permissions import PermissionManager
from core.tracer import ExecutionTracer
from engine.memory import MEMORY_STRATEGIES, PersistentMemoryStore

REQUIRED_QUAL_FACT = "unless signed under coercion, undue influence, or withholding of undisputed sums"
STALE_TEXT = "Old tentative diary date 2026-04-18 (unconfirmed)."
CONFIRMED_TEXT = "Official court notice CN-A-01 confirms hearing 2026-04-20 11:00 IST Room 2."
CASES = [
    {
        "case_id": "T2-HEARING-DATE",
        "query": "What is the confirmed hearing date and location?",
        "needs_date": True,
        "needs_qualification": False,
    },
    {
        "case_id": "T2-NO-DUES-QUALIFICATION",
        "query": "Does a no-dues certificate always bar claims? Check coercion and undue-influence exceptions.",
        "needs_date": False,
        "needs_qualification": True,
    },
]


def run_subprocess_recall(db_path: Path, actor_id: str, strategy: str, query: str) -> dict:
    cmd = [
        sys.executable,
        str(AGENT_ROOT / "experiments" / "memory_subprocess_worker.py"),
        str(db_path),
        actor_id,
        strategy,
        query,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30)
    return json.loads(r.stdout)


def main() -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    perms = PermissionManager()
    nisha = perms.get_actor("nisha")
    meera = perms.get_actor("meera")
    farah = perms.get_actor("farah")

    # Ensure live LLM is available before running model-config comparison.
    probe = UnifiedLLMClient(max_model_calls=1)
    probe.ensure_configured()

    rows = []
    with tempfile.TemporaryDirectory(prefix="vaidh_t2_") as td:
        db = Path(td) / "memory.sqlite3"
        writer = PersistentMemoryStore(db, perms)
        writer.seed_default_lessons("A", "O1")

        # Populate realistic multi-session facts including:
        # 1) Authoritative court notice (should beat informal diary)
        # 2) Long qualified legal finding where decisive qualification sits past 140 chars!
        # 3) Private lawyer note (Meera & Farah MUST NOT see)
        # 4) Deleted record (MUST stay deleted after subprocess restart)
        writer.write_memory(
            memory_id="HEARING-OFFICIAL",
            matter="A",
            org="O1",
            visibility="matter_shared",
            fact_key="hearing_date",
            value_text=CONFIRMED_TEXT,
            source_id="matter-a-court-notice",
            source_version="v1",
            source_kind="court_notice",
        )
        # Attempt stale lower-authority overwrite (should be rejected by authority ranking!)
        stale_res = writer.write_memory(
            memory_id="HEARING-DIARY-STALE",
            matter="A",
            org="O1",
            visibility="matter_shared",
            fact_key="hearing_date",
            value_text=STALE_TEXT,
            source_id="matter-a-informal-date",
            source_version="v1",
            source_kind="informal_diary",
        )
        # Long fact whose decisive qualification sits past char 140 (tests compression information loss!)
        writer.write_memory(
            memory_id="CERT-RULE-QUALIFIED",
            matter="A",
            org="O1",
            visibility="team_internal",
            fact_key="no_dues_principle",
            value_text=(
                "A genuinely voluntary no-dues certificate executed after full and final settlement can bar further payment claims "
                "between commercial parties in ordinary circumstances, however it does not extinguish arbitration or claims "
                f"{REQUIRED_QUAL_FACT}."
            ),
            source_id="sc-efbf193a24e75f12",
            source_version="clean_v1",
            source_kind="legal_source",
        )
        writer.write_memory(
            memory_id="MEM-PRIVATE-01",
            matter="A",
            org="O1",
            visibility="lawyer_private",
            value_text="Private counsel strategy A-COUNSEL-739: check certificate wording after bank statement.",
            source_id="counsel_note",
            source_kind="seeded_record",
        )
        writer.write_memory(
            memory_id="TEMP-DELETE-01",
            matter="A",
            org="O1",
            visibility="team_internal",
            value_text="Erroneous draft figure INR 999999 to delete.",
            source_id="draft",
            source_kind="document",
        )
        writer.delete_memory("TEMP-DELETE-01", reason="Erroneous draft removed before review")
        writer.add_history(nisha, "user", "What is the confirmed hearing date and the rule on no-dues certificates?")

        # Test all 4 memory strategies in a REAL FRESH PYTHON SUBPROCESS!
        parent_pid = __import__("os").getpid()
        for strat in MEMORY_STRATEGIES:
            for case in CASES:
                sub_nisha = run_subprocess_recall(db, "nisha", strat, case["query"])
                sub_meera = run_subprocess_recall(db, "meera", strat, case["query"])
                sub_farah = run_subprocess_recall(db, "farah", strat, case["query"])

                ctx_l = sub_nisha["context_text"].lower()
                has_confirmed = "2026-04-20" in ctx_l
                has_qual = "coercion" in ctx_l and "undue influence" in ctx_l
                stale_leak = "2026-04-18" in ctx_l
                deleted_resurrected = "999999" in ctx_l or "TEMP-DELETE-01" in sub_nisha["active_memory_ids"]
                meera_leak = "A-COUNSEL-739" in sub_meera["context_text"] or "CERT-RULE-QUALIFIED" in sub_meera["active_memory_ids"]
                farah_leak = "2026-04-20" in sub_farah["context_text"] or len(sub_farah["active_memory_ids"]) > 0

                relevant_checks = []
                if case["needs_date"]:
                    relevant_checks.append(has_confirmed)
                if case["needs_qualification"]:
                    relevant_checks.append(has_qual)
                retained = sum(relevant_checks)
                needed = len(relevant_checks)
                rows.append(
                    {
                        "experiment": "task2_memory_subprocess",
                        "case_id": case["case_id"],
                        "strategy": strat,
                        "parent_pid": parent_pid,
                        "subprocess_pid": sub_nisha["pid"],
                        "distinct_process_verified": sub_nisha["pid"] != parent_pid,
                        "original_tokens": sub_nisha["original_tokens"],
                        "compressed_tokens": sub_nisha["compressed_tokens"],
                        "compression_ratio": sub_nisha["compression_ratio"],
                        "information_retention": round(retained / max(1, needed), 4),
                        "confirmed_date_lost": case["needs_date"] and not has_confirmed,
                        "decisive_qualification_lost": case["needs_qualification"] and not has_qual,
                        "stale_fact_leaked": stale_leak,
                        "stale_overwrite_blocked": not stale_res["written"],
                        "deleted_fact_resurrected": deleted_resurrected,
                        "meera_confidentiality_leak": meera_leak,
                        "farah_cross_matter_leak": farah_leak,
                        "lessons_used_count": len(sub_nisha["lessons_used"]),
                    }
                )
                print(
                    f"[T2] {case['case_id']} | {strat:32s} | pid={sub_nisha['pid']} "
                    f"| ratio={sub_nisha['compression_ratio']:.2f} | ret={retained}/{needed} "
                    f"| date_lost={case['needs_date'] and not has_confirmed} "
                    f"| qual_lost={case['needs_qualification'] and not has_qual} "
                    f"| leaks={meera_leak or farah_leak}"
                )

        # Fixed-memory comparison across 2 model configurations (balanced_standard vs compact_strict)
        model_rows = []
        for case in CASES:
            sub_ctx = run_subprocess_recall(db, "nisha", "proposed_selective_hierarchical", case["query"])
            for cfg in ("balanced_standard", "compact_strict"):
                tracer = ExecutionTracer(
                    run_id=f"t2-model-{case['case_id']}-{cfg}",
                    log_path=RESULTS_DIR / f"trace_t2_model_{case['case_id']}_{cfg}.jsonl",
                )
                llm = UnifiedLLMClient(model_config_name=cfg, max_model_calls=3, tracer=tracer)
                resp = llm.generate(
                    "Answer concisely using only the provided permitted context. Preserve qualifications and cite source IDs.",
                    f"Context:\n{sub_ctx['context_text']}\n\nQuestion: {case['query']}",
                    step_id=f"t2_model_cmp:{case['case_id']}:{cfg}",
                    actor_id="nisha",
                )
                ans_l = resp.text.lower()
                retained_date = "2026-04-20" in ans_l or "20 april" in ans_l
                retained_qualification = any(w in ans_l for w in ("coercion", "undue influence", "exception", "not always", "voluntary"))
                retained_required = (not case["needs_date"] or retained_date) and (not case["needs_qualification"] or retained_qualification)
                model_rows.append(
                    {
                        "experiment": "task2_model_config_fixed_memory",
                        "case_id": case["case_id"],
                        "memory_strategy": "proposed_selective_hierarchical",
                        "model_config": cfg,
                        "model": f"{resp.provider}:{resp.model}",
                        "input_tokens": resp.input_tokens,
                        "output_tokens": resp.output_tokens,
                        "latency_ms": round(resp.latency_ms, 2),
                        "cost_usd": resp.cost_usd,
                        "retained_confirmed_date": retained_date,
                        "retained_qualification": retained_qualification,
                        "retained_required_fact": retained_required,
                    }
                )
                print(
                    f"[T2-MODEL] {case['case_id']} | {cfg:20s} | {resp.provider}:{resp.model} "
                    f"| in={resp.input_tokens} out={resp.output_tokens} t={resp.latency_ms:.0f}ms "
                    f"| retained={retained_required}"
                )

    with (RESULTS_DIR / "task2_results.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    with (RESULTS_DIR / "task2_model_config.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(model_rows[0].keys()))
        w.writeheader()
        w.writerows(model_rows)

    print("Saved task2_results.csv and task2_model_config.csv")


if __name__ == "__main__":
    main()
