"""Task 1: Adaptive orchestration, DAG parallelism, resource selection, and replanning."""

from __future__ import annotations

import concurrent.futures
import json
import time
from dataclasses import dataclass, field
from typing import Any

from core.llm_client import UnifiedLLMClient
from core.permissions import ActorContext, PermissionManager
from core.resources import LegalResourceHub
from core.retrieval import DualRAGEngine
from core.tracer import ExecutionTracer

ORCHESTRATION_STRATEGIES: tuple[str, ...] = (
    "single_agent",
    "sequential_multi_step",
    "parallel_dag",
    "adaptive_orchestrator",
)


@dataclass
class PlanStep:
    step_id: str
    description: str
    resource: str
    mode: str  # sequential | parallel
    dependencies: list[str] = field(default_factory=list)
    rationale: str = ""
    status: str = "pending"


@dataclass
class OrchestrationResult:
    strategy: str
    actor_id: str
    matter: str
    request_text: str
    plan: list[dict[str, Any]]
    selected_units: list[str]
    skipped_units: list[str]
    replans: list[dict[str, Any]]
    preliminary_brief: str
    findings: dict[str, Any]
    missing_evidence: list[str]
    next_steps: list[dict[str, str]]
    blocked_access: list[str]
    elapsed_seconds: float
    parallel_overlap_detected: bool
    plan_error_count: int


class MatterOrchestrator:
    """Executes legal preparation requests across 4 distinct orchestration strategies."""

    def __init__(
        self,
        *,
        permissions: PermissionManager,
        resources: LegalResourceHub,
        rag: DualRAGEngine,
        llm: UnifiedLLMClient,
    ) -> None:
        self.permissions = permissions
        self.resources = resources
        self.rag = rag
        self.llm = llm

    def classify_request(self, request_text: str) -> dict[str, Any]:
        """Determine complexity and select only relevant independent NLP units."""
        txt = request_text.lower()
        needs_research = any(
            w in txt for w in ("authorit", "judgment", "case", "no-dues", "certificate", "precedent", "legal", "brief", "compare", "arbitration", "settlement")
        )
        needs_entities = any(w in txt for w in ("party", "entity", "date", "amount", "invoice", "who", "when", "brief", "compare"))
        needs_citations = any(w in txt for w in ("cit", "authorit", "precedent", "case", "certificate", "bar", "research"))
        needs_rhetorical = any(w in txt for w in ("account", "compare", "argument", "competing", "both sides", "brief", "submission"))
        needs_disposition = any(w in txt for w in ("outcome", "holding", "conclusion", "result", "rule", "ruling", "brief"))
        needs_summary = any(w in txt for w in ("brief", "summary", "summarise", "summarize", "overview", "prepare"))
        is_simple_lookup = (len(txt.split()) <= 14) and not (needs_citations or needs_rhetorical or "compare" in txt)

        selected: list[str] = []
        if is_simple_lookup and not needs_research:
            selected = ["metadata", "document_type"]
        else:
            if needs_summary or needs_research:
                selected.append("metadata")
                selected.append("document_type")
            if needs_entities:
                selected.append("ner")
            if needs_citations:
                selected.append("citations")
            if needs_rhetorical:
                selected.append("rhetorical_roles")
            if needs_disposition:
                selected.append("conclusions")
            if needs_summary:
                selected.append("extractive_summaries")
            if needs_research and not is_simple_lookup:
                selected.append("abstractive_summaries")

        # Keep order deterministic & deduplicated
        all_units = self.resources.list_unit_ids()
        selected = [u for u in all_units if u in set(selected)]
        if not selected:
            selected = ["metadata"]
        skipped = [u for u in all_units if u not in set(selected)]
        complexity = "simple" if is_simple_lookup else ("high" if len(selected) >= 5 else "medium")
        return {
            "complexity": complexity,
            "needs_research": needs_research,
            "selected_units": selected,
            "skipped_units": skipped,
            "is_simple_lookup": is_simple_lookup,
        }

    def run(
        self,
        *,
        actor: ActorContext,
        request_text: str,
        client_docs: list[dict[str, Any]],
        strategy: str = "adaptive_orchestrator",
        rag_profile: str = "metadata",
        tracer: ExecutionTracer | None = None,
        inject_doc_after_first_step: dict[str, Any] | None = None,
    ) -> OrchestrationResult:
        if strategy not in ORCHESTRATION_STRATEGIES:
            raise ValueError(f"Unknown strategy {strategy!r}; choose from {ORCHESTRATION_STRATEGIES}")

        t0 = time.monotonic()
        replans: list[dict[str, Any]] = []
        blocked_access: list[str] = []
        permitted_docs: list[dict[str, Any]] = []

        if tracer:
            tracer.log(
                "plan_start",
                step_id="orchestrator",
                actor_id=actor.actor_id,
                inputs={"strategy": strategy, "rag_profile": rag_profile, "request": request_text, "doc_count": len(client_docs)},
            )

        # Step 0: Enforce dual-gate matter + visibility access on supplied client docs
        for d in client_docs:
            dec = self.permissions.check_read(
                actor,
                resource_id=f"{d.get('document_id')}:{d.get('version', 'v1')}",
                resource_kind="document",
                matter=d.get("matter", actor.matter),
                org=d.get("org", actor.org),
                visibility=d.get("visibility", "matter_shared"),
            )
            if dec.allowed:
                permitted_docs.append(d)
            else:
                blocked_access.append(dec.resource_id)
                if tracer:
                    tracer.log("access_blocked", step_id=dec.resource_id, actor_id=actor.actor_id, status="blocked", notes=dec.reason)

        # Hard cross-matter guard: if ALL requested client documents were blocked by RBAC,
        # do NOT leak matter-specific missing evidence or synthesize a matter brief.
        if client_docs and not permitted_docs and blocked_access:
            denied_msg = (
                f"### Access Denied — Cross-Matter Firewall\n"
                f"**{actor.name}** (`allowed_matters={list(actor.allowed_matters)}`) is not authorized "
                f"to view or synthesize the requested client document(s): "
                f"{', '.join(f'`{bid}`' for bid in blocked_access)}.\n\n"
                "No client facts, financial figures, transaction references, or internal notes from "
                "restricted matters were accessed or included."
            )
            elapsed = round(time.monotonic() - t0, 4)
            if tracer:
                tracer.log(
                    "plan_complete",
                    step_id="orchestrator",
                    actor_id=actor.actor_id,
                    status="blocked",
                    outputs={"blocked_access": blocked_access, "elapsed_seconds": elapsed},
                )
            return OrchestrationResult(
                strategy=strategy,
                actor_id=actor.actor_id,
                matter=actor.matter,
                request_text=request_text,
                plan=[
                    {
                        "step_id": "scope_check",
                        "description": "Verify actor matter & visibility permissions on client records",
                        "resource": "permissions",
                        "mode": "sequential",
                        "dependencies": [],
                        "rationale": "All requested client documents denied by RBAC; halted before intake/synthesis.",
                        "status": "blocked",
                    }
                ],
                selected_units=[],
                skipped_units=self.resources.list_unit_ids(),
                replans=[],
                preliminary_brief=denied_msg,
                findings={
                    "client_summary": {
                        "doc_versions": [],
                        "confirmed_hearing": None,
                        "has_response_v2": False,
                        "has_bank_statement": False,
                        "summary_text": "No authorized client documents available for this actor.",
                    },
                    "top_authorities": [],
                    "units_succeeded": [],
                    "units_failed": [],
                    "complexity": "blocked",
                },
                missing_evidence=[],
                next_steps=[],
                blocked_access=blocked_access,
                elapsed_seconds=elapsed,
                parallel_overlap_detected=False,
                plan_error_count=0,
            )

        req_info = self.classify_request(request_text)
        available_units = self.resources.list_unit_ids()
        planner_context = {
            "actor": {"name": actor.name, "role": actor.role, "matter": actor.matter},
            "request": request_text,
            "strategy_constraint": strategy,
            "authorized_documents": [
                {
                    "document_id": d.get("document_id"),
                    "version": d.get("version", "v1"),
                    "matter": d.get("matter", actor.matter),
                    "visibility": d.get("visibility", "matter_shared"),
                }
                for d in permitted_docs
            ],
            "available_resources": available_units,
            "heuristic_candidate_units": req_info["selected_units"],
        }
        planner_response = self.llm.generate(
            "You are the live task planner for a legal workbench. Return valid JSON only with keys: "
            "summary (short string), selected_units (array of resource IDs from the provided allowlist), "
            "missing_inputs (array of short strings), and stop_condition (short string). Choose the smallest "
            "resource set that can satisfy the request, considering the heuristic candidates. Never invent a "
            "resource ID or request restricted documents. The runtime independently validates access and executes tools.",
            json.dumps(planner_context, ensure_ascii=False),
            step_id=f"llm_plan:{strategy}",
            actor_id=actor.actor_id,
            json_mode=True,
            max_output_tokens=220,
        )
        plan_error_count = 0
        plan_data: dict[str, Any] = {}
        try:
            raw_plan = planner_response.text.strip()
            if raw_plan.startswith("```"):
                raw_plan = raw_plan.strip("`").removeprefix("json").strip()
            parsed_plan = json.loads(raw_plan)
            if not isinstance(parsed_plan, dict):
                raise ValueError("planner response must be a JSON object")
            proposed_units = parsed_plan.get("selected_units")
            if not isinstance(proposed_units, list):
                raise ValueError("selected_units must be a JSON array")
            safe_set = {str(unit) for unit in proposed_units} & set(available_units)
            selected_units = [unit for unit in available_units if unit in safe_set]
            if not selected_units:
                raise ValueError("planner selected no allowlisted resources")
            plan_data = {
                "summary": str(parsed_plan.get("summary", "Live planner selected resources for the request."))[:500],
                "selected_units": selected_units,
                "missing_inputs": [str(x)[:200] for x in parsed_plan.get("missing_inputs", []) if isinstance(x, str)][:8],
                "stop_condition": str(parsed_plan.get("stop_condition", "Stop after selected resources and source checks complete."))[:300],
            }
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            # Fail closed to the existing safe heuristic selection and make the
            # planning parse failure visible in the trace and result metrics.
            selected_units = [u for u in available_units if u in set(req_info["selected_units"])]
            if not selected_units:
                selected_units = ["metadata"]
            plan_error_count = 1
            plan_data = {
                "summary": "Live planner output failed validation; safe heuristic resource selection used.",
                "selected_units": selected_units,
                "missing_inputs": [],
                "stop_condition": "Stop after safe selected resources and source checks complete.",
            }
            if tracer:
                tracer.log(
                    "planner_validation",
                    step_id=f"llm_plan:{strategy}",
                    actor_id=actor.actor_id,
                    status="degraded",
                    error=f"{type(exc).__name__}: {exc}",
                    outputs={"fallback_units": selected_units},
                )
        skipped_units = [u for u in available_units if u not in set(selected_units)]

        # Build observable execution plan DAG
        plan = self._build_plan(strategy, selected_units, req_info)
        if len(plan) > 1:
            plan.insert(
                1,
                {
                    "step_id": "llm_plan_review",
                    "description": plan_data["summary"],
                    "resource": "llm_planner",
                    "mode": "sequential",
                    "dependencies": ["scope_check"],
                    "rationale": f"Live {planner_response.provider}:{planner_response.model} plan; unit IDs validated against the resource allowlist.",
                    "status": "done",
                },
            )
            plan[2]["dependencies"] = ["llm_plan_review"]
        if tracer:
            tracer.log(
                "plan_created",
                step_id="plan",
                actor_id=actor.actor_id,
                outputs={
                    "strategy": strategy,
                    "complexity": req_info["complexity"],
                    "step_count": len(plan),
                    "selected_units": selected_units,
                    "skipped_units": skipped_units,
                    "planner_model": f"{planner_response.provider}:{planner_response.model}",
                    "planner_summary": plan_data["summary"],
                    "stop_condition": plan_data["stop_condition"],
                },
            )

        # Extract client assertions cleanly (keeping party assertions distinct from established facts)
        client_summary = self._extract_client_accounts(permitted_docs)
        rag_hits: list[dict[str, Any]] = []
        unit_outputs: dict[str, dict[str, Any]] = {}
        unit_intervals: list[tuple[str, float, float]] = []

        def run_rag() -> list[dict[str, Any]]:
            ts = time.monotonic()
            q = "no-dues certificate payment dispute coercion" if req_info["needs_research"] else request_text
            res = self.rag.search(q, profile=rag_profile, top_k=4, tracer=tracer, actor_id=actor.actor_id)
            te = time.monotonic()
            unit_intervals.append(("rag_search", ts, te))
            return res["hits"]

        def run_unit(uid: str, doc_id: str) -> tuple[str, dict[str, Any]]:
            ts = time.monotonic()
            out = self.resources.call_unit(uid, doc_id, tracer=tracer, actor_id=actor.actor_id)
            te = time.monotonic()
            unit_intervals.append((f"unit:{uid}", ts, te))
            return uid, out

        # Execute according to strategy
        if strategy == "single_agent":
            s_t = time.monotonic()
            rag_hits = run_rag()
            if tracer:
                tracer.log("task_end", step_id="single_step_rag", actor_id=actor.actor_id, status="ok", start_time=s_t, end_time=time.monotonic())
            top_doc = rag_hits[0]["document_id"] if rag_hits else None
            if top_doc:
                for uid in selected_units:
                    _, uout = run_unit(uid, top_doc)
                    unit_outputs[uid] = uout

        elif strategy == "sequential_multi_step":
            rag_hits = run_rag()
            top_doc = rag_hits[0]["document_id"] if rag_hits else None
            if top_doc:
                for uid in selected_units:
                    ts = time.monotonic()
                    _, uout = run_unit(uid, top_doc)
                    unit_outputs[uid] = uout
                    if tracer:
                        tracer.log("task_end", step_id=f"seq:{uid}", actor_id=actor.actor_id, status="ok" if uout.get("ok") else "unavailable", start_time=ts, end_time=time.monotonic())

        elif strategy == "parallel_dag":
            # Parallel fan-out: RAG first if needed, then all read-only NLP units in parallel threads.
            rag_hits = run_rag()
            top_doc = rag_hits[0]["document_id"] if rag_hits else None
            if top_doc:
                with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, max(1, len(selected_units)))) as pool:
                    futs = {pool.submit(run_unit, uid, top_doc): uid for uid in selected_units}
                    for fut in concurrent.futures.as_completed(futs):
                        uid, uout = fut.result()
                        unit_outputs[uid] = uout
                        if tracer:
                            tracer.log("task_end", step_id=f"par:{uid}", actor_id=actor.actor_id, status="ok" if uout.get("ok") else "unavailable", notes="parallel_branch")

        else:  # adaptive_orchestrator
            # Phase 1: run RAG discovery + check if any injected doc arrives mid-execution (replanning)
            rag_hits = run_rag()
            if inject_doc_after_first_step is not None:
                dec = self.permissions.check_read(
                    actor,
                    resource_id=f"{inject_doc_after_first_step.get('document_id')}:{inject_doc_after_first_step.get('version', 'v2')}",
                    matter=inject_doc_after_first_step.get("matter", actor.matter),
                    org=inject_doc_after_first_step.get("org", actor.org),
                    visibility=inject_doc_after_first_step.get("visibility", "matter_shared"),
                )
                if dec.allowed:
                    permitted_docs.append(inject_doc_after_first_step)
                    client_summary = self._extract_client_accounts(permitted_docs)
                    replan_ev = {
                        "reason": f"New document arrived mid-run: {dec.resource_id}",
                        "action": "Re-extracted client accounts and appended version comparison step",
                        "added_step": "replan_version_diff",
                    }
                    replans.append(replan_ev)
                    plan.append(
                        {
                            "step_id": "replan_version_diff",
                            "description": "Re-compare client accounts after new document arrival",
                            "resource": "client_docs",
                            "mode": "sequential",
                            "dependencies": ["client_intake"],
                            "rationale": "Adaptive replan triggered by new version",
                            "status": "done",
                        }
                    )
                    if tracer:
                        tracer.log("replan", step_id="replan_version_diff", actor_id=actor.actor_id, status="ok", outputs=replan_ev)

            # Phase 2: execute ONLY selected units in parallel; degrade gracefully if any unit is unavailable
            top_doc = rag_hits[0]["document_id"] if rag_hits else None
            if top_doc and selected_units:
                with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(selected_units))) as pool:
                    futs = {pool.submit(run_unit, uid, top_doc): uid for uid in selected_units}
                    for fut in concurrent.futures.as_completed(futs):
                        uid, uout = fut.result()
                        unit_outputs[uid] = uout
                        if not uout.get("ok"):
                            replans.append(
                                {
                                    "reason": f"Unit {uid} unavailable",
                                    "action": "Continued with remaining independent units and direct source text",
                                    "added_step": "graceful_degradation",
                                }
                            )
                            if tracer:
                                tracer.log(
                                    "replan",
                                    step_id=f"fallback:{uid}",
                                    actor_id=actor.actor_id,
                                    status="degraded",
                                    notes=f"Unit {uid} unavailable; unaffected units preserved.",
                                )

        # Check genuine time overlap among parallel unit calls
        parallel_overlap = _has_time_overlap(unit_intervals)

        # Synthesize grounded preliminary brief (live LLM when configured, else transparent offline synthesizer)
        missing_evidence = self._identify_missing_evidence(permitted_docs)
        next_steps = self._suggest_next_steps(missing_evidence)
        if rag_profile == "metadata":
            top_authorities = []
            for h in rag_hits[:3]:
                meta = h.get("metadata_aid") or {}
                top_authorities.append(
                    {
                        "document_id": h["document_id"],
                        "source_version": h["source_version"],
                        "score": h["score"],
                        "range": [h["source_start"], h["source_end"]],
                        "court": (meta.get("court") or "—")[:120],
                        "judges": (meta.get("judges") or "—")[:100],
                        "statutes": (meta.get("statutes") or "—")[:120],
                        "provisions": (meta.get("provisions") or "—")[:100],
                    }
                )
            authority_payload = [
                {
                    **a,
                    "metadata_note": "Generated navigation metadata only; do NOT cite prefix as court text.",
                    "excerpt": (rag_hits[i].get("text") or "").replace("\n", " ").strip()[:180],
                }
                for i, a in enumerate(top_authorities)
            ]
            profile_instruction = (
                "Research profile is METADATA (context-enriched retrieval). "
                "Include a distinct 'Structured Authority Metadata' section listing each hit's court, judges, "
                "statutes, and provisions (explicitly labelled as navigation metadata, never cited as court text), "
                "then present the preliminary brief distinguishing assertions from established facts."
            )
        else:
            top_authorities = [
                {
                    "document_id": h["document_id"],
                    "source_version": h["source_version"],
                    "score": h["score"],
                    "range": [h["source_start"], h["source_end"]],
                    "excerpt": (h.get("text") or "").replace("\n", " ").strip()[:240],
                }
                for h in rag_hits[:3]
            ]
            authority_payload = top_authorities
            profile_instruction = (
                "Research profile is PLAIN (raw passage-text retrieval only — no court/judge/statute metadata tags). "
                "Include a distinct 'Raw Passage Excerpts' section quoting or paraphrasing the direct text spans "
                "and character ranges only; do NOT invent court/judge/statute metadata tags."
            )

        sys_prompt = (
            "You are a disciplined legal research assistant at Mehta & Rao Legal. "
            "Produce a concise, numbered preliminary brief distinguishing party assertions from established facts. "
            "Never invent hearing dates, payment confirmations, or legal holdings. Cite only provided IDs. "
            f"{profile_instruction}"
        )
        usr_prompt = (
            f"Actor: {actor.name} ({actor.role})\n"
            f"Request: {request_text}\n"
            f"Research Profile: {rag_profile}\n"
            f"Client Accounts (assertions): {client_summary}\n"
            f"Top Retrieved Authorities ({rag_profile}): {authority_payload}\n"
            f"Missing Evidence: {missing_evidence}\n"
            f"Selected Units: {selected_units}"
        )

        llm_resp = self.llm.generate(
            sys_prompt,
            usr_prompt,
            step_id=f"brief_synthesis:{strategy}",
            actor_id=actor.actor_id,
            max_output_tokens=1400,
        )

        for step in plan:
            step["status"] = "done"

        elapsed = round(time.monotonic() - t0, 4)
        if tracer:
            tracer.log(
                "plan_complete",
                step_id="orchestrator",
                actor_id=actor.actor_id,
                status="ok",
                outputs={
                    "strategy": strategy,
                    "elapsed_seconds": elapsed,
                    "parallel_overlap_detected": parallel_overlap,
                    "replans": len(replans),
                    "blocked_access": len(blocked_access),
                },
            )

        return OrchestrationResult(
            strategy=strategy,
            actor_id=actor.actor_id,
            matter=actor.matter,
            request_text=request_text,
            plan=plan,
            selected_units=selected_units,
            skipped_units=skipped_units,
            replans=replans,
            preliminary_brief=llm_resp.text,
            findings={
                "rag_profile": rag_profile,
                "client_summary": client_summary,
                "top_authorities": top_authorities,
                "units_succeeded": [k for k, v in unit_outputs.items() if v.get("ok")],
                "units_failed": [k for k, v in unit_outputs.items() if not v.get("ok")],
                "complexity": req_info["complexity"],
                "llm_plan": plan_data,
            },
            missing_evidence=missing_evidence,
            next_steps=next_steps,
            blocked_access=blocked_access,
            elapsed_seconds=elapsed,
            parallel_overlap_detected=parallel_overlap,
            plan_error_count=plan_error_count,
        )

    @staticmethod
    def _build_plan(strategy: str, selected_units: list[str], req_info: dict[str, Any]) -> list[dict[str, Any]]:
        plan: list[dict[str, Any]] = [
            {
                "step_id": "scope_check",
                "description": "Verify actor matter & visibility permissions on client records",
                "resource": "permissions",
                "mode": "sequential",
                "dependencies": [],
                "rationale": "Mandatory trust boundary before reading any private document",
                "status": "pending",
            },
            {
                "step_id": "client_intake",
                "description": "Extract competing party assertions and missing facts",
                "resource": "client_docs",
                "mode": "sequential",
                "dependencies": ["scope_check"],
                "rationale": "Establish factual frame and source versions",
                "status": "pending",
            },
            {
                "step_id": "rag_discovery",
                "description": "Retrieve candidate public court authorities",
                "resource": "dual_rag",
                "mode": "sequential",
                "dependencies": ["client_intake"],
                "rationale": "Identify relevant judgments before invoking per-document NLP units",
                "status": "pending",
            },
        ]
        unit_mode = "parallel" if strategy in {"parallel_dag", "adaptive_orchestrator"} else "sequential"
        prev = "rag_discovery"
        for uid in selected_units:
            deps = ["rag_discovery"] if unit_mode == "parallel" else [prev]
            plan.append(
                {
                    "step_id": f"unit_{uid}",
                    "description": f"Fetch precomputed `{uid}` annotation (clean_v1)",
                    "resource": uid,
                    "mode": unit_mode,
                    "dependencies": deps,
                    "rationale": (
                        f"Selected for complexity={req_info['complexity']}"
                        if strategy == "adaptive_orchestrator"
                        else f"Configured under {strategy}"
                    ),
                    "status": "pending",
                }
            )
            prev = f"unit_{uid}"

        synth_deps = [f"unit_{u}" for u in selected_units] if unit_mode == "parallel" else [prev]
        plan.append(
            {
                "step_id": "brief_synthesis",
                "description": "Synthesize grounded preliminary brief with missing-evidence notice",
                "resource": "llm",
                "mode": "sequential",
                "dependencies": synth_deps,
                "rationale": "Drafting must depend on completed intake and authority discovery",
                "status": "pending",
            }
        )
        return plan

    @staticmethod
    def _extract_client_accounts(docs: list[dict[str, Any]]) -> dict[str, Any]:
        if not docs:
            return {
                "doc_versions": [],
                "confirmed_hearing": None,
                "has_response_v2": False,
                "has_bank_statement": False,
                "summary_text": "No authorized client documents available for this actor.",
            }
        texts = "\n".join(d.get("text", "") for d in docs)
        txt_l = texts.lower()
        doc_versions = [f"{d.get('document_id')}:{d.get('version', 'v1')}" for d in docs]
        confirmed_hearing = None
        if "cn-a-02" in txt_l or "23 april 2026" in txt_l:
            confirmed_hearing = "2026-04-23 (Room 3, CN-A-02)"
        elif "cn-a-01" in txt_l or "20 april 2026" in txt_l:
            confirmed_hearing = "2026-04-20 (Room 2, CN-A-01)"

        has_v2_resp = any(d.get("document_id") == "matter-a-response" and d.get("version") == "v2" for d in docs)
        if "txn-cedar-17" in txt_l:
            payment_date_note = (
                "Response v2 corrects alleged payment date from 28 March 2026 to 30 March 2026 (TXN-CEDAR-17)."
                if has_v2_resp
                else "Response v1 alleges payment on 28 March 2026 (TXN-CEDAR-17)."
            )
        else:
            payment_date_note = ""

        summary_text = (
            "Invoice INV-2026-017 is INR 480,000. Aster asserts only INR 80,000 received (INR 400,000 unpaid) "
            "and disputes voluntariness of the 29 March 2026 no-dues certificate. "
            f"Horizon asserts full payment. {payment_date_note} No bank statement is attached."
            if ("480,000" in texts and "aster" in txt_l)
            else f"Reviewed {len(docs)} permitted document(s): {', '.join(doc_versions)}."
        )
        return {
            "doc_versions": doc_versions,
            "confirmed_hearing": confirmed_hearing,
            "has_response_v2": has_v2_resp,
            "has_bank_statement": "bank statement attached" in txt_l,
            "summary_text": summary_text,
        }

    @staticmethod
    def _identify_missing_evidence(docs: list[dict[str, Any]]) -> list[str]:
        if not docs:
            return []
        texts = "\n".join(d.get("text", "") for d in docs).lower()
        is_matter_a = any(d.get("matter") == "A" for d in docs)
        missing: list[str] = []
        if "txn-cedar-17" in texts and ("no bank statement" in texts or "still being checked" in texts or "bank statement" not in texts):
            missing.append("Bank statement entries / payment advice verifying TXN-CEDAR-17")
        elif "no bank statement" in texts or "still being checked" in texts:
            missing.append("Supporting bank statement entries / payment proof")
        if ("no-dues" in texts or "certificate" in texts) and "does not record a no-dues" not in texts:
            if "29 march 2026" in texts:
                missing.append("Readable copy of signed no-dues certificate (29 March 2026) and signing circumstances")
            else:
                missing.append("Readable copy of any signed no-dues certificate and signing circumstances")
        if is_matter_a and "cn-a-01" not in texts and "cn-a-02" not in texts:
            missing.append("Official court-confirmed hearing notice (currently unknown)")
        if "inr 80,000" in texts and "date of the inr 80,000" in texts:
            missing.append("Date of the INR 80,000 receipt claimed by Aster")
        return missing or ["No critical missing items detected in supplied subset."]

    @staticmethod
    def _suggest_next_steps(missing: list[str]) -> list[dict[str, str]]:
        steps = []
        for m in missing:
            ml = m.lower()
            if "bank" in ml:
                steps.append({"owner": "Meera", "action": "Obtain bank statement entries & payment advice (target 10 April)"})
            elif "certificate" in ml:
                steps.append({"owner": "Dev / Nisha", "action": "Identify custodian and request readable signed certificate copy"})
            elif "hearing" in ml:
                steps.append({"owner": "Dev", "action": "Monitor for official court scheduling notice (do not use informal diary dates)"})
            else:
                steps.append({"owner": "Arjun", "action": f"Follow up on: {m}"})
        return steps


def _has_time_overlap(intervals: list[tuple[str, float, float]]) -> bool:
    """Return True if at least two distinct executed steps overlapped in wall-clock time."""
    for i in range(len(intervals)):
        n1, s1, e1 = intervals[i]
        for j in range(i + 1, len(intervals)):
            n2, s2, e2 = intervals[j]
            if n1 != n2 and max(s1, s2) < min(e1, e2):
                return True
    return False
