"""Local Ollama HTTP API client for Road2Hire Phase 14 (Llama 3.2 3B)."""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from typing import Any

DEFAULT_OLLAMA_ENDPOINT = "http://localhost:11434"
DEFAULT_OLLAMA_MODEL = "llama3.2:3b"
DEFAULT_CONTEXT_WINDOW = 4096
DEFAULT_TEMPERATURE = 0.2
DEFAULT_MAX_TOKENS = 512
DEFAULT_TIMEOUT_SEC = 120.0


class OllamaClient:
    """Lightweight HTTP client for local Ollama inference (no extra dependencies)."""

    def __init__(
        self,
        *,
        model: str = DEFAULT_OLLAMA_MODEL,
        endpoint: str = DEFAULT_OLLAMA_ENDPOINT,
        num_ctx: int = DEFAULT_CONTEXT_WINDOW,
        temperature: float = DEFAULT_TEMPERATURE,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        timeout: float = DEFAULT_TIMEOUT_SEC,
    ) -> None:
        self.model = model
        self.endpoint = endpoint.rstrip("/")
        self.num_ctx = num_ctx
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout

    def check_availability(self, *, timeout: float = 5.0) -> dict[str, Any]:
        """Check whether Ollama is reachable and the configured model is installed."""
        url = f"{self.endpoint}/api/tags"
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            return {
                "available": False,
                "model_installed": False,
                "installed_models": [],
                "endpoint": self.endpoint,
                "error": str(exc),
            }

        models = payload.get("models") or []
        names = [str(m.get("name") or m.get("model") or "") for m in models if isinstance(m, dict)]
        target_cf = self.model.casefold()
        installed = any(
            n.casefold() == target_cf or n.casefold().startswith(f"{target_cf}:")
            for n in names
        )
        return {
            "available": True,
            "model_installed": installed,
            "installed_models": names,
            "endpoint": self.endpoint,
            "error": None if installed else f"Model {self.model!r} is not installed in Ollama.",
        }

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        num_ctx: int | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Call local Ollama /api/chat and return structured text, usage, and timings."""
        if not isinstance(prompt, str) or not prompt.strip():
            return {
                "status": "invalid_input",
                "text": "",
                "model": self.model,
                "usage": {},
                "timings": {},
                "error": "Prompt must be a non-empty string.",
            }

        messages: list[dict[str, str]] = []
        if system and system.strip():
            messages.append({"role": "system", "content": system.strip()})
        messages.append({"role": "user", "content": prompt.strip()})

        body = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": self.temperature if temperature is None else temperature,
                "num_predict": self.max_tokens if max_tokens is None else max_tokens,
                "num_ctx": self.num_ctx if num_ctx is None else num_ctx,
            },
        }
        req = urllib.request.Request(
            f"{self.endpoint}/api/chat",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        eff_timeout = self.timeout if timeout is None else timeout
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=eff_timeout) as resp:
                raw = resp.read().decode("utf-8")
        except (TimeoutError, socket.timeout) as exc:
            return {
                "status": "timeout",
                "text": "",
                "model": self.model,
                "usage": {},
                "timings": {"wall_latency_ms": round((time.perf_counter() - t0) * 1000.0, 2)},
                "error": f"Ollama request timed out after {eff_timeout}s: {exc}",
            }
        except urllib.error.HTTPError as exc:
            return {
                "status": "http_error",
                "text": "",
                "model": self.model,
                "usage": {},
                "timings": {"wall_latency_ms": round((time.perf_counter() - t0) * 1000.0, 2)},
                "error": f"Ollama HTTP {exc.code}: {exc.reason}",
            }
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            is_timeout = isinstance(reason, (TimeoutError, socket.timeout))
            return {
                "status": "timeout" if is_timeout else "unavailable",
                "text": "",
                "model": self.model,
                "usage": {},
                "timings": {"wall_latency_ms": round((time.perf_counter() - t0) * 1000.0, 2)},
                "error": f"Ollama connection error: {reason}",
            }
        except Exception as exc:
            return {
                "status": "unavailable",
                "text": "",
                "model": self.model,
                "usage": {},
                "timings": {"wall_latency_ms": round((time.perf_counter() - t0) * 1000.0, 2)},
                "error": str(exc),
            }

        wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            return {
                "status": "invalid_response",
                "text": "",
                "model": self.model,
                "usage": {},
                "timings": {"wall_latency_ms": wall_ms},
                "error": f"Malformed JSON from Ollama: {exc}",
            }

        if not isinstance(data, dict) or not isinstance(data.get("message"), dict):
            return {
                "status": "invalid_response",
                "text": "",
                "model": self.model,
                "usage": {},
                "timings": {"wall_latency_ms": wall_ms},
                "error": "Ollama response missing 'message' object.",
            }

        text = str(data["message"].get("content") or "").strip()
        if not text:
            return {
                "status": "invalid_response",
                "text": "",
                "model": self.model,
                "usage": {},
                "timings": {"wall_latency_ms": wall_ms},
                "error": "Ollama returned empty message content.",
            }

        prompt_eval_count = int(data.get("prompt_eval_count") or 0)
        eval_count = int(data.get("eval_count") or 0)
        load_ns = int(data.get("load_duration") or 0)
        prompt_eval_ns = int(data.get("prompt_eval_duration") or 0)
        eval_ns = int(data.get("eval_duration") or 0)
        total_ns = int(data.get("total_duration") or 0)
        tps = round(eval_count / (eval_ns / 1e9), 2) if eval_ns > 0 and eval_count > 0 else None

        return {
            "status": "success",
            "text": text,
            "model": str(data.get("model") or self.model),
            "usage": {
                "prompt_tokens": prompt_eval_count,
                "completion_tokens": eval_count,
                "total_tokens": prompt_eval_count + eval_count,
            },
            "timings": {
                "wall_latency_ms": wall_ms,
                "total_duration_ms": round(total_ns / 1e6, 2),
                "load_duration_ms": round(load_ns / 1e6, 2),
                "prompt_eval_duration_ms": round(prompt_eval_ns / 1e6, 2),
                "eval_duration_ms": round(eval_ns / 1e6, 2),
                "tokens_per_second": tps,
            },
            "error": None,
        }
