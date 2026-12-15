"""Text cleaning, deduplication, MiniLM-compatible chunking, and trust filtering."""

from __future__ import annotations

import hashlib
import html
import re
from typing import Any

from AI.RAG.knowledge_schema import (
    detect_pii_signals,
    is_license_reusable,
    validate_knowledge_chunk,
    validate_knowledge_document,
)

DEFAULT_MINILM_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_MAX_CHUNK_TOKENS = 220
DEFAULT_OVERLAP_TOKENS = 32

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_SPACE_RE = re.compile(r"[ \t\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_WORDPIECE_APPROX_RE = re.compile(r"[A-Za-z0-9]+|[^\w\s]")


def clean_text(text: str) -> str:
    """Normalize HTML entities, whitespace, and line endings without altering meaning."""
    if not isinstance(text, str):
        return ""
    cleaned = html.unescape(text)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = cleaned.replace("\u00a0", " ").replace("\u200b", "")
    lines = [_MULTI_SPACE_RE.sub(" ", ln).strip() for ln in cleaned.splitlines()]
    cleaned = "\n".join(lines)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def make_doc_id(source_type: str, source_ref: str, title: str) -> str:
    """Create a deterministic document identifier from stable source attributes."""
    key = f"{source_type.strip().casefold()}|{source_ref.strip()}|{title.strip().casefold()}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return f"doc_{digest}"


def make_chunk_id(doc_id: str, chunk_index: int) -> str:
    """Create a deterministic chunk identifier."""
    return f"{doc_id}::chunk_{chunk_index:04d}"


def get_minilm_tokenizer(local_files_only: bool = True) -> Any:
    """Load the local MiniLM WordPiece tokenizer if cached; return None otherwise."""
    try:
        from transformers import AutoTokenizer

        return AutoTokenizer.from_pretrained(
            DEFAULT_MINILM_MODEL_NAME,
            local_files_only=local_files_only,
        )
    except Exception:
        return None


def count_tokens(text: str, tokenizer: Any = None) -> int:
    """Count tokens using MiniLM tokenizer if available, else deterministic subword heuristic."""
    if not text or not text.strip():
        return 0
    if tokenizer is not None:
        try:
            encoded = tokenizer.encode(text, add_special_tokens=False)
            return len(encoded)
        except Exception:
            pass
    # Conservative approximation (~1.25x word/punctuation tokens to stay within 256 WordPiece limit)
    raw_tokens = _WORDPIECE_APPROX_RE.findall(text)
    return max(1, int(round(len(raw_tokens) * 1.15)))


def _split_into_units(text: str) -> list[str]:
    """Split text into paragraph/sentence units for natural chunk boundaries."""
    units: list[str] = []
    for para in text.split("\n"):
        p = para.strip()
        if not p:
            continue
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", p)
        for sent in sentences:
            s = sent.strip()
            if s:
                units.append(s)
    return units


def chunk_text(
    text: str,
    *,
    max_tokens: int = DEFAULT_MAX_CHUNK_TOKENS,
    overlap_tokens: int = DEFAULT_OVERLAP_TOKENS,
    tokenizer: Any = None,
) -> list[dict[str, Any]]:
    """Split cleaned text into deterministic MiniLM-compatible overlapping chunks."""
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive.")
    if overlap_tokens < 0 or overlap_tokens >= max_tokens:
        raise ValueError("overlap_tokens must be in [0, max_tokens).")

    cleaned = clean_text(text)
    if not cleaned:
        return []

    total_tokens = count_tokens(cleaned, tokenizer=tokenizer)
    if total_tokens <= max_tokens:
        return [{"text": cleaned, "token_count": total_tokens}]

    units = _split_into_units(cleaned)
    chunks: list[dict[str, Any]] = []
    current_units: list[str] = []

    def _flush(buf: list[str]) -> None:
        joined = " ".join(buf).strip()
        if joined:
            chunks.append(
                {
                    "text": joined,
                    "token_count": count_tokens(joined, tokenizer=tokenizer),
                }
            )

    for unit in units:
        unit_toks = count_tokens(unit, tokenizer=tokenizer)
        # Handle single overly long sentence by word-splitting
        if unit_toks > max_tokens:
            if current_units:
                _flush(current_units)
                current_units = []
            words = unit.split()
            word_buf: list[str] = []
            for w in words:
                candidate = " ".join(word_buf + [w])
                if word_buf and count_tokens(candidate, tokenizer=tokenizer) > max_tokens:
                    _flush(word_buf)
                    # Keep small overlap from tail
                    overlap_words: list[str] = []
                    for rw in reversed(word_buf):
                        test_ov = " ".join([rw] + overlap_words)
                        if count_tokens(test_ov, tokenizer=tokenizer) <= overlap_tokens:
                            overlap_words.insert(0, rw)
                        else:
                            break
                    word_buf = overlap_words + [w]
                else:
                    word_buf.append(w)
            if word_buf:
                _flush(word_buf)
            continue

        candidate = " ".join(current_units + [unit]).strip()
        if current_units and count_tokens(candidate, tokenizer=tokenizer) > max_tokens:
            _flush(current_units)
            # Carry trailing units up to overlap_tokens
            overlap_buf: list[str] = []
            for prev_u in reversed(current_units):
                test_ov = " ".join([prev_u] + overlap_buf)
                if count_tokens(test_ov, tokenizer=tokenizer) <= overlap_tokens:
                    overlap_buf.insert(0, prev_u)
                else:
                    break
            current_units = overlap_buf + [unit]
        else:
            current_units.append(unit)

    if current_units:
        _flush(current_units)

    return chunks


def deduplicate_documents(
    docs: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Remove duplicate documents deterministically by normalized title + text content."""
    seen_hashes: set[str] = set()
    unique: list[dict[str, Any]] = []
    removed = 0
    for doc in docs:
        title = clean_text(str(doc.get("title") or "")).casefold()
        body = clean_text(str(doc.get("text") or "")).casefold()
        content_sig = hashlib.sha256(f"{title}||{body}".encode("utf-8")).hexdigest()
        if content_sig in seen_hashes:
            removed += 1
            continue
        seen_hashes.add(content_sig)
        unique.append(doc)
    return unique, removed


def process_documents(
    raw_docs: list[dict[str, Any]],
    *,
    max_tokens: int = DEFAULT_MAX_CHUNK_TOKENS,
    overlap_tokens: int = DEFAULT_OVERLAP_TOKENS,
    tokenizer: Any = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Clean, validate, filter (verification/license/PII), deduplicate, and chunk documents."""
    stats: dict[str, int] = {
        "total_input": len(raw_docs),
        "excluded_invalid": 0,
        "excluded_unverified": 0,
        "excluded_license": 0,
        "excluded_pii": 0,
        "duplicates_removed": 0,
        "verified_documents": 0,
        "total_chunks": 0,
    }

    cleaned_candidates: list[dict[str, Any]] = []
    for raw in raw_docs:
        if not isinstance(raw, dict):
            stats["excluded_invalid"] += 1
            continue

        doc = dict(raw)
        doc["title"] = clean_text(str(doc.get("title") or ""))
        doc["text"] = clean_text(str(doc.get("text") or ""))
        doc["source_name"] = clean_text(str(doc.get("source_name") or ""))
        doc["source_ref"] = str(doc.get("source_ref") or "").strip()
        doc["license"] = clean_text(str(doc.get("license") or ""))

        if not doc.get("doc_id") and doc.get("source_type") and doc["source_ref"] and doc["title"]:
            doc["doc_id"] = make_doc_id(str(doc["source_type"]), doc["source_ref"], doc["title"])

        if validate_knowledge_document(doc):
            stats["excluded_invalid"] += 1
            continue

        if doc.get("verification_status") != "verified":
            stats["excluded_unverified"] += 1
            continue

        meta = doc.get("metadata")
        if isinstance(meta, dict) and meta.get("url_verified") is False:
            stats["excluded_unverified"] += 1
            continue

        if not is_license_reusable(doc.get("license")):
            stats["excluded_license"] += 1
            continue

        if detect_pii_signals(f"{doc['title']}\n{doc['text']}"):
            stats["excluded_pii"] += 1
            continue

        cleaned_candidates.append(doc)

    deduped_docs, dup_count = deduplicate_documents(cleaned_candidates)
    stats["duplicates_removed"] = dup_count
    # Sort deterministically by doc_id
    deduped_docs.sort(key=lambda d: d["doc_id"])
    stats["verified_documents"] = len(deduped_docs)

    all_chunks: list[dict[str, Any]] = []
    for doc in deduped_docs:
        pieces = chunk_text(
            doc["text"],
            max_tokens=max_tokens,
            overlap_tokens=overlap_tokens,
            tokenizer=tokenizer,
        )
        for idx, piece in enumerate(pieces):
            chunk = {
                "doc_id": doc["doc_id"],
                "chunk_id": make_chunk_id(doc["doc_id"], idx),
                "chunk_index": idx,
                "token_count": piece["token_count"],
                "title": doc["title"],
                "text": piece["text"],
                "source_name": doc["source_name"],
                "source_ref": doc["source_ref"],
                "source_type": doc["source_type"],
                "domain": doc["domain"],
                "skills": list(doc["skills"]),
                "esco_uris": list(doc["esco_uris"]),
                "license": doc["license"],
                "verification_status": doc["verification_status"],
            }
            if isinstance(doc.get("metadata"), dict):
                chunk["metadata"] = dict(doc["metadata"])
            if validate_knowledge_chunk(chunk):
                continue
            all_chunks.append(chunk)

    stats["total_chunks"] = len(all_chunks)
    return deduped_docs, all_chunks, stats
