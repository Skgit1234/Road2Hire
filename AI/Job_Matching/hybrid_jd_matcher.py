"""Phase 4 Hybrid Resume-JD Matching engine reusing Road2Hire AI/ML components."""

from __future__ import annotations

from typing import Any, Callable

from scipy.optimize import linear_sum_assignment

from AI.Job_Description_Processing.requirement_extractor import JD_SKILL_SYNONYMS
from AI.Job_Matching.matching_schema import (
    JOB_MATCHING_DISCLAIMER,
    build_empty_match_result,
)
from AI.Knowledge_Graph.esco_graph import ESCOKnowledgeGraph, get_esco_graph
from AI.Semantic_Matching.semantic_matcher import (
    KNOWN_DISTINCT_PAIRS,
    KNOWN_RELATED_PAIRS,
    PROVISIONAL_MATCH_THRESHOLD,
    PROVISIONAL_UNCERTAIN_THRESHOLD,
)
from AI.Skill_Extraction.skill_embeddings import (
    cosine_similarity,
    generate_skill_embeddings,
)
from AI.Skill_Gap.gap_scoring import (
    DEFAULT_ESSENTIAL_WEIGHT,
    DEFAULT_OPTIONAL_WEIGHT,
    EXACT_MATCH_CREDIT,
    GRAPH_BROADER_CREDIT,
    GRAPH_NARROWER_CREDIT,
    GRAPH_RELATED_CREDIT,
    SEMANTIC_CONFIRMED_CREDIT,
    SEMANTIC_PARTIAL_SCALE,
)


def _canonical_alias(name: str) -> str:
    cleaned = " ".join(str(name or "").strip().split())
    return JD_SKILL_SYNONYMS.get(cleaned.casefold(), cleaned)


def _extract_candidate_skills(candidate_profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize candidate skills from Profile, V2_Final, or lightweight dict inputs."""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(name: str, uri: str | None = None, emb: list[float] | None = None) -> None:
        s_name = _canonical_alias(name)
        if not s_name:
            return
        key = uri or s_name.casefold()
        if key in seen:
            return
        seen.add(key)
        items.append({"name": s_name, "uri": uri or None, "embedding": emb})

    # 1. Structured candidate profile skills list[dict | str]
    raw_skills = candidate_profile.get("skills")
    if isinstance(raw_skills, list):
        for entry in raw_skills:
            if isinstance(entry, dict):
                nm = (
                    entry.get("normalized_name")
                    or entry.get("ESCO_Skill_Name")
                    or entry.get("skill")
                    or entry.get("name")
                    or ""
                )
                uri = entry.get("esco_skill_uri") or entry.get("ESCO_Skill_Id") or entry.get("uri")
                emb = entry.get("embedding")
                _add(str(nm), str(uri) if uri else None, emb)
            elif isinstance(entry, str):
                _add(entry)
    elif isinstance(raw_skills, dict):
        for v in raw_skills.values():
            if isinstance(v, list):
                for entry in v:
                    if isinstance(entry, dict):
                        _add(str(entry.get("name") or entry.get("skill") or ""))
                    elif isinstance(entry, str):
                        _add(entry)

    # 2. V2_Final candidate schema fields (normalized_skills + esco_skill_ids + technical_tools)
    norm_list = candidate_profile.get("normalized_skills") or []
    uri_list = candidate_profile.get("esco_skill_ids") or []
    for idx, nm in enumerate(norm_list):
        uri = uri_list[idx] if idx < len(uri_list) else None
        _add(str(nm), str(uri) if uri else None)
    for extra in candidate_profile.get("unmapped_skills") or []:
        _add(str(extra))
    for tool in candidate_profile.get("technical_tools") or []:
        _add(str(tool))

    return items


def _default_embedder(labels: list[str]) -> dict[str, list[float]]:
    if not labels:
        return {}
    res = generate_skill_embeddings(labels)
    return {
        item["skill"].casefold(): item["embedding"]
        for item in res.get("skills", [])
        if item.get("embedding")
    }


class HybridJobMatcher:
    """Three-tier (Exact, ESCO Graph, Semantic) resume-to-JD matcher."""

    def __init__(
        self,
        *,
        graph: ESCOKnowledgeGraph | None = None,
        embedder: Callable[[list[str]], dict[str, list[float]]] | None = None,
        essential_weight: float = DEFAULT_ESSENTIAL_WEIGHT,
        optional_weight: float = DEFAULT_OPTIONAL_WEIGHT,
        match_threshold: float = PROVISIONAL_MATCH_THRESHOLD,
        uncertain_threshold: float = PROVISIONAL_UNCERTAIN_THRESHOLD,
    ) -> None:
        self._graph = graph
        self._embedder = embedder or _default_embedder
        self.essential_weight = essential_weight
        self.optional_weight = optional_weight
        self.match_threshold = match_threshold
        self.uncertain_threshold = uncertain_threshold

    @property
    def graph(self) -> ESCOKnowledgeGraph:
        if self._graph is None:
            self._graph = get_esco_graph()
        return self._graph

    def _graph_relation(self, c_uri: str | None, t_uri: str | None) -> tuple[str | None, float]:
        if not c_uri or not t_uri:
            return None, 0.0
        g = getattr(self.graph, "graph", None)
        if g is None or c_uri not in g or t_uri not in g:
            return None, 0.0

        def _extract_rels(edge_data: Any) -> set[str]:
            if not isinstance(edge_data, dict):
                return set()
            if "relation" in edge_data or "relation_type" in edge_data:
                rel = edge_data.get("relation") or edge_data.get("relation_type")
                return {str(rel)} if rel else set()
            return {
                str(d.get("relation") or d.get("relation_type"))
                for d in edge_data.values()
                if isinstance(d, dict) and (d.get("relation") or d.get("relation_type"))
            }

        best_rel: str | None = None
        best_credit = 0.0
        if g.has_edge(c_uri, t_uri):
            rel_names = _extract_rels(g.get_edge_data(c_uri, t_uri))
            if "broader_skill" in rel_names and GRAPH_NARROWER_CREDIT > best_credit:
                best_rel, best_credit = "candidate_narrower_than_target", GRAPH_NARROWER_CREDIT
            if ("related" in rel_names or "related_skill" in rel_names) and GRAPH_RELATED_CREDIT > best_credit:
                best_rel, best_credit = "related_skill", GRAPH_RELATED_CREDIT
            if "narrower_skill" in rel_names and GRAPH_BROADER_CREDIT > best_credit:
                best_rel, best_credit = "candidate_broader_than_target", GRAPH_BROADER_CREDIT
        if g.has_edge(t_uri, c_uri):
            rel_names = _extract_rels(g.get_edge_data(t_uri, c_uri))
            if "narrower_skill" in rel_names and GRAPH_NARROWER_CREDIT > best_credit:
                best_rel, best_credit = "candidate_narrower_than_target", GRAPH_NARROWER_CREDIT
            if ("related" in rel_names or "related_skill" in rel_names) and GRAPH_RELATED_CREDIT > best_credit:
                best_rel, best_credit = "related_skill", GRAPH_RELATED_CREDIT
            if "broader_skill" in rel_names and GRAPH_BROADER_CREDIT > best_credit:
                best_rel, best_credit = "candidate_broader_than_target", GRAPH_BROADER_CREDIT
        return best_rel, best_credit

    def _build_match_entry(
        self,
        *,
        cand: dict[str, Any],
        target_name: str,
        target_uri: str | None,
        category: str,
        tier: str,
        graph_rel: str | None,
        sim: float | None,
        credit: float,
        evidence: str,
    ) -> dict[str, Any]:
        return {
            "candidate_skill": cand["name"],
            "target_requirement": target_name,
            "esco_uri": target_uri or cand.get("uri"),
            "requirement_category": category,
            "matching_tier": tier,
            "graph_relationship": graph_rel,
            "semantic_similarity": round(float(sim), 4) if sim is not None else None,
            "assigned_credit": round(min(1.0, max(0.0, float(credit))), 4),
            "supporting_evidence": evidence,
        }

    def _match_target_list(
        self,
        cand_skills: list[dict[str, Any]],
        available_cands: set[int],
        targets: list[dict[str, Any]],
        category: str,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """Run 3-tier 1-to-1 matching for a list of target requirements in one category."""
        full_matches: list[dict[str, Any]] = []
        partial_matches: list[dict[str, Any]] = []
        unmatched_targets = list(targets)

        # Tier 1: Exact matching (URI equality or normalized/synonym label equality)
        still_unmatched: list[dict[str, Any]] = []
        for t in unmatched_targets:
            t_name = _canonical_alias(t.get("normalized_name") or t.get("original_mention") or "")
            t_uri = t.get("esco_skill_uri")
            matched_idx: int | None = None
            reason = ""
            for c_idx in sorted(available_cands):
                c = cand_skills[c_idx]
                if t_uri and c.get("uri") and t_uri == c["uri"]:
                    matched_idx = c_idx
                    reason = f"Exact ESCO URI match with {category} requirement '{t_name}'."
                    break
                if c["name"].casefold() == t_name.casefold():
                    matched_idx = c_idx
                    reason = f"Exact normalized skill match with {category} requirement '{t_name}'."
                    break
            if matched_idx is not None:
                c = cand_skills[matched_idx]
                available_cands.remove(matched_idx)
                full_matches.append(
                    self._build_match_entry(
                        cand=c,
                        target_name=t_name,
                        target_uri=t_uri,
                        category=category,
                        tier="exact",
                        graph_rel="exact_concept_match",
                        sim=1.0,
                        credit=EXACT_MATCH_CREDIT,
                        evidence=t.get("source_evidence") or reason,
                    )
                )
            else:
                still_unmatched.append({**t, "_canon": t_name})

        # Tier 2: ESCO Knowledge Graph matching (greedy descending credit 1-to-1)
        graph_candidates: list[tuple[float, int, int, str, dict[str, Any]]] = []
        for c_idx in sorted(available_cands):
            c = cand_skills[c_idx]
            if not c.get("uri"):
                continue
            for t_idx, t in enumerate(still_unmatched):
                rel, credit = self._graph_relation(c.get("uri"), t.get("esco_skill_uri"))
                if rel and credit > 0.0:
                    graph_candidates.append((credit, c_idx, t_idx, rel, t))
        graph_candidates.sort(key=lambda x: (-x[0], x[1], x[2]))

        matched_t_indices: set[int] = set()
        for credit, c_idx, t_idx, rel, t in graph_candidates:
            if c_idx not in available_cands or t_idx in matched_t_indices:
                continue
            c = cand_skills[c_idx]
            available_cands.remove(c_idx)
            matched_t_indices.add(t_idx)
            partial_matches.append(
                self._build_match_entry(
                    cand=c,
                    target_name=t["_canon"],
                    target_uri=t.get("esco_skill_uri"),
                    category=category,
                    tier="graph",
                    graph_rel=rel,
                    sim=None,
                    credit=credit,
                    evidence=t.get("source_evidence")
                    or f"ESCO graph '{rel}' between '{c['name']}' and '{t['_canon']}'.",
                )
            )

        remaining_targets = [t for i, t in enumerate(still_unmatched) if i not in matched_t_indices]

        # Tier 3: Semantic similarity matching (Hungarian 1-to-1)
        remaining_c_indices = sorted(available_cands)
        missing_targets: list[dict[str, Any]] = []
        if remaining_c_indices and remaining_targets:
            c_labels_needed = [
                cand_skills[i]["name"]
                for i in remaining_c_indices
                if not cand_skills[i].get("embedding")
            ]
            t_labels = [t["_canon"] for t in remaining_targets]
            embed_map = self._embedder(list(dict.fromkeys(c_labels_needed + t_labels)))

            sim_matrix = [[0.0] * len(remaining_targets) for _ in range(len(remaining_c_indices))]
            for r_i, c_idx in enumerate(remaining_c_indices):
                c = cand_skills[c_idx]
                c_vec = c.get("embedding") or embed_map.get(c["name"].casefold())
                if not c_vec:
                    continue
                for c_j, t in enumerate(remaining_targets):
                    t_name = t["_canon"]
                    t_vec = embed_map.get(t_name.casefold())
                    if not t_vec:
                        continue
                    pair_key = frozenset({c["name"].casefold(), t_name.casefold()})
                    if pair_key in KNOWN_DISTINCT_PAIRS:
                        sim_matrix[r_i][c_j] = 0.0
                        continue
                    try:
                        sim = cosine_similarity(c_vec, t_vec)
                    except Exception:
                        sim = 0.0
                    sim_matrix[r_i][c_j] = max(0.0, float(sim))

            cost = [[1.0 - sim_matrix[r][c] for c in range(len(remaining_targets))] for r in range(len(remaining_c_indices))]
            row_ind, col_ind = linear_sum_assignment(cost)
            assigned_t: set[int] = set()
            for r_i, c_j in zip(row_ind, col_ind):
                sim = sim_matrix[r_i][c_j]
                c_idx = remaining_c_indices[r_i]
                t = remaining_targets[c_j]
                c = cand_skills[c_idx]
                t_name = t["_canon"]
                pair_key = frozenset({c["name"].casefold(), t_name.casefold()})

                if pair_key in KNOWN_RELATED_PAIRS and sim >= self.uncertain_threshold:
                    credit = round(SEMANTIC_PARTIAL_SCALE * sim, 4)
                    available_cands.remove(c_idx)
                    assigned_t.add(c_j)
                    partial_matches.append(
                        self._build_match_entry(
                            cand=c,
                            target_name=t_name,
                            target_uri=t.get("esco_skill_uri"),
                            category=category,
                            tier="semantic",
                            graph_rel="semantic_related",
                            sim=sim,
                            credit=credit,
                            evidence=f"Related domain pair ({sim:.2f} similarity): {KNOWN_RELATED_PAIRS[pair_key]}",
                        )
                    )
                elif pair_key not in KNOWN_RELATED_PAIRS and sim >= self.match_threshold:
                    available_cands.remove(c_idx)
                    assigned_t.add(c_j)
                    full_matches.append(
                        self._build_match_entry(
                            cand=c,
                            target_name=t_name,
                            target_uri=t.get("esco_skill_uri"),
                            category=category,
                            tier="semantic",
                            graph_rel=None,
                            sim=sim,
                            credit=SEMANTIC_CONFIRMED_CREDIT,
                            evidence=t.get("source_evidence")
                            or f"Confirmed semantic match ({sim:.2f} similarity) with '{t_name}'.",
                        )
                    )
                elif sim >= self.uncertain_threshold:
                    credit = round(SEMANTIC_PARTIAL_SCALE * sim, 4)
                    available_cands.remove(c_idx)
                    assigned_t.add(c_j)
                    partial_matches.append(
                        self._build_match_entry(
                            cand=c,
                            target_name=t_name,
                            target_uri=t.get("esco_skill_uri"),
                            category=category,
                            tier="semantic",
                            graph_rel="semantic_related",
                            sim=sim,
                            credit=credit,
                            evidence=t.get("source_evidence")
                            or f"Partial semantic match ({sim:.2f} similarity) with '{t_name}'.",
                        )
                    )

            for idx, t in enumerate(remaining_targets):
                if idx not in assigned_t:
                    missing_targets.append(t)
        else:
            missing_targets = remaining_targets

        return full_matches, partial_matches, missing_targets

    def match(
        self,
        candidate_profile: dict[str, Any],
        job_requirements: dict[str, Any],
    ) -> dict[str, Any]:
        """Match extracted candidate profile against structured Phase 3 JD requirements."""
        if not isinstance(candidate_profile, dict) or not isinstance(job_requirements, dict):
            return build_empty_match_result(
                warnings=["Invalid input: candidate_profile and job_requirements must be dicts."]
            )

        cand_id = candidate_profile.get("candidate_id")
        job_id = job_requirements.get("job_id")
        job_title = job_requirements.get("job_title")

        res = build_empty_match_result(
            candidate_id=str(cand_id) if cand_id is not None else None,
            job_id=str(job_id) if job_id is not None else None,
            job_title=str(job_title) if job_title is not None else None,
        )
        warnings = res["matching_warnings"]

        cand_skills = _extract_candidate_skills(candidate_profile)
        if not cand_skills:
            warnings.append("Candidate profile contains no extracted skills.")

        available_cands = set(range(len(cand_skills)))

        # Build lookup of skill metadata from JD so alt group options preserve ESCO URIs if present
        jd_skill_meta: dict[str, dict[str, Any]] = {}
        for bucket in ("required_skills", "preferred_skills", "unclassified_skills"):
            for s in job_requirements.get(bucket) or []:
                nm = _canonical_alias(s.get("normalized_name") or s.get("original_mention") or "")
                if nm and nm.casefold() not in jd_skill_meta:
                    jd_skill_meta[nm.casefold()] = s

        alt_groups_raw = job_requirements.get("alternative_requirement_groups") or []
        alt_option_names_by_cat: dict[str, set[str]] = {"required": set(), "preferred": set(), "unclassified": set()}
        req_unit_credits: list[float] = []
        pref_unit_credits: list[float] = []

        # 1. Evaluate alternative requirement groups (each group counts as 1 requirement unit)
        for grp in alt_groups_raw:
            options = [str(o) for o in (grp.get("options") or []) if str(o).strip()]
            if not options:
                continue
            cat = grp.get("requirement_category") or "unclassified"
            if cat not in alt_option_names_by_cat:
                cat = "unclassified"
            for o in options:
                alt_option_names_by_cat[cat].add(_canonical_alias(o).casefold())

            # Evaluate each option non-destructively first to find best winning candidate skill
            best_score = -1.0
            best_entry: dict[str, Any] | None = None
            best_cand_idx: int | None = None
            for opt in options:
                opt_canon = _canonical_alias(opt)
                meta = jd_skill_meta.get(opt_canon.casefold(), {})
                target_stub = {
                    "normalized_name": opt_canon,
                    "esco_skill_uri": meta.get("esco_skill_uri"),
                    "source_evidence": grp.get("source_evidence") or meta.get("source_evidence"),
                }
                temp_avail = set(available_cands)
                full_m, part_m, _ = self._match_target_list(cand_skills, temp_avail, [target_stub], cat)
                cand_consumed = available_cands - temp_avail
                entry = (full_m + part_m)[0] if (full_m or part_m) else None
                if entry and entry["assigned_credit"] > best_score:
                    best_score = entry["assigned_credit"]
                    best_entry = entry
                    best_cand_idx = next(iter(cand_consumed)) if cand_consumed else None

            if best_entry is not None and best_cand_idx is not None:
                available_cands.remove(best_cand_idx)
                if best_entry["assigned_credit"] >= 1.0:
                    res["matched_skills"].append(best_entry)
                else:
                    res["partial_matches"].append(best_entry)
                credit_val = best_entry["assigned_credit"]
            else:
                credit_val = 0.0
                if cat == "required":
                    res["missing_required_skills"].append(
                        {
                            "requirement": " OR ".join(options),
                            "esco_uri": None,
                            "is_alternative_group": True,
                            "options": options,
                            "source_evidence": grp.get("source_evidence") or "",
                        }
                    )
                elif cat == "preferred":
                    res["missing_preferred_skills"].append(
                        {
                            "requirement": " OR ".join(options),
                            "esco_uri": None,
                            "is_alternative_group": True,
                            "options": options,
                            "source_evidence": grp.get("source_evidence") or "",
                        }
                    )

            res["alternative_group_results"].append(
                {
                    "options": options,
                    "requirement_category": cat,
                    "satisfied": credit_val > 0.0,
                    "assigned_credit": credit_val,
                    "best_match": best_entry,
                    "source_evidence": grp.get("source_evidence") or "",
                }
            )
            if cat == "required":
                req_unit_credits.append(credit_val)
            elif cat == "preferred":
                pref_unit_credits.append(credit_val)

        # Deduplicate standalone skills against alt groups of the same/higher precedence
        # without letting preferred/unclassified alt groups remove required skills.
        seen_targets: set[str] = set(alt_option_names_by_cat["required"])

        def _filter_standalone(raw_list: list[dict[str, Any]], extra_exclude: set[str] | None = None) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            excluded = seen_targets | (extra_exclude or set())
            for s in raw_list:
                nm = _canonical_alias(s.get("normalized_name") or s.get("original_mention") or "")
                if not nm or nm.casefold() in excluded:
                    continue
                seen_targets.add(nm.casefold())
                excluded.add(nm.casefold())
                out.append(s)
            return out

        req_targets = _filter_standalone(job_requirements.get("required_skills") or [])
        pref_targets = _filter_standalone(
            job_requirements.get("preferred_skills") or [],
            extra_exclude=alt_option_names_by_cat["preferred"],
        )
        uncl_targets = _filter_standalone(
            job_requirements.get("unclassified_skills") or [],
            extra_exclude=alt_option_names_by_cat["unclassified"],
        )

        # 2. Required skills
        req_full, req_part, req_miss = self._match_target_list(
            cand_skills, available_cands, req_targets, "required"
        )
        res["matched_skills"].extend(req_full)
        res["partial_matches"].extend(req_part)
        for m in req_full:
            req_unit_credits.append(m["assigned_credit"])
        for m in req_part:
            req_unit_credits.append(m["assigned_credit"])
        for m in req_miss:
            req_unit_credits.append(0.0)
            res["missing_required_skills"].append(
                {
                    "requirement": _canonical_alias(m.get("normalized_name") or m.get("original_mention") or ""),
                    "esco_uri": m.get("esco_skill_uri"),
                    "is_alternative_group": False,
                    "source_evidence": m.get("source_evidence") or "",
                }
            )

        # 3. Preferred skills
        pref_full, pref_part, pref_miss = self._match_target_list(
            cand_skills, available_cands, pref_targets, "preferred"
        )
        res["matched_skills"].extend(pref_full)
        res["partial_matches"].extend(pref_part)
        for m in pref_full:
            pref_unit_credits.append(m["assigned_credit"])
        for m in pref_part:
            pref_unit_credits.append(m["assigned_credit"])
        for m in pref_miss:
            pref_unit_credits.append(0.0)
            res["missing_preferred_skills"].append(
                {
                    "requirement": _canonical_alias(m.get("normalized_name") or m.get("original_mention") or ""),
                    "esco_uri": m.get("esco_skill_uri"),
                    "is_alternative_group": False,
                    "source_evidence": m.get("source_evidence") or "",
                }
            )

        # 4. Unclassified skills (never folded into required/preferred coverage)
        uncl_full, uncl_part, _ = self._match_target_list(
            cand_skills, available_cands, uncl_targets, "unclassified"
        )
        res["unclassified_skill_matches"].extend(uncl_full + uncl_part)

        # 5. Scoring (75% required / 25% preferred when both exist; single category if only one exists; null if neither)
        req_cov = round(sum(req_unit_credits) / len(req_unit_credits), 4) if req_unit_credits else None
        pref_cov = round(sum(pref_unit_credits) / len(pref_unit_credits), 4) if pref_unit_credits else None

        if req_cov is not None and pref_cov is not None:
            w_sum = self.essential_weight + self.optional_weight
            w_req = self.essential_weight / w_sum if w_sum > 0 else DEFAULT_ESSENTIAL_WEIGHT
            w_pref = self.optional_weight / w_sum if w_sum > 0 else DEFAULT_OPTIONAL_WEIGHT
            overall = round(min(1.0, max(0.0, w_req * req_cov + w_pref * pref_cov)), 4)
            weights_used = {"required": round(w_req, 4), "preferred": round(w_pref, 4)}
        elif req_cov is not None:
            overall = round(min(1.0, max(0.0, req_cov)), 4)
            weights_used = {"required": 1.0, "preferred": 0.0}
        elif pref_cov is not None:
            overall = round(min(1.0, max(0.0, pref_cov)), 4)
            weights_used = {"required": 0.0, "preferred": 1.0}
            warnings.append(
                "No required skills were extracted; overall_skill_compatibility reflects preferred skills only."
            )
        else:
            overall = None
            weights_used = {"required": 0.0, "preferred": 0.0}
            warnings.append(
                "Insufficient job requirements: no required or preferred skills available to compute compatibility."
            )

        res["required_coverage"] = req_cov
        res["preferred_coverage"] = pref_cov
        res["overall_skill_compatibility"] = overall

        all_matched = res["matched_skills"] + res["partial_matches"]
        res["matching_summary"] = {
            "total_required_units": len(req_unit_credits),
            "total_preferred_units": len(pref_unit_credits),
            "total_unclassified_skills": len(uncl_targets),
            "matched_count": len(res["matched_skills"]),
            "partial_count": len(res["partial_matches"]),
            "missing_required_count": len(res["missing_required_skills"]),
            "missing_preferred_count": len(res["missing_preferred_skills"]),
            "scoring_weights": weights_used,
            "tier_breakdown": {
                "exact": sum(1 for m in all_matched if m["matching_tier"] == "exact"),
                "graph": sum(1 for m in all_matched if m["matching_tier"] == "graph"),
                "semantic": sum(1 for m in all_matched if m["matching_tier"] == "semantic"),
            },
            "non_skill_requirements_for_phase5": {
                "experience_requirements": job_requirements.get("experience_requirements"),
                "education_requirements": job_requirements.get("education_requirements"),
                "certifications": job_requirements.get("certifications"),
            },
            "disclaimer": JOB_MATCHING_DISCLAIMER,
        }
        return res


def match_resume_to_job(
    candidate_profile: dict[str, Any],
    job_requirements: dict[str, Any],
    *,
    matcher: HybridJobMatcher | None = None,
) -> dict[str, Any]:
    """Public Phase 4 entry point for hybrid resume-to-JD matching."""
    engine = matcher if matcher is not None else HybridJobMatcher()
    return engine.match(candidate_profile, job_requirements)
