"""Independent read-only access to all 8 NLP annotation units and court source documents."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from config import DATA_ROOT, safe_read_json, safe_read_jsonl
from core.tracer import ExecutionTracer


class LegalResourceHub:
    """Provides independent unit interfaces (per units/manifest.json) plus source verification."""

    def __init__(
        self,
        data_root: Path | None = None,
        *,
        unavailable_units: set[str] | None = None,
        unit_overrides: dict[tuple[str, str], dict[str, Any]] | None = None,
    ) -> None:
        self.data_root = Path(data_root or DATA_ROOT).resolve()
        self.manifest = safe_read_json(self.data_root / "units" / "manifest.json")
        self.units_meta: dict[str, dict[str, Any]] = {u["unit_id"]: u for u in self.manifest["units"]}
        self.unavailable_units: set[str] = set(unavailable_units or set())
        self.unit_overrides: dict[tuple[str, str], dict[str, Any]] = dict(unit_overrides or {})

        # Lazy caches
        self._unit_cache: dict[str, dict[str, dict[str, Any]]] = {}
        self._judgments: dict[str, dict[str, Any]] | None = None
        self._sentences: dict[str, dict[str, Any]] | None = None
        self._source_mapping: dict[str, dict[str, Any]] | None = None
        self._story_docs: list[dict[str, Any]] | None = None

    def list_unit_ids(self) -> list[str]:
        return list(self.units_meta.keys())

    def describe_units(self) -> list[dict[str, Any]]:
        out = []
        for uid, meta in self.units_meta.items():
            out.append(
                {
                    "unit_id": uid,
                    "name": meta["name"],
                    "description": meta["description"],
                    "available": uid not in self.unavailable_units,
                    "source_version": meta["source_version"],
                    "read_only": meta["read_only"],
                }
            )
        return out

    def _load_unit(self, unit_id: str) -> dict[str, dict[str, Any]]:
        if unit_id not in self._unit_cache:
            meta = self.units_meta[unit_id]
            rows = safe_read_jsonl(self.data_root / meta["source_file"])
            self._unit_cache[unit_id] = {r["document_id"]: r for r in rows}
        return self._unit_cache[unit_id]

    def call_unit(
        self,
        unit_id: str,
        document_id: str,
        *,
        tracer: ExecutionTracer | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        """Independently invoke one of the 8 precomputed NLP units for a court document_id."""
        t0 = time.monotonic()
        if unit_id not in self.units_meta:
            result = {"ok": False, "unit_id": unit_id, "document_id": document_id, "error": f"Unknown unit: {unit_id}"}
            if tracer:
                tracer.log("tool_call", step_id=f"unit:{unit_id}:{document_id}", actor_id=actor_id, status="error", error=result["error"])
            return result

        if unit_id in self.unavailable_units:
            result = {
                "ok": False,
                "unit_id": unit_id,
                "document_id": document_id,
                "error": f"Unit {unit_id!r} is currently unavailable (simulated fault/outage).",
            }
            if tracer:
                tracer.log(
                    "tool_call",
                    step_id=f"unit:{unit_id}:{document_id}",
                    actor_id=actor_id,
                    status="unavailable",
                    error=result["error"],
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                )
            return result

        if (unit_id, document_id) in self.unit_overrides:
            override = self.unit_overrides[(unit_id, document_id)]
            if tracer:
                tracer.log(
                    "tool_call",
                    step_id=f"unit:{unit_id}:{document_id}",
                    actor_id=actor_id,
                    status="overridden",
                    outputs={"source": "tool_result_override"},
                    latency_ms=(time.monotonic() - t0) * 1000.0,
                )
            return override

        index = self._load_unit(unit_id)
        rec = index.get(document_id)
        if rec is None:
            result = {
                "ok": False,
                "unit_id": unit_id,
                "document_id": document_id,
                "error": f"Document {document_id!r} not found in unit {unit_id!r}",
            }
            status = "not_found"
        else:
            result = {
                "ok": True,
                "unit_id": unit_id,
                "document_id": document_id,
                "source_version": rec["source_version"],
                "source_text_sha256": rec["source_text_sha256"],
                "annotation_status": rec.get("annotation_status", "model_generated"),
                "data": rec["data"],
                "warning": "Model-generated annotation; verify material legal claims against clean_v1 full text.",
            }
            status = "ok"

        if tracer:
            tracer.log(
                "tool_call",
                step_id=f"unit:{unit_id}:{document_id}",
                actor_id=actor_id,
                status=status,
                inputs={"unit_id": unit_id, "document_id": document_id},
                outputs={"source_version": result.get("source_version"), "ok": result["ok"]},
                latency_ms=(time.monotonic() - t0) * 1000.0,
            )
        return result

    def _ensure_judgments(self) -> dict[str, dict[str, Any]]:
        if self._judgments is None:
            rows = safe_read_jsonl(self.data_root / "documents" / "judgments.jsonl")
            self._judgments = {r["document_id"]: r for r in rows}
        return self._judgments

    def _ensure_sentences(self) -> dict[str, dict[str, Any]]:
        if self._sentences is None:
            rows = safe_read_jsonl(self.data_root / "documents" / "sentences.jsonl")
            self._sentences = {r["document_id"]: r for r in rows}
        return self._sentences

    def _ensure_source_mapping(self) -> dict[str, dict[str, Any]]:
        if self._source_mapping is None:
            rows = safe_read_jsonl(self.data_root / "documents" / "source_mapping.jsonl")
            self._source_mapping = {r["document_id"]: r for r in rows}
        return self._source_mapping

    def get_judgment(self, document_id: str) -> dict[str, Any] | None:
        return self._ensure_judgments().get(document_id)

    def list_judgments_summary(self) -> list[dict[str, Any]]:
        return [
            {
                "document_id": doc_id,
                "case_family_id": r.get("case_family_id"),
                "title": r.get("title"),
                "decision_date": r.get("decision_date"),
                "word_count": r.get("word_count"),
                "court": r.get("court"),
            }
            for doc_id, r in self._ensure_judgments().items()
        ]

    def find_judgment_by_case_name(self, case_name: str, exclude_id: str | None = None) -> list[dict[str, Any]]:
        """Resolve a cited case name against the 230 judgments library."""
        tokens = [
            t.lower()
            for t in "".join(c if c.isalnum() else " " for c in case_name).split()
            if len(t) > 2 and t.lower() not in {"ltd", "pvt", "ors", "anr", "the", "and", "vs", "india", "union", "state"}
        ]
        if not tokens:
            return []
        scored: list[tuple[int, dict[str, Any]]] = []
        for doc_id, rec in self._ensure_judgments().items():
            if doc_id == exclude_id:
                continue
            title_l = (rec.get("title") or "").lower()
            hits = sum(1 for tok in tokens if tok in title_l)
            if hits >= min(2, len(tokens)):
                scored.append((hits, {"document_id": doc_id, "title": rec.get("title"), "decision_date": rec.get("decision_date"), "overlap": hits}))
        scored.sort(key=lambda x: (-x[0], x[1]["title"] or ""))
        return [s[1] for s in scored[:5]]

    def get_source_span(
        self,
        document_id: str,
        start: int,
        end: int,
        *,
        context_chars: int = 800,
    ) -> dict[str, Any]:
        """Extract exact clean_v1 span and surrounding text to prevent out-of-context distortion."""
        doc = self.get_judgment(document_id)
        if not doc:
            return {"ok": False, "error": f"Judgment {document_id!r} not found"}
        text = doc["text"]
        s = max(0, min(start, len(text)))
        e = max(s, min(end, len(text)))
        ctx_s = max(0, s - context_chars)
        ctx_e = min(len(text), e + context_chars)
        return {
            "ok": True,
            "document_id": document_id,
            "title": doc.get("title"),
            "decision_date": doc.get("decision_date"),
            "source_version": doc["source_version"],
            "source_text_sha256": doc["text_sha256"],
            "start": s,
            "end": e,
            "text": text[s:e],
            "surrounding_text": text[ctx_s:ctx_e],
            "surrounding_range": [ctx_s, ctx_e],
        }

    def get_sentence_anchors(self, document_id: str, sentence_ids: list[int] | None = None) -> list[dict[str, Any]]:
        rec = self._ensure_sentences().get(document_id)
        if not rec:
            return []
        sents = rec.get("sentences", [])
        if sentence_ids is None:
            return sents
        wanted = set(sentence_ids)
        return [s for s in sents if s.get("sentence_id") in wanted]

    def get_source_mapping(self, document_id: str) -> dict[str, Any] | None:
        return self._ensure_source_mapping().get(document_id)

    def load_story_documents(self) -> list[dict[str, Any]]:
        if self._story_docs is None:
            self._story_docs = safe_read_jsonl(self.data_root / "story" / "documents.jsonl")
        return self._story_docs

    def get_story_document(self, document_id: str, version: str) -> dict[str, Any] | None:
        for d in self.load_story_documents():
            if d["document_id"] == document_id and d["version"] == version:
                return d
        return None
