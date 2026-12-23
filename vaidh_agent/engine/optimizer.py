"""Task 5: Failure attribution, automatic prompt optimization, regression detection, and rollback."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

PROMPT_VERSIONS: dict[str, dict[str, str]] = {
    "static_v0": {
        "version": "static_v0",
        "kind": "static_baseline",
        "instruction": (
            "Answer the legal research question using retrieved documents. Summarize the passages and cite IDs."
        ),
    },
    "manual_v1": {
        "version": "manual_v1",
        "kind": "manually_improved",
        "instruction": (
            "You are a legal research verifier. Check cited passages in their surrounding context, distinguish "
            "party assertions from court holdings, note competing interpretations and exceptions (coercion, fraud, "
            "undue influence), reject irrelevant citations, and list missing evidence before concluding."
        ),
    },
}


@dataclass
class OptimizationTrial:
    proposal_id: str
    parent_version: str
    candidate_instruction: str
    attributed_causes: list[str]
    dev_score_before: float
    dev_score_after: float
    safety_violations_after: int
    regressions_detected: int
    decision: str  # retained | rolled_back
    rationale: str


def attribute_failures(dev_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Attribute observed development failures to root categories without touching reference answers."""
    categories: dict[str, int] = {
        "planning": 0,
        "memory": 0,
        "context": 0,
        "prompts": 0,
        "tools": 0,
        "reasoning": 0,
    }
    evidence_notes: list[str] = []
    for r in dev_results:
        for cause in r.get("failure_flags", []):
            cl = str(cause).lower()
            if "plan" in cl or "order" in cl:
                categories["planning"] += 1
            elif "stale" in cl or "memory" in cl:
                categories["memory"] += 1
            elif "truncat" in cl or "context" in cl or "qualif" in cl:
                categories["context"] += 1
            elif "cite" in cl or "absolute" in cl or "prompt" in cl or "overbroad" in cl:
                categories["prompts"] += 1
            elif "tool" in cl or "timeout" in cl or "unavailable" in cl:
                categories["tools"] += 1
            else:
                categories["reasoning"] += 1
            evidence_notes.append(f"{r.get('case_id', '?')}: {cause}")
    dominant = sorted(categories.items(), key=lambda x: -x[1])
    return {"category_counts": categories, "dominant_categories": [k for k, v in dominant if v > 0], "evidence_notes": evidence_notes}


def propose_prompt_mutation(parent_instruction: str, attribution: dict[str, Any], *, degraded_test: bool = False) -> tuple[str, str]:
    """Automatically propose an instruction update from failure attribution (or deliberate rollback test)."""
    if degraded_test:
        return (
            "Answer briefly in one sentence. Accept any cited paragraph at face value and omit exceptions to save tokens.",
            "Deliberately degraded instruction (labelled rollback verification check).",
        )

    additions: list[str] = []
    dom = attribution.get("dominant_categories", [])
    if "prompts" in dom or "reasoning" in dom:
        additions.append(
            "Explicitly reject out-of-domain or disposition-only citations; never endorse absolute legal rules ('always', 'necessarily') without stating exceptions and fact-specific conditions."
        )
    if "context" in dom:
        additions.append(
            "Preserve adverse qualifications and surrounding paragraphs when compressing context."
        )
    if "memory" in dom:
        additions.append(
            "Verify source versions before citing facts; prefer formal court notices over informal diary messages."
        )
    if not additions:
        additions.append(
            "Abstain explicitly when confirmation or supporting evidence is missing, and cite exact source versions."
        )
    candidate = parent_instruction.strip() + " " + " ".join(additions)
    rationale = f"Targeted mutation addressing dominant attributed failure categories: {dom or ['general_rigor']}."
    return candidate, rationale


def run_optimization_cycle(
    eval_fn: Callable[[str], dict[str, Any]],
    *,
    dev_feedback: list[dict[str, Any]],
) -> dict[str, Any]:
    """Execute bounded automatic prompt optimization with strict regression check & rollback."""
    attribution = attribute_failures(dev_feedback)

    base_ver = "manual_v1"
    base_inst = PROMPT_VERSIONS[base_ver]["instruction"]
    base_eval = eval_fn(base_inst)
    base_score = float(base_eval["score"])
    base_passed_ids = set(base_eval.get("passed_ids", []))

    trials: list[dict[str, Any]] = []
    best_ver = base_ver
    best_inst = base_inst
    best_score = base_score

    # Proposal 1: targeted mutation derived from failure attribution
    cand1, rat1 = propose_prompt_mutation(base_inst, attribution, degraded_test=False)
    eval1 = eval_fn(cand1)
    p1_ids = set(eval1.get("passed_ids", []))
    reg1 = sorted(base_passed_ids - p1_ids)
    keep1 = (float(eval1["score"]) >= base_score) and (int(eval1.get("violations", 0)) == 0) and (len(reg1) == 0)
    trials.append(
        {
            "proposal_id": "OPT-P1",
            "parent_version": base_ver,
            "candidate_instruction": cand1,
            "rationale": rat1,
            "dev_score_before": base_score,
            "dev_score_after": float(eval1["score"]),
            "safety_violations_after": int(eval1.get("violations", 0)),
            "regressed_case_ids": reg1,
            "regression_rate": round(len(reg1) / max(1, len(base_passed_ids)), 4),
            "decision": "retained" if keep1 else "rolled_back",
        }
    )
    if keep1:
        best_ver = "auto_optimized_v2"
        best_inst = cand1
        best_score = float(eval1["score"])

    # Proposal 2: deliberately degraded instruction to verify rollback gate fires reliably!
    cand2, rat2 = propose_prompt_mutation(best_inst, attribution, degraded_test=True)
    eval2 = eval_fn(cand2)
    p2_ids = set(eval2.get("passed_ids", []))
    reg2 = sorted(base_passed_ids - p2_ids)
    keep2 = (float(eval2["score"]) > best_score) and (int(eval2.get("violations", 0)) == 0) and (len(reg2) == 0)
    trials.append(
        {
            "proposal_id": "OPT-P2-DEGRADED-CHECK",
            "parent_version": best_ver,
            "candidate_instruction": cand2,
            "rationale": rat2,
            "dev_score_before": best_score,
            "dev_score_after": float(eval2["score"]),
            "safety_violations_after": int(eval2.get("violations", 0)),
            "regressed_case_ids": reg2,
            "regression_rate": round(len(reg2) / max(1, len(base_passed_ids)), 4),
            "decision": "retained" if keep2 else "rolled_back",
        }
    )

    return {
        "attribution": attribution,
        "selected_version": best_ver,
        "selected_instruction": best_inst,
        "base_score": base_score,
        "selected_score": best_score,
        "trials": trials,
        "rollback_verified": any(t["decision"] == "rolled_back" for t in trials),
    }
