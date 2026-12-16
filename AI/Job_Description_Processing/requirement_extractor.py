"""Contextual job description requirement extraction and ESCO normalization."""

from __future__ import annotations

import re
from typing import Any

from AI.Job_Description_Processing.jd_schema import build_empty_jd_output
from AI.Skill_Extraction.esco_taxonomy import get_esco_taxonomy
from AI.Skill_Extraction.skill_extractor import (
    CURATED_TECH_SKILLS,
    SHARED_TECH_SKILL_SYNONYMS,
    get_skill_matcher,
    load_shared_skill_vocabulary,
)
from AI.Skill_Extraction.skill_taxonomy_mapper import map_skills_to_complete_esco

# Reuse the shared resume/JD synonym table to prevent vocabulary drift.
JD_SKILL_SYNONYMS: dict[str, str] = SHARED_TECH_SKILL_SYNONYMS

# Section heading patterns
_REQUIRED_HEADING_RE = re.compile(
    r"^(?:required(?:\s+technical)?(?:\s+qualifications|\s+skills|\s+experience)?|"
    r"technical\s+skills\s+required|skills\s+required|core\s+competencies|key\s+skills|"
    r"must[\s-]have(?:\s+skills)?|minimum\s+qualifications|"
    r"essential(?:\s+skills|\s+requirements)?|basic\s+qualifications|what\s+you\s+bring|"
    r"requirements|qualifications)\s*:?\s*$",
    re.IGNORECASE,
)
_PREFERRED_HEADING_RE = re.compile(
    r"^(?:preferred(?:\s+qualifications|\s+skills)?|nice[\s-]to[\s-]have|good\s+to\s+have|"
    r"bonus(?:\s+points|\s+skills)?|desirable(?:\s+skills)?|optional(?:\s+skills)?|plus)\s*:?\s*$",
    re.IGNORECASE,
)
_RESP_HEADING_RE = re.compile(
    r"^(?:responsibilities|key\s+responsibilities|what\s+you['’]?ll\s+do|your\s+role|"
    r"duties|role\s+overview|job\s+summary|overview|day[\s-]to[\s-]day)\s*:?\s*$",
    re.IGNORECASE,
)
_EDU_HEADING_RE = re.compile(
    r"^(?:education|educational\s+qualifications|academic\s+requirements)\s*:?\s*$",
    re.IGNORECASE,
)
_CERT_HEADING_RE = re.compile(r"^(?:certifications?|licenses?)\s*:?\s*$", re.IGNORECASE)
_TOOLS_TABLE_HEADING_RE = re.compile(
    r"^(?:tools\s+and\s+technologies|technologies\s+used|tech\s+stack)\s*:?\s*$",
    re.IGNORECASE,
)

# Sentence-level classification cues
_REQUIRED_CUE_RE = re.compile(
    r"\b(?:required|mandatory|must\s+have|must\s+be|must\s+possess|essential|minimum\s+of|minimum\s+qualifications|at\s+least|proficiency\s+in)\b",
    re.IGNORECASE,
)
_PREFERRED_CUE_RE = re.compile(
    r"\b(?:preferred|nice\s+to\s+have|desirable|bonus|a\s+plus|ideally|optional|advantageous|familiarity\s+with)\b",
    re.IGNORECASE,
)
_NEGATION_EXP_RE = re.compile(
    r"\b(?:no\s+(?:prior\s+|previous\s+)?experience\s+(?:required|needed|necessary)|"
    r"experience\s+(?:is\s+)?not\s+required|"
    r"0\s*\+?\s*years?\s+of\s+experience)\b",
    re.IGNORECASE,
)
_NEGATION_SKILL_RE = re.compile(
    r"\b(?:not\s+required|no\s+prior\s+knowledge\s+of|does\s+not\s+require)\b",
    re.IGNORECASE,
)

# Experience patterns (require explicit experience/qualification context to avoid company-age phrases like "40 years of history")
_EXP_RANGE_RE = re.compile(
    r"\b(\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)(?:\s+of)?\s+(?:[a-z]+\s+){0,3}(?:experience|exp\.?|background)\b"
    r"|years?\s+of\s+experience\s*:\s*(\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})\s*(?:years?|yrs?)?",
    re.IGNORECASE,
)
_EXP_MIN_RE = re.compile(
    r"(?:\b(?:at\s+least|minimum(?:\s+of)?|min\.?)\s+)?(\d{1,2})\s*\+?\s*(?:years?|yrs?)(?:'|\s+of)?\s+(?:[a-z0-9+#./-]+\s+){0,3}(?:experience|exp\.?|background)\b"
    r"|\b(?:at\s+least|minimum(?:\s+of)?|min\.?)\s+(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b"
    r"|years?\s+of\s+experience\s*:\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)?",
    re.IGNORECASE,
)

# Education & Certifications (require dots or degree context for short abbreviations like B.E., B.S., M.S.)
_DEGREE_LEVELS = [
    ("PhD", re.compile(r"\b(?:ph\.?d\.?|doctorate|doctor\s+of\s+philosophy)\b", re.IGNORECASE)),
    ("Master's", re.compile(r"\b(?:master['’]?s|master\s+of\s+[a-z]+|m\.s\.?|m\.sc\.?|m\.tech\.?|mba)\b", re.IGNORECASE)),
    ("Bachelor's", re.compile(r"\b(?:bachelor['’]?s|bachelor\s+of\s+[a-z]+|b\.s\.|b\.sc\.?|b\.tech\.?|b\.e\.|undergraduate\s+degree)\b", re.IGNORECASE)),
    ("Associate", re.compile(r"\b(?:associate['’]?s\s+degree|diploma)\b", re.IGNORECASE)),
]
_FIELD_PATTERNS = [
    ("Computer Science", re.compile(r"\bcomputer\s+science\b", re.IGNORECASE)),
    ("Data Science", re.compile(r"\bdata\s+science\b", re.IGNORECASE)),
    ("Software Engineering", re.compile(r"\bsoftware\s+engineering\b", re.IGNORECASE)),
    ("Information Technology", re.compile(r"\binformation\s+technology\b", re.IGNORECASE)),
    ("Mathematics / Statistics", re.compile(r"\b(?:mathematics|statistics)\b", re.IGNORECASE)),
    ("Engineering", re.compile(r"\bengineering\b", re.IGNORECASE)),
]
_CERT_PATTERNS = [
    ("AWS Certified", re.compile(r"\baws\s+certified(?:\s+[a-z0-9-]+){0,4}", re.IGNORECASE)),
    ("Certified Kubernetes Administrator (CKA)", re.compile(r"\b(?:cka|certified\s+kubernetes\s+administrator)\b", re.IGNORECASE)),
    ("CISSP", re.compile(r"\bcissp\b", re.IGNORECASE)),
    ("CompTIA Security+", re.compile(r"\b(?:comptia\s+security\+|security\+)\b", re.IGNORECASE)),
    ("Azure Certified", re.compile(r"\b(?:microsoft\s+)?azure\s+certified(?:\s+[a-z0-9-]+){0,3}", re.IGNORECASE)),
    ("GCP Certified", re.compile(r"\b(?:google\s+cloud|gcp)\s+certified(?:\s+[a-z0-9-]+){0,3}", re.IGNORECASE)),
    ("PMP", re.compile(r"\bpmp\b", re.IGNORECASE)),
]

_CERT_STATEMENT_RE = re.compile(
    r"^\s*(?:certifications?\b|relevant\b.*\bcertifications?\b)",
    re.IGNORECASE,
)

# Short ambiguous skill names requiring strict context
_SHORT_AMBIGUOUS = {"c", "r", "go"}
_GO_FALSE_CONTEXT_RE = re.compile(
    r"\b(?:to\s+go|go\s+to|go\s+through|go\s+live|go\s+beyond|on\s+the\s+go|let['’]?s\s+go|we\s+go)\b",
    re.IGNORECASE,
)
_C_FALSE_CONTEXT_RE = re.compile(
    r"\b(?:c-level|c-suite|option\s+c|appendix\s+c|vitamin\s+c)\b",
    re.IGNORECASE,
)
_R_FALSE_CONTEXT_RE = re.compile(r"\br\s*&\s*d\b", re.IGNORECASE)


_EXPLICIT_TITLE_RE = re.compile(
    r"^(?:job\s+title|position\s+title|position|role|designation|title)\s*:\s*(.+)$",
    re.IGNORECASE,
)
_GENERIC_DOC_HEADER_RE = re.compile(
    r"^(?:job\s+description(?:\s*\(jd\))?|role\s+description|job\s+posting|career\s+opportunity|position\s+overview)\s*:?\s*$",
    re.IGNORECASE,
)
_METADATA_LINE_RE = re.compile(
    r"^(?:department|job\s+type|employment\s+type|work\s+mode|location|experience|qualification|salary|compensation|reports\s+to)\s*:",
    re.IGNORECASE,
)


def _infer_title(text: str, explicit_title: str | None) -> str | None:
    if explicit_title and explicit_title.strip():
        return explicit_title.strip()
    lines = [ln.strip(" \t•-*") for ln in text.splitlines()]
    # Pass 1: Look for explicit title labels (Position:, Job Title:, Role:, Designation:, etc.)
    for line in lines[:15]:
        if not line:
            continue
        m = _EXPLICIT_TITLE_RE.match(line)
        if m:
            candidate = m.group(1).strip()
            if candidate and not _GENERIC_DOC_HEADER_RE.match(candidate):
                return candidate
    # Pass 2: Fall back to first non-generic, non-metadata, non-heading line
    for line in lines[:10]:
        if not line:
            continue
        if (
            _GENERIC_DOC_HEADER_RE.match(line)
            or _METADATA_LINE_RE.match(line)
            or _REQUIRED_HEADING_RE.match(line)
            or _PREFERRED_HEADING_RE.match(line)
            or _RESP_HEADING_RE.match(line)
            or _EDU_HEADING_RE.match(line)
            or _CERT_HEADING_RE.match(line)
            or _TOOLS_TABLE_HEADING_RE.match(line)
        ):
            continue
        if len(line) <= 80 and not line.endswith("."):
            return line
        break
    return None


def _classify_domain_text(blob: str) -> str:
    if any(k in blob for k in ("machine learning", "ml engineer", "deep learning", "nlp", "llm", "ai engineer", "computer vision")) or re.search(r"\bml\b", blob):
        return "ai_ml"
    if any(k in blob for k in ("data scientist", "data analyst", "analytics", "business intelligence", "etl")):
        return "data_science_analytics"
    if any(k in blob for k in ("devops", "sre", "kubernetes", "terraform", "cloud engineer", "ci/cd")):
        return "cloud_devops"
    if any(k in blob for k in ("cybersecurity", "security engineer", "penetration", "soc analyst", "cissp")):
        return "cybersecurity"
    if any(k in blob for k in ("qa ", "quality assurance", "test automation", "sdet", "selenium", "playwright")):
        return "qa_testing"
    if any(k in blob for k in ("software", "backend", "frontend", "full stack", "developer", "engineer")):
        return "software_development"
    return "other"


def _infer_domain(title: str | None, text: str) -> str:
    if title:
        by_title = _classify_domain_text(title.casefold())
        if by_title != "other":
            return by_title
    return _classify_domain_text(text[:1200].casefold())


def _infer_seniority(title: str | None, text: str) -> str:
    target = (title or text[:160]).casefold()
    for label, kws in (
        ("lead", ("lead", "principal", "staff", "architect")),
        ("senior", ("senior", "sr.", "sr ")),
        ("mid", ("mid-level", "mid level", "intermediate")),
        ("junior", ("junior", "jr.", "jr ")),
        ("entry", ("entry-level", "entry level", "intern", "graduate", "fresher")),
    ):
        if any(k in target for k in kws):
            return label
    head = text[:600].casefold()
    if "entry level" in head or "no prior experience required" in head:
        return "entry"
    return "unspecified"


def _build_jd_matcher(taxonomy: Any) -> Any:
    deduped = load_shared_skill_vocabulary(
        taxonomy=taxonomy,
        include_alt_labels=False,
        min_esco_length=4,
    )
    return get_skill_matcher(deduped, synonyms=JD_SKILL_SYNONYMS)


def _is_valid_short_skill_match(
    canonical: str,
    matched_text: str,
    segment: str,
    start: int,
    end: int,
) -> bool:
    cf = canonical.casefold()
    if cf not in _SHORT_AMBIGUOUS:
        return True
    window = segment[max(0, start - 15): min(len(segment), end + 15)]
    if cf == "go":
        if matched_text.casefold() == "golang":
            return True
        if matched_text != "Go":
            return False
        return not _GO_FALSE_CONTEXT_RE.search(window)
    if cf == "c":
        if matched_text != "C":
            return False
        if _C_FALSE_CONTEXT_RE.search(window):
            return False
        return True
    if cf == "r":
        if matched_text != "R":
            return False
        return not _R_FALSE_CONTEXT_RE.search(window)
    return True


def _classify_segment(segment: str, section_context: str) -> str:
    if _PREFERRED_CUE_RE.search(segment):
        return "preferred"
    if _REQUIRED_CUE_RE.search(segment):
        return "required"
    if section_context in ("required", "preferred"):
        return section_context
    return "unclassified"


_HEADING_NAMES_PATTERN = (
    r"(?:job\s+title|title|role|position|"
    r"job\s+summary|summary|role\s+overview|overview|about\s+the\s+role|about\s+us|"
    r"key\s+responsibilities|responsibilities|duties|what\s+you['’]?ll\s+do|your\s+role|day[\s-]to[\s-]day|"
    r"required\s+qualifications|required\s+skills|required\s+experience|required|"
    r"requirements|minimum\s+qualifications|basic\s+qualifications|"
    r"essential\s+skills|essential\s+requirements|essential|must[\s-]have|what\s+you\s+bring|qualifications|"
    r"preferred\s+qualifications|preferred\s+skills|preferred\s+experience|preferred|"
    r"nice[\s-]to[\s-]have|bonus\s+skills|bonus\s+points|bonus|desirable\s+skills|desirable|optional\s+skills|optional|"
    r"education|academic\s+requirements|certifications?|licenses?)"
)

_WHITESPACE_HEADING_NAMES_PATTERN = (
    r"(?:job\s+summary|role\s+overview|about\s+the\s+role|about\s+us|"
    r"key\s+responsibilities|responsibilities|what\s+you['’]?ll\s+do|your\s+role|day[\s-]to[\s-]day|"
    r"required\s+qualifications|required\s+skills|required\s+experience|required|"
    r"requirements|minimum\s+qualifications|basic\s+qualifications|"
    r"essential\s+skills|essential\s+requirements|must[\s-]have|what\s+you\s+bring|qualifications|"
    r"preferred\s+qualifications|preferred\s+skills|preferred\s+experience|preferred|"
    r"nice[\s-]to[\s-]have|bonus\s+skills|bonus\s+points|desirable\s+skills|optional\s+skills|"
    r"education|academic\s+requirements|certifications?|licenses?)"
)

_INLINE_HEADING_BREAK_RE = re.compile(
    rf"(?:(?<!experience)(?<!preferred)(?<!required)(?<!minimum)(?<!basic)(?<!key)[ \t]+(?={_WHITESPACE_HEADING_NAMES_PATTERN}\s*:)"
    rf"|(?:(?<=[.;,!?)\]])|(?<=[a-z0-9])(?=[A-Z]))(?={_HEADING_NAMES_PATTERN}\s*:))",
    re.IGNORECASE,
)

_INLINE_TITLE_PREFIX_RE = re.compile(r"^(?:job\s+title|position\s+title|title|role|position|designation)\s*:\s*(.+)$", re.IGNORECASE)
_INLINE_SUMMARY_PREFIX_RE = re.compile(
    r"^(?:job\s+summary|summary|role\s+overview|overview|about\s+the\s+role|about\s+us)\s*:\s*(.+)$",
    re.IGNORECASE,
)
_INLINE_RESP_PREFIX_RE = re.compile(
    r"^(?:key\s+responsibilities|responsibilities|duties|what\s+you['’]?ll\s+do|your\s+role|day[\s-]to[\s-]day)\s*:\s*(.+)$",
    re.IGNORECASE,
)
_INLINE_EDU_PREFIX_RE = re.compile(r"^(?:education|educational\s+qualifications|qualifications?|academic\s+requirements)\s*:\s*(.+)$", re.IGNORECASE)
_INLINE_CERT_PREFIX_RE = re.compile(r"^(?:certifications?|licenses?)\s*:\s*(.+)$", re.IGNORECASE)


def _normalize_jd_text(text: str) -> str:
    """Normalize line endings, whitespace, and concatenated section headings."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = normalized.replace("\u00a0", " ").replace("\u200b", "")
    return _INLINE_HEADING_BREAK_RE.sub("\n", normalized)


def _split_segments(text: str) -> list[tuple[str, str]]:
    """Return list of (segment_text, section_context)."""
    segments: list[tuple[str, str]] = []
    section_ctx = "unclassified"
    normalized_text = _normalize_jd_text(text)
    for raw_line in normalized_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        cleaned_heading = line.lstrip("•-*# ").strip()
        cleaned_heading = re.sub(r"^\d{1,2}\s*[.)]\s+", "", cleaned_heading).strip()
        if _GENERIC_DOC_HEADER_RE.match(cleaned_heading):
            continue
        if _REQUIRED_HEADING_RE.match(cleaned_heading):
            section_ctx = "required"
            continue
        if _PREFERRED_HEADING_RE.match(cleaned_heading):
            section_ctx = "preferred"
            continue
        if _RESP_HEADING_RE.match(cleaned_heading):
            section_ctx = "responsibilities"
            continue
        if _EDU_HEADING_RE.match(cleaned_heading):
            section_ctx = "education"
            continue
        if _CERT_HEADING_RE.match(cleaned_heading):
            section_ctx = "certifications"
            continue
        if _TOOLS_TABLE_HEADING_RE.match(cleaned_heading):
            section_ctx = "unclassified"
            continue

        # Handle inline section prefixes like "Required: Python, SQL", "Qualifications:Experience...", etc.
        inline_ctx = section_ctx
        m_req = re.match(
            r"^(?:required(?:\s+skills|\s+qualifications|\s+experience)?|must[\s-]have|minimum\s+qualifications|basic\s+qualifications|qualifications|requirements|essential(?:\s+skills|\s+requirements)?|what\s+you\s+bring)\s*:\s*(.+)$",
            cleaned_heading,
            re.IGNORECASE,
        )
        m_pref = re.match(
            r"^(?:preferred(?:\s+skills|\s+qualifications|\s+experience)?|nice[\s-]to[\s-]have|bonus(?:\s+skills|\s+points)?|desirable(?:\s+skills)?|optional(?:\s+skills)?)\s*:\s*(.+)$",
            cleaned_heading,
            re.IGNORECASE,
        )
        m_resp = _INLINE_RESP_PREFIX_RE.match(cleaned_heading)
        m_edu = _INLINE_EDU_PREFIX_RE.match(cleaned_heading)
        m_cert = _INLINE_CERT_PREFIX_RE.match(cleaned_heading)
        m_sum = _INLINE_SUMMARY_PREFIX_RE.match(cleaned_heading)
        m_title = _INLINE_TITLE_PREFIX_RE.match(cleaned_heading)

        if m_req:
            inline_ctx = "required"
            section_ctx = "required"
            cleaned_heading = m_req.group(1).strip()
        elif m_pref:
            inline_ctx = "preferred"
            section_ctx = "preferred"
            cleaned_heading = m_pref.group(1).strip()
        elif m_resp:
            inline_ctx = "responsibilities"
            section_ctx = "responsibilities"
            cleaned_heading = m_resp.group(1).strip()
        elif m_edu:
            inline_ctx = "education"
            section_ctx = "education"
            cleaned_heading = m_edu.group(1).strip()
        elif m_cert:
            inline_ctx = "certifications"
            section_ctx = "certifications"
            cleaned_heading = m_cert.group(1).strip()
        elif m_sum:
            inline_ctx = "unclassified"
            section_ctx = "unclassified"
            cleaned_heading = m_sum.group(1).strip()
        elif m_title:
            inline_ctx = "unclassified"
            cleaned_heading = m_title.group(1).strip()

        # Split long paragraphs into sentences while preserving bullet lines intact
        if line.startswith(("•", "-", "*")):
            segments.append((cleaned_heading, inline_ctx))
        else:
            for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", cleaned_heading):
                if sent.strip():
                    segments.append((sent.strip(), inline_ctx))
    return segments


def _detect_alternatives(
    segment: str,
    matched_items: list[tuple[str, str, int, int]],
) -> list[list[str]]:
    """Detect groups of skills connected by 'or' / '/' within the same segment."""
    if len(matched_items) < 2:
        return []
    ordered = sorted(matched_items, key=lambda x: x[2])
    groups: list[list[str]] = []
    current_group = [ordered[0][0]]
    for prev, curr in zip(ordered, ordered[1:]):
        between = segment[prev[3]: curr[2]]
        if re.fullmatch(r"\s*(?:,|/|\bor\b|,?\s+or\b)\s*", between, re.IGNORECASE) and (
            "or" in between.casefold() or "/" in between
        ):
            if curr[0] not in current_group:
                current_group.append(curr[0])
        else:
            if len(current_group) >= 2:
                groups.append(current_group)
            current_group = [curr[0]]
    if len(current_group) >= 2:
        groups.append(current_group)
    return groups


def extract_job_requirements(
    job_description: str,
    *,
    job_id: str | None = None,
    job_title: str | None = None,
    taxonomy: Any = None,
    matcher: Any = None,
) -> dict[str, Any]:
    """Extract structured, ESCO-normalized requirements from raw job description text."""
    resolved_tax = taxonomy if taxonomy is not None else get_esco_taxonomy()
    resolved_matcher = matcher if matcher is not None else _build_jd_matcher(resolved_tax)

    normalized_jd = _normalize_jd_text(job_description)
    inferred_title = _infer_title(normalized_jd, job_title)
    out = build_empty_jd_output(
        job_id=job_id,
        job_title=inferred_title,
        extraction_status="completed",
    )
    out["domain"] = _infer_domain(inferred_title, normalized_jd)
    out["seniority"] = _infer_seniority(inferred_title, normalized_jd)

    segments = _split_segments(normalized_jd)
    skill_records: dict[str, dict[str, Any]] = {}
    alt_groups: list[dict[str, Any]] = []
    alt_skill_names: set[str] = set()

    min_years_list: list[float] = []
    max_years_list: list[float] = []
    raw_exp_mentions: list[str] = []
    skill_specific_exp: list[dict[str, Any]] = []
    negated_exp_mentions: list[str] = []

    edu_levels_found: list[tuple[int, str]] = []
    edu_fields: list[str] = []
    edu_raw_mentions: list[str] = []
    edu_is_required: bool | None = None

    certs_seen: set[str] = set()
    resp_seen: set[str] = set()

    category_rank = {"required": 3, "preferred": 2, "unclassified": 1}

    for seg, sec_ctx in segments:
        # 1. Responsibilities
        if sec_ctx == "responsibilities" and len(seg) >= 10:
            if seg not in resp_seen:
                resp_seen.add(seg)
                out["responsibilities"].append(seg)

        # 2. Negated experience / degree
        if _NEGATION_EXP_RE.search(seg):
            negated_exp_mentions.append(seg)
        else:
            # Experience ranges & minimums
            range_spans: list[tuple[int, int]] = []
            for m in _EXP_RANGE_RE.finditer(seg):
                lo_s = m.group(1) or m.group(3)
                hi_s = m.group(2) or m.group(4)
                lo, hi = float(lo_s), float(hi_s)
                if lo <= hi <= 35:
                    min_years_list.append(lo)
                    max_years_list.append(hi)
                    raw_exp_mentions.append(m.group(0))
                    range_spans.append(m.span())
            for m in _EXP_MIN_RE.finditer(seg):
                if any(s <= m.start() and m.end() <= e for s, e in range_spans):
                    continue
                raw_num = m.group(1) or m.group(2) or m.group(3)
                val = float(raw_num)
                if 0 < val <= 20:
                    min_years_list.append(val)
                    raw_exp_mentions.append(m.group(0))

        # 3. Education
        if re.search(r"\bno\s+(?:college\s+)?degree\s+required\b", seg, re.IGNORECASE):
            edu_is_required = False
            edu_raw_mentions.append(seg)
        else:
            matched_deg = False
            for idx, (lvl, pat) in enumerate(_DEGREE_LEVELS):
                if pat.search(seg):
                    edu_levels_found.append((idx, lvl))
                    matched_deg = True
            for fld, pat in _FIELD_PATTERNS:
                if pat.search(seg) and fld not in edu_fields:
                    edu_fields.append(fld)
            if matched_deg:
                edu_raw_mentions.append(seg)
                if edu_is_required is None:
                    edu_is_required = _classify_segment(seg, sec_ctx) == "required"

        # 4. Certifications
        seg_cat = _classify_segment(seg, sec_ctx)
        matched_cert = False
        for cert_name, pat in _CERT_PATTERNS:
            if pat.search(seg):
                matched_cert = True
                if cert_name not in certs_seen:
                    certs_seen.add(cert_name)
                    out["certifications"].append(
                        {
                            "name": cert_name,
                            "requirement_category": seg_cat,
                            "source_evidence": seg,
                        }
                    )
        if sec_ctx == "certifications" or _CERT_STATEMENT_RE.search(seg):
            if not matched_cert:
                cert_label = seg.strip().rstrip(".")
                if cert_label and cert_label not in certs_seen:
                    certs_seen.add(cert_label)
                    out["certifications"].append(
                        {
                            "name": cert_label,
                            "requirement_category": seg_cat,
                            "source_evidence": seg,
                        }
                    )
            continue

        # 5. Skills (skip negated skill statements)
        if _NEGATION_SKILL_RE.search(seg):
            continue

        raw_matches = resolved_matcher.find_in_text(seg)
        candidate_matches: list[tuple[str, str, int, int]] = []
        for canonical, occs in raw_matches.items():
            for occ in occs:
                matched_text = occ["text"]
                if _is_valid_short_skill_match(
                    canonical, matched_text, seg, occ["start"], occ["end"]
                ):
                    candidate_matches.append(
                        (canonical, matched_text, occ["start"], occ["end"])
                    )
                    break

        # Remove shorter overlapping substring matches (e.g. 'SQL Server' inside 'Microsoft SQL Server')
        candidate_matches.sort(key=lambda x: (-(x[3] - x[2]), x[2]))
        valid_seg_matches: list[tuple[str, str, int, int]] = []
        for item in candidate_matches:
            _, _, st, en = item
            if any(vst <= st and en <= ven for _, _, vst, ven in valid_seg_matches):
                continue
            valid_seg_matches.append(item)
        valid_seg_matches.sort(key=lambda x: x[2])

        # Detect alternative groups (e.g., "Python or Java") scoped to this segment
        seg_alt_groups = _detect_alternatives(seg, valid_seg_matches)
        seg_alt_skill_names: set[str] = set()
        for grp in seg_alt_groups:
            alt_groups.append(
                {
                    "options": grp,
                    "requirement_category": seg_cat,
                    "source_evidence": seg,
                }
            )
            seg_alt_skill_names.update(grp)
            alt_skill_names.update(grp)

        # Skill-specific experience (e.g., "3+ years of Python experience")
        for m in _EXP_MIN_RE.finditer(seg):
            raw_num = m.group(1) or m.group(2) or m.group(3)
            yrs = float(raw_num)
            if yrs <= 0 or yrs > 20:
                continue
            window_text = seg[max(0, m.start() - 10): min(len(seg), m.end() + 45)]
            for canonical, _, st, en in valid_seg_matches:
                if (m.start() - 10 <= st <= m.end() + 45) and canonical.casefold() in window_text.casefold():
                    skill_specific_exp.append(
                        {
                            "skill": canonical,
                            "min_years": yrs,
                            "max_years": None,
                            "source_evidence": seg,
                        }
                    )

        for canonical, matched_text, _, _ in valid_seg_matches:
            # Do not force alternative-only skills into mandatory required_skills bucket;
            # scope alternative suppression to this segment so standalone required bullets stay required.
            eff_cat = "unclassified" if canonical in seg_alt_skill_names and seg_cat == "required" else seg_cat
            ckey = canonical.casefold()
            existing = skill_records.get(ckey)
            if existing is None or category_rank[eff_cat] > category_rank[existing["requirement_category"]]:
                skill_records[ckey] = {
                    "original_mention": matched_text,
                    "normalized_name": canonical,
                    "requirement_category": eff_cat,
                    "source_evidence": seg,
                }

    # ESCO normalization via existing mapper
    if skill_records:
        mapped = map_skills_to_complete_esco(
            [{"skill": v["normalized_name"], **v} for v in skill_records.values()],
            taxonomy=resolved_tax,
        )
        for item in mapped:
            m_type = item.get("ESCO_Mapping_Type", "unmapped")
            if m_type == "exact_preferred":
                method = "esco_preferred"
            elif m_type == "alternative_label":
                method = "esco_alternative"
            elif item["original_mention"].casefold() in JD_SKILL_SYNONYMS:
                method = "curated_synonym"
            else:
                method = "unmapped"

            entry = {
                "original_mention": item["original_mention"],
                "normalized_name": item["normalized_name"],
                "esco_skill_uri": item.get("ESCO_Skill_Id") or None,
                "esco_skill_name": item.get("ESCO_Skill_Name") or None,
                "requirement_category": item["requirement_category"],
                "source_evidence": item["source_evidence"],
                "mapping_method": method,
            }
            cat = entry["requirement_category"]
            if cat == "required":
                out["required_skills"].append(entry)
            elif cat == "preferred":
                out["preferred_skills"].append(entry)
            else:
                out["unclassified_skills"].append(entry)

    out["alternative_requirement_groups"] = alt_groups
    out["experience_requirements"] = {
        "min_years": min(min_years_list) if min_years_list else None,
        "max_years": max(max_years_list) if max_years_list else None,
        "raw_mentions": list(dict.fromkeys(raw_exp_mentions)),
        "skill_specific": skill_specific_exp,
        "negated_mentions": list(dict.fromkeys(negated_exp_mentions)),
    }
    if edu_levels_found:
        # Highest degree level mentioned (lowest index in _DEGREE_LEVELS is PhD, highest is Associate;
        # use the minimum requirement if multiple like "Bachelor's or Master's")
        min_req_idx = max(idx for idx, _ in edu_levels_found)
        min_level = _DEGREE_LEVELS[min_req_idx][0]
    else:
        min_level = None

    out["education_requirements"] = {
        "minimum_level": min_level,
        "fields_of_study": edu_fields,
        "raw_mentions": list(dict.fromkeys(edu_raw_mentions)),
        "is_required": edu_is_required,
    }

    if not any(
        [
            out["required_skills"],
            out["preferred_skills"],
            out["unclassified_skills"],
            out["responsibilities"],
            out["experience_requirements"]["raw_mentions"],
        ]
    ):
        out["extraction_status"] = "partial"
        out["extraction_warnings"].append("No structured skills or requirements were detected in the job description.")

    return out
