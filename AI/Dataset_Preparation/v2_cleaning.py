"""Recursive PII cleaning, deterministic hashing, and provenance utilities for V2_Final."""

from __future__ import annotations

import hashlib
import re
from typing import Any

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
URL_PII_RE = re.compile(
    r"https?://(?:www\.)?(?:linkedin\.com|github\.com|gitlab\.com|bitbucket\.org|twitter\.com|x\.com|facebook\.com|instagram\.com)/\S+",
    re.IGNORECASE,
)
# Phone-like patterns excluding ISO dates (YYYY-MM-DD), year ranges, and bare 4-4-4 model numbers (e.g. 9600 9800 9900)
PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[\s.-]|\(\d{2,4}\)[\s.-]?)\d{3,5}[\s.-]?\d{3,5}(?:[\s.-]?\d{3,4})?(?!\d)"
    r"|(?<!\d)\d{3}[\s.-]\d{3}[\s.-]\d{4}(?!\d)"
    r"|(?<!\d)\+\d{10,15}(?!\d)"
)
STREET_ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+[A-Za-z0-9.\s]{2,30}\s+(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|Lane|Ln\.?|Drive|Dr\.?|Way|Court|Ct\.?)\b",
    re.IGNORECASE,
)

# Licensing classification by source
SOURCE_LICENSING: dict[str, dict[str, Any]] = {
    "Datasets/master_resumes.jsonl": {
        "licensing_status": "internal_unverified_no_redistribution",
        "colab_eligible": False,
        "redistribution_allowed": False,
        "notes": "Local resume corpus containing original PII; stripped for local V2 preparation only.",
    },
    "Datasets/scraped_jobs.json": {
        "licensing_status": "scraped_unverified_research_only",
        "colab_eligible": False,
        "redistribution_allowed": False,
        "notes": "Scraped job descriptions without explicit redistribution license.",
    },
    "Datasets/External/Job_Resume_Matching/": {
        "licensing_status": "external_unverified_research_only",
        "colab_eligible": False,
        "redistribution_allowed": False,
        "notes": "External CV-Job matching dataset; no explicit commercial/redistribution license verified.",
    },
    "Datasets/synthetic_profiles.json": {
        "licensing_status": "project_synthetic_internal",
        "colab_eligible": True,
        "redistribution_allowed": True,
        "notes": "Project-generated synthetic profiles; no real personal data.",
    },
    "Datasets/Processed/readiness_annotation.xlsx": {
        "licensing_status": "project_internal_annotation_restricted",
        "colab_eligible": False,
        "redistribution_allowed": False,
        "notes": "Contains human-annotated pilot records; keep local.",
    },
    "Datasets/Skill_Taxonomy/Raw/ESCO/": {
        "licensing_status": "esco_eu_open_attribution",
        "colab_eligible": True,
        "redistribution_allowed": False,
        "notes": "European Commission ESCO taxonomy; subject to EU attribution terms.",
    },
    "Datasets/ESCO_ONET/Mappings/ONET_Skill_Mapping.csv": {
        "licensing_status": "onet_cc_by_4_0",
        "colab_eligible": True,
        "redistribution_allowed": True,
        "notes": "O*NET taxonomy mappings.",
    },
}


def deterministic_hash(payload: str, length: int = 16) -> str:
    """Return a deterministic SHA-256 hex prefix for canonicalized text."""
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:length]


def normalize_whitespace(text: str) -> str:
    """Collapse repeated whitespace while preserving single spaces."""
    return " ".join(text.split())


def redact_text_pii(
    text: str,
    known_names: list[str] | None = None,
) -> tuple[str, dict[str, int]]:
    """Redact emails, personal social/portfolio URLs, phone numbers, addresses, and known names."""
    counts = {"emails": 0, "urls": 0, "phones": 0, "addresses": 0, "names": 0}
    if not text:
        return "", counts

    out = text
    out, n = EMAIL_RE.subn("[REDACTED_EMAIL]", out)
    counts["emails"] += n

    out, n = URL_PII_RE.subn("[REDACTED_URL]", out)
    counts["urls"] += n

    out, n = PHONE_RE.subn("[REDACTED_PHONE]", out)
    counts["phones"] += n

    out, n = STREET_ADDRESS_RE.subn("[REDACTED_ADDRESS]", out)
    counts["addresses"] += n

    if known_names:
        for raw_name in known_names:
            cand = raw_name.strip()
            if len(cand) < 4:
                continue
            pattern = re.compile(r"\b" + re.escape(cand) + r"\b", re.IGNORECASE)
            out, n = pattern.subn("[REDACTED_NAME]", out)
            counts["names"] += n

    return out, counts


def recursive_redact(
    obj: Any,
    known_names: list[str] | None = None,
    *,
    drop_keys: frozenset[str] = frozenset({"email", "phone", "linkedin", "github", "address", "personal_info"}),
) -> tuple[Any, dict[str, int]]:
    """Recursively redact PII across nested dicts, lists, and strings."""
    totals = {"emails": 0, "urls": 0, "phones": 0, "addresses": 0, "names": 0}

    if isinstance(obj, str):
        return redact_text_pii(obj, known_names=known_names)

    if isinstance(obj, list):
        cleaned_list = []
        for item in obj:
            c_item, c_counts = recursive_redact(item, known_names=known_names, drop_keys=drop_keys)
            for k, v in c_counts.items():
                totals[k] += v
            cleaned_list.append(c_item)
        return cleaned_list, totals

    if isinstance(obj, dict):
        cleaned_dict: dict[str, Any] = {}
        for k, v in obj.items():
            if k.casefold() in drop_keys:
                continue
            c_val, c_counts = recursive_redact(v, known_names=known_names, drop_keys=drop_keys)
            for ck, cv in c_counts.items():
                totals[ck] += cv
            cleaned_dict[k] = c_val
        return cleaned_dict, totals

    return obj, totals


def _strip_non_pii_identifiers(obj: Any) -> Any:
    """Remove deterministic IDs, hashes, and ESCO URIs before PII regex scanning."""
    if isinstance(obj, dict):
        return {
            k: _strip_non_pii_identifiers(v)
            for k, v in obj.items()
            if k not in {"candidate_id", "job_id", "pair_id", "content_hash", "esco_skill_ids", "esco_occupation_id", "source_id"}
        }
    if isinstance(obj, list):
        return [_strip_non_pii_identifiers(x) for x in obj]
    if isinstance(obj, str) and obj.startswith("http://data.europa.eu/esco/"):
        return ""
    return obj


def audit_record_pii(obj: Any, known_names: list[str] | None = None) -> dict[str, int]:
    """Scan a cleaned object to report any residual PII-like patterns."""
    import json

    blob = json.dumps(_strip_non_pii_identifiers(obj), ensure_ascii=False)
    hits = {
        "emails": len(EMAIL_RE.findall(blob)),
        "social_urls": len(URL_PII_RE.findall(blob)),
        "phones": len(PHONE_RE.findall(blob)),
        "addresses": len(STREET_ADDRESS_RE.findall(blob)),
        "known_names": 0,
    }
    if known_names:
        blob_cf = blob.casefold()
        for nm in known_names:
            if len(nm.strip()) >= 4 and nm.strip().casefold() in blob_cf:
                hits["known_names"] += 1
    return hits
