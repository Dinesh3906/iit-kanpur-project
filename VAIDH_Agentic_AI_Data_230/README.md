# VAIDH Agentic AI — data pack

**Deadline: 28 December 2026, 11:00 AM IST.** Demo video: **3–5 minutes**, with your face, own voice and a screen recording. See the assignment PDF and docs/EVALUATION_GUIDE.md for submission requirements.

Free-tier APIs or local language models are sufficient; API credits, premium subscriptions and dedicated GPUs are not required. Report calls, context size, tokens and estimated inference cost alongside accuracy and reliability. Higher spending provides no independent assessment advantage. Reuse supplied resources, compatible runs and recorded traces.

This archive supplies data and technical documentation for one connected agent application. Read the main assignment PDF for problems, tasks and submission requirements.

There are **230 court records**, the same records in all eight annotation files and both retrieval sets. The clean judgment text contains **943,965 words**. Alternate text captures and chunks are additional views of these records, not additional judgments.

## The ten supplied resources

| Resource | Location |
|---|---|
| Case metadata | annotations/metadata.jsonl |
| Document type | annotations/document_type.jsonl |
| Named entities | annotations/ner.jsonl |
| Citations | annotations/citations.jsonl |
| Rhetorical roles | annotations/rhetorical_roles.jsonl |
| Extractive summaries | annotations/extractive_summaries.jsonl |
| Abstractive summaries | annotations/abstractive_summaries.jsonl |
| Conclusions | annotations/conclusions.jsonl |
| Ordinary retrieval embeddings and chunks | rag/plain/ |
| Metadata-enriched retrieval embeddings and chunks | rag/metadata/ |

The eight outputs are **independent units**: each can be called by court document ID without first running the others. units/manifest.json describes their inputs, outputs and source files. Candidates implement the callable interfaces and investigate which combinations help the task; the saved NLP outputs are already supplied. No orchestration sequence is prescribed.

The main text is in documents/judgments.jsonl. Each retrieval set contains **3,262 saved 1,024-dimensional vectors**, matching chunks and full source text.

## Check and open the data

Use Python 3.10 or newer. From this folder:

~~~sh
python -m pip install -r requirements.txt
python verify_data.py
~~~

NumPy is enough to load the vectors and run the supplied example searches. No Chroma server, database credentials or GPU is needed. Model weights are not included. Generating embeddings for new questions requires the compatible query encoder described in rag/README.md; the four supplied example questions already have saved query vectors.

## One client matter

Mehta & Rao Legal represents Aster Components in its payment dispute with Horizon Assemblies. Nisha leads the matter, Arjun researches, Meera represents the client, Kavya reviews evidence and Dev coordinates approved follow-ups. Farah works on Malabar Trading's restricted matter B. Organization O1 identifies the firm workspace; Meera remains an external client representative.

story/scenario.json links a small staged input fixture: requests.jsonl, events.jsonl and initial_workspace.json. The hearing date starts unknown. Court notices, conflicting informal information, an outdated approval and interrupted execution arrive later. Read story/FORMAT.md for replay semantics. The fixture supplies inputs, not an agent or completed runner.

The client PDFs and meeting are fictional assessment documents. The 230 public court records form a separate research library. Keep another client's private records separate even when invoice numbers or amounts match.

## Source text and derived information

The annotation text and the older RAG text are different captures of the same cases. documents/source_mapping.jsonl connects them by document_id. Each annotation or chunk identifies its own source version and text hash. Open that version when checking a quote; character offsets from one version must not be used with another.

Summaries, entities, roles, citations, conclusions and metadata are model-generated aids, not independently checked answer labels. In the metadata retrieval set, the generated DOCUMENT CONTEXT prefix is part of the original embedding input; it is not a court quotation.

The common/ folder contains 12 separate regression cases and their existing public checker. They have their own initial states and are independent of the client story and the 230-record library. Its expected.json is for scoring, not agent input.

## Documentation

- DATA_FORMAT.md: data fields, source references and permissions.
- story/FORMAT.md: connected-matter request and event contracts.
- story/evaluation_windows.json: document-change observation points for the three workflow strategies.
- research/README.md and research/questions.jsonl: three shared investigation inputs.
- research/reference_evidence.json: scoring-only checked passages and findings, excluded from agent and optimiser inputs.
- docs/BENCHMARK_GUIDE.md: common CLI adapter, event and result contracts, and run commands.
- docs/EVALUATION_GUIDE.md: required comparisons, metrics, reporting tables and reproducibility.

The technical guides supplement the main assignment. This data pack contains no completed agent implementation or model-training requirement.
