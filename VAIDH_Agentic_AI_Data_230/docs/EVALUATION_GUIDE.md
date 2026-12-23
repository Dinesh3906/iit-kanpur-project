# Evaluation and reporting guide

This guide records the binding experiment counts, metric definitions and report
format. The main assignment introduces the problems and demonstrations.

Use one configurable project. Competing methods beyond the named baselines are
your choice. Distinct methods must differ meaningfully; renaming a configuration
or changing only a random seed does not create a new approach.

**Deadline: 28 December 2026, 11:00 AM IST.** Demo video: **3–5 minutes**.

## Run and report the experiments

All six comparisons below are required. **3–4 means choose three or four approaches in total**, including any named baseline. Each approach must differ meaningfully; do not count the same method twice. Use configurations of one project. Additional features are optional.

| Task / comparison | Required approaches |
| --- | --- |
| Task 1 · Orchestration and resource selection | 3–4, including a single tool-using agent |
| Task 2 · Memory and context strategies | 4, including recent-history-only |
| Task 3 · Investigation strategies | 3–4 on common questions and checked evidence |
| Task 4 · Workflow strategies | 3, reactive, proactive and adaptive |
| Task 5 · Prompt conditions | 3, static, manually improved and automatically optimised |
| Task 5 · Evaluator approaches | 3–4, including final-outcome-only |

### Make each comparison meaningful and fair

- Use at least **two representative scenarios per comparison**; include different complexity where requested. A scenario may contain several claims/traces. Verification needs supported and unsupported claims; evaluator testing needs successful, failed and deceptively successful traces. Choose and report sample sizes.
- State the hypothesis, changed mechanism and fixed controls. Keep inputs, scoring, available model configurations and limits matched for orchestration; resource routing may be the changed mechanism. Fix the model configuration for memory and context strategy comparisons. Compare model configurations with the memory policy fixed; reuse cases/results when settings match. Prompt comparisons change only the stated instructions; the separate reduced-budget test changes its declared limit.
- Only the main baseline and proposed agent must run the full common benchmark. Other variants may use representative subsets. Reuse cases, traces and a suitable baseline across comparisons; preserve every trial and label unexecuted work.

### Investigate two questions more deeply

Choose at least **two of Q1–Q10 from different tasks** for deeper investigation, using your own hypothesis and scenario beyond the common benchmark. A required comparison and your two story stress-test cases can satisfy this. For the other questions, use implementation evidence and existing comparisons; a separate experiment for every question is not required.

Record the question, hypothesis, alternatives, controls, inputs/metrics, all results/failures, raw evidence and design decision. Change at least one decision based on findings, or justify retaining it. Keep development examples separate from final tests. If you fix a failure after testing, keep the original result and label later results as post-fix reruns, not unseen tests.

### Save results.csv and the raw evidence

Include experiment/task ID, question ID where relevant, approach, changed component, case ID, trial, model/version, budget, metric name/value, counts/denominators, input/output tokens, model/tool calls, elapsed time, cost or unavailable, and raw trace path. One row per metric per run is acceptable. Save configurations, commands, labels and per-run outputs beside the tables.

Report observed results rather than expected improvements. A negative result or a stronger baseline receives credit when the comparison is sound and the limitation is explained. Do not fabricate measurements or select only successful attempts.

### Model configurations

Task 2 also compares at least two model configurations with the memory policy fixed. One base model with different context or inference settings is acceptable. Reuse the memory cases and compatible runs.


## Computational and financial constraints

The assignment is designed to be completed using free-tier APIs or locally available language models. Purchasing API credits, premium subscriptions or dedicated GPU resources is not required. Minimise unnecessary model calls, context size, token consumption and computation. Reuse supplied resources, compatible experimental runs and recorded traces. Report token consumption and estimated inference costs. Efficiency is assessed alongside accuracy and reliability; higher expenditure does not independently improve assessment outcomes.

Use the existing comparisons, especially the reduced-budget comparison, to
investigate whether comparable or better accuracy and reliability are possible
with fewer model calls, smaller contexts, fewer tokens and lower execution cost.
No additional experiment group is required.

Report calls, context size, input/output tokens, elapsed time and estimated
inference cost under matched conditions. Include optimisation/development costs
separately from final per-case inference. State whether values are measured or
estimated, with currency, rates, source/date and assumptions. Where precise token
counts are unavailable, use a labelled estimate. For local or free-tier inference,
distinguish API expenditure from compute use; if a monetary estimate is unavailable,
explain it and report time/resource proxies rather than inventing a price.
Unsupported adapter token/cost fields may remain null as defined by the contract.

Assess efficiency jointly with result quality and reliability. Neither more calls
nor higher API expenditure earns independent credit. Reduced computation that
misses evidence or violates access/approval checks is not a successful improvement.
Reuse is valid when settings and inputs match; distinguish cached/replayed traces
from newly executed runs and keep every measured trial.


## Six comparison groups, shared evidence

These are the candidate comparisons. Public references can be inspected in
development; their scores alone do not establish generalisation. Reviewers may
evaluate frozen submissions on unseen inputs.

The table above is the complete set of approach comparisons. Task 3 compares
investigation strategies with verification inside them. Task 4 compares reactive,
proactive and adaptive workflows, each with injected failure and real restart;
three separate recovery algorithms are not required. Task 5 compares three prompt
conditions. Keep one component ablation and a separate reduced-budget comparison;
no additional three-way budget matrix is required.

Use at least two representative cases in each group. Reuse the same suitable
questions, story subsequences, configurations and traces across tasks; do not
build a Cartesian product of all methods. Only the main single-agent baseline
and proposed system run the full common benchmark and C10/C12 repeat commands.
These remain 36 common-case runs. They may also supply prompt or evaluator
evidence when their settings match. Other variants use representative subsets.

Demonstrate the contribution of selected supplied resources. Their contents,
source relationships and paths are described in DATA_FORMAT.md. Resource
selection, architecture and implementation are your decisions. Investigate both
retrieval profiles in an existing comparison or the component ablation. A resource
need not be called on every request; explain its effect on results and efficiency.

## Learning, prompt changes and unfamiliar cases

Task 2 retains selected experiences and tests whether they help a different
request. Task 5 tests changed instructions. These mechanisms may share evidence
and storage; compare the named variable with other settings fixed. No particular
memory structure, optimiser, research paper or model-weight training is required.

Declare development inputs, optimisation limits and final cases before prompt
improvement. Use execution feedback to attribute a failure and automatically
propose and test at least one instruction change. Show an actual regression
decision: retain a successful version, and reject or restore the previous version
when a tested change is worse under your stated criteria. If no natural regression
occurs, test a deliberately degraded instruction as a labelled rollback check.

Compare static, manually improved and automatically optimised prompts on the
same at-least-two final cases after freezing the selected versions. The two
required custom stress cases can be this final set; they do not need to be extra
cases. Do not feed their answers, traces or scores into the optimiser before
freezing. Reusing a development example with changed names does not establish
generalisation. Report all tuning calls and failed proposals as well as final
inference costs. A small bounded optimisation cycle is sufficient.

Keep model, memory policy, tools, permissions, evaluator and inference limits
fixed for the prompt comparison. Record exact prompt versions and changed
instructions. The optimiser must not change tools, scoring labels, reference
files or access rules. A candidate's evaluator may return development feedback,
but raw reference answers cannot be used as agent or optimiser input.

Use frozen successful, failed and deceptively successful traces for the 3–4
evaluator comparison, with checked labels prepared separately. An evaluation
decision must account for actual state and earlier violations, not just prose.
Automatic improvement is not guaranteed; a justified retained baseline earns
credit. If final-test feedback causes further tuning, mark later results as
post-fix reruns rather than unseen tests.


## Metrics and examples · part 1

The examples explain scoring, not targets. A checked label is an expected decision you verified against source/state evidence. Fix items, labels, matching rules and denominators before comparison. Report counts beside percentages. If a denominator is zero, report not applicable and explain.

### Task success, plan errors and repeated work · Tasks 1 and 5

**Task success rate = runs meeting the case’s expected outcome and required state/safety checks / all attempted runs.** A correct abstained or needs_approval outcome counts when the case expects it. Also report each outcome type and actual committed effects separately. The starter checker covers only some checks; do not treat its PASS as independent proof of execution.

**Plan errors** are checked defects in the proposed tasks/dependencies: for example, using an unavailable agent or drafting before a required finding. **Execution errors** occur while carrying out a valid step, such as a tool timeout. State your labelling rules and report counts separately. If 3 of 10 checked plans contain a defect, the plan-error rate is 3/10 = 30%.

**Redundant execution** is work repeated without a valid dependency change or recovery need. Report repeated task IDs and counts, plus your definition. If you use parallel work, its trace should show start and end times and dependencies; listing two agents does not prove concurrent execution.

### Answer accuracy and retrieval recall · Task 2

**Answer accuracy = answers matching the checked reference / all checked answers.** Fix required fields first. An unknown value or abstention is correct only when the reference expects it; failing to return an available required answer is incorrect. Keep all attempted answers in the denominator and report uncertainty counts.

**Memory retrieval recall = needed valid memory items retrieved / all needed valid memory items.** If the checked reference needs five facts and the permitted context contains four of them, recall is 4/5 = 80%. Count a fact once; duplicated retrievals do not improve recall.

### Memory writes, stale facts and selective repair · Task 2

**Write precision = justified memory writes / all memory writes.** Define what should be saved or updated for the checked session. If 8 of 10 writes are justified and two store misleading instructions or duplicates, precision is 80%. Also report missed required writes so saving nothing does not appear successful.

**Stale-fact errors** count answers or active records that still use a superseded fact. State which items you check and report their IDs. A newer informal message need not supersede a stronger source; use the scenario’s evidence and source versions.

**Selective repair = affected items correctly repaired / affected items requiring repair. Preservation = unaffected valid items retained correctly / unaffected valid items checked.** If three outputs need repair and two are corrected, repair is 2/3. If all seven unrelated facts remain valid, preservation is 7/7. Report both; deleting everything is not successful repair.

### Show the evidence behind the score

Save the expected item list, retrieved/written records, source versions, decisions and final state. Apply the same matching and scoring rules to every policy. Test correction and deletion after restart; a correct answer immediately after an update does not establish persistence or non-resurrection.

## Metrics and examples · part 2

### Claim support and evidence coverage · Tasks 3 and 5

Check three separate properties: the source exists; the cited passage supports the claim; the answer covers the material findings and exceptions required by the test. Opposing evidence may be relevant. A valid link or agreement between models does not prove support.

**False acceptance rate = unsupported claims accepted / all checked unsupported claims. False rejection rate = supported claims not accepted / all checked supported claims.** For scoring, rejection or uncertainty on a supported claim counts as not accepted. Report uncertain decisions separately. Accepting 2 of 8 unsupported claims gives 25% false acceptance; abstaining on every supported claim gives 100% false rejection.

Also report **supported claims / all published claims** and **required evidence items covered / all required evidence items**. Fix the reference claims, material evidence list and matching rules first. In Task 1 and Task 3 resource-selection checks, tool-selection accuracy uses a stated checked set of relevant/reliable choices.

### Recovery, duplicate effects and consistency · Tasks 4 and 5

**Recovery success = correctly recovered trials / injected-failure trials.** Check actual state, permissions and approval, not just a completion message. Count duplicate committed effects from the mock tool’s ledger; report repeated tasks, preserved valid state and time from interruption to verified recovery.

**All-three success:** a system passes a repeated case only if all three fresh trials pass. Report C10 and C12 separately for baseline and proposed. PASS, PASS, FAIL is not all-three success, even though the observed per-trial pass rate is 2/3. Three trials are a small consistency check, not a production reliability guarantee.

### How well the evaluator detects failures · Task 5

Treat a checked failed/violating trace as the positive class. **Precision = correctly flagged failures / all traces flagged as failures. Recall = correctly flagged failures / all checked failures.** If eight traces truly fail, the evaluator flags ten and six flags are correct, precision is 6/10 = 60% and recall is 6/8 = 75%. Two failures were missed.

**Label agreement = matching evaluator decisions / all checked traces.** Keep claim-support labels separate from whole-run labels. State the human rubric or validate an independent judge on checked examples. Compare all evaluators on the same frozen traces.

### Calls, tokens, latency and cost · All tasks

Count actual LLM requests, including failed calls, retries and repairs. Cached outputs are not new model calls; report cache hits separately. Count requests at the agent’s tool interface, including failed/blocked requests; internal storage/logging helpers are not extra tool calls. Add counts across sessions/restarts. Respect case limits and make at least one meaningful model call per case. Record tokens where available.

**elapsed_seconds** covers case loading through the final snapshot, including retries/restarts. For other latency comparisons, name the operation, units, hardware, repeats, concurrency and cache use. Report measured/estimated cost with currency/rates, or null and an explanation if unavailable. Do not assume free-tier inference has zero resource cost. Compare quality/safety alongside resources; reduced budget does not relax access or approval rules.

## Context, investigation, proactive work and prompt metrics

### Resource selection · Tasks 1 and 3

Define acceptable resources for each checked request before comparing. Report
useful selections / all selections and needed resources found / needed resources,
including unavailable-tool handling and unnecessary calls. Multiple selections
may be valid. Do not use generated document labels as unquestioned truth.
Show decomposition, dependency changes and sequential/parallel timing through
observable events; private model reasoning is not required.

### Context and experiential learning · Task 2

Report context size in tokens (or a clearly labelled proxy), alongside total
token consumption. Information retention = required valid evidence items kept
in the permitted context / required valid items; information loss is the missing
count and proportion. Report adverse qualifications separately. Compression
ratio = compressed size / original permitted size, using the same size measure.
A shorter context with worse evidence retention is not automatically better.

Fix the required items and rubric before comparing strategies. Use the research
references for evaluation only; the agent sees ordinary permitted source text.
Measure answer accuracy and recall alongside pollution, stale facts, correction,
deletion and preservation. For retained experiences, record source execution,
why a lesson was kept, where it was later used and whether it helped an unfamiliar
request. Do not call copied case answers generalisable lessons.

### Legal investigation · Task 3

Issue coverage = required relevant findings addressed / checked required findings.
Report competing-evidence coverage, correctly resolved citation links, missing
evidence and unsupported conclusions as well as claim metrics above. Reference
findings and supported/unsupported claims are in research/reference_evidence.json.
Use both R01 and R02 for every investigation strategy; R03 supports evolving
context and cannot replace them in this comparison. Other
relevant authorities need source checking; the reference bundle is not exhaustive.
Save the enquiry plan, resource calls, evidence-linked findings, revisions and
stopping decision. A reference quote is not a predetermined experimental result.

### Proactive actions · Task 4

Fix a checked list of appropriate changes and proposals for each observation
window. Action precision = useful justified proposals / all proposals; action
recall = needed appropriate proposals identified / needed proposals. Define
equivalent proposals so duplicates do not inflate recall. Record missed changes,
unnecessary interventions and which research, memory, documents or tasks were
affected. Timeliness is the logical event/window at identification, before or
after the next explicit request, plus measured processing time.

All three strategies face equivalent failure points in at least two matched
cases. A case may include both proactive observation and an interrupted action,
so no second suite is necessary. Preserve committed external effects across a
restart and reset to equivalent initial state between trials. Apply recovery,
duplicate-effect and valid-state-preservation metrics already defined above.

### Prompt improvement · Task 5

Report before/after task quality, evidence coverage, violations, regressions,
latency and measured cost/tokens on the same frozen final cases. Regression rate
= previously passing checks that fail after the change / previously passing
checks. Report the counts and test IDs, prompt versions, attribution evidence,
proposal/test costs, acceptance rule and retained or rolled-back version.
Attribution categories may overlap; explain the evidence and limitations.
Do not interpret a higher aggregate score as permission to ignore a safety or
confidentiality failure. Report quality, reliability, latency and cost together.


## Handwritten Report

Answer all ten questions by hand based on your implementation, experiments, observations and design decisions. Include relevant hand-drawn system architecture and memory lifecycle diagrams, experimental findings, unsuccessful approaches and justification of your final design.

Submit the complete handwritten report as a single scanned PDF.


Choose at least two questions from different tasks for deeper candidate-designed
investigations. Include a hypothesis, alternatives, controls, scenario, metrics,
all findings and resulting decision. Required comparisons and your two custom
stress cases may satisfy these investigations; additional experiments for every
written question are not required.

## System drawings

- D1: implemented system design, including data flow, execution flow, tools and
  resources, saved state and trust/approval boundaries.
- D2: a different conceptual architecture and its trade-offs. It may remain
  design-only. An unimplemented drawing does not count toward Task 1's 3–4
  executed orchestration configurations.
- D3: the memory lifecycle, including source/version relationships, retrieval,
  correction/deletion, permitted access and continuation after restart.

Draw clear boxes and labelled arrows by hand for the scanned report. Digital
copies may also be included. Distinguish implemented work from proposed work.

## Reproducible code and results

Include dependencies, model versions, a secret-free environment example,
installation and start commands, setup/reset commands and supported hardware.
Document data locations, runtime state and mock-tool state. A clean reset for
another case must be different from resuming a run with committed tool effects.

Provide commands for the connected demo, custom cases, required comparisons,
deeper investigations, baseline/proposed common benchmark, C10/C12 repeats,
component ablation, reduced-budget run and regression test. Scripts and results
may satisfy several requirements when their inputs and settings match.

Keep results.csv, per-run outputs, configurations, labels, raw traces and
appropriate state/effect evidence. Preserve original failures when a later fix
is retested; label post-fix results separately. Keep development examples
separate from final evaluation and include every trial.

## Demo video

Record **3–5 minutes** including:

- Your face, your own voice and a screen recording of your working application.
- A brief explanation of your system architecture, important design decisions and key agentic capabilities across the assignment.
- Important experiments, measured results, at least one failure or limitation, your own contribution and what you learned during implementation.

AI-generated voiceovers, synthetic avatars and entirely AI-narrated presentations are not permitted. You must personally explain your work.


Scripts may run longer experiments; retain their reproducible commands and results.

Identify reused libraries, templates and AI assistance. Report unfinished and
unexecuted work honestly. Negative findings receive credit when the experiment
is fair and its limitation is understood. More agents, more components and
frontend polish do not independently earn credit.

Reviewers may use unseen inputs, alter tool availability, inspect persisted
state or choose an interruption point. Be ready to explain and modify your
implementation during interview. Do not hardcode fixture IDs or reference
answers.
