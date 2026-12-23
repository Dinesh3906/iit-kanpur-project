"""Unified real-provider LLM client (Gemini <-> Ollama).

NO MOCK OR OFFLINE FALLBACKS:
- Falls back ONLY between real configured LLM providers.
- Fails loudly with MissingLLMProviderError if no valid API key (or reachable Ollama) is available.
"""

from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from config import DEFAULT_MODEL_CONFIGS, estimate_cost_usd
from core.tracer import ExecutionTracer


class MissingLLMProviderError(RuntimeError):
    """Raised when no real LLM provider (Gemini or Ollama) is configured or reachable."""


class BudgetExceededError(RuntimeError):
    """Raised when the configured max_model_calls budget would be exceeded."""


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    cost_usd: float | None
    cached: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


def approx_tokens(text: str) -> int:
    """Conservative token estimate (~4 chars/token) used only for context budget trimming."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _ollama_reachable(base_url: str, timeout: float = 1.5) -> bool:
    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.get(f"{base_url}/api/tags")
            return r.status_code == 200
    except Exception:
        return False


class UnifiedLLMClient:
    """Real multi-provider LLM client with failover between live providers only."""

    def __init__(
        self,
        *,
        provider: str | None = None,
        model_config_name: str = "balanced_standard",
        max_model_calls: int = 20,
        timeout_seconds: float = 35.0,
        max_retries: int = 1,
        tracer: ExecutionTracer | None = None,
        enable_cache: bool = True,
    ) -> None:
        self.model_config = dict(
            DEFAULT_MODEL_CONFIGS.get(model_config_name, DEFAULT_MODEL_CONFIGS["balanced_standard"])
        )
        self.model_config_name = model_config_name
        self.max_model_calls = max_model_calls
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.tracer = tracer
        self.enable_cache = enable_cache

        self.gemini_key = (
            os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
        )
        self.ollama_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").strip().rstrip("/")
        self.requested_provider = (provider or os.getenv("VAIDH_LLM_PROVIDER", "auto")).strip().lower()

        self.provider_chain = self._build_provider_chain(self.requested_provider)
        self.provider = self.provider_chain[0] if self.provider_chain else "unconfigured"
        self.model = self._resolve_model(self.provider) if self.provider_chain else "none"

        self._cache: dict[str, LLMResponse] = {}
        self.model_calls = 0
        self.cache_hits = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.total_cost_usd = 0.0
        self.total_latency_ms = 0.0
        self.failed_calls = 0
        self.call_history: list[dict[str, Any]] = []

    def _build_provider_chain(self, requested: str) -> list[str]:
        """Ordered list of real configured providers for failover (never includes mocks)."""
        configured: list[str] = []
        if requested in {"gemini", "ollama"}:
            if requested == "gemini" and self.gemini_key:
                configured.append("gemini")
            elif requested == "ollama" and _ollama_reachable(self.ollama_url):
                configured.append("ollama")
            # Allow failover to OTHER real providers if configured
            if self.gemini_key and "gemini" not in configured:
                configured.append("gemini")
            return configured

        # auto mode
        if self.gemini_key:
            configured.append("gemini")
        if not configured and _ollama_reachable(self.ollama_url):
            configured.append("ollama")
        return configured

    def _resolve_model(self, provider: str) -> str:
        if provider == "gemini":
            return str(self.model_config["gemini_model"])
        if provider == "ollama":
            return str(self.model_config["ollama_model"])
        return "none"

    @property
    def is_live_configured(self) -> bool:
        return bool(self.provider_chain)

    def ensure_configured(self) -> None:
        """Fail loudly with actionable instructions when no real LLM provider is configured."""
        if not self.provider_chain:
            raise MissingLLMProviderError(
                "No live LLM provider is configured. VAIDH does NOT use mock or offline fallbacks. "
                "Set GEMINI_API_KEY (free tier at https://aistudio.google.com/) in vaidh_agent/.env, "
                "or start a local Ollama server at OLLAMA_BASE_URL."
            )

    def status_summary(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "provider_chain": self.provider_chain,
            "model": self.model,
            "model_config": self.model_config_name,
            "is_live_configured": self.is_live_configured,
            "gemini_key_present": bool(self.gemini_key),
            "max_model_calls": self.max_model_calls,
            "model_calls": self.model_calls,
            "cache_hits": self.cache_hits,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_cost_usd": round(self.total_cost_usd, 8),
        }

    def usage_dict(self, elapsed_seconds: float) -> dict[str, Any]:
        return {
            "model_calls": self.model_calls,
            "cache_hits": self.cache_hits,
            "tool_calls": self.tracer.tool_calls if self.tracer else 0,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "model": f"{self.provider}:{self.model}",
            "model_config": self.model_config_name,
            "provider_chain": self.provider_chain,
            "elapsed_seconds": round(elapsed_seconds, 4),
            "cost": round(self.total_cost_usd, 8),
            "cost_basis": "estimated_usd_list_rate",
        }

    def _trim_context(self, user_prompt: str) -> str:
        max_ctx_tokens = int(self.model_config.get("max_context_tokens", 4000))
        max_chars = max_ctx_tokens * 4
        if len(user_prompt) <= max_chars:
            return user_prompt
        return user_prompt[:max_chars] + f"\n...[context trimmed to {max_ctx_tokens} token budget]"

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        step_id: str = "llm_call",
        actor_id: str | None = None,
        json_mode: bool = False,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
    ) -> LLMResponse:
        """Execute a real LLM call with retry and failover across configured live providers only."""
        self.ensure_configured()

        trimmed_prompt = self._trim_context(user_prompt)
        temp = float(self.model_config["temperature"] if temperature is None else temperature)
        max_out = int(
            self.model_config["max_output_tokens"] if max_output_tokens is None else max_output_tokens
        )

        cache_key = hashlib.sha256(
            f"{self.provider_chain}|{self.model_config_name}|{temp}|{max_out}|{json_mode}|{system_prompt}|{trimmed_prompt}".encode(
                "utf-8"
            )
        ).hexdigest()

        if self.enable_cache and cache_key in self._cache:
            cached = self._cache[cache_key]
            self.cache_hits += 1
            if self.tracer:
                self.tracer.log(
                    "llm_cache_hit",
                    step_id=step_id,
                    actor_id=actor_id,
                    status="ok",
                    tokens={"input": 0, "output": 0, "saved_input": cached.input_tokens},
                    cost_usd=0.0,
                    notes=f"Reused cached live response from {cached.provider}:{cached.model}",
                )
            return LLMResponse(
                text=cached.text,
                provider=cached.provider,
                model=cached.model,
                input_tokens=0,
                output_tokens=0,
                latency_ms=0.0,
                cost_usd=0.0,
                cached=True,
                metadata=dict(cached.metadata),
            )

        errors: list[str] = []
        resp: LLMResponse | None = None

        for prov in self.provider_chain:
            model_name = self._resolve_model(prov)
            for attempt in range(self.max_retries + 1):
                if self.model_calls >= self.max_model_calls:
                    raise BudgetExceededError(
                        f"Model call budget exceeded ({self.model_calls}/{self.max_model_calls}) at step {step_id}"
                    )
                self.model_calls += 1
                try:
                    if prov == "gemini":
                        resp = self._call_gemini(
                            model_name, system_prompt, trimmed_prompt, temp, max_out, json_mode
                        )
                    else:
                        resp = self._call_ollama(
                            model_name, system_prompt, trimmed_prompt, temp, max_out, json_mode
                        )
                    self.provider = prov
                    self.model = model_name
                    break
                except Exception as exc:
                    self.failed_calls += 1
                    err_msg = f"{prov}:{model_name} attempt {attempt + 1} failed: {type(exc).__name__}: {exc}"
                    errors.append(err_msg)
                    if self.tracer:
                        self.tracer.log(
                            "llm_error",
                            step_id=step_id,
                            actor_id=actor_id,
                            status="error",
                            error=err_msg,
                        )
                    if attempt < self.max_retries and self.model_calls < self.max_model_calls:
                        time.sleep(min(2.0, 0.4 * (2**attempt)))
            if resp is not None:
                break

        if resp is None:
            raise MissingLLMProviderError(
                "All configured real LLM providers failed. No mock fallback is permitted.\nErrors:\n- "
                + "\n- ".join(errors)
            )

        self.input_tokens += resp.input_tokens
        self.output_tokens += resp.output_tokens
        self.total_cost_usd += resp.cost_usd or 0.0
        self.total_latency_ms += resp.latency_ms

        self.call_history.append(
            {
                "step_id": step_id,
                "provider": resp.provider,
                "model": resp.model,
                "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens,
                "latency_ms": round(resp.latency_ms, 2),
                "cost_usd": resp.cost_usd,
            }
        )
        if self.tracer:
            self.tracer.log(
                "llm_call",
                step_id=step_id,
                actor_id=actor_id,
                status="ok",
                inputs={"system_chars": len(system_prompt), "user_chars": len(trimmed_prompt), "provider": resp.provider, "model": resp.model},
                outputs={"text_chars": len(resp.text)},
                latency_ms=resp.latency_ms,
                tokens={"input": resp.input_tokens, "output": resp.output_tokens},
                cost_usd=resp.cost_usd,
            )

        if self.enable_cache:
            self._cache[cache_key] = resp
        return resp

    def _call_gemini(
        self, model_name: str, system_prompt: str, user_prompt: str, temperature: float, max_output_tokens: int, json_mode: bool
    ) -> LLMResponse:
        t0 = time.monotonic()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        gen_cfg: dict[str, Any] = {"temperature": temperature, "maxOutputTokens": max_output_tokens}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        if "thinking_budget" in self.model_config and "2.5" in model_name:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": int(self.model_config["thinking_budget"])}
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        with httpx.Client(timeout=self.timeout_seconds) as client:
            r = client.post(url, params={"key": self.gemini_key}, json=payload)
            r.raise_for_status()
            data = r.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError("Gemini returned no candidates")
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(str(p.get("text", "")) for p in parts).strip()
        usage = data.get("usageMetadata") or {}
        in_tok = int(usage.get("promptTokenCount", approx_tokens(system_prompt + user_prompt)))
        out_tok = int(usage.get("candidatesTokenCount", approx_tokens(text)))
        cost = estimate_cost_usd(model_name, in_tok, out_tok)
        return LLMResponse(
            text=text,
            provider="gemini",
            model=model_name,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=(time.monotonic() - t0) * 1000.0,
            cost_usd=cost,
            metadata={"token_count_basis": "api_measured" if "promptTokenCount" in usage else "char_div_4_estimate"},
        )

    def _call_ollama(
        self, model_name: str, system_prompt: str, user_prompt: str, temperature: float, max_output_tokens: int, json_mode: bool
    ) -> LLMResponse:
        t0 = time.monotonic()
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_output_tokens},
        }
        if json_mode:
            payload["format"] = "json"
        with httpx.Client(timeout=self.timeout_seconds) as client:
            r = client.post(f"{self.ollama_url}/api/chat", json=payload)
            r.raise_for_status()
            data = r.json()
        text = str(data.get("message", {}).get("content", "")).strip()
        in_tok = int(data.get("prompt_eval_count", approx_tokens(system_prompt + user_prompt)))
        out_tok = int(data.get("eval_count", approx_tokens(text)))
        return LLMResponse(
            text=text,
            provider="ollama",
            model=model_name,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=(time.monotonic() - t0) * 1000.0,
            cost_usd=0.0,
            metadata={"token_count_basis": "api_measured" if "prompt_eval_count" in data else "char_div_4_estimate"},
        )
