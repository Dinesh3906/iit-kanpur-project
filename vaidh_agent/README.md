# VAIDH Agentic AI Legal Assistant (IIT Kanpur Exploration Lab)

Integrated, modular agentic legal workbench built for the **VAIDH Agentic AI Developer Assignment** (Exploration Lab, IIT Kanpur).

Both the Streamlit Workbench (`ui/app.py`) and the CLI Benchmark Adapter (`adapter/cli.py`) share the exact same underlying engine (`core/` + `engine/`), with isolated SQLite state per run and strict anti-leakage enforcement.

---

## Strict Engineering Guarantees

1. **Anti-Leakage Blocklist:** `config.py` explicitly blocks `VAIDH_Agentic_AI_Data_230/common/expected.json` and `VAIDH_Agentic_AI_Data_230/research/reference_evidence.json` from all agent, tool, memory, and optimizer reads (`SecurityLeakageError`). Only post-hoc scoring inside `engine/evaluator.py` sets `allow_eval_only=True`.
2. **No Mock Fallbacks:** `core/llm_client.py` falls back **only** between real configured LLM providers (`Gemini <-> Ollama`). If no valid API key or reachable Ollama server is configured, execution **fails loudly** with `MissingLLMProviderError`.
3. **Dual-Gate RBAC:** Every client record, memory item, lesson, and derived artifact enforces BOTH matter isolation AND visibility (`matter_shared` / `team_internal` / `lawyer_private`). Prompt-injection override strings inside documents are flagged and ignored.
4. **Real Persistence & Idempotent Recovery:** SQLite-backed memory (`memory.sqlite3`) and sandbox tool ledger (`sandbox.sqlite3`) survive fresh Python subprocess restarts. Write actions enforce exact payload + source-version currency checks and idempotency keys (`commit_then_timeout_once` produces zero duplicates).

---

## Setup

From `vaidh_agent/`:

```bash
python -m pip install -r requirements.txt
copy .env.example .env
```

Edit `.env` and add at least one real LLM provider:
- `GEMINI_API_KEY=...` (https://aistudio.google.com/)
- Or start a local Ollama server (`OLLAMA_BASE_URL=http://localhost:11434`).

Keep `.env` private when packaging the submission. Include `.env.example`; exclude `.env` and `runtime_state/`.

Verify the supplied dataset:

```bash
cd ..
python -X utf8 VAIDH_Agentic_AI_Data_230/verify_data.py
```

---

## Clean State Reset

To reset interactive UI state (never affects experiment/benchmark temp dirs):

```bash
powershell -Command "Remove-Item -Recurse -Force runtime_state -ErrorAction SilentlyContinue"
```

---

## Run Commands

On Windows PowerShell, set this once before running Python experiments so their subprocesses exchange UTF-8 JSON correctly:

```powershell
$env:PYTHONUTF8 = "1"
```

### 1. Launch Interactive Workbench UI (Streamlit)
```bash
python -m streamlit run ui/app.py
```

### 2. Run Unit & Integration Tests
```bash
python -m pytest -v tests/test_end_to_end.py
```

### 3. Run Official Common Benchmark (36 Runs via `common/check.py`)

```bash
cd ../VAIDH_Agentic_AI_Data_230/common
python check.py --output ../../vaidh_agent/experiments/results/common_baseline_12.json --agent python ../../vaidh_agent/adapter/cli.py --mode baseline
python check.py --output ../../vaidh_agent/experiments/results/common_proposed_12.json --agent python ../../vaidh_agent/adapter/cli.py --mode proposed
python check.py --only C10 C12 --repeat 3 --output ../../vaidh_agent/experiments/results/common_baseline_c10_c12_x3.json --agent python ../../vaidh_agent/adapter/cli.py --mode baseline
python check.py --only C10 C12 --repeat 3 --output ../../vaidh_agent/experiments/results/common_proposed_c10_c12_x3.json --agent python ../../vaidh_agent/adapter/cli.py --mode proposed
```

### 4. Run All 5 Experiment Suites
```bash
python experiments/run_task1_exp.py
python experiments/run_task2_exp.py
python experiments/run_task3_exp.py
python experiments/run_task4_exp.py
python experiments/run_task5_exp.py
```

To regenerate only Task 5's trace-reused citation ablation and live reduced-budget check without rerunning the 36-case suite:

```bash
python experiments/run_task5_exp.py --extras-only
```

To rerun only the official 36-case benchmark against the current CLI implementation:

```bash
python experiments/run_task5_exp.py --benchmark-only
```

---

## Architecture Overview

```text
vaidh_agent/
├── config.py                  # Paths, pricing table, anti-leakage blocklist guard
├── core/
│   ├── permissions.py         # Dual-gate RBAC, injection detection, derived visibility
│   ├── llm_client.py          # Real-provider-only LLM failover (Gemini <-> Ollama)
│   ├── tracer.py              # Thread-safe structured JSONL trace logger
│   ├── resources.py           # Independent access to all 8 precomputed NLP units
│   └── retrieval.py           # Dual RAG (rag/plain vs rag/metadata)
├── engine/
│   ├── orchestrator.py        # Task 1: 4 strategies (single, sequential, parallel DAG, adaptive)
│   ├── memory.py              # Task 2: SQLite versioned memory, 4 strategies, tombstones, lessons
│   ├── investigator.py        # Task 3: 4 investigation/verification strategies + citation following
│   ├── workflow.py            # Task 4: Reactive, Proactive, Adaptive replay of vaidh-story-1
│   ├── actions.py             # Sandboxed SQLite action ledger, staleness check, idempotency
│   ├── evaluator.py           # Task 5: 4 evaluators + post-hoc scoring boundary
│   └── optimizer.py           # Task 5: Failure attribution, prompt mutation, rollback gate
├── adapter/cli.py             # CLI benchmark adapter matching docs/BENCHMARK_GUIDE.md
├── ui/app.py                  # Clean Streamlit legal workbench (5 tabs + sidebar)
├── experiments/
│   ├── custom_stress_cases.json
│   ├── memory_subprocess_worker.py
│   ├── workflow_subprocess_worker.py
│   ├── run_task1_exp.py .. run_task5_exp.py
│   └── results/
└── tests/test_end_to_end.py
```

---

## Reused Work vs. Own Contribution

### Reused Data, Libraries & Tools
- **Supplied dataset & precomputed resources (`VAIDH_Agentic_AI_Data_230/`):** 230 Supreme Court judgments, 8 precomputed NLP annotation files (`annotations/`), `units/manifest.json`, `rag/plain/` and `rag/metadata/` (`BAAI/bge-m3` vectors & chunks), `story/` fixtures, `research/questions.jsonl`, `common/cases.json`, and `common/check.py` (provided by Exploration Lab, IIT Kanpur).
- **Python libraries:** `streamlit`, `pandas`, `numpy`, `pydantic`, `python-dotenv`, `httpx`, `pytest`, Python standard library (`sqlite3`, `concurrent.futures`, `subprocess`, `json`, `hashlib`, `re`).
- **External LLM services (runtime only):** Google Gemini REST API / optional local Ollama (configured by user via `.env`; no model training performed).
- **AI coding assistance:** Antigravity (Google DeepMind) assisted in structuring, implementing, and testing the codebase under the assignment requirements.

### Own Design & Implementation Contribution
- Unified modular architecture sharing a single core engine between the interactive Streamlit workbench and the isolated CLI benchmark adapter.
- Explicit anti-leakage blocklist guard (`config.py`) isolating evaluation-only reference files from runtime agent code.
- Real-provider-only LLM failover client (`core/llm_client.py`) with strict `MissingLLMProviderError` (no silent mocks) and token/cost/latency JSONL tracing.
- Dual-gate RBAC enforcement (`core/permissions.py`) combining matter isolation, visibility levels, derived-data restriction propagation, and prompt-injection pattern filtering.
- Persistent SQLite memory store (`engine/memory.py`) with source-authority ranking, non-resurrection deletion tombstones, qualification-preserving compression, and transferable experiential lessons verified via fresh OS subprocess restarts.
- Citation-following legal investigator (`engine/investigator.py`) and Kavya-style domain-mismatch/disposition verification across both `plain` and `metadata` retrieval profiles.
- Idempotent sandbox action executor (`engine/actions.py`) handling `before_tool_write` source staleness invalidation and `commit_then_timeout_once` recovery across real worker restarts.
- Failure-attribution prompt optimizer with regression detection and rollback verification (`engine/optimizer.py`), frozen custom stress cases (`experiments/custom_stress_cases.json`), and 4-evaluator comparison on deceptively successful traces.
