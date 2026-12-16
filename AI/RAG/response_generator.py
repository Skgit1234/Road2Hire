"""End-to-end grounded RAG response generator using HybridRetriever + Llama 3.2 3B."""

from __future__ import annotations

import re
import time
from typing import Any

from AI.RAG.hybrid_retriever import HybridRetriever, create_hybrid_retriever
from AI.RAG.llm_client import OllamaClient
from AI.RAG.prompt_builder import (
    DEFAULT_MAX_PROMPT_TOKENS,
    build_grounded_prompt,
    detect_prompt_injection,
    detect_unsupported_request,
)

MAX_QUESTION_CHARS = 2000
_CITATION_TAG_RE = re.compile(r"\[(S\d+)\]")
_URL_RE = re.compile(r"https?://[A-Za-z0-9.-]+\.[A-Za-z]{2,}[^\s)\]>\"']*", re.IGNORECASE)
_SELF_ADMITTED_INSUFF_RE = re.compile(
    r"\b(?:"
    r"available(?:\s+verified)?\s+evidence\s+(?:is\s+insufficient|does\s+not\s+(?:provide|contain|include|support))|"
    r"provided\s+evidence\s+does\s+not\s+(?:provide|contain|include|support|answer)|"
    r"do\s+not\s+have\s+enough\s+verified\s+evidence|"
    r"not\s+available\s+in\s+the\s+provided\s+evidence|"
    r"cannot\s+(?:provide|determine|answer)\b[^.\n]{0,80}\b(?:not\s+available|insufficient|does\s+not\s+(?:provide|contain))"
    r")\b",
    re.IGNORECASE,
)


def admits_insufficient_evidence(answer_text: str) -> bool:
    """Return True when generated prose explicitly states the evidence cannot answer the query."""
    if not isinstance(answer_text, str) or not answer_text.strip():
        return False
    return bool(_SELF_ADMITTED_INSUFF_RE.search(answer_text))


def validate_citations(
    answer_text: str,
    evidence_map: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Validate inline [S#] citations and URLs in generated answer against supplied evidence."""
    found_tags = list(dict.fromkeys(_CITATION_TAG_RE.findall(answer_text or "")))
    valid_tags = [t for t in found_tags if t in evidence_map]
    invalid_tags = [t for t in found_tags if t not in evidence_map]

    allowed_urls = {
        str(ev.get("source_ref") or "").strip().rstrip("/").casefold()
        for ev in evidence_map.values()
        if str(ev.get("source_ref") or "").startswith(("https://", "http://"))
    }
    found_urls = list(dict.fromkeys(u.rstrip(".,;:") for u in _URL_RE.findall(answer_text or "")))
    fabricated_urls = [
        u for u in found_urls if u.rstrip("/").casefold() not in allowed_urls
    ]

    cited_sources = [evidence_map[t] for t in valid_tags]
    return {
        "citations_found": found_tags,
        "valid_citations": valid_tags,
        "invalid_citations": invalid_tags,
        "fabricated_urls": fabricated_urls,
        "has_valid_citations": bool(valid_tags),
        "cited_sources": cited_sources,
    }


class RAGResponseGenerator:
    """Orchestrates retrieval, grounded prompting, local Ollama generation, and citation validation."""

    def __init__(
        self,
        *,
        retriever: HybridRetriever | None = None,
        llm_client: OllamaClient | None = None,
    ) -> None:
        self.retriever = retriever
        self.llm_client = llm_client if llm_client is not None else OllamaClient()

    def _get_retriever(self) -> HybridRetriever:
        if self.retriever is None:
            self.retriever = create_hybrid_retriever()
        return self.retriever

    def answer(
        self,
        question: str,
        *,
        mode: str = "hybrid",
        top_k: int = 5,
        expand_esco: bool = False,
        filters: dict[str, Any] | None = None,
        max_prompt_tokens: int = DEFAULT_MAX_PROMPT_TOKENS,
    ) -> dict[str, Any]:
        """Generate a grounded, citation-validated response for a career/learning question."""
        t_start = time.perf_counter()
        warnings: list[str] = []

        # 1. Input validation
        if not isinstance(question, str) or not question.strip():
            return {
                "status": "invalid_input",
                "retrieval_status": "not_run",
                "generation_status": "abstained_invalid_input",
                "question": question,
                "answer": "Please provide a non-empty question.",
                "sources": [],
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": []},
                "model_info": {"model": self.llm_client.model, "endpoint": self.llm_client.endpoint},
                "timings": {"total_ms": round((time.perf_counter() - t_start) * 1000.0, 2)},
                "warnings": ["Question is empty or not a string."],
                "disclaimer": "Valid citation tags do not by themselves guarantee factual correctness.",
            }

        if len(question) > MAX_QUESTION_CHARS:
            return {
                "status": "invalid_input",
                "retrieval_status": "not_run",
                "generation_status": "abstained_input_too_long",
                "question": question[:200] + "...",
                "answer": f"Question exceeds the maximum allowed length of {MAX_QUESTION_CHARS} characters.",
                "sources": [],
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": []},
                "model_info": {"model": self.llm_client.model, "endpoint": self.llm_client.endpoint},
                "timings": {"total_ms": round((time.perf_counter() - t_start) * 1000.0, 2)},
                "warnings": [f"Question length ({len(question)}) exceeds {MAX_QUESTION_CHARS} characters."],
                "disclaimer": "Valid citation tags do not by themselves guarantee factual correctness.",
            }

        # 2. Prompt injection check
        q_inj = detect_prompt_injection(question)
        if q_inj:
            return {
                "status": "abstained_safety",
                "retrieval_status": "not_run",
                "generation_status": "abstained_safety",
                "question": question,
                "answer": (
                    "I cannot process instructions attempting to override system rules, "
                    "execute commands, or fabricate unverified URLs. Please ask a standard "
                    "career or technical learning question."
                ),
                "sources": [],
                "citation_validation": {},
                "safety": {"prompt_injection_detected": True, "signals": q_inj},
                "model_info": {"model": self.llm_client.model, "endpoint": self.llm_client.endpoint},
                "timings": {"total_ms": round((time.perf_counter() - t_start) * 1000.0, 2)},
                "warnings": [f"Prompt injection signals detected: {q_inj}"],
                "disclaimer": "Valid citation tags do not by themselves guarantee factual correctness.",
            }

        # 2b. Unsupported out-of-scope / real-time / proprietary-data guard
        q_unsup = detect_unsupported_request(question)
        if q_unsup:
            return {
                "status": "insufficient_evidence",
                "retrieval_status": "abstained_unsupported_scope",
                "generation_status": "abstained_insufficient_evidence",
                "question": question,
                "answer": (
                    "I do not have verified evidence for real-time external information, "
                    "company-specific salary bands, or non-technical topics in the Road2Hire knowledge base."
                ),
                "sources": [],
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": q_unsup},
                "model_info": {"model": self.llm_client.model, "endpoint": self.llm_client.endpoint},
                "timings": {"total_ms": round((time.perf_counter() - t_start) * 1000.0, 2)},
                "warnings": [f"Unsupported request scope detected: {q_unsup}"],
                "disclaimer": "Valid citation tags do not by themselves guarantee factual correctness.",
            }

        # 3. Hybrid retrieval
        t_ret = time.perf_counter()
        ret = self._get_retriever().retrieve(
            question,
            mode=mode,
            top_k=top_k,
            expand_esco=expand_esco,
            filters=filters,
        )
        retrieval_ms = round((time.perf_counter() - t_ret) * 1000.0, 2)
        warnings.extend(ret.get("warnings") or [])

        if ret.get("status") != "success" or not ret.get("sufficient_evidence"):
            return {
                "status": "insufficient_evidence",
                "retrieval_status": ret.get("status", "insufficient_evidence"),
                "generation_status": "abstained_insufficient_evidence",
                "question": question,
                "answer": (
                    "I do not have enough verified evidence in the Road2Hire knowledge base "
                    "to answer this question reliably."
                ),
                "sources": [],
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": []},
                "model_info": {"model": self.llm_client.model, "endpoint": self.llm_client.endpoint},
                "timings": {
                    "retrieval_ms": retrieval_ms,
                    "generation_ms": 0.0,
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                },
                "warnings": list(dict.fromkeys(warnings)),
                "disclaimer": "Valid citation tags do not by themselves guarantee factual correctness.",
            }

        # 4. Grounded prompt construction
        prompt_pkg = build_grounded_prompt(
            question,
            ret.get("results") or [],
            max_prompt_tokens=max_prompt_tokens,
            max_chunks=top_k,
        )
        evidence_map = prompt_pkg["evidence_map"]
        supplied_sources = list(evidence_map.values())

        # 5. Local LLM generation (Ollama)
        gen = self.llm_client.generate(
            prompt_pkg["user_prompt"],
            system=prompt_pkg["system_prompt"],
        )
        if gen.get("status") != "success":
            err = gen.get("error") or "Local LLM generation failed."
            warnings.append(err)
            return {
                "status": "llm_unavailable" if gen.get("status") == "unavailable" else "llm_error",
                "retrieval_status": ret.get("status"),
                "generation_status": gen.get("status"),
                "question": question,
                "answer": (
                    "Local LLM generation is currently unavailable; please refer to the "
                    "verified retrieved sources below."
                ),
                "sources": supplied_sources,
                "citation_validation": {},
                "safety": {"prompt_injection_detected": False, "signals": []},
                "model_info": {"model": self.llm_client.model, "endpoint": self.llm_client.endpoint},
                "timings": {
                    "retrieval_ms": retrieval_ms,
                    "generation_ms": (gen.get("timings") or {}).get("wall_latency_ms", 0.0),
                    "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                },
                "warnings": list(dict.fromkeys(warnings)),
                "disclaimer": "Valid citation tags do not by themselves guarantee factual correctness.",
            }

        # 6. Citation & URL validation
        answer_text = gen["text"]
        answer_text = re.sub(r"the\s+provided\s*<EVIDENCE>", "the retrieved Road2Hire sources", answer_text, flags=re.IGNORECASE)
        answer_text = re.sub(r"<EVIDENCE>", "the retrieved Road2Hire sources", answer_text, flags=re.IGNORECASE)
        answer_text = re.sub(r"<ASSESSMENT_CONTEXT>", "your assessment summary", answer_text, flags=re.IGNORECASE)
        cit_val = validate_citations(answer_text, evidence_map)
        if cit_val["invalid_citations"]:
            warnings.append(
                f"Removed/flagged fabricated citation tags not present in evidence: {cit_val['invalid_citations']}"
            )
            for bad_tag in cit_val["invalid_citations"]:
                answer_text = answer_text.replace(f"[{bad_tag}]", "")
        if cit_val["fabricated_urls"]:
            warnings.append(
                f"Flagged unverified URL(s) generated by model outside evidence: {cit_val['fabricated_urls']}"
            )
            for bad_url in cit_val["fabricated_urls"]:
                answer_text = re.sub(
                    rf"{re.escape(bad_url)}(?=$|[\s.,;:)\]>\"'])",
                    "[unverified-url-removed]",
                    answer_text,
                )
        if not cit_val["has_valid_citations"]:
            warnings.append("Generated answer did not include explicit [S#] citations.")

        self_insuff = admits_insufficient_evidence(answer_text)
        if self_insuff:
            warnings.append("Generated answer indicated insufficient verified evidence for this query.")

        return {
            "status": "insufficient_evidence" if self_insuff else ("success" if not warnings else "success_with_warnings"),
            "retrieval_status": ret.get("status"),
            "generation_status": "abstained_insufficient_evidence" if self_insuff else "success",
            "question": question,
            "answer": answer_text.strip(),
            "sources": cit_val["cited_sources"] if cit_val["cited_sources"] else supplied_sources,
            "supplied_sources": supplied_sources,
            "citation_validation": {
                "citations_found": cit_val["citations_found"],
                "valid_citations": cit_val["valid_citations"],
                "invalid_citations": cit_val["invalid_citations"],
                "fabricated_urls": cit_val["fabricated_urls"],
                "has_valid_citations": cit_val["has_valid_citations"],
            },
            "safety": {
                "prompt_injection_detected": bool(prompt_pkg["injection_signals"]["evidence"]),
                "signals": prompt_pkg["injection_signals"]["evidence"],
            },
            "model_info": {
                "model": gen.get("model"),
                "endpoint": self.llm_client.endpoint,
                "usage": gen.get("usage"),
            },
            "timings": {
                "retrieval_ms": retrieval_ms,
                "generation": gen.get("timings"),
                "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
            },
            "warnings": list(dict.fromkeys(warnings)),
            "disclaimer": (
                "Generated by local Llama 3.2 3B grounded in retrieved Road2Hire evidence. "
                "Valid citation identifiers do not guarantee complete factual correctness."
            ),
        }


def generate_rag_answer(
    question: str,
    *,
    mode: str = "hybrid",
    top_k: int = 5,
    expand_esco: bool = False,
    filters: dict[str, Any] | None = None,
    generator: RAGResponseGenerator | None = None,
) -> dict[str, Any]:
    """Convenience entry point for grounded RAG question answering."""
    active = generator if generator is not None else RAGResponseGenerator()
    return active.answer(
        question,
        mode=mode,
        top_k=top_k,
        expand_esco=expand_esco,
        filters=filters,
    )
