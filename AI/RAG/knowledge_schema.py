"""Canonical schema, privacy, licensing, and verification validators for Phase 11 RAG KB."""

from __future__ import annotations

import re
from typing import Any

RAG_KB_SCHEMA_VERSION = "1.0.0"

VALID_RAG_DOMAINS: frozenset[str] = frozenset(
    {
        "software_development",
        "ai_ml",
        "data_science_analytics",
        "cloud_devops",
        "cybersecurity",
        "qa_testing",
        "general_tech",
        "other",
    }
)

VALID_SOURCE_TYPES: frozenset[str] = frozenset(
    {
        "esco_skill",
        "esco_occupation",
        "esco_skill_group",
        "esco_relationship",
        "learning_resource",
        "official_documentation",
        "career_pathway",
        "project_recommendation",
        "interview_prep",
        "skill_sequence",
    }
)

VALID_VERIFICATION_STATUSES: frozenset[str] = frozenset(
    {
        "verified",
        "unverified",
        "excluded",
    }
)

DISALLOWED_LICENSE_KEYWORDS: tuple[str, ...] = (
    "restricted",
    "proprietary",
    "confidential",
    "internal_only",
    "no_redistribution",
    "unverified",
    "unknown",
    "all rights reserved",
)

# Lightweight PII patterns to prevent private resumes/profiles from entering the retrieval corpus
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)"
)
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")

REQUIRED_DOCUMENT_FIELDS: tuple[str, ...] = (
    "doc_id",
    "title",
    "text",
    "source_name",
    "source_ref",
    "source_type",
    "domain",
    "skills",
    "esco_uris",
    "license",
    "verification_status",
)

REQUIRED_CHUNK_FIELDS: tuple[str, ...] = (
    "doc_id",
    "chunk_id",
    "chunk_index",
    "token_count",
    "title",
    "text",
    "source_name",
    "source_ref",
    "source_type",
    "domain",
    "skills",
    "esco_uris",
    "license",
    "verification_status",
)


def detect_pii_signals(text: str) -> list[str]:
    """Return list of PII signal types detected in text (empty if clean)."""
    if not text:
        return []
    signals: list[str] = []
    if _EMAIL_RE.search(text):
        signals.append("email")
    if _PHONE_RE.search(text):
        signals.append("phone")
    if _SSN_RE.search(text):
        signals.append("ssn")
    return signals


def is_license_reusable(license_text: str | None) -> bool:
    """Return True if the license string explicitly permits educational/RAG reuse."""
    if not isinstance(license_text, str) or not license_text.strip():
        return False
    cf = license_text.strip().casefold()
    return not any(bad in cf for bad in DISALLOWED_LICENSE_KEYWORDS)


def validate_knowledge_document(doc: dict[str, Any]) -> list[str]:
    """Validate a knowledge base document record against the canonical schema."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["Document must be a dictionary."]

    for field in REQUIRED_DOCUMENT_FIELDS:
        if field not in doc:
            errors.append(f"Missing required document field: {field}")

    for str_field in ("doc_id", "title", "text", "source_name", "source_ref", "license"):
        val = doc.get(str_field)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"Field '{str_field}' must be a non-empty string.")

    if doc.get("source_type") not in VALID_SOURCE_TYPES:
        errors.append(f"Invalid source_type: {doc.get('source_type')!r}")

    if doc.get("domain") not in VALID_RAG_DOMAINS:
        errors.append(f"Invalid domain: {doc.get('domain')!r}")

    if doc.get("verification_status") not in VALID_VERIFICATION_STATUSES:
        errors.append(f"Invalid verification_status: {doc.get('verification_status')!r}")

    for list_field in ("skills", "esco_uris"):
        val = doc.get(list_field)
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            errors.append(f"Field '{list_field}' must be a list of strings.")

    return errors


def validate_knowledge_chunk(chunk: dict[str, Any]) -> list[str]:
    """Validate a processed knowledge chunk record against the canonical schema."""
    errors: list[str] = []
    if not isinstance(chunk, dict):
        return ["Chunk must be a dictionary."]

    for field in REQUIRED_CHUNK_FIELDS:
        if field not in chunk:
            errors.append(f"Missing required chunk field: {field}")

    for str_field in ("doc_id", "chunk_id", "title", "text", "source_name", "source_ref", "license"):
        val = chunk.get(str_field)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"Chunk field '{str_field}' must be a non-empty string.")

    idx = chunk.get("chunk_index")
    if not isinstance(idx, int) or idx < 0:
        errors.append(f"Invalid chunk_index: {idx!r}")

    tok = chunk.get("token_count")
    if not isinstance(tok, int) or tok <= 0:
        errors.append(f"Invalid token_count: {tok!r}")

    if chunk.get("source_type") not in VALID_SOURCE_TYPES:
        errors.append(f"Invalid source_type: {chunk.get('source_type')!r}")

    if chunk.get("domain") not in VALID_RAG_DOMAINS:
        errors.append(f"Invalid domain: {chunk.get('domain')!r}")

    if chunk.get("verification_status") not in VALID_VERIFICATION_STATUSES:
        errors.append(f"Invalid verification_status: {chunk.get('verification_status')!r}")

    return errors
