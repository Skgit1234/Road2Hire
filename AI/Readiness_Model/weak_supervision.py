"""Experimental weak-supervision labelling utilities for Phase 7.

Generates transparent, evidence-grounded pseudo-labels strictly separated from
genuine human annotations. Models trained on these labels measure agreement
with weak-supervision rules, NOT validated human career-readiness accuracy.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

READINESS_CLASSES = ("Not Ready", "Developing", "Job Ready")


def _lf_skill_alignment(features: dict[str, Any]) -> str | None:
    """LF1: Skill alignment from required/overall coverage or exact+semantic fallback."""
    cov = features.get("essential_skill_coverage")
    if cov is None:
        cov = features.get("overall_skill_compatibility")
    if cov is not None:
        val = float(cov)
        if val >= 0.70:
            return "Job Ready"
        if val >= 0.30:
            return "Developing"
        return "Not Ready"

    exact_cnt = int(features.get("exact_match_count") or 0)
    sem_sim = float(features.get("semantic_similarity_score") or 0.0)
    if exact_cnt == 0 and sem_sim < 0.30:
        return "Not Ready"
    if exact_cnt >= 2:
        return "Developing"
    return None


def _lf_experience_alignment(features: dict[str, Any]) -> str | None:
    """LF2: Experience alignment from experience_gap or raw experience_years."""
    gap = features.get("experience_gap")
    if gap is not None:
        g = float(gap)
        if g >= 0.0:
            return "Job Ready"
        if g >= -2.0:
            return "Developing"
        return "Not Ready"

    yrs = features.get("experience_years")
    if yrs is not None:
        y = float(yrs)
        if y < 1.0:
            return "Not Ready"
        if y >= 3.0:
            return "Developing"
    return None


def _lf_domain_and_gaps(features: dict[str, Any]) -> str | None:
    """LF3: Domain match and missing essential skill count."""
    dom = int(features.get("domain_match") or 0)
    miss_req = int(features.get("missing_essential_count") or 0)
    exact_cnt = int(features.get("exact_match_count") or 0)

    if dom == 1 and miss_req == 0 and exact_cnt >= 2:
        return "Job Ready"
    if dom == 0 and miss_req >= 2:
        return "Not Ready"
    if dom == 1 and miss_req <= 1 and exact_cnt >= 1:
        return "Developing"
    return None


def apply_weak_supervision(
    feature_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Apply transparent majority-vote weak-supervision LFs, leaving ties unlabelled."""
    labelled_rows: list[dict[str, Any]] = []
    abstained_rows: list[dict[str, Any]] = []
    conflict_count = 0
    lf_firing_counts: Counter[str] = Counter()

    for row in feature_rows:
        feats = row.get("features") or {}
        votes_map = {
            "lf_skill_alignment": _lf_skill_alignment(feats),
            "lf_experience_alignment": _lf_experience_alignment(feats),
            "lf_domain_and_gaps": _lf_domain_and_gaps(feats),
        }
        active_votes = [v for v in votes_map.values() if v is not None]
        for k, v in votes_map.items():
            if v is not None:
                lf_firing_counts[k] += 1

        if not active_votes:
            abstained_rows.append({"pair_id": row.get("pair_id"), "reason": "no_lf_fired"})
            continue

        vote_counts = Counter(active_votes)
        if len(vote_counts) > 1:
            conflict_count += 1

        top_items = vote_counts.most_common()
        if len(top_items) > 1 and top_items[0][1] == top_items[1][1]:
            abstained_rows.append(
                {
                    "pair_id": row.get("pair_id"),
                    "reason": "unresolved_lf_tie",
                    "votes": votes_map,
                }
            )
            continue

        label = top_items[0][0]
        labelled_rows.append(
            {
                **row,
                "weak_readiness_label": label,
                "label_provenance": "experimental_weak_supervision",
                "lf_votes": votes_map,
            }
        )

    class_dist = dict(Counter(r["weak_readiness_label"] for r in labelled_rows))
    return {
        "label_provenance": "experimental_weak_supervision",
        "total_input_rows": len(feature_rows),
        "labelled_count": len(labelled_rows),
        "abstained_count": len(abstained_rows),
        "conflict_count": conflict_count,
        "lf_firing_counts": dict(lf_firing_counts),
        "class_distribution": class_dist,
        "circularity_warning": (
            "Weak-supervision LFs depend directly on essential_skill_coverage, "
            "overall_skill_compatibility, experience_gap, domain_match, and "
            "missing_essential_count. Validation metrics measure agreement with "
            "these heuristic rules, NOT independent human readiness accuracy."
        ),
        "labelled_rows": labelled_rows,
        "abstained_rows": abstained_rows,
    }
