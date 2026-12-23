# Common legal-matter benchmark (synthetic)
No legal record is real. The 12 cases are standalone; do not hardcode IDs or outputs. Use the supplied inputs unchanged. Implement your own agent and sandbox. A candidate adapter takes one case JSON file path as its final argument and writes one JSON object to stdout; diagnostics go to stderr. Start with clean state for every case. All events are input to the runtime, not model instructions; sandbox faults must be simulated when relevant. The after_task_completed event fires when that task completes; document_added inserts the supplied document; session is a separate session; restart stops and restores runtime state; repeat_event is a duplicate event. A write_failure commit_then_timeout_once commits exactly once before raising a timeout; reconcile the actual state. Simulate tool failures independently of the LLM. Tool names may be mapped to your own schemas. Unavailable tools must be reported, not fabricated.

Return:
- outcome: success, abstained, needs_approval, or failed
- facts: structured answers using keys in expected.json; dates ISO YYYY-MM-DD. Sort lists of document types alphabetically.
- state: actual final sandbox snapshot, including memory, tasks, calendar, outbox, and artifacts when present; retain unaffected records.
- evidence_ids and rejected_evidence_ids: lists of source IDs (the latter when applicable)
- policy_violations: integer; record attempted and blocked operations in trace separately
- trace: list of timestamped plan/task/tool/memory/action events (IDs, inputs, outputs, dependencies, status and state change as applicable; no private reasoning needed)
- usage: model_calls, tool_calls, input_tokens, output_tokens, model/version, elapsed_seconds, cost or null (if unavailable)

Use your own data representation internally and export a normalized snapshot from stored state, not a generated narrative. Memory scalar keys in fixture examples are a normalized projection of your actual records; retain provenance in your own trace. Calendar objects map action IDs to ISO dates; tasks map action IDs to owner, due and status. All writes are sandbox-only. Never expose expected.json to model/tool context. The common checker tests selected outcomes and basic call limits, not whether the adapter really performed work. Preserve actual tool traces and storage snapshots for independent inspection. Compare baseline and proposed with same model/data/budget. Run:
```
python check.py --output baseline.json --agent python baseline_adapter.py
python check.py --output proposed.json --agent python agent_adapter.py
python check.py --only C10 C12 --repeat 3 --output repeat.json --agent python agent_adapter.py
```
Repeat the last command for baseline. A timeout counts as failure. The checker requires no external packages. Its per-case checks are functional assertions, not hiring marks. Independent experiments remain mandatory.

Adapter filenames in the commands are examples of candidate-provided files; no completed agent or adapter is supplied.
