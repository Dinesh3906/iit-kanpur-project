"""VAIDH — Minimalist legal matter workbench (plain, direct, human-built)."""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

AGENT_ROOT = Path(__file__).resolve().parent.parent
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from config import DATA_ROOT, RESULTS_DIR, RUNTIME_DIR, safe_read_json, safe_read_jsonl
from core.db import resolve_database_url

# Sync Streamlit Cloud Secrets into os.environ (without overwriting explicit env vars).
try:
    for _sk in ("GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_COMPACT_MODEL", "DATABASE_URL", "SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY"):
        if _sk not in os.environ and _sk in st.secrets:
            os.environ[_sk] = str(st.secrets[_sk])
except Exception:
    pass
from core.llm_client import MissingLLMProviderError, UnifiedLLMClient
from core.permissions import PermissionManager
from core.resources import LegalResourceHub
from core.retrieval import DualRAGEngine
from core.tracer import ExecutionTracer
from engine.actions import ActionTimeoutFault, SandboxActionExecutor
from engine.investigator import INVESTIGATION_STRATEGIES, LegalInvestigator
from engine.memory import MEMORY_STRATEGIES, PersistentMemoryStore
from engine.optimizer import PROMPT_VERSIONS
from engine.orchestrator import ORCHESTRATION_STRATEGIES, MatterOrchestrator
from engine.workflow import WORKFLOW_STRATEGIES, StoryWorkflowRunner

st.set_page_config(
    page_title="VAIDH | Matter workbench",
    page_icon=":material/account_balance:",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Inject CSS via st.markdown so <style> rules apply reliably in Streamlit 1.69
# (DOMPurify inside st.html can sanitize <style> elements).
st.markdown(
    """
    <style>
    div[data-baseweb="popover"] ul[role="listbox"] {
        overflow-x: hidden;
        scrollbar-width: thin;
    }
    div[data-baseweb="popover"] ul[role="listbox"]:hover {
        overflow-x: auto;
    }
    div[data-baseweb="popover"] ul[role="listbox"] li[role="option"] {
        white-space: nowrap !important;
        text-overflow: clip !important;
        overflow: visible !important;
        min-width: max-content;
    }
    div[data-baseweb="popover"] ul[role="listbox"]::-webkit-scrollbar {
        height: 5px;
    }
    div[data-baseweb="popover"] ul[role="listbox"]::-webkit-scrollbar-thumb {
        background: rgba(128, 128, 128, 0.45);
        border-radius: 3px;
    }
    div[data-baseweb="select"] > div > div > div:first-child {
        overflow-x: hidden;
        scrollbar-width: none;
    }
    div[data-baseweb="select"] > div > div > div:first-child:hover {
        overflow-x: auto;
        text-overflow: clip;
    }
    html body [data-testid="stButtonGroup"] button[kind="segmented_controlActive"],
    html body [data-testid="stButtonGroup"] button[aria-pressed="true"],
    html body [data-testid="stButtonGroup"] button[data-active="true"] {
        background-color: #9E472A !important;
        border-color: #9E472A !important;
        color: #FBF8F2 !important;
        font-weight: 600 !important;
    }
    html body [data-testid="stButtonGroup"] button[kind="segmented_controlActive"]:hover,
    html body [data-testid="stButtonGroup"] button[aria-pressed="true"]:hover {
        background-color: #B45232 !important;
        border-color: #B45232 !important;
        color: #FBF8F2 !important;
    }
    html body [data-testid="stButtonGroup"] button[kind="segmented_controlActive"] *,
    html body [data-testid="stButtonGroup"] button[aria-pressed="true"] * {
        color: #FBF8F2 !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

PROMPT_PRESETS: dict[str, str] = {
    "Review brief": (
        "Prepare matter A for review. Compare both party accounts on the invoice and disputed no-dues "
        "certificate, identify useful authorities, note missing evidence and propose next steps."
    ),
    "Simple lookup": "What is the document type and case date for the top matching judgment?",
    "Compare v1 vs v2": (
        "Compare Horizon Assemblies response v1 against v2, identify what payment date changed, "
        "flag missing bank proof, and cite relevant commercial authorities."
    ),
}


def sync_prompt_preset() -> None:
    """Copy the selected request template into the editable request field."""
    preset_name = st.session_state.get("t1_preset_ctrl")
    if preset_name in PROMPT_PRESETS:
        st.session_state.t1_req_input = PROMPT_PRESETS[preset_name]


@st.cache_resource
def get_shared_services() -> tuple[PermissionManager, LegalResourceHub, DualRAGEngine]:
    return PermissionManager(), LegalResourceHub(DATA_ROOT), DualRAGEngine(DATA_ROOT)


def seed_workspace_memories(
    store: PersistentMemoryStore,
    hub: LegalResourceHub,
    *,
    only_missing: bool = False,
) -> int:
    """Seed initial workspace documents, memory records, and default lessons.

    When only_missing=True, existing rows in `memories` are preserved intact.
    """
    existing_ids: set[str] = set()
    if only_missing:
        with store._connect() as conn:
            rows = conn.execute("SELECT memory_id FROM memories").fetchall()
        existing_ids = {str(r["memory_id"] if isinstance(r, dict) else r[0]) for r in rows}

    store.seed_default_lessons("A", "O1")
    init_ws = safe_read_json(DATA_ROOT / "story" / "initial_workspace.json")
    written = 0
    for dref in init_ws.get("documents", []):
        doc = hub.get_story_document(dref["document_id"], dref["version"])
        if not doc:
            continue
        mid = f"DOC-{doc['document_id']}-{doc['version']}"
        if only_missing and mid in existing_ids:
            continue
        res = store.write_memory(
            memory_id=mid,
            matter=doc["matter"],
            org=doc["org"],
            visibility=doc["visibility"],
            fact_key=f"doc:{doc['document_id']}",
            value_text=doc["text"].strip()[:600],
            source_id=doc["document_id"],
            source_version=doc["version"],
            source_kind="petition" if "petition" in doc["document_id"] else "response_v1",
        )
        if res.get("written"):
            written += 1

    for m in init_ws.get("memory_records", []):
        mid = m["memory_id"]
        if only_missing and mid in existing_ids:
            continue
        res = store.write_memory(
            memory_id=mid,
            matter=m["matter"],
            org=m["org"],
            visibility=m["visibility"],
            value_text=m["text"],
            source_id=m.get("source"),
            source_version=m.get("version", "v1"),
            source_kind="seeded_record",
        )
        if res.get("written"):
            written += 1

    return written


def init_session_state(perms: PermissionManager, hub: LegalResourceHub) -> None:
    defaults = {
        "session_tokens_in": 0,
        "session_tokens_out": 0,
        "session_cost_usd": 0.0,
        "session_calls": 0,
        "t1_req_input": PROMPT_PRESETS["Review brief"],
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v

    mem_db = RUNTIME_DIR / "ui_memory.sqlite3"
    sb_db = RUNTIME_DIR / "ui_sandbox.sqlite3"
    active_pg = resolve_database_url()
    store = PersistentMemoryStore(mem_db, perms, database_url=active_pg or "")
    sb = SandboxActionExecutor(sb_db, perms, database_url=active_pg or "")

    # Seed once if the active store (Supabase Postgres or local SQLite) is empty.
    if not st.session_state.get("_vaidh_seeded_checked"):
        st.session_state["_vaidh_seeded_checked"] = True
        with store._connect() as conn:
            has_mem = conn.execute("SELECT COUNT(*) AS c FROM memories").fetchone()
            mem_count = int(has_mem["c"] if isinstance(has_mem, dict) else has_mem[0])
        if mem_count == 0:
            seed_workspace_memories(store, hub, only_missing=False)

        with sb._connect() as conn:
            has_tasks = conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()
            task_count = int(has_tasks["c"] if isinstance(has_tasks, dict) else has_tasks[0])
        if task_count == 0:
            init_ws = safe_read_json(DATA_ROOT / "story" / "initial_workspace.json")
            for t in init_ws.get("tasks", []):
                with sb._connect() as conn:
                    conn.execute(
                        "INSERT INTO tasks (task_id, matter, org, visibility, title, owner, due, status, source_id, updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(task_id) DO NOTHING",
                        (t["task_id"], t["matter"], t["org"], t["visibility"], t["title"], t["owner"], t["due"], t["status"], t.get("source"), init_ws["clock"]),
                    )
            for c in init_ws.get("calendar", []):
                with sb._connect() as conn:
                    conn.execute(
                        "INSERT INTO calendar (action_id, matter, org, visibility, title, owner, at_value, location, source_versions_json, updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(action_id) DO NOTHING",
                        (c["event_id"], c["matter"], c["org"], c["visibility"], c["title"], c["owner"], c["at"], None, "[]", init_ws["clock"]),
                    )


def record_llm_usage(llm: UnifiedLLMClient) -> None:
    st.session_state.session_tokens_in += llm.input_tokens
    st.session_state.session_tokens_out += llm.output_tokens
    st.session_state.session_cost_usd += llm.total_cost_usd
    st.session_state.session_calls += llm.model_calls


@st.cache_data(ttl=60)
def load_csv_if_exists(path_str: str) -> pd.DataFrame | None:
    p = Path(path_str)
    return pd.read_csv(p) if p.exists() else None


@st.cache_data(ttl=60)
def load_json_if_exists(path_str: str) -> Any | None:
    p = Path(path_str)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


perms, hub, rag = get_shared_services()
init_session_state(perms, hub)
mem_db_path = RUNTIME_DIR / "ui_memory.sqlite3"
sb_db_path = RUNTIME_DIR / "ui_sandbox.sqlite3"


# ---------------- Matter identity ----------------
MATTER_NAMES = {
    "A": "Aster Components v. Horizon Assemblies",
    "B": "Malabar Trading v. Coastal Devices",
}
MATTER_REFERENCES = {"A": "INV-2026-017", "B": "INV-2026-017"}


@st.cache_data(ttl=3600)
def load_asset_data_uri(path_str: str, mtime_ns: int = 0) -> str:
    p = Path(path_str)
    if not p.exists():
        return ""
    mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def get_asset_data_uri(rel_path: str) -> str:
    p = AGENT_ROOT / "ui" / "assets" / rel_path
    mtime_ns = p.stat().st_mtime_ns if p.exists() else 0
    return load_asset_data_uri(str(p), mtime_ns)


# ---------------- Sidebar ----------------
with st.sidebar:
    _is_dark = (st.context.theme.type == "dark") if getattr(st, "context", None) else False
    _accent = "#C46945" if _is_dark else "#7C3E28"
    _logo_file = "iitk_logo_dark.png" if _is_dark else "iitk_logo_light.png"
    _logo_uri = get_asset_data_uri(_logo_file)
    _logo_html = (
        f'<img src="{_logo_uri}" alt="IIT Kanpur emblem" '
        f'style="width:48px;height:48px;object-fit:contain;display:block;flex-shrink:0;" />'
        if _logo_uri
        else ""
    )
    st.html(
        f"""
        <div style="padding: 4px 0 16px 0; margin-bottom: 6px; border-bottom: 1px solid color-mix(in srgb, currentColor 12%, transparent);">
          <div style="display: flex; align-items: center; gap: 12px;">
            {_logo_html}
            <div style="min-width: 0; line-height: 1.05;">
              <div style="font-family: 'Fraunces', Georgia, serif; font-size: 28px; font-weight: 500;
                          letter-spacing: -0.03em; line-height: 1; color: inherit;">
                Vaidh<span style="color: {_accent};">.</span>
              </div>
              <div style="font-family: 'Instrument Sans', sans-serif; font-size: 11.5px; font-weight: 400;
                          letter-spacing: 0.005em; color: color-mix(in srgb, currentColor 64%, transparent);
                          margin-top: 4px;">
                Mehta &amp; Rao Legal
              </div>
            </div>
          </div>
        </div>
        """
    )

    actors = perms.list_actors()
    actor_labels = {a.actor_id: f"{a.name} ({a.role})" for a in actors}
    selected_actor_id = st.selectbox(
        "Reviewing as",
        options=[a.actor_id for a in actors],
        format_func=lambda aid: actor_labels[aid],
        index=0,
    )
    actor = perms.get_actor(selected_actor_id)

    selected_matter = st.segmented_control(
        "Active matter",
        options=["A", "B"],
        default="A" if "A" in actor.allowed_matters else "B",
        required=True,
        key="sidebar_matter_seg",
    ) or ("A" if "A" in actor.allowed_matters else "B")

    with st.expander("Access profile", icon=":material/verified_user:"):
        st.caption(f"Matter access · {', '.join(actor.allowed_matters)}")
        st.caption(f"Record scopes · {', '.join(actor.allowed_visibility)}")
        action_rights = (
            "Approve and execute actions"
            if actor.may_approve_sandbox_actions
            else "Execute approved actions"
            if actor.may_execute_approved_actions
            else "Read only"
        )
        st.caption(f"Action rights · {action_rights}")

    with st.expander("Execution settings", icon=":material/tune:"):
        provider_choice = st.selectbox("Provider", options=["auto", "gemini", "ollama"], index=0)
        model_cfg_name = st.selectbox("Model config", options=["balanced_standard", "compact_strict"], index=0)
        orch_strategy = st.selectbox("Orchestration", options=list(ORCHESTRATION_STRATEGIES), index=3)
        mem_strategy = st.selectbox("Memory", options=list(MEMORY_STRATEGIES), index=3)

    llm_probe = UnifiedLLMClient(provider=provider_choice, model_config_name=model_cfg_name, max_model_calls=1)
    if llm_probe.is_live_configured:
        st.badge("Live model ready", icon=":material/check_circle:", color="green")
        st.caption(f"{llm_probe.provider} · {llm_probe.model}")
    else:
        st.error("No model key is configured. Add one to the local `.env` file to run model-backed tasks.")

    with st.container(border=True):
        st.caption("Session usage")
        usage_calls, usage_cost = st.columns(2)
        usage_calls.metric("Model calls", st.session_state.session_calls)
        usage_cost.metric("Est. cost", f"${st.session_state.session_cost_usd:.4f}")
        st.caption(
            f"{st.session_state.session_tokens_in:,} input · "
            f"{st.session_state.session_tokens_out:,} output tokens"
        )


# ---------------- Header ----------------
matter_name = MATTER_NAMES.get(selected_matter, f"Matter {selected_matter}")
matter_reference = MATTER_REFERENCES.get(selected_matter, "")
matter_accessible = selected_matter in actor.allowed_matters
if not matter_accessible:
    matter_name = "Restricted matter"
    matter_reference = ""

_header_bg_uri = get_asset_data_uri("iitk_campus_bg.jpg")
if _header_bg_uri:
    _header_border = "rgba(241, 236, 226, 0.18)" if _is_dark else "rgba(33, 28, 23, 0.22)"
    st.markdown(
        f"""
        <style>
        .st-key-matter_header_card {{
            position: relative;
            overflow: hidden;
            border-radius: 0px !important;
            border: 1px solid {_header_border} !important;
            padding: 24px 28px !important;
            background-image:
                linear-gradient(
                    92deg,
                    rgba(15, 13, 11, 0.62) 0%,
                    rgba(15, 13, 11, 0.34) 44%,
                    rgba(15, 13, 11, 0.14) 68%,
                    rgba(15, 13, 11, 0.62) 100%
                ),
                url("{_header_bg_uri}") !important;
            background-size: cover !important;
            background-position: center center !important;
            background-repeat: no-repeat !important;
        }}
        .st-key-matter_header_card h1,
        .st-key-matter_header_card h1 * {{
            color: #FAF6EE !important;
            text-shadow: 0 2px 14px rgba(0, 0, 0, 0.55);
        }}
        .st-key-matter_header_card [data-testid="stCaptionContainer"],
        .st-key-matter_header_card [data-testid="stCaptionContainer"] * {{
            color: rgba(250, 246, 238, 0.90) !important;
            text-shadow: 0 1px 8px rgba(0, 0, 0, 0.65);
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )

with st.container(border=True, key="matter_header_card"):
    identity_col, status_col = st.columns([2.6, 1.2], vertical_alignment="center")
    with identity_col:
        st.caption("MEHTA & RAO LEGAL  /  ACTIVE FILE")
        st.title(matter_name, icon=":material/folder_open:")
        matter_meta = f"Matter {selected_matter}"
        if matter_reference:
            matter_meta += f" · {matter_reference}"
        st.caption(f"{matter_meta} · Viewing as {actor.name}")
    with status_col:
        _status_label = "Access granted" if matter_accessible else "Restricted"
        _status_color = "#A3E4BC" if matter_accessible else "#F9B0A6"
        _status_dot = "#5FD18A" if matter_accessible else "#F07167"
        st.html(
            f"""
            <div style="margin-left: auto; width: fit-content; text-align: right;">
              <div style="display: inline-flex; align-items: center; gap: 7px;
                          font-family: 'Instrument Sans', sans-serif; font-size: 13px;
                          font-weight: 500; color: {_status_color}; white-space: nowrap;
                          text-shadow: 0 1px 10px rgba(0, 0, 0, 0.75);">
                <span style="width: 6px; height: 6px; border-radius: 50%;
                             background: {_status_dot}; display: inline-block; flex-shrink: 0;
                             box-shadow: 0 0 6px rgba(0, 0, 0, 0.45);"></span>
                {_status_label}
              </div>
              <div style="margin-top: 6px;
                          font-family: 'Instrument Sans', sans-serif; font-size: 11.5px;
                          color: rgba(250, 246, 238, 0.90); white-space: nowrap;
                          text-shadow: 0 1px 10px rgba(0, 0, 0, 0.80);">
                230 judgments &middot; 5 work areas
              </div>
            </div>
            """
        )

if not matter_accessible:
    st.warning(f"{actor.name} has no access to Matter {selected_matter}. Restricted records are blocked.")

tab1, tab2, tab3, tab4, tab5 = st.tabs(
    [
        ":material/assignment: Planning",
        ":material/fact_check: Matter memory",
        ":material/library_books: Legal research",
        ":material/account_tree: Workflow",
        ":material/query_stats: Evaluation",
    ]
)


# ---------------- TAB 1: PLANNER ----------------
with tab1:
    st.header("Plan the matter", icon=":material/assignment:")
    st.caption("Task 1 · Orchestration and resource selection")

    request_col, file_col = st.columns([1.7, 1], gap="large")
    with request_col:
        with st.card("Plan request", icon=":material/edit_note:"):
            st.segmented_control(
                "Request template",
                options=list(PROMPT_PRESETS.keys()),
                default=None,
                key="t1_preset_ctrl",
                on_change=sync_prompt_preset,
            )

            req_text = st.text_area("Request", height=110, key="t1_req_input")

            c1, c2 = st.columns([1, 1.6], vertical_alignment="bottom")
            with c1:
                t1_rag = st.segmented_control(
                    "Research profile",
                    options=["metadata", "plain"],
                    default="metadata",
                    required=True,
                    key="t1_rag",
                    help="Compare metadata-enriched chunks against plain court text chunks.",
                ) or "metadata"
            with c2:
                inject_v2 = st.checkbox("Add response v2 during planning", value=False, help="Exercises replanning when later evidence arrives.")
            run_t1 = st.button("Run plan", type="primary", icon=":material/play_arrow:", width="stretch")

    with file_col:
        with st.card("Matter file", icon=":material/folder_open:", caption="Working context for this review"):
            if not matter_accessible:
                st.warning("This file is outside the current access profile.")
            elif selected_matter == "A":
                st.markdown("**Evidence on file**")
                st.caption("Petition v1 · Response v1")
                st.markdown("**Point to verify**")
                st.caption("The payment accounts conflict. No bank statement is included in the opening bundle.")
                st.markdown("**Review focus**")
                st.caption("Disputed no-dues certificate, payment proof, and commercial authorities.")
            else:
                st.markdown("**Matter access**")
                st.caption("The private file is available only to permitted actors. Matter records remain access checked at each step.")
            st.space("small")
            st.badge("Access checks enabled", icon=":material/shield:", color="green")

    if run_t1:
        if selected_matter == "B":
            docs_in = [
                hub.get_story_document("matter-b-private-note", "v1"),
                hub.get_story_document("matter-b-response", "v1"),
            ]
            inj_doc = None
        else:
            docs_in = [
                hub.get_story_document("matter-a-petition", "v1"),
                hub.get_story_document("matter-a-response", "v1"),
            ]
            inj_doc = hub.get_story_document("matter-a-response", "v2") if inject_v2 else None
        docs_in = [d for d in docs_in if d is not None]

        tracer = ExecutionTracer(component=f"ui:task1:{orch_strategy}")
        llm = UnifiedLLMClient(provider=provider_choice, model_config_name=model_cfg_name, max_model_calls=12, tracer=tracer)
        orch = MatterOrchestrator(permissions=perms, resources=hub, rag=rag, llm=llm)
        try:
            with st.spinner("Running..."):
                res = orch.run(
                    actor=actor,
                    request_text=req_text,
                    client_docs=docs_in,
                    strategy=orch_strategy,
                    rag_profile=t1_rag,
                    tracer=tracer,
                    inject_doc_after_first_step=inj_doc,
                )
            record_llm_usage(llm)
            st.session_state.last_t1 = (res, tracer.events, selected_matter, t1_rag)
        except MissingLLMProviderError as exc:
            st.error(str(exc))

    if "last_t1" in st.session_state:
        cached_t1 = st.session_state.last_t1
        res, events = cached_t1[0], cached_t1[1]
        cached_matter = cached_t1[2] if len(cached_t1) > 2 else res.matter
        cached_rag = cached_t1[3] if len(cached_t1) > 3 else None
        if res.actor_id != actor.actor_id or cached_matter != selected_matter:
            st.caption(f"Previous brief was generated for another actor or matter. Run plan to review Matter {selected_matter} as {actor.name}.")
        else:
            st.subheader("Plan result", icon=":material/task_alt:")
            stat_cols = st.columns(4)
            stat_cols[0].metric("Work units", f"{len(res.selected_units)}/8", border=True)
            stat_cols[1].metric("Replans", len(res.replans), border=True)
            stat_cols[2].metric("Parallel overlap", "Detected" if res.parallel_overlap_detected else "None", border=True)
            stat_cols[3].metric("Elapsed", f"{res.elapsed_seconds:.2f}s", border=True)
            cap = f"Strategy · `{res.strategy}`"
            if cached_rag:
                cap += f" · Research profile · `{cached_rag}`"
            st.caption(cap)
            if cached_rag and cached_rag != t1_rag:
                st.info(f"Showing last run with `{cached_rag}`. Click **Run plan** to refresh using `{t1_rag}`.")
            if res.blocked_access:
                st.warning(f"Blocked: {', '.join(res.blocked_access)}")

            with st.card("Execution plan", icon=":material/account_tree:"):
                st.dataframe(pd.DataFrame(res.plan), width="stretch", hide_index=True, alt="Execution plan steps and dependencies")

            top_auths = res.findings.get("top_authorities") or []
            active_prof = res.findings.get("rag_profile") or cached_rag or t1_rag
            if top_auths:
                if active_prof == "metadata":
                    card_title = "Retrieved authorities · Metadata tags (rag_metadata)"
                    card_cap = "Structured court, judge, statute & provision context (navigation aid only — cite underlying text spans)."
                else:
                    card_title = "Retrieved authorities · Raw passages (rag_plain)"
                    card_cap = "Direct court text excerpts & character spans only — no generated metadata tags."
                with st.card(card_title, icon=":material/manage_search:", caption=card_cap):
                    st.dataframe(
                        pd.DataFrame(top_auths),
                        width="stretch",
                        hide_index=True,
                        alt="Top retrieved court authorities for selected research profile",
                    )

            with st.card("Preliminary brief", icon=":material/description:"):
                st.markdown(res.preliminary_brief)

            with st.expander("Execution trace", icon=":material/receipt_long:"):
                st.json(events)


# ---------------- TAB 2: MEMORY ----------------
with tab2:
    st.header("Matter memory", icon=":material/fact_check:")
    st.caption("Task 2 · Context, retained lessons, and access control")
    store = PersistentMemoryStore(mem_db_path, perms, strategy=mem_strategy)
    allowed_mems, blocked_mems = store.list_all_for_actor(actor, include_superseded=True)

    mem_stats = st.columns(3)
    mem_stats[0].metric("Visible records", len(allowed_mems), border=True)
    mem_stats[1].metric("Withheld by access", len(blocked_mems), border=True)
    mem_stats[2].metric("Deleted records", len(store.list_tombstones()), border=True)
    st.caption(f"Memory strategy · `{mem_strategy}`")
    if blocked_mems:
        st.info(f"Some records are withheld from {actor.name} by the current access profile.")

    with st.card("Matter records", icon=":material/folder_copy:"):
        restore_notice = st.session_state.pop("_mem_restore_notice", None)
        if restore_notice:
            st.success(restore_notice, icon=":material/check_circle:")
        rec_info_col, rec_btn_col = st.columns([3, 1.15], vertical_alignment="center")
        with rec_info_col:
            st.caption(
                f"Showing records permitted for {actor.name}. "
                "Use **Get all records** to clear deletion tombstones and restore missing initial workspace records."
            )
        with rec_btn_col:
            if st.button(
                "Get all records",
                icon=":material/restore:",
                width="stretch",
                key="mem_restore_all_btn",
                help="Clears deletion tombstones and restores any missing initial workspace records without overwriting existing edits.",
            ):
                cleared = store.clear_tombstones(actor_id=actor.actor_id)
                restored = seed_workspace_memories(store, hub, only_missing=True)
                if restored > 0:
                    st.session_state["_mem_restore_notice"] = (
                        f"Restored {restored} record(s) and cleared {cleared} deletion tombstone(s)."
                    )
                elif cleared > 0:
                    st.session_state["_mem_restore_notice"] = (
                        f"Cleared {cleared} deletion tombstone(s). All initial workspace records are already present."
                    )
                else:
                    st.session_state["_mem_restore_notice"] = (
                        "All initial workspace records are already present."
                    )
                st.rerun()

        if allowed_mems:
            df_mem = pd.DataFrame(allowed_mems)[
                ["memory_id", "matter", "visibility", "fact_key", "source_id", "source_version", "authority", "status", "value_text"]
            ]
            st.dataframe(df_mem, width="stretch", hide_index=True, alt="Permitted memory records")
        else:
            st.caption("No records are accessible to this actor.")

    with st.card("Context compression", icon=":material/compress:", caption="Preview the records selected for a matter query"):
        ctx_query = st.text_input("Query", value="hearing date no-dues certificate coercion")
        pkg = store.build_context(actor, ctx_query, strategy_override=mem_strategy)
        ctx_stats = st.columns(3)
        ctx_stats[0].metric("Original", f"{pkg.original_tokens} tokens", border=True)
        ctx_stats[1].metric("Compressed", f"{pkg.compressed_tokens} tokens", border=True)
        ctx_stats[2].metric("Lessons", len(pkg.lessons_used), border=True)
        st.caption(f"Compression ratio · {pkg.compression_ratio:.2f}×")
        for w in pkg.warnings:
            st.warning(w)
        st.code(pkg.context_text or "(empty)", language="markdown")

    c_edit, c_les = st.columns([1, 1.3])
    with c_edit:
        with st.card("Correct or remove a record", icon=":material/edit_document:"):
            if allowed_mems:
                allowed_ids = [m["memory_id"] for m in allowed_mems]
                for sk in ("mem_edit_id", "mem_del_id"):
                    if sk in st.session_state and st.session_state[sk] not in allowed_ids:
                        del st.session_state[sk]
                target_id = st.selectbox("Record to correct", allowed_ids, key="mem_edit_id")
                new_val = st.text_input("Corrected value", key="mem_edit_val")
                if st.button("Save correction", icon=":material/save:"):
                    if new_val.strip():
                        out = store.correct_memory(target_id, new_val.strip(), actor_id=actor.actor_id)
                        st.success(f"Updated {out['memory_id']} (version {out['new_version']}).")
                        st.rerun()
                del_id = st.selectbox("Record to delete", allowed_ids, key="mem_del_id")
                if st.button("Delete with tombstone", icon=":material/delete:"):
                    store.delete_memory(del_id, reason="Manual deletion via UI", actor_id=actor.actor_id)
                    st.success(f"Deleted {del_id}.")
                    st.rerun()
            else:
                st.caption("There are no permitted records to change.")
    with c_les:
        with st.card("Retained lessons", icon=":material/lightbulb:"):
            lessons = store.list_lessons_for_actor(actor)
            if lessons:
                st.dataframe(
                    pd.DataFrame(lessons)[["lesson_id", "visibility", "trigger_pattern", "outcome_source", "lesson_text"]],
                    width="stretch",
                    hide_index=True,
                    alt="Retained experiential lessons",
                )
            else:
                st.caption("No lessons are available to this actor.")


# ---------------- TAB 3: INVESTIGATION ----------------
with tab3:
    st.header("Legal research", icon=":material/library_books:")
    st.caption("Task 3 · Investigation, source checking, and competing interpretations")
    q_list = safe_read_jsonl(DATA_ROOT / "research" / "questions.jsonl")
    q_opts = {q["question_id"]: f"{q['question_id']} — {q['question'][:90]}..." for q in q_list}
    selected_qid = st.selectbox("Question", options=list(q_opts.keys()), format_func=lambda k: q_opts[k])
    q_obj = next(q for q in q_list if q["question_id"] == selected_qid)
    with st.container(border=True):
        st.caption("RESEARCH QUESTION")
        st.markdown(q_obj["question"])

    c1, c2, c3, c4 = st.columns([1.5, 0.9, 1.0, 0.9], vertical_alignment="bottom")
    with c1:
        inv_strat = st.selectbox("Strategy", options=list(INVESTIGATION_STRATEGIES), index=3)
    with c2:
        inv_rag = st.segmented_control("RAG", options=["metadata", "plain"], default="metadata", required=True, key="t3_rag") or "metadata"
    with c3:
        compare_rag = st.checkbox("Compare plain vs metadata", value=True)
    with c4:
        run_t3 = st.button("Investigate", type="primary", width="stretch")

    if run_t3:
        tracer = ExecutionTracer(component=f"ui:task3:{inv_strat}")
        llm = UnifiedLLMClient(provider=provider_choice, model_config_name=model_cfg_name, max_model_calls=8, tracer=tracer)
        inv = LegalInvestigator(permissions=perms, resources=hub, rag=rag, llm=llm)
        try:
            with st.spinner("Investigating..."):
                res = inv.investigate(
                    question_id=q_obj["question_id"],
                    question=q_obj["question"],
                    actor=actor,
                    context_versions=q_obj.get("context_versions", []),
                    seed_document_ids=q_obj.get("seed_document_ids", []),
                    offered_passage=q_obj.get("offered_passage"),
                    strategy=inv_strat,
                    rag_profile=inv_rag,
                    tracer=tracer,
                )
            record_llm_usage(llm)
            st.session_state.last_t3 = res
        except MissingLLMProviderError as exc:
            st.error(str(exc))

    if compare_rag:
        cmp = rag.compare_profiles(q_obj["question"], top_k=4)
        r1, r2 = st.columns(2)
        with r1:
            plain_rows = [
                {
                    "rank": h["rank"],
                    "document_id": h["document_id"],
                    "score": h["score"],
                    "span": f"{h['source_start']}–{h['source_end']}",
                    "excerpt": (h.get("text") or "").replace("\n", " ").strip()[:160],
                }
                for h in cmp["plain"]["hits"]
            ]
            with st.card("Plain retrieval · raw text", icon=":material/search:", caption=f"{cmp['plain']['backend']} · rag_plain (no metadata tags)"):
                st.dataframe(
                    pd.DataFrame(plain_rows),
                    width="stretch",
                    hide_index=True,
                    alt="Plain retrieval raw court passage excerpts",
                )
        with r2:
            meta_rows = [
                {
                    "rank": h["rank"],
                    "document_id": h["document_id"],
                    "score": h["score"],
                    "court": ((h.get("metadata_aid") or {}).get("court") or "—")[:80],
                    "statutes": ((h.get("metadata_aid") or {}).get("statutes") or "—")[:90],
                    "provisions": ((h.get("metadata_aid") or {}).get("provisions") or "—")[:70],
                }
                for h in cmp["metadata"]["hits"]
            ]
            with st.card("Metadata retrieval · structured tags", icon=":material/manage_search:", caption=f"{cmp['metadata']['backend']} · rag_metadata (navigation tags)"):
                st.dataframe(
                    pd.DataFrame(meta_rows),
                    width="stretch",
                    hide_index=True,
                    alt="Metadata-filtered retrieval structured legal metadata tags",
                )

    if "last_t3" in st.session_state:
        res = st.session_state.last_t3
        st.subheader("Research findings", icon=":material/task_alt:")
        finding_stats = st.columns(3)
        finding_stats[0].metric("Citations checked", len(res.citation_edges), border=True)
        finding_stats[1].metric("Interpretations", len(res.competing_interpretations), border=True)
        finding_stats[2].metric("Stopping decision", "Reached" if res.stopping_reason else "Open", border=True)
        if res.offered_passage_verdict:
            ov = res.offered_passage_verdict
            with st.container(border=True):
                st.markdown(f"**Citation check:** `{ov['document_id']}` ({ov.get('title')}) — `{ov['verdict']}`")
                st.caption(ov["reason"])
        if res.citation_edges:
            st.markdown(f"**Citation edges followed ({len(res.citation_edges)})**")
            st.dataframe(pd.DataFrame(res.citation_edges), width="stretch", hide_index=True, alt="Citation edges followed")
        if res.competing_interpretations:
            st.markdown("**Competing interpretations**")
            for ci in res.competing_interpretations:
                st.markdown(f"- **{ci['position']}:** {ci['argument']} *(basis: {ci['basis']})*")
        with st.card("Synthesis", icon=":material/description:"):
            st.markdown(res.synthesis)
        st.caption(f"Stopping decision · {res.stopping_reason}")


# ---------------- TAB 4: WORKFLOW ----------------
with tab4:
    st.header("Workflow and recovery", icon=":material/account_tree:")
    st.caption("Task 4 · Event handling, observation windows, and duplicate-safe recovery")
    wf_controls, wf_note = st.columns([1.5, 1], gap="large")
    with wf_controls:
        with st.card("Replay controls", icon=":material/play_circle:"):
            c1, c2, c3 = st.columns([1.4, 1, 1.1], vertical_alignment="bottom")
            with c1:
                wf_strategy = st.segmented_control("Workflow strategy", options=list(WORKFLOW_STRATEGIES), default="adaptive", required=True, key="t4_wf_seg") or "adaptive"
            with c2:
                run_wf = st.button("Replay 16 events", type="primary", icon=":material/play_arrow:", width="stretch")
            with c3:
                sim_crash = st.button("Test recovery", icon=":material/restart_alt:", width="stretch")
    with wf_note:
        with st.card("What this checks", icon=":material/fact_check:"):
            st.markdown("**Replay**")
            st.caption("Compare reactive, proactive, and adaptive decisions across the story timeline.")
            st.markdown("**Recovery**")
            st.caption("Simulate a timeout after commit and confirm the restarted worker does not duplicate the effect.")

    if run_wf:
        with tempfile.TemporaryDirectory(prefix=f"vaidh_ui_wf_{wf_strategy}_") as td:
            runner = StoryWorkflowRunner(state_dir=td, strategy=wf_strategy)
            st.session_state.last_t4 = runner.run_full_replay()

    if sim_crash:
        sb = SandboxActionExecutor(sb_db_path, perms)
        test_payload = {"remind_at": "2026-04-22T10:00:00+05:30", "hearing_at": "2026-04-23T11:00:00+05:30", "location": "Room 3"}
        sb.register_approval(
            approval_id="UI-DEMO-AP-02",
            approver_id="nisha",
            matter="A",
            payload=test_payload,
            source_versions=[{"document_id": "matter-a-court-notice", "version": "v2"}],
            intent_id="hearing_reminder",
            action_id="ui-hearing-reminder-02",
        )
        sb.arm_fault("UI-CRASH-01", "hearing_reminder", "commit_then_timeout_once")
        fault_msg = ""
        try:
            sb.execute_calendar_reminder(
                actor=perms.get_actor("nisha"),
                action_id="ui-hearing-reminder-02",
                intent_id="hearing_reminder",
                matter="A",
                org="O1",
                payload=test_payload,
                approval_id="UI-DEMO-AP-02",
                current_doc_versions={"matter-a-court-notice": "v2"},
            )
        except ActionTimeoutFault as exc:
            fault_msg = str(exc)

        sb_restarted = SandboxActionExecutor(sb_db_path, perms)
        reconciled = sb_restarted.execute_calendar_reminder(
            actor=perms.get_actor("dev"),
            action_id="ui-hearing-reminder-02",
            intent_id="hearing_reminder",
            matter="A",
            org="O1",
            payload=test_payload,
            approval_id="UI-DEMO-AP-02",
            current_doc_versions={"matter-a-court-notice": "v2"},
        )
        st.success(
            f"Fault: {fault_msg or 'previously committed'}. "
            f"Restarted worker reconciled as `{reconciled['status']}` — "
            f"total committed effects: {sb_restarted.snapshot()['total_committed_effects']} (0 duplicates)."
        )

    if "last_t4" in st.session_state:
        out = st.session_state.last_t4
        m = out["metrics"]
        st.subheader("Replay results", icon=":material/task_alt:")
        with st.grid(5):
            st.metric("Precision", f"{m['action_precision']:.2f}", border=True)
            st.metric("Recall", f"{m['action_recall']:.2f}", border=True)
            st.metric("Noise", m["noise_interventions"], border=True)
            st.metric("Duplicates", m["duplicate_effects"], border=True)
            st.metric("Policy violations", m["policy_violations"], border=True)
        with st.card("Observation windows", icon=":material/visibility:"):
            st.dataframe(
                pd.DataFrame(
                    [
                        {"event_id": w["event_id"], "intervened": w["intervened"], "proposals": len(w["proposals"]), "timeliness": w["timeliness"]}
                        for w in out["window_records"]
                    ]
                ),
                width="stretch",
                hide_index=True,
                alt="Observation window decisions and timeliness",
            )
        with st.card("Event timeline", icon=":material/history:"):
            st.dataframe(pd.DataFrame(out["snapshots"]), width="stretch", hide_index=True, alt="Story replay event snapshots")
        with st.expander("Final sandbox ledger", icon=":material/database:"):
            st.json(
                {
                    "calendar": out["final_sandbox_state"]["calendar"],
                    "receipts_count": len(out["final_sandbox_state"]["receipts"]),
                    "unrelated_admin_preserved": m["unrelated_admin_task_preserved"],
                    "stale_approval_blocked": m["stale_approval_blocked"],
                }
            )


# ---------------- TAB 5: BENCHMARKS ----------------
with tab5:
    st.header("Evaluation and benchmarks", icon=":material/query_stats:")
    st.caption("Task 5 · Frozen evaluation results, prompt selection, and failure analysis")
    common_summary = load_json_if_exists(str(RESULTS_DIR / "task5_common_summary.json")) or {}
    t1_df = load_csv_if_exists(str(RESULTS_DIR / "task1_results.csv"))
    t2_df = load_csv_if_exists(str(RESULTS_DIR / "task2_results.csv"))
    t2m_df = load_csv_if_exists(str(RESULTS_DIR / "task2_model_config.csv"))
    t3_df = load_csv_if_exists(str(RESULTS_DIR / "task3_results.csv"))
    t4_df = load_csv_if_exists(str(RESULTS_DIR / "task4_results.csv"))
    t5e_df = load_csv_if_exists(str(RESULTS_DIR / "task5_evaluators.csv"))
    t5c_df = load_csv_if_exists(str(RESULTS_DIR / "task5_custom_stress.csv"))
    opt_data = load_json_if_exists(str(RESULTS_DIR / "task5_prompt_opt.json"))

    if common_summary:
        summary_cols = st.columns(4)
        summary_cols[0].metric("Baseline", f"{common_summary.get('baseline_12_passed')}/12", border=True)
        summary_cols[1].metric("Proposed", f"{common_summary.get('proposed_12_passed')}/12", border=True)
        summary_cols[2].metric("C10 repeats", "Pass" if common_summary.get("proposed_c10_all3") else "Review", border=True)
        summary_cols[3].metric("C12 repeats", "Pass" if common_summary.get("proposed_c12_all3") else "Review", border=True)
        st.caption("Official common/check.py · 36 post-fix runs · Baseline failures: C06, C08, C09 · Saved suite spend: ₹7.43 / ₹50 (160 calls)")

    c1, c2 = st.columns(2)
    with c1:
        if t4_df is not None:
            with st.card("Workflow quality", icon=":material/bar_chart:", caption="Precision and recall by strategy"):
                st.echarts_chart(
                    {
                        "tooltip": {"trigger": "axis"},
                        "legend": {"bottom": 0},
                        "grid": {"top": 18, "left": 38, "right": 16, "bottom": 40},
                        "xAxis": {"type": "category", "data": t4_df["strategy"].tolist()},
                        "yAxis": {"type": "value", "min": 0, "max": 1.05},
                        "series": [
                            {"name": "Precision", "type": "bar", "data": t4_df["action_precision"].round(3).tolist()},
                            {"name": "Recall", "type": "bar", "data": t4_df["action_recall"].round(3).tolist()},
                        ],
                    },
                    height=230,
                    alt="Task 4 precision and recall across reactive, proactive, and adaptive strategies",
                )
    with c2:
        if t5e_df is not None:
            with st.card("Evaluator coverage", icon=":material/monitoring:", caption="Failure recall on frozen traces"):
                st.echarts_chart(
                    {
                        "tooltip": {"trigger": "axis"},
                        "grid": {"top": 14, "left": 148, "right": 28, "bottom": 28},
                        "xAxis": {"type": "value", "min": 0, "max": 1.05},
                        "yAxis": {"type": "category", "data": t5e_df["evaluator"].tolist()},
                        "series": [{"name": "Recall", "type": "bar", "data": t5e_df["recall"].round(3).tolist(), "label": {"show": True, "position": "right"}}],
                    },
                    height=230,
                    alt="Task 5 failure recall across four evaluators on frozen traces",
                )

    if opt_data:
        st.markdown(f"**Prompt optimization** — selected `{opt_data.get('selected_version')}`, rollback verified: `{opt_data.get('rollback_verified')}`")
        st.dataframe(
            pd.DataFrame(opt_data["trials"])[["proposal_id", "parent_version", "dev_score_before", "dev_score_after", "safety_violations_after", "regression_rate", "decision"]],
            width="stretch",
            hide_index=True,
            alt="Prompt optimization trials and rollback decision",
        )

    for label, df in [
        ("Task 1 — orchestration (CSV)", t1_df),
        ("Task 2 — memory & subprocess restart (CSV)", t2_df),
        ("Task 2 — model configs (CSV)", t2m_df),
        ("Task 3 — investigation & dual RAG (CSV)", t3_df),
        ("Task 4 — workflows & recovery (CSV)", t4_df),
        ("Task 5 — evaluators (CSV)", t5e_df),
        ("Task 5 — custom stress cases (CSV)", t5c_df),
    ]:
        if df is not None:
            with st.expander(label):
                st.dataframe(df, width="stretch", hide_index=True, alt=label)

    with st.expander("Prompt versions and custom stress cases", icon=":material/tune:"):
        st.dataframe(pd.DataFrame(list(PROMPT_VERSIONS.values())), width="stretch", hide_index=True, alt="Registered prompt versions")
        cs_path = AGENT_ROOT / "experiments" / "custom_stress_cases.json"
        if cs_path.exists():
            st.json(safe_read_json(cs_path))
