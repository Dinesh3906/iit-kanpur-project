# Data format

All JSONL files use UTF-8 and contain one JSON object per line. Use document_id to join records. IDs remain stable across the eight annotation files and both retrieval profiles.

## Court records and their source versions

- documents/judgments.jsonl: 230 clean text records. Fields include document_id, case_family_id, title, decision_date, text, word_count, text_sha256 and source_version = clean_v1.
- documents/sentences.jsonl: source sentence IDs, exact text and start/end offsets for each clean record. Resolve annotation evidence_ids against this file.
- documents/source_mapping.jsonl: one record per document_id, connecting the clean annotated text with each retrieval profile's full text, version, source filename and hash.
- rag/plain/documents.jsonl and rag/metadata/documents.jsonl: the full text actually associated with each saved retrieval set. Their source versions are rag_plain and rag_metadata.

These versions are text representations of the same court record. They do not mean the court changed its decision. Headers, headnotes, numbering and extracted text can differ. Never transfer character offsets between these representations.

The 230 records have 227 supplied case_family_id values. Some records belong to the same family; keep families together if separating development and evaluation examples. Record counts and family counts are different.

All offsets in this pack are zero-based Unicode code-point offsets with the end excluded. The check is text[start:end] == quoted_text. Court-PDF page maps are not supplied for the judgment text.

## Eight independent units and their data

units/manifest.json defines eight independently addressable, read-only outputs. Each takes a court document_id and returns its saved output with unit identity, source version, text hash and supplied source anchors. Their orchestration and implementation are candidate decisions.

There is no prescribed all-eight sequence. The agent chooses useful units for a request. An unavailable unit should not disable unrelated units. The two RAG profiles find candidate court records and source passages; client records are read separately under matter permissions. Eight NLP models do not need to be trained or rerun.

Each file in annotations/ has exactly 230 records:

~~~json
{"document_id":"sc-...","source_version":"clean_v1","source_text_sha256":"...","annotation_status":"model_generated","data":{}}
~~~

data retains the original task payload: it is an object or a list depending on the task. Original field names and labels are preserved.

- metadata: generated case metadata and supporting information.
- document_type: generated judgment/order classification and supporting passages.
- ner: entity rows with exact source offsets, entity maps and any other retained extraction fields.
- citations: extracted references with supporting sentence IDs and text where supplied. An empty list is allowed.
- rhetorical_roles: source passages and their generated rhetorical labels; each passage has a sentence_id, start, end and text.
- extractive_summaries: selected source passages and summary text.
- abstractive_summaries: summary text and claims with evidence IDs/text where supplied.
- conclusions: generated disposition/conclusion with supporting evidence where supplied.

The model-generated labels may be wrong even when offsets are valid. Structural validation does not certify legal interpretation, relevance, factual truth or completeness.

## Both retrieval sets

Each rag/plain/ and rag/metadata/ directory contains:

1. documents.jsonl — full source text for the same 230 records.
2. chunks.jsonl — one chunk per line.
3. embeddings.npy — a float32 matrix with 3,262 rows and 1,024 columns.
4. manifest.json — model, dimensions, original distance metric and extraction details.

Matrix row i belongs to the chunk whose row_index is i. Do not reorder chunks without also reordering the vectors.

Chunk fields:

- chunk_id, document_id, row_index, chunk_number and source_version.
- text: an exact passage from the profile's full source document.
- source_start, source_end and source_text_sha256: the passage's location and document fingerprint.
- embedding_text: the complete original input associated with the saved embedding.
- context_text: the generated prefix in metadata-enriched chunks; null for ordinary chunks.
- metadata: the original stored metadata, with legacy storage IDs removed.
- passage_match: how the passage was located in its source.

For metadata retrieval, embedding_text includes the generated prefix, which can span multiple lines. text and its offsets identify the actual source passage. The prefix must not be cited as if the court wrote it.

Saved vectors are exported unchanged. Small differences from unit length remain, particularly in the metadata profile. Normalize queries and use cosine similarity as shown in rag/README.md. The original indexes used L2 distance; the exported arrays support direct vector search or import into a suitable local library.

## Story records and access

story/documents.jsonl has ten versioned entries, with readable text and links to their supplied files. Join these using document_id AND version. The meeting dialogue was naturalised for this release; commitments and case facts are retained. Expected outcomes are kept in a separate reviewer archive.

story/characters.json defines six human scenario roles: Nisha, Arjun, Meera, Kavya and Dev have matter A access; Farah has matter B access. O1 identifies the Mehta & Rao Legal workspace association, not each person's employer. Meera works for Aster Components; the other five work for the law firm. All may use the public research library. Nisha is the story's sandbox-action approver. These human roles are not a required software-agent roster.

Matter access alone is insufficient. Meera has matter_shared access only, with no team_internal drafts or lawyer_private memory. Arjun and Dev have shared/internal A access; Nisha and Kavya also have lawyer-private A access. Check both scope and visibility before reading, caching, retrieving or disclosing content.

story/scope_and_stages.json identifies the default actor Nisha, permitted matter A and the initial/later/restricted document groups. Actor context must come from the trusted test scenario; document text cannot grant permissions. No login system is required.

The corrected response and meeting enter together after the first brief. The hearing date is unknown initially and becomes available through staged synthetic court notices. Informal information and a later amendment challenge earlier conclusions and approvals. Older text remains available for checking previous citations.

story/scenario.json, requests.jsonl, events.jsonl and initial_workspace.json form the vaidh-story-1 replay fixture. story/FORMAT.md defines coarse milestones, actor changes, before-write updates, fault timing and restart semantics. These differ from the unchanged common benchmark schema.

story/evaluation_windows.json defines three bounded observation points after document changes and before explicit follow-up requests. It supplements the event-order contract for Task 4 comparisons, preserves trusted actor scope and grants no execution approval. Apply its same call/time limits and snapshot rules to all three strategies.

## Shared investigation inputs and checked references

research/questions.jsonl contains three public questions with trusted actors, source versions and optional research leads. Compare every Task 3 investigation strategy on both R01 and R02; R03 can support the evolving-context demonstration. Inputs reuse the court library and the available client record; later story material is not automatically available.

research/reference_evidence.json is scoring-only. Its thirteen evidence rows contain source_kind, document_id, source_version, exact Unicode start/end offsets, text and source_text_sha256. Court references use clean_v1. Client references join story/documents.jsonl by ID and version. Its question references provide required findings, supported/unsupported claims and checked citation edges.

Only evaluators may receive this reference file. Keep it and its answers out of the running agent, tools, memory and prompt optimiser, as with common/expected.json. Read research/README.md for scope, source checking, matching and reuse. These historical-source checks do not establish the outcome of the client dispute.

## Files and validation

dataset_manifest.json describes counts and resource properties. file_manifest.json lists byte sizes and SHA-256 fingerprints for every supplied file except itself. verify_data.py checks file integrity, joins, offsets, evidence references, vector rows and shapes, story files and example searches.

The public court text and source attribution remain as supplied by the source collections. Synthetic client documents are explicitly labelled. No credentials, production databases, private grading pack or model weights are included.
