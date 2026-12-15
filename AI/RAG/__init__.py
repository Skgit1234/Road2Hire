"""Road2Hire Phase 11 RAG Knowledge Base Preparation package."""

from AI.RAG.document_processor import (
    DEFAULT_MAX_CHUNK_TOKENS,
    DEFAULT_MINILM_MODEL_NAME,
    DEFAULT_OVERLAP_TOKENS,
    chunk_text,
    clean_text,
    count_tokens,
    deduplicate_documents,
    get_minilm_tokenizer,
    make_chunk_id,
    make_doc_id,
    process_documents,
)
from AI.RAG.knowledge_base_builder import (
    CURATED_CAREER_PATHWAYS,
    CURATED_OFFICIAL_DOCS,
    DEFAULT_KB_OUTPUT_DIR,
    build_knowledge_base,
    classify_rag_domain,
)
from AI.RAG.knowledge_schema import (
    RAG_KB_SCHEMA_VERSION,
    VALID_RAG_DOMAINS,
    VALID_SOURCE_TYPES,
    VALID_VERIFICATION_STATUSES,
    detect_pii_signals,
    is_license_reusable,
    validate_knowledge_chunk,
    validate_knowledge_document,
)

__all__ = [
    "CURATED_CAREER_PATHWAYS",
    "CURATED_OFFICIAL_DOCS",
    "DEFAULT_KB_OUTPUT_DIR",
    "DEFAULT_MAX_CHUNK_TOKENS",
    "DEFAULT_MINILM_MODEL_NAME",
    "DEFAULT_OVERLAP_TOKENS",
    "RAG_KB_SCHEMA_VERSION",
    "VALID_RAG_DOMAINS",
    "VALID_SOURCE_TYPES",
    "VALID_VERIFICATION_STATUSES",
    "build_knowledge_base",
    "chunk_text",
    "classify_rag_domain",
    "clean_text",
    "count_tokens",
    "deduplicate_documents",
    "detect_pii_signals",
    "get_minilm_tokenizer",
    "is_license_reusable",
    "make_chunk_id",
    "make_doc_id",
    "process_documents",
    "validate_knowledge_chunk",
    "validate_knowledge_document",
]
