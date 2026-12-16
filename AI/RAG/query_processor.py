"""Optional, bounded ESCO-based query normalization and expansion for RAG retrieval."""

from __future__ import annotations

from typing import Any

from AI.Job_Description_Processing.requirement_extractor import (
    CURATED_TECH_SKILLS,
    JD_SKILL_SYNONYMS,
)
from AI.Skill_Extraction.esco_taxonomy import get_esco_taxonomy
from AI.Skill_Extraction.skill_extractor import get_skill_matcher

# Verified technical alias expansions (directional, non-prerequisite)
_VERIFIED_QUERY_ALIASES: dict[str, tuple[str, ...]] = {
    "k8s": ("Kubernetes",),
    "kubernetes": ("container orchestration",),
    "docker": ("containerization",),
    "postgres": ("PostgreSQL",),
    "postgresql": ("SQL",),
    "golang": ("Go",),
    "ci/cd": ("continuous integration", "continuous deployment"),
    "c++": ("C++ programming",),
    "c#": ("C# programming",),
    ".net": (".NET framework",),
    "fastapi": ("Python REST API",),
    "pytest": ("Python unit testing",),
    "playwright": ("browser test automation",),
    "terraform": ("infrastructure as code",),
    "machine learning": ("supervised learning",),
    "cybersecurity": ("application security",),
}


def _build_query_skill_matcher() -> Any:
    vocab = list(dict.fromkeys(list(CURATED_TECH_SKILLS) + [".NET", "OWASP", "SQLite"]))
    return get_skill_matcher(vocab, synonyms=JD_SKILL_SYNONYMS)


def process_query(
    query: str,
    *,
    expand_esco: bool = False,
    max_related_per_skill: int = 2,
    max_total_expansions: int = 6,
    taxonomy: Any = None,
    graph: Any = None,
) -> dict[str, Any]:
    """Normalize query and optionally apply bounded ESCO/alias expansion."""
    if not isinstance(query, str):
        return {
            "original_query": query,
            "normalized_query": "",
            "expanded_query": "",
            "recognized_skills": [],
            "applied_expansions": [],
            "expand_esco": expand_esco,
        }

    normalized = " ".join(query.strip().split())
    if not normalized:
        return {
            "original_query": query,
            "normalized_query": "",
            "expanded_query": "",
            "recognized_skills": [],
            "applied_expansions": [],
            "expand_esco": expand_esco,
        }

    matcher = _build_query_skill_matcher()
    matches = matcher.find_in_text(normalized)
    recognized_skills = list(matches.keys())

    if not expand_esco or not recognized_skills:
        return {
            "original_query": query,
            "normalized_query": normalized,
            "expanded_query": normalized,
            "recognized_skills": recognized_skills,
            "applied_expansions": [],
            "expand_esco": expand_esco,
        }

    resolved_tax = taxonomy
    if resolved_tax is None:
        try:
            resolved_tax = get_esco_taxonomy()
        except Exception:
            resolved_tax = None

    applied_expansions: list[dict[str, str]] = []
    added_terms: list[str] = []
    seen_cf = {normalized.casefold()}
    for sk in recognized_skills:
        seen_cf.add(sk.casefold())

    def _add_term(skill: str, term: str, rel_type: str, source: str) -> bool:
        if len(added_terms) >= max_total_expansions:
            return False
        t = term.strip()
        if not t or t.casefold() in seen_cf or t.casefold() in normalized.casefold():
            return False
        # Guard against Java <-> JavaScript cross-contamination
        if skill.casefold() == "java" and "javascript" in t.casefold():
            return False
        if skill.casefold() == "javascript" and t.casefold() == "java":
            return False
        seen_cf.add(t.casefold())
        added_terms.append(t)
        applied_expansions.append(
            {
                "matched_skill": skill,
                "expansion_term": t,
                "relation_type": rel_type,
                "source": source,
            }
        )
        return True

    for skill in recognized_skills:
        if len(added_terms) >= max_total_expansions:
            break

        # 1. Verified curated aliases
        for alias in _VERIFIED_QUERY_ALIASES.get(skill.casefold(), ()):
            _add_term(skill, alias, "verified_alias", "curated_alias")

        # 2. ESCO taxonomy preferred label & bounded related skills
        if resolved_tax is not None:
            esco_skill = resolved_tax.find_skill(skill)
            if esco_skill is not None:
                _add_term(skill, esco_skill.preferred_label, "esco_preferred_label", "esco_taxonomy")

                related_added = 0
                if graph is not None:
                    try:
                        rels = graph.get_related_skills(esco_skill.concept_uri, max_results=max_related_per_skill)
                        for rel in rels:
                            if related_added >= max_related_per_skill:
                                break
                            lbl = str(rel.get("preferred_label") or rel.get("label") or "").strip()
                            if lbl and _add_term(skill, lbl, str(rel.get("relation_type") or "related"), "esco_graph"):
                                related_added += 1
                    except Exception:
                        pass
                else:
                    for rel in resolved_tax.skill_relations.get(esco_skill.concept_uri, []):
                        if related_added >= max_related_per_skill:
                            break
                        target_skill = resolved_tax.skills.get(rel.get("related_uri", ""))
                        if target_skill is not None:
                            if _add_term(
                                skill,
                                target_skill.preferred_label,
                                str(rel.get("relation_type") or "related"),
                                "esco_taxonomy",
                            ):
                                related_added += 1

    expanded_query = f"{normalized} {' '.join(added_terms)}".strip() if added_terms else normalized
    return {
        "original_query": query,
        "normalized_query": normalized,
        "expanded_query": expanded_query,
        "recognized_skills": recognized_skills,
        "applied_expansions": applied_expansions,
        "expand_esco": expand_esco,
    }
