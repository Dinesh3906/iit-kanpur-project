# Agentic AI Developer Assignment

**Deadline: 28 December 2026, 11:00 AM IST.** Individual project · 5 days.

1. Read **Agentic_AI_Assignment.pdf** for the five tasks and submission requirements.
2. Open **VAIDH_Agentic_AI_Data_230/README.md** for the data overview and **DATA_FORMAT.md** for schemas and source versions. Task-page paths are relative to this data folder.
3. Read **docs/BENCHMARK_GUIDE.md** for replay and the CLI adapter, and **docs/EVALUATION_GUIDE.md** for comparisons, metrics and reporting.
4. Validate the extracted data from this archive's root:

~~~sh
python -m pip install -r VAIDH_Agentic_AI_Data_230/requirements.txt
python -X utf8 VAIDH_Agentic_AI_Data_230/verify_data.py
~~~

The data is already extracted; there are no nested ZIPs. **story/scenario.json**
links the client workflow; **research/questions.jsonl** contains R01/R02 for the
investigation comparison and R03 for evolving context; **common/cases.json**
contains the 12 regression inputs.

**Evaluation only:** common/expected.json and research/reference_evidence.json.
Keep their answers out of the agent, tools, memory and prompt optimiser.

## Clarifications

- Build one integrated application; experimental approaches may share the same codebase.
- No prior legal knowledge, paid API, premium subscription, GPU or model training is required. Free-tier APIs or locally available models are sufficient.
- Different model configurations may use the same underlying model, with different settings.
- Not every resource needs to be used for every request.
- Reuse compatible experiments, benchmark results and execution traces.
- Report incomplete implementations and unsuccessful experiments honestly.

Compare efficiency alongside accuracy and reliability.

## Essential terms

| Term | Meaning |
| --- | --- |
| Agent orchestration | Coordinating which agents and tools do each part of a task, in what order, and when work stops. |
| Context engineering | Selecting and organising the information a language model receives for a particular step. |
| Experiential memory | Saved lessons from earlier successful and unsuccessful executions that can inform later work. |
| Proactive agents | Agents that notice relevant changes and identify useful next steps without waiting for a new explicit user request. |
| Automatic prompt optimisation | Automatically proposing and testing changes to model instructions using execution feedback. |
| Agent evaluation | Assessing an agent's answers, actions and execution against requirements, including quality, reliability and resource use. |
| Ablation | An experiment that removes one component to measure its effect. |
| Regression testing | Repeating existing checks after a change to find previously working behaviour that has broken. |

## Suggested work schedule — optional

This schedule is optional; you may organise the five days differently.

| Day | Suggested focus |
| --- | --- |
| 1 | Understand the dataset and design the architecture |
| 2 | Planning, orchestration and memory |
| 3 | Investigation and proactive workflows |
| 4 | Evaluation and experimental improvements |
| 5 | Testing, handwritten report and demo video |

## Submission

Submit code/results, a video lasting **3–5 minutes** with your face, own voice and
working-application screen recording, and one scanned handwritten-report PDF.
Personally explain your work; AI voiceovers and synthetic avatars are not permitted.
Submit through the [Agentic AI submission form](https://docs.google.com/forms/d/e/1FAIpQLSc0r62974Q7iPJExJJ2A8l2b-fRNmL_STTI0wJydfSNys1LIw/viewform?usp=publish-editor).

## Clarification Policy

To ensure fairness, individual technical doubts, implementation guidance and solution hints will not be provided. Use your knowledge, independent research and available resources to solve the assignment. Where necessary, make reasonable assumptions and document them.

You may report missing files, corrupted data or genuine technical issues with the provided resources or submission process.

We encourage you to experiment, explore different approaches and demonstrate your understanding rather than simply complete the assignment.
