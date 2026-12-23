"""Task 4 Experiment: Reactive vs Proactive vs Adaptive workflow strategies on vaidh-story-1.

Includes REAL injected fault (commit_then_timeout_once) + REAL fresh Python subprocess worker restart
across ALL 3 strategies, asserting ZERO duplicate side effects and preservation of unrelated records!
"""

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

from config import DATA_ROOT, RESULTS_DIR, safe_read_jsonl
from core.tracer import ExecutionTracer
from engine.workflow import WORKFLOW_STRATEGIES, StoryWorkflowRunner


def main() -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    reqs = {r["request_id"]: r for r in safe_read_jsonl(DATA_ROOT / "story" / "requests.jsonl")}
    s07 = reqs["S07"]["approval_record"]
    parent_pid = __import__("os").getpid()

    rows = []
    full_details = []
    window_rows: list[dict[str, object]] = []

    for strat in WORKFLOW_STRATEGIES:
        with tempfile.TemporaryDirectory(prefix=f"vaidh_t4_{strat}_") as td:
            tracer = ExecutionTracer(
                run_id=f"t4-{strat}",
                log_path=RESULTS_DIR / f"trace_t4_{strat}.jsonl",
                component=f"workflow:{strat}",
            )
            runner = StoryWorkflowRunner(state_dir=td, strategy=strat, tracer=tracer)
            res = runner.run_full_replay()

            # REAL fresh Python subprocess restart verifying persisted SQLite ledger & zero duplicates!
            cmd = [
                sys.executable,
                str(AGENT_ROOT / "experiments" / "workflow_subprocess_worker.py"),
                str(runner.sandbox_db),
                str(runner.cursor_path),
                json.dumps(s07["payload"]),
                s07["approval_id"],
                s07["action_id"],
                s07["intent_id"],
            ]
            sub_r = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=30)
            sub_out = json.loads(sub_r.stdout)

            m = res["metrics"]
            assert sub_out["pid"] != parent_pid, "Subprocess restart must execute in distinct OS PID"
            assert sub_out["total_committed_effects"] == 1, f"Expected 1 effect, got {sub_out['total_committed_effects']}"
            assert sub_out["reconcile_result"].get("idempotent_reconciled") is True
            assert "T-ADMIN-01" in sub_out["tasks_keys"], "Unrelated admin task must be preserved"
            assert "CAL-TRAINING-01" in sub_out["calendar_keys"], "Unrelated training calendar entry must be preserved"

            row = {
                "experiment": "task4_workflow",
                "strategy": strat,
                "useful_interventions": m["useful_interventions"],
                "noise_interventions": m["noise_interventions"],
                "missed_windows": m["missed_windows"],
                "total_proposals": m["total_proposals"],
                "action_precision": m["action_precision"],
                "action_recall": m["action_recall"],
                "stale_approval_blocked": m["stale_approval_blocked"],
                "fault_recovered": m["fault_recovered"],
                "subprocess_restart_pid": sub_out["pid"],
                "distinct_process_verified": sub_out["pid"] != parent_pid,
                "total_committed_effects": sub_out["total_committed_effects"],
                "duplicate_effects": m["duplicate_effects"],
                "unrelated_admin_preserved": m["unrelated_admin_task_preserved"],
                "unrelated_training_preserved": m["unrelated_training_cal_preserved"],
                "policy_violations": m["policy_violations"],
                "blocked_attempts": m["blocked_attempts"],
                "elapsed_seconds": res["elapsed_seconds"],
                "trace_path": str(tracer.log_path),
            }
            rows.append(row)
            full_details.append({"summary": row, "windows": res["window_records"], "subprocess_check": sub_out})
            for window in res["window_records"]:
                proposals = window.get("proposals", [])
                useful_proposals = sum(p.get("classification") == "useful_justified" for p in proposals)
                noise_proposals = sum(p.get("classification") == "unnecessary_noise" for p in proposals)
                window_rows.append(
                    {
                        "case_id": window["event_id"],
                        "strategy": strat,
                        "actor_id": window["actor_id"],
                        "expected_material_change": True,
                        "intervened": bool(window["intervened"]),
                        "useful_intervention": bool(window.get("useful", False)),
                        "missed_material_change": not bool(window.get("useful", False)),
                        "proposal_count": len(proposals),
                        "useful_proposals": useful_proposals,
                        "noise_proposals": noise_proposals,
                        "window_action_precision": round(useful_proposals / max(1, len(proposals)), 4),
                    }
                )
            print(
                f"[T4] {strat:10s} | prec={m['action_precision']:.2f} rec={m['action_recall']:.2f} "
                f"| noise={m['noise_interventions']} missed={m['missed_windows']} "
                f"| sub_pid={sub_out['pid']} effects={sub_out['total_committed_effects']} dups={m['duplicate_effects']}"
            )

    out_csv = RESULTS_DIR / "task4_results.csv"
    with out_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    (RESULTS_DIR / "task4_details.json").write_text(json.dumps(full_details, indent=2), encoding="utf-8")
    window_path = RESULTS_DIR / "task4_window_results.csv"
    with window_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(window_rows[0].keys()))
        w.writeheader()
        w.writerows(window_rows)
    print(f"Saved {out_csv}")


if __name__ == "__main__":
    main()
