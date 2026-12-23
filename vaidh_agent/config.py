"""Central configuration, anti-leakage guard, and model pricing for VAIDH Agent."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent
WORKSPACE_ROOT = PROJECT_ROOT.parent
DATA_ROOT = Path(os.getenv("VAIDH_DATA_ROOT", str(WORKSPACE_ROOT / "VAIDH_Agentic_AI_Data_230"))).resolve()
RUNTIME_DIR = Path(os.getenv("VAIDH_RUNTIME_DIR", str(PROJECT_ROOT / "runtime_state"))).resolve()
RESULTS_DIR = PROJECT_ROOT / "experiments" / "results"

# Load local .env if present (never commit real secrets).
load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(WORKSPACE_ROOT / ".env")


class SecurityLeakageError(PermissionError):
    """Raised when non-evaluator code attempts to access evaluation-only files."""


# STRICT ANTI-LEAKAGE BLOCKLIST:
# These files are EVALUATION ONLY and must NEVER enter agent, tool, memory, or optimizer context.
BLOCKED_EVAL_ONLY_PATHS: frozenset[Path] = frozenset(
    {
        (DATA_ROOT / "common" / "expected.json").resolve(),
        (DATA_ROOT / "research" / "reference_evidence.json").resolve(),
    }
)

BLOCKED_EVAL_ONLY_SUFFIXES: tuple[str, ...] = (
    "common/expected.json",
    "common\\expected.json",
    "research/reference_evidence.json",
    "research\\reference_evidence.json",
)


def assert_not_blocked_path(path: Path | str, *, allow_eval_only: bool = False) -> Path:
    """Resolve a path and raise SecurityLeakageError if it targets an eval-only file."""
    resolved = Path(path).resolve()
    if allow_eval_only:
        return resolved

    if resolved in BLOCKED_EVAL_ONLY_PATHS:
        raise SecurityLeakageError(
            f"Anti-leakage guard blocked access to evaluation-only file: {resolved.name}"
        )

    norm_str = str(resolved).replace("\\", "/").lower()
    for suffix in BLOCKED_EVAL_ONLY_SUFFIXES:
        if norm_str.endswith(suffix.replace("\\", "/").lower()):
            raise SecurityLeakageError(
                f"Anti-leakage guard blocked access to evaluation-only path suffix: {suffix}"
            )
    return resolved


def safe_read_json(path: Path | str, *, allow_eval_only: bool = False) -> Any:
    """Read a JSON file while enforcing the evaluation-only anti-leakage guard."""
    checked = assert_not_blocked_path(path, allow_eval_only=allow_eval_only)
    with checked.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def safe_read_jsonl(path: Path | str, *, allow_eval_only: bool = False) -> list[dict[str, Any]]:
    """Read a JSONL file while enforcing the evaluation-only anti-leakage guard."""
    checked = assert_not_blocked_path(path, allow_eval_only=allow_eval_only)
    rows: list[dict[str, Any]] = []
    with checked.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


# Estimated reference pricing in USD per 1M tokens (used solely for cost reporting).
# Note: Free-tier API usage has $0 billed spend, while equivalent list prices serve as resource proxies.
MODEL_PRICING_USD_PER_1M: dict[str, dict[str, Any]] = {
    "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50, "source": "Google AI Studio / Cloud list estimate (2026)"},
    "gemini-3.5-flash": {"input": 0.50, "output": 3.00, "source": "Google AI list estimate (2026)"},
    "gemini-2.5-flash": {"input": 0.15, "output": 0.60, "source": "Google AI list estimate (2025-2026)"},
    "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40, "source": "Google AI list estimate (2025-2026)"},
    "gemini-2.0-flash": {"input": 0.10, "output": 0.40, "source": "Google AI list estimate (2025-2026)"},
    "ollama": {"input": 0.0, "output": 0.0, "source": "Local compute (no API charge; electricity/time only)"},
}

DEFAULT_MODEL_CONFIGS: dict[str, dict[str, Any]] = {
    "balanced_standard": {
        "name": "balanced_standard",
        "description": "Balanced context and concise output budget (cost-optimal default)",
        "gemini_model": os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        "ollama_model": os.getenv("OLLAMA_MODEL", "llama3.2"),
        "temperature": 0.1,
        "max_output_tokens": 420,
        "max_context_tokens": 2000,
    },
    "compact_strict": {
        "name": "compact_strict",
        "description": "Tighter context window & deterministic temperature (efficiency config)",
        "gemini_model": os.getenv("GEMINI_COMPACT_MODEL", "gemini-3.5-flash-lite"),
        "ollama_model": os.getenv("OLLAMA_MODEL", "llama3.2"),
        "temperature": 0.0,
        "max_output_tokens": 220,
        "max_context_tokens": 1100,
    },
}


def estimate_cost_usd(model: str, input_tokens: int | None, output_tokens: int | None) -> float | None:
    """Return estimated USD inference cost, or None if token counts are unavailable."""
    if input_tokens is None or output_tokens is None:
        return None
    rate = MODEL_PRICING_USD_PER_1M.get(model)
    if rate is None:
        for key, val in MODEL_PRICING_USD_PER_1M.items():
            if model.lower().startswith(key.lower()):
                rate = val
                break
    if rate is None:
        return None
    cost = (input_tokens * rate["input"] + output_tokens * rate["output"]) / 1_000_000.0
    return round(cost, 8)
