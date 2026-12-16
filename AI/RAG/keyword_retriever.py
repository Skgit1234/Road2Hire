"""BM25 keyword retrieval with technical-term-preserving tokenization."""

from __future__ import annotations

import re
from typing import Any

from rank_bm25 import BM25Okapi

# Preserve compound tech tokens (.net, ci/cd, node.js, c++, c#, scikit-learn) before general words
_TECH_TOKEN_RE = re.compile(
    r"\.net\b"
    r"|[a-z0-9]+(?:\+\+|#)"
    r"|[a-z0-9]+(?:/[a-z0-9]+)+"
    r"|[a-z0-9]+(?:[._-][a-z0-9]+)+"
    r"|[a-z0-9]+",
    re.IGNORECASE,
)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "before", "best", "between", "by",
        "can", "difference", "do", "does", "explain", "for", "from", "good", "great",
        "how", "i", "if", "in", "into", "is", "it", "me", "my", "of", "on", "or",
        "should", "suggest", "recommend", "that", "the", "their", "this", "to",
        "what", "when", "where", "which", "who", "why", "will", "with", "you", "your",
    }
)


def tokenize_technical_text(text: str) -> list[str]:
    """Tokenize text while preserving technical terms (C++, C#, CI/CD, .NET, Node.js)."""
    if not isinstance(text, str) or not text.strip():
        return []
    raw_tokens = _TECH_TOKEN_RE.findall(text.casefold())
    tokens: list[str] = []
    for tok in raw_tokens:
        if tok in _STOPWORDS:
            continue
        if len(tok) == 1 and tok not in ("c", "r"):
            continue
        tokens.append(tok)
    return tokens


def _format_chunk_for_bm25(chunk: dict[str, Any]) -> str:
    title = str(chunk.get("title") or "")
    skills = " ".join(str(s) for s in (chunk.get("skills") or []))
    text = str(chunk.get("text") or "")
    return f"{title} {skills} {text}".strip()


class BM25KeywordRetriever:
    """In-memory BM25Okapi keyword retriever over verified knowledge chunks."""

    def __init__(self, chunks: list[dict[str, Any]]) -> None:
        if not isinstance(chunks, list) or not chunks:
            raise ValueError("chunks must be a non-empty list of chunk dictionaries.")
        self.chunks = chunks
        self.tokenized_corpus = [tokenize_technical_text(_format_chunk_for_bm25(ch)) for ch in chunks]
        self.bm25 = BM25Okapi(self.tokenized_corpus)

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        allowed_indices: list[int] | None = None,
    ) -> list[dict[str, Any]]:
        """Return top-K strictly positive BM25 matches, deterministic on ties."""
        if not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be a positive integer.")
        if not isinstance(query, str) or not query.strip():
            return []

        q_tokens = tokenize_technical_text(query)
        if not q_tokens:
            return []

        scores = self.bm25.get_scores(q_tokens)
        candidate_indices = allowed_indices if allowed_indices is not None else range(len(self.chunks))

        scored: list[tuple[float, str, int]] = []
        for idx in candidate_indices:
            sc = float(scores[idx])
            if sc <= 0.0:
                continue
            cid = str(self.chunks[idx].get("chunk_id") or "")
            scored.append((sc, cid, idx))

        # Deterministic sort: highest BM25 score first, then lexicographical chunk_id
        scored.sort(key=lambda x: (-x[0], x[1]))

        results: list[dict[str, Any]] = []
        for rank, (sc, _, idx) in enumerate(scored[:top_k], start=1):
            rec = dict(self.chunks[idx])
            rec["rank"] = rank
            rec["bm25_score"] = round(sc, 6)
            results.append(rec)
        return results
