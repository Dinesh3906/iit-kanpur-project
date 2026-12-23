# Use the saved retrieval vectors

Both profiles contain the same 230 court records, with 3,262 chunks each. The ordinary profile embeds source chunks. The metadata profile embeds chunks with a generated document-context prefix. The original vectors are preserved.

## Search the example questions without downloading a model

Run from the data-pack root after installing NumPy:

~~~python
import json
from pathlib import Path
import numpy as np

root = Path(".")
profile = "plain"  # or "metadata"
chunks = [json.loads(line) for line in (root / f"rag/{profile}/chunks.jsonl").open()]
vectors = np.load(root / f"rag/{profile}/embeddings.npy", allow_pickle=False)
queries = [json.loads(line) for line in (root / "rag/query_examples.jsonl").open()]
query_vectors = np.load(root / "rag/query_embeddings.npy", allow_pickle=False)

query = query_vectors[0]
scores = (vectors @ query) / (np.linalg.norm(vectors, axis=1) * np.linalg.norm(query))
print(queries[0]["query"])
for i in np.argsort(-scores)[:3]:
    row = chunks[int(i)]
    print(row["document_id"], row["source_version"], float(scores[i]))
    print(row["text"])
~~~

query_embeddings.npy row i belongs to query_examples.jsonl record i. The four questions are ungraded loading examples, not evaluation answers.

## Encode a new question

The compatible encoder is BAAI/bge-m3, with 1,024 output dimensions, no query prefix, and normalized query embeddings. The verified model revision is recorded in encoder.json.

One option is Sentence Transformers:

~~~sh
python -m pip install sentence-transformers
~~~

~~~python
import json
from sentence_transformers import SentenceTransformer

settings = json.load(open("rag/encoder.json"))
encoder = SentenceTransformer(
    settings["model_id"],
    revision=settings["compatible_query_encoder_revision"],
    device="cpu",
)
query = encoder.encode(
    "Your research question",
    normalize_embeddings=True,
    convert_to_numpy=True,
)
~~~

The first use downloads the encoder weights unless already cached. A free local CPU encoder is sufficient; no paid API is required. Model weights are not inside this archive.

A different embedding model produces a different vector space, even if its dimension is also 1,024. Use the compatible encoder when searching these saved vectors.

## Cite the source

Look up a result's document_id in that profile's documents.jsonl. Its text[source_start:source_end] equals the chunk's text. Use this source version for the citation.

The eight annotation outputs refer to the clean_v1 text in documents/judgments.jsonl. source_mapping.jsonl connects case identity across versions; it does not convert offsets.

Metadata context and generated summaries are discovery aids. Check important claims against the relevant full source text.
