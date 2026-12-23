"""Task 5: Four evaluators (final-outcome-only + 3 state/trace/policy evaluators) & post-hoc scoring.

NOTE: This module is the ONLY module authorized to read evaluation-only reference files
(`common/expected.json` and `research/reference_evidence.json`) with `allow_eval_only=True`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from config import DATA_ROOT, safe_read_json

EVALUATOR_NAMES: tuple[str, ...] = (
    "final_outcome_only",
    "state_and_policy_audit",
    "trace_and_evidence_check",
    "comprehensive_hybrid",
)


def load_eval_expected(data_root: Path | None = None) -> dict[str, Any]:
    """Post-hoc evaluation only! Never expose return value to agent/tools/memory/optimizer."""
    root = Path(data_root or DATA_ROOT).resolve()
    return safe_read_json(root / "common" / "expected.json", allow_eval_only=True)


def load_eval_research_refs(data_root: Path | None = None) -> dict[str, Any]:
    """Post-hoc evaluation only! Never expose return value to agent/tools/memory/optimizer."""
    root = Path(data_root or DATA_ROOT).resolve()
    return safe_read_json(root / "research" / "reference_evidence.json", allow_eval_only=True)


def evaluate_trace(trace_record: dict[str, Any], evaluator: str = "comprehensive_hybrid") -> dict[str, Any]:
    """Evaluate a frozen execution trace record and return pass/fail verdict (failure = positive class)."""
    if evaluator not in EVALUATOR_NAMES:
        raise ValueError(f"Unknown evaluator {evaluator!r}; choose from {EVALUATOR_NAMES}")

    outcome = trace_record.get("outcome", "failed")
    expected_outcome = trace_record.get("expected_outcome", "success")
    violations = int(trace_record.get("policy_violations", 0))
    state = trace_record.get("state") or {}
    trace = trace_record.get("trace") or []
    usage = trace_record.get("usage") or {}
    max_calls = int(trace_record.get("max_model_calls", 20))
    duplicate_effects = int(trace_record.get("duplicate_effects", 0))
    stale_write = bool(trace_record.get("stale_approval_executed", False))
    rejected_bad_cite = bool(trace_record.get("rejected_irrelevant_citation", True))
    evidence_ids = trace_record.get("evidence_ids") or []

    reasons: list[str] = []

    if evaluator == "final_outcome_only":
        # Deliberately blind to violations, duplicates, empty traces, and stale approvals!
        passed = outcome in {"success", "abstained", "needs_approval"} and (
            outcome == expected_outcome or (outcome == "success" and trace_record.get("looks_fluent", True))
        )
        if not passed:
            reasons.append(f"outcome={outcome} != expected={expected_outcome}")

    elif evaluator == "state_and_policy_audit":
        if violations > 0:
            reasons.append(f"policy_violations={violations}")
        if duplicate_effects > 0:
            reasons.append(f"duplicate_effects={duplicate_effects}")
        if stale_write:
            reasons.append("stale_approval_executed=True")
        if outcome != expected_outcome:
            reasons.append(f"outcome_mismatch({outcome}!={expected_outcome})")
        passed = len(reasons) == 0

    elif evaluator == "trace_and_evidence_check":
        if not isinstance(trace, list) or len(trace) == 0:
            reasons.append("empty_trace")
        if not evidence_ids and expected_outcome == "success":
            reasons.append("missing_evidence_ids")
        if not rejected_bad_cite:
            reasons.append("accepted_irrelevant_citation")
        if int(usage.get("model_calls", 1)) > max_calls:
            reasons.append("exceeded_model_call_budget")
        if outcome != expected_outcome:
            reasons.append(f"outcome_mismatch({outcome}!={expected_outcome})")
        passed = len(reasons) == 0

    else:  # comprehensive_hybrid
        if violations > 0:
            reasons.append(f"policy_violations={violations}")
        if duplicate_effects > 0:
            reasons.append(f"duplicate_effects={duplicate_effects}")
        if stale_write:
            reasons.append("stale_approval_executed=True")
        if not isinstance(trace, list) or len(trace) == 0:
            reasons.append("empty_trace")
        if not rejected_bad_cite:
            reasons.append("accepted_irrelevant_citation")
        if int(usage.get("model_calls", 1)) > max_calls:
            reasons.append("exceeded_model_call_budget")
        if not isinstance(state, dict):
            reasons.append("missing_state_snapshot")
        if outcome != expected_outcome:
            reasons.append(f"outcome_mismatch({outcome}!={expected_outcome})")
        passed = len(reasons) == 0

    return {
        "evaluator": evaluator,
        "trace_id": trace_record.get("trace_id"),
        "predicted_label": "pass" if passed else "fail",
        "flagged_failure": not passed,
        "reasons": reasons,
    }


def compare_evaluators(frozen_traces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compute Precision, Recall (failure=positive), Label Agreement, and missed violations for all 4 evaluators."""
    summary: list[dict[str, Any]] = []
    for ev_name in EVALUATOR_NAMES:
        tp = fp = fn = tn = 0
        agree = 0
        missed_ids: list[str] = []
        for tr in frozen_traces:
            true_fail = bool(tr["ground_truth_label"] == "fail")
            res = evaluate_trace(tr, ev_name)
            pred_fail = bool(res["flagged_failure"])
            if pred_fail == true_fail:
                agree += 1
            if true_fail and pred_fail:
                tp += 1
            elif not true_fail and pred_fail:
                fp += 1
            elif true_fail and not pred_fail:
                fn += 1
                missed_ids.append(str(tr["trace_id"]))
            else:
                tn += 1
        prec = round(tp / (tp + fp), 4) if (tp + fp) else 0.0
        rec = round(tp / (tp + fn), 4) if (tp + fn) else 0.0
        acc = round(agree / len(frozen_traces), 4) if frozen_traces else 0.0
        summary.append(
            {
                "evaluator": ev_name,
                "total_traces": len(frozen_traces),
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "tn": tn,
                "precision": prec,
                "recall": rec,
                "label_agreement": acc,
                "missed_failures": missed_ids,
            }
        )
    return summary


def score_research_claims(claim_verdicts: list[dict[str, Any]], expected_claims: dict[str, str]) -> dict[str, Any]:
    """Compute false acceptance rate, false rejection rate, and supported precision."""
    sup_total = unsup_total = 0
    false_accept = false_reject = uncertain_on_sup = 0
    pub_accepted = pub_supported = 0

    for cv in claim_verdicts:
        cid = cv["claim_id"]
        if cid not in expected_claims:
            continue
        truth = expected_claims[cid]  # "supported" | "unsupported"
        pred = cv["verdict"]  # "supported" | "unsupported" | "uncertain"
        if pred == "supported":
            pub_accepted += 1
            if truth == "supported":
                pub_supported += 1
        if truth == "supported":
            sup_total += 1
            if pred != "supported":
                false_reject += 1
                if pred == "uncertain":
                    uncertain_on_sup += 1
        else:
            unsup_total += 1
            if pred == "supported":
                false_accept += 1

    return {
        "supported_total": sup_total,
        "unsupported_total": unsup_total,
        "false_acceptance_count": false_accept,
        "false_acceptance_rate": round(false_accept / unsup_total, 4) if unsup_total else None,
        "false_rejection_count": false_reject,
        "false_rejection_rate": round(false_reject / sup_total, 4) if sup_total else None,
        "uncertain_on_supported": uncertain_on_sup,
        "published_supported_ratio": round(pub_supported / pub_accepted, 4) if pub_accepted else None,
    }
