"""Dual RAG engine supporting rag/plain/ and rag/metadata/ with honest backend labelling."""

from __future__ import annotations

import math
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from config import DATA_ROOT, safe_read_jsonl
from core.tracer import ExecutionTracer

STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "are", "was", "were", "have", "has", "had",
        "not", "but", "what", "which", "who", "when", "where", "why", "how", "can", "will", "would",
        "should", "could", "may", "might", "into", "about", "under", "over", "does", "did", "been",
        "being", "also", "more", "than", "then", "they", "them", "their", "there", "these", "those",
        "its", "his", "her", "our", "your", "any", "all", "such", "some", "one", "two", "only", "very",
    }
)
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9\-']{1,}")


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall((text or "").lower()) if t not in STOPWORDS]


class DualRAGEngine:
    """Queries both rag/plain/ and rag/metadata/ profiles without re-embedding the 230 court records."""

    def __init__(self, data_root: Path | None = None) -> None:
        self.data_root = Path(data_root or DATA_ROOT).resolve()
        self._chunks: dict[str, list[dict[str, Any]]] = {}
        self._vectors: dict[str, np.ndarray] = {}
        self._bm25: dict[str, dict[str, Any]] = {}
        self._query_examples: list[dict[str, Any]] | None = None
        self._query_vectors: np.ndarray | None = None
        self._bge_encoder: Any = None
        self._bge_attempted = False

    def _load_profile(self, profile: str) -> tuple[list[dict[str, Any]], np.ndarray]:
        if profile not in {"plain", "metadata"}:
            raise ValueError(f"Unsupported RAG profile: {profile!r}. Use 'plain' or 'metadata'.")
        if profile not in self._chunks:
            self._chunks[profile] = safe_read_jsonl(self.data_root / "rag" / profile / "chunks.jsonl")
            vec_path = self.data_root / "rag" / profile / "embeddings.npy"
            mat = np.load(vec_path, allow_pickle=False).astype(np.float32)
            norms = np.linalg.norm(mat, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            self._vectors[profile] = mat / norms
        return self._chunks[profile], self._vectors[profile]

    def _build_bm25_index(self, profile: str) -> dict[str, Any]:
        if profile in self._bm25:
            return self._bm25[profile]
        chunks, _ = self._load_profile(profile)
        N = len(chunks)
        doc_tfs: list[Counter[str]] = []
        doc_lens: list[int] = []
        df: Counter[str] = Counter()
        for c in chunks:
            # For metadata profile, search over embedding_text (which includes context prefix).
            # For plain profile, search over raw chunk text only.
            # NOTE: Returned citations ALWAYS use c["text"] and clean offsets, never context_text!
            searchable = c.get("embedding_text") if profile == "metadata" else c.get("text", "")
            toks = tokenize(searchable or c.get("text", ""))
            tf = Counter(toks)
            doc_tfs.append(tf)
            doc_lens.append(len(toks))
            for tok in tf:
                df[tok] += 1
        avgdl = sum(doc_lens) / max(1, N)
        idf = {tok: math.log(1.0 + (N - freq + 0.5) / (freq + 0.5)) for tok, freq in df.items()}
        idx = {"doc_tfs": doc_tfs, "doc_lens": doc_lens, "avgdl": avgdl, "idf": idf, "N": N}
        self._bm25[profile] = idx
        return idx

    def _get_query_examples(self) -> tuple[list[dict[str, Any]], np.ndarray]:
        if self._query_examples is None:
            self._query_examples = safe_read_jsonl(self.data_root / "rag" / "query_examples.jsonl")
            qmat = np.load(self.data_root / "rag" / "query_embeddings.npy", allow_pickle=False).astype(np.float32)
            norms = np.linalg.norm(qmat, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            self._query_vectors = qmat / norms
        return self._query_examples, self._query_vectors  # type: ignore[return-value]

    def _try_get_bge_encoder(self) -> Any:
        if os.getenv("ENABLE_BGE_M3", "0") != "1":
            return None
        if self._bge_attempted:
            return self._bge_encoder
        self._bge_attempted = True
        try:
            from sentence_transformers import SentenceTransformer

            settings = safe_read_jsonl(self.data_root / "rag" / "encoder.json") if False else None
            import json
            with (self.data_root / "rag" / "encoder.json").open("r", encoding="utf-8") as fh:
                cfg = json.load(fh)
            self._bge_encoder = SentenceTransformer(
                cfg["model_id"],
                revision=cfg["compatible_query_encoder_revision"],
                device="cpu",
            )
        except Exception:
            self._bge_encoder = None
        return self._bge_encoder

    def search_by_vector(self, query_vec: np.ndarray, *, profile: str = "plain", top_k: int = 5) -> list[dict[str, Any]]:
        chunks, mat = self._load_profile(profile)
        q = query_vec.astype(np.float32)
        qnorm = np.linalg.norm(q)
        if qnorm > 0:
            q = q / qnorm
        scores = mat @ q
        top_idx = np.argsort(-scores)[:top_k]
        results = []
        for rank, i in enumerate(top_idx, start=1):
            c = chunks[int(i)]
            results.append(self._format_hit(c, float(scores[int(i)]), rank, profile, "bge_m3_cosine"))
        return results

    def search(
        self,
        query: str,
        *,
        profile: str = "plain",
        top_k: int = 5,
        tracer: ExecutionTracer | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        """Search either rag/plain or rag/metadata and return source-anchored hits."""
        t0 = time.monotonic()
        chunks, _ = self._load_profile(profile)

        # 1. Exact match against supplied precomputed query embeddings
        q_examples, q_vecs = self._get_query_examples()
        for i, ex in enumerate(q_examples):
            if ex["query"].strip().lower() == query.strip().lower():
                hits = self.search_by_vector(q_vecs[i], profile=profile, top_k=top_k)
                out = {
                    "query": query,
                    "profile": profile,
                    "backend": "precomputed_bge_m3_cosine",
                    "top_k": top_k,
                    "hits": hits,
                    "latency_ms": round((time.monotonic() - t0) * 1000.0, 2),
                }
                self._log_search(tracer, actor_id, out)
                return out

        # 2. Optional live BAAI/bge-m3 encoder
        enc = self._try_get_bge_encoder()
        if enc is not None:
            qvec = enc.encode(query, normalize_embeddings=True, convert_to_numpy=True)
            hits = self.search_by_vector(qvec, profile=profile, top_k=top_k)
            out = {
                "query": query,
                "profile": profile,
                "backend": "bge_m3_cosine",
                "top_k": top_k,
                "hits": hits,
                "latency_ms": round((time.monotonic() - t0) * 1000.0, 2),
            }
            self._log_search(tracer, actor_id, out)
            return out

        # 3. Fast local BM25 lexical index over plain text vs metadata-enriched embedding_text
        idx = self._build_bm25_index(profile)
        qtoks = tokenize(query)
        k1, b = 1.5, 0.75
        avgdl = idx["avgdl"]
        idf = idx["idf"]
        doc_tfs = idx["doc_tfs"]
        doc_lens = idx["doc_lens"]

        scores = np.zeros(idx["N"], dtype=np.float32)
        for i in range(idx["N"]):
            tf = doc_tfs[i]
            dl = doc_lens[i]
            s = 0.0
            for tok in qtoks:
                f = tf.get(tok, 0)
                if f:
                    s += idf.get(tok, 0.0) * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / avgdl))
            scores[i] = s

        top_idx = np.argsort(-scores)[:top_k]
        hits = []
        for rank, i in enumerate(top_idx, start=1):
            sc = float(scores[int(i)])
            if sc <= 0:
                continue
            hits.append(self._format_hit(chunks[int(i)], sc, rank, profile, "bm25_lexical_proxy"))

        out = {
            "query": query,
            "profile": profile,
            "backend": "bm25_lexical_proxy",
            "backend_note": "Set ENABLE_BGE_M3=1 with sentence-transformers for live BAAI/bge-m3 encoding; precomputed vectors are used directly for supplied query_examples.",
            "top_k": top_k,
            "hits": hits,
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 2),
        }
        self._log_search(tracer, actor_id, out)
        return out

    def compare_profiles(
        self,
        query: str,
        *,
        top_k: int = 5,
        tracer: ExecutionTracer | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        plain = self.search(query, profile="plain", top_k=top_k, tracer=tracer, actor_id=actor_id)
        meta = self.search(query, profile="metadata", top_k=top_k, tracer=tracer, actor_id=actor_id)
        plain_docs = {h["document_id"] for h in plain["hits"]}
        meta_docs = {h["document_id"] for h in meta["hits"]}
        return {
            "query": query,
            "plain": plain,
            "metadata": meta,
            "overlap_docs": sorted(plain_docs & meta_docs),
            "plain_only_docs": sorted(plain_docs - meta_docs),
            "metadata_only_docs": sorted(meta_docs - plain_docs),
        }

    def _format_hit(self, chunk: dict[str, Any], score: float, rank: int, profile: str, backend: str) -> dict[str, Any]:
        return {
            "rank": rank,
            "score": round(score, 4),
            "chunk_id": chunk["chunk_id"],
            "document_id": chunk["document_id"],
            "source_version": chunk["source_version"],
            "source_start": chunk["source_start"],
            "source_end": chunk["source_end"],
            "source_text_sha256": chunk["source_text_sha256"],
            "text": chunk["text"],
            "metadata_aid_present": bool(chunk.get("context_text")),
            "metadata_aid": chunk.get("metadata") or {},
            "citation_warning": (
                "Cite only `text` at [source_start:source_end] under source_version; do NOT cite generated metadata prefix."
                if profile == "metadata"
                else None
            ),
            "profile": profile,
            "backend": backend,
        }

    @staticmethod
    def _log_search(tracer: ExecutionTracer | None, actor_id: str | None, out: dict[str, Any]) -> None:
        if tracer:
            tracer.log(
                "tool_call",
                step_id=f"rag:{out['profile']}",
                actor_id=actor_id,
                status="ok",
                inputs={"query": out["query"], "profile": out["profile"], "top_k": out["top_k"]},
                outputs={
                    "backend": out["backend"],
                    "hit_count": len(out["hits"]),
                    "doc_ids": [h["document_id"] for h in out["hits"]],
                },
                latency_ms=out["latency_ms"],
            )
