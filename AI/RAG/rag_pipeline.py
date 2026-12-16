"""Unified public RAGPipeline and answer_career_query() interface (Phase 17)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from AI.RAG.career_assistant import PersonalizedCareerAssistant
from AI.RAG.context_builder import classify_conversational_turn, classify_intent
from AI.RAG.conversation_manager import ConversationManager
from AI.RAG.hybrid_retriever import HybridRetriever, create_hybrid_retriever
from AI.RAG.index_builder import DEFAULT_INDEX_DIR, load_kb_chunks, load_vector_index
from AI.RAG.keyword_retriever import BM25KeywordRetriever
from AI.RAG.knowledge_base_builder import DEFAULT_KB_OUTPUT_DIR
from AI.RAG.llm_client import (
    DEFAULT_CONTEXT_WINDOW,
    DEFAULT_MAX_TOKENS,
    DEFAULT_OLLAMA_ENDPOINT,
    DEFAULT_OLLAMA_MODEL,
    DEFAULT_TEMPERATURE,
    DEFAULT_TIMEOUT_SEC,
    OllamaClient,
)
from AI.RAG.rag_schema import (
    build_canonical_rag_response,
    validate_structured_roadmap,
)
from AI.RAG.vector_store import StaleIndexError

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _validate_local_endpoint(endpoint: str, allow_remote: bool = False) -> str:
    parsed = urlparse(endpoint)
    host = (parsed.hostname or "").casefold()
    if not allow_remote and host not in _LOCAL_HOSTS:
        raise ValueError(
            f"Refusing non-local Ollama endpoint {endpoint!r}; only localhost/127.0.0.1 is permitted by default."
        )
    return endpoint


class RAGPipeline:
    """Thread-safe, lazy-initialized unified RAG pipeline for general and personalized Q&A."""

    def __init__(
        self,
        *,
        kb_dir: Path | str = DEFAULT_KB_OUTPUT_DIR,
        index_dir: Path | str = DEFAULT_INDEX_DIR,
        retrieval_mode: str = "hybrid",
        expand_esco: bool = False,
        top_k: int = 4,
        model: str = DEFAULT_OLLAMA_MODEL,
        endpoint: str = DEFAULT_OLLAMA_ENDPOINT,
        num_ctx: int = DEFAULT_CONTEXT_WINDOW,
        temperature: float = DEFAULT_TEMPERATURE,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        timeout: float = DEFAULT_TIMEOUT_SEC,
        allow_remote_endpoint: bool = False,
        retriever: HybridRetriever | None = None,
        llm_client: OllamaClient | None = None,
    ) -> None:
        self.kb_dir = Path(kb_dir)
        self.index_dir = Path(index_dir)
        self.default_mode = retrieval_mode
        self.default_expand_esco = expand_esco
        self.default_top_k = top_k

        safe_endpoint = _validate_local_endpoint(endpoint, allow_remote=allow_remote_endpoint)
        self._lock = threading.RLock()
        self._retriever: HybridRetriever | None = retriever
        self._init_error_status: str | None = None
        self._init_error_msg: str | None = None

        self.llm_client = (
            llm_client
            if llm_client is not None
            else OllamaClient(
                model=model,
                endpoint=safe_endpoint,
                num_ctx=num_ctx,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )
        )
        self.conversations = ConversationManager()
        self._assistant = PersonalizedCareerAssistant(
            retriever=self._retriever,
            llm_client=self.llm_client,
            conversation_manager=self.conversations,
        )

    def _ensure_retriever(self) -> tuple[HybridRetriever | None, str | None, str | None]:
        """Lazy-load FAISS index and BM25 retriever once, diagnosing missing/stale artifacts."""
        with self._lock:
            if self._retriever is not None:
                return self._retriever, None, None
            if self._init_error_status is not None:
                return None, self._init_error_status, self._init_error_msg

            t0 = time.perf_counter()
            if not (self.kb_dir / "chunks.jsonl").is_file():
                self._init_error_status = "kb_unavailable"
                self._init_error_msg = "Knowledge base chunks file is unavailable."
                return None, self._init_error_status, self._init_error_msg

            vstore = None
            kw = None
            stale_msg = None
            try:
                vstore = load_vector_index(index_dir=self.index_dir, kb_dir=self.kb_dir)
                kw = BM25KeywordRetriever(vstore.chunk_mapping)
            except StaleIndexError as exc:
                self._init_error_status = "stale_index"
                self._init_error_msg = str(exc)
                return None, self._init_error_status, self._init_error_msg
            except Exception as exc:
                stale_msg = str(exc)
                try:
                    chunks, _, _ = load_kb_chunks(self.kb_dir)
                    kw = BM25KeywordRetriever(chunks)
                except Exception:
                    self._init_error_status = "kb_unavailable"
                    self._init_error_msg = f"Knowledge base and vector index unavailable: {stale_msg}"
                    return None, self._init_error_status, self._init_error_msg

            self._retriever = HybridRetriever(vector_store=vstore, keyword_retriever=kw)
            self._assistant.retriever = self._retriever
            self._init_cold_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return self._retriever, None, stale_msg

    def start_session(self, *, assessment: dict[str, Any] | None = None, session_id: str | None = None) -> str:
        """Create a new isolated conversation session."""
        with self._lock:
            return self.conversations.create_session(session_id=session_id, assessment=assessment)

    def set_assessment(self, session_id: str, assessment: dict[str, Any] | None) -> dict[str, Any] | None:
        """Attach or replace the assessment context in an existing session."""
        with self._lock:
            return self.conversations.set_assessment(session_id, assessment)

    def reset_session(self, session_id: str, *, clear_assessment: bool = False) -> None:
        """Clear conversation history (and optionally assessment) for a session."""
        with self._lock:
            self.conversations.reset_session(session_id, clear_assessment=clear_assessment)

    def close_session(self, session_id: str) -> bool:
        """Delete an in-memory conversation session and return whether it existed."""
        with self._lock:
            return self.conversations._sessions.pop(session_id, None) is not None

    def ask(
        self,
        question: str,
        *,
        session_id: str | None = None,
        assessment: dict[str, Any] | None = None,
        mode: str | None = None,
        top_k: int | None = None,
        expand_esco: bool | None = None,
    ) -> dict[str, Any]:
        """Process a general or personalized career query and return canonical Phase 17 JSON."""
        t0 = time.perf_counter()
        eff_mode = mode if mode is not None else self.default_mode
        eff_top_k = top_k if top_k is not None else self.default_top_k
        eff_expand = expand_esco if expand_esco is not None else self.default_expand_esco

        try:
            with self._lock:
                sid = session_id or self.conversations.create_session(assessment=assessment)
                if assessment is not None:
                    ctx = self.conversations.set_assessment(sid, assessment)
                else:
                    ctx = self.conversations.get_session(sid).get("assessment_context")

            # Fast-path conversational greetings without initializing FAISS or Ollama
            if classify_conversational_turn(str(question or "")) is not None:
                raw_conv = self._assistant.ask(question, session_id=sid)
                return build_canonical_rag_response(
                    status="success",
                    session_id=sid,
                    intent="conversational_greeting",
                    answer=str(raw_conv.get("answer") or ""),
                    used_assessment_context=False,
                    timings=raw_conv.get("timings") or {"total_ms": round((time.perf_counter() - t0) * 1000.0, 2)},
                )

            # Ensure retriever is ready (unless direct deterministic assessment query can run without it)
            retriever, init_err_status, init_err_msg = self._ensure_retriever()
            intent_hint = classify_intent(str(question or ""), has_assessment=ctx is not None)
            is_direct_assessment = ctx is not None and intent_hint in (
                "shap_explanation",
                "readiness_explanation",
                "compatibility_summary",
            )

            if init_err_status is not None and not is_direct_assessment:
                # For missing_skills/roadmap_request with assessment, still provide deterministic assessment fallback
                if ctx is not None and intent_hint in ("missing_skills", "roadmap_request"):
                    # Temporarily use a no-op retriever so PersonalizedCareerAssistant produces deterministic fallback
                    self._assistant.retriever = HybridRetriever(vector_store=None, keyword_retriever=None)
                else:
                    return build_canonical_rag_response(
                        status=init_err_status,
                        session_id=sid,
                        intent=intent_hint,
                        answer="Knowledge retrieval index is currently unavailable or stale.",
                        used_assessment_context=ctx is not None,
                        assessment_evidence={"job_title": ctx.get("job_title")} if ctx else None,
                        warnings=[init_err_msg or init_err_status],
                        timings={"total_ms": round((time.perf_counter() - t0) * 1000.0, 2)},
                    )

            raw = self._assistant.ask(
                question,
                session_id=sid,
                assessment=None,  # Already attached to session above
                mode=eff_mode,
                top_k=eff_top_k,
                expand_esco=eff_expand,
            )

            raw_status = str(raw.get("status") or "internal_error")
            if raw_status == "abstained_safety":
                mapped_status = "unsupported_request"
            elif raw_status == "llm_error":
                mapped_status = (
                    "generation_timeout"
                    if any("timed out" in str(w).casefold() for w in (raw.get("warnings") or []))
                    else "llm_unavailable"
                )
            elif raw_status in ("success", "success_with_warnings", "insufficient_evidence", "invalid_input", "llm_unavailable"):
                mapped_status = raw_status
            else:
                mapped_status = "internal_error"

            roadmap = raw.get("structured_roadmap")
            warnings = list(raw.get("warnings") or [])
            if init_err_msg:
                warnings.append(init_err_msg)
            if roadmap is not None and validate_structured_roadmap(roadmap):
                warnings.append("Generated roadmap failed structural validation and could not be verified.")
                roadmap = None
                answer_out = (
                    "A reliable structured learning roadmap could not be validated from the available evidence."
                )
                if mapped_status in ("success", "success_with_warnings"):
                    mapped_status = "insufficient_evidence"
            else:
                answer_out = str(raw.get("answer") or "")

            cit_val = raw.get("citation_validation") or {}
            gen_info = raw.get("model_info") or {}
            return build_canonical_rag_response(
                status=mapped_status,
                session_id=raw.get("session_id") or sid,
                intent=str(raw.get("intent") or intent_hint),
                answer=answer_out,
                used_assessment_context=bool(raw.get("used_assessment_context", False)),
                assessment_evidence=raw.get("assessment_evidence") or None,
                sources=raw.get("sources") or [],
                structured_roadmap=roadmap,
                retrieval_metadata={
                    "mode": eff_mode,
                    "top_k": eff_top_k,
                    "expand_esco": eff_expand,
                    "index_available": retriever is not None and retriever.vector_store is not None,
                    "keyword_available": retriever is not None and retriever.keyword_retriever is not None,
                },
                generation_metadata={
                    "model": gen_info.get("model") or self.llm_client.model,
                    "usage": gen_info.get("usage") or {},
                    "citation_validation": cit_val,
                    "safety": raw.get("safety") or {},
                },
                warnings=warnings,
                limitations=raw.get("limitations") or [],
                timings=raw.get("timings") or {"total_ms": round((time.perf_counter() - t0) * 1000.0, 2)},
            )
        except Exception:
            return build_canonical_rag_response(
                status="internal_error",
                session_id=session_id,
                intent="general_career",
                answer="An internal error occurred while processing the career query.",
                used_assessment_context=False,
                warnings=["Internal RAG pipeline error; details suppressed for safety."],
                timings={"total_ms": round((time.perf_counter() - t0) * 1000.0, 2)},
            )


_SHARED_PIPELINE: RAGPipeline | None = None
_SHARED_LOCK = threading.RLock()


def get_rag_pipeline(**kwargs: Any) -> RAGPipeline:
    """Return a reusable thread-safe RAGPipeline instance."""
    global _SHARED_PIPELINE
    if kwargs:
        return RAGPipeline(**kwargs)
    with _SHARED_LOCK:
        if _SHARED_PIPELINE is None:
            _SHARED_PIPELINE = RAGPipeline()
        return _SHARED_PIPELINE


def answer_career_query(
    question: str,
    *,
    assessment: dict[str, Any] | None = None,
    session_id: str | None = None,
    mode: str = "hybrid",
    top_k: int = 4,
    expand_esco: bool = False,
    pipeline: RAGPipeline | None = None,
) -> dict[str, Any]:
    """Public one-call interface returning canonical Phase 17 RAG JSON."""
    active = pipeline if pipeline is not None else get_rag_pipeline()
    return active.ask(
        question,
        session_id=session_id,
        assessment=assessment,
        mode=mode,
        top_k=top_k,
        expand_esco=expand_esco,
    )
