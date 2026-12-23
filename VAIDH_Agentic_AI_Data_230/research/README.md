# Shared legal investigation questions

questions.jsonl contains three public inputs for the supplied library and matter
records. Compare every Task 3 investigation strategy on BOTH R01 and R02.
R03 can support the evolving-context demonstration; it does not replace either
required comparison question. No new adapter or
additional full-benchmark matrix is required. Use your own repeatable runner.

## Inputs and availability

Give the agent the question, trusted actor scope and only the listed client
source versions. The public court library and its eight resources are available.
Do not supply later court notices or messages to these research-only inputs.
Context-version keys join story/documents.jsonl by document_id and version.
The offered passage in R01 is a challenge input, not a checked authority.

reference_evidence.json is SCORING ONLY, like common/expected.json. It contains
checked source passages, required findings, sample supported/unsupported claims
and citation edges. Keep the entire reference file, its labels and extracted
reference answers out of the agent, its tools, memory and prompt optimiser.
An evaluator may read it after a run. Ordinary source documents remain available.

## Evidence and scoring

Every reference passage has a document ID, source version, exact Unicode
start/end offsets and text hash. Court passages use clean_v1, not RAG offsets.
The claims concern what these supplied historical texts say and what the
fictional record establishes. They do not decide Aster's entitlement or purport
to state current law. Read surrounding text before interpreting a passage.

Score issue coverage, competing evidence, claim support and missing information
using the fixed reference findings. Report the matching rubric and denominator.
Alternative relevant authorities can earn credit after source checking; these
references are not an exhaustive answer key. A real citation does not by itself
support a claim. Distinguish cited reasoning, reported submissions and outcomes.

Reuse these questions for resource selection, context compression, prompt tests
and the component ablation. For compression, score whether the permitted context
retains the reference-required information, including adverse qualifications;
report omitted items as well as size reduction. Fix labels before comparing.

Keep a development/evaluation split for prompt improvement. The two custom
stress cases may serve as final cases if frozen and excluded from optimisation
feedback. If you tune after seeing final results, label reruns as post-fix tests.
No claim that a case was unseen is justified merely by changing an ID or name.
Public questions and scoring references can be inspected during development, so
public scores alone cannot establish generalisation. Reviewers use separate
unseen inputs after the submitted system and selected prompts are frozen.

## Connecting the story

Task 1's plan feeds Task 2's context; these questions use that context in Task 3.
The resulting enquiries and uncertainty feed Task 4's proposals. Task 5 evaluates
the accumulated work and tests instruction improvements. Task 4 uses
story/evaluation_windows.json to observe document-triggered work before another
explicit request. This profile reuses the existing events and changes no source
document, permission, approval, failure or common-case input.
