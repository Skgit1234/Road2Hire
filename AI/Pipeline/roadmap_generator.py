"""Personalized Learning Roadmap Generator (Road2Hire).

Constructs a structured, prioritized 4-phase learning roadmap tailored to
candidate skill gaps identified against canonical ESCO occupation requirements.
"""

from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any

from AI.Pipeline.pipeline_schema import LearningRoadmap, RoadmapItem, RoadmapPhase

logger = logging.getLogger(__name__)

ROADMAP_DISCLAIMERS = [
    "This learning roadmap is generated algorithmically from candidate resume evidence against the ESCO occupational framework.",
    "Completion of recommended learning items builds domain competency but does not guarantee employment, interviews, or certified Job Ready status.",
    "Estimated durations are guidelines for deliberate practice and may vary depending on individual background and prior experience.",
    "Suggested activities and projects are illustrative portfolio scenarios; no specific commercial course or provider is endorsed.",
]


class RoadmapGenerator:
    """Generates a structured, prioritized 4-phase learning roadmap from skill gap results."""

    def __init__(self, taxonomy: Any = None) -> None:
        self.taxonomy = taxonomy

    def generate_roadmap(
        self,
        gap_report: dict[str, Any],
        target_occupation_title: str,
        target_occupation_uri: str,
        max_items_per_phase: int = 5,
    ) -> LearningRoadmap:
        """Construct the 4-phase personalized learning roadmap.

        Parameters
        ----------
        gap_report:
            SkillGapReport dictionary produced by `Road2HireModel.detect_skill_gap()`.
        target_occupation_title:
            Resolved title of the target occupation.
        target_occupation_uri:
            ESCO URI of the target occupation.
        max_items_per_phase:
            Maximum recommended learning items per phase to keep learning actionable.

        Returns
        -------
        LearningRoadmap
            Complete structured learning roadmap.
        """
        missing_essential = gap_report.get("missing_essential_skills", [])
        partially_matched = gap_report.get("partially_matched_skills", [])
        missing_optional = gap_report.get("missing_optional_skills", [])

        seen_uris: set[str] = set()
        seen_names: set[str] = set()

        # Phase 1: Foundational Skills & Core Knowledge
        # Group missing essential skills that are classified as 'knowledge' or have broader relationships
        p1_candidates = []
        p2_candidates = []

        for item in missing_essential:
            s_name = item.get("skill_label") or item.get("skill_name") or ""
            s_uri = item.get("skill_uri") or ""
            s_type = item.get("skill_type") or ""

            if not s_name or s_name.casefold() in seen_names:
                continue

            if s_type == "knowledge":
                p1_candidates.append(item)
            else:
                p2_candidates.append(item)

        # If few knowledge items exist, take the first 2-3 essential skills as foundational
        if len(p1_candidates) < 2 and len(p2_candidates) > 3:
            p1_candidates.extend(p2_candidates[:2])
            p2_candidates = p2_candidates[2:]

        # Phase 1 Items
        p1_items: list[RoadmapItem] = []
        for raw in p1_candidates[:max_items_per_phase]:
            s_name = raw.get("skill_label") or raw.get("skill_name") or ""
            s_uri = raw.get("skill_uri") or ""
            seen_names.add(s_name.casefold())
            if s_uri:
                seen_uris.add(s_uri)

            p1_items.append(self._build_roadmap_item(
                skill_name=s_name,
                esco_uri=s_uri,
                status="missing_essential",
                priority="Critical",
                target_occupation=target_occupation_title,
                phase_type="foundational",
            ))

        # Phase 2: Core Technical Competencies (Remaining Missing Essential Skills)
        p2_items: list[RoadmapItem] = []
        for raw in p2_candidates[:max_items_per_phase]:
            s_name = raw.get("skill_label") or raw.get("skill_name") or ""
            s_uri = raw.get("skill_uri") or ""
            if s_name.casefold() in seen_names:
                continue
            seen_names.add(s_name.casefold())
            if s_uri:
                seen_uris.add(s_uri)

            p2_items.append(self._build_roadmap_item(
                skill_name=s_name,
                esco_uri=s_uri,
                status="missing_essential",
                priority="Critical",
                target_occupation=target_occupation_title,
                phase_type="core_technical",
            ))

        # Phase 3: Practical Application & Projects (Partially Matched Skills to Deepen)
        p3_items: list[RoadmapItem] = []
        for raw in partially_matched[:max_items_per_phase]:
            s_name = (
                raw.get("target_skill")
                or raw.get("occupation_skill")
                or raw.get("candidate_skill")
                or ""
            )
            s_uri = raw.get("target_uri") or raw.get("skill_uri") or ""
            if not s_name or s_name.casefold() in seen_names:
                continue
            seen_names.add(s_name.casefold())
            if s_uri:
                seen_uris.add(s_uri)

            p3_items.append(self._build_roadmap_item(
                skill_name=s_name,
                esco_uri=s_uri,
                status="partially_matched_essential",
                priority="High",
                target_occupation=target_occupation_title,
                phase_type="practical_deepening",
                sim_score=raw.get("similarity_score", 0.0),
            ))

        # Phase 4: Advanced Specialization & Optional Skills
        p4_items: list[RoadmapItem] = []
        for raw in missing_optional[:max_items_per_phase]:
            s_name = raw.get("skill_label") or raw.get("skill_name") or ""
            s_uri = raw.get("skill_uri") or ""
            if not s_name or s_name.casefold() in seen_names:
                continue
            seen_names.add(s_name.casefold())
            if s_uri:
                seen_uris.add(s_uri)

            p4_items.append(self._build_roadmap_item(
                skill_name=s_name,
                esco_uri=s_uri,
                status="missing_optional",
                priority="Medium",
                target_occupation=target_occupation_title,
                phase_type="advanced_optional",
            ))

        # Assemble Phases
        phases = [
            RoadmapPhase(
                phase_number=1,
                phase_name="Phase 1: Foundational Competencies & Core Knowledge",
                description=(
                    "Establish essential theoretical principles, standards, and conceptual foundations "
                    f"required for the {target_occupation_title} occupation."
                ),
                estimated_weeks="2 – 4 Weeks",
                items=p1_items,
            ),
            RoadmapPhase(
                phase_number=2,
                phase_name="Phase 2: Core Technical Implementation Skills",
                description=(
                    "Acquire practical engineering tools, workflows, and core techniques directly "
                    f"mandated by {target_occupation_title} industry requisitions."
                ),
                estimated_weeks="4 – 8 Weeks",
                items=p2_items,
            ),
            RoadmapPhase(
                phase_number=3,
                phase_name="Phase 3: Applied Systems & Portfolio Project Execution",
                description=(
                    "Bridge partially demonstrated skills into verified hands-on production capability "
                    "through end-to-end applied projects."
                ),
                estimated_weeks="4 – 6 Weeks",
                items=p3_items,
            ),
            RoadmapPhase(
                phase_number=4,
                phase_name="Phase 4: Advanced Specialization & Optional Capabilities",
                description=(
                    "Expand professional differentiation through specialized optional technologies "
                    "and enterprise architecture patterns."
                ),
                estimated_weeks="2 – 4 Weeks",
                items=p4_items,
            ),
        ]

        total_skills = sum(len(p.items) for p in phases)
        estimated_weeks = (
            "0 Weeks (Candidate profile fulfills all target occupation requirements)"
            if total_skills == 0
            else "12 – 22 Weeks"
        )

        return LearningRoadmap(
            target_occupation_title=target_occupation_title,
            target_occupation_uri=target_occupation_uri,
            total_roadmap_skills=total_skills,
            total_estimated_weeks=estimated_weeks,
            phases=phases,
            disclaimers=ROADMAP_DISCLAIMERS,
        )

    def _build_roadmap_item(
        self,
        skill_name: str,
        esco_uri: str | None,
        status: str,
        priority: str,
        target_occupation: str,
        phase_type: str,
        sim_score: float = 0.0,
    ) -> RoadmapItem:
        """Construct detailed learning metadata for a single skill item."""
        prerequisites: list[str] = []
        if self.taxonomy and esco_uri:
            try:
                broader = self.taxonomy.get_broader_skills(esco_uri)
                prerequisites = [b.preferred_label for b in broader[:2]]
            except Exception:
                prerequisites = []

        if phase_type == "foundational":
            duration = "1 – 2 Weeks"
            rationale = (
                f"Essential prerequisite knowledge for '{target_occupation}' to ensure sound architectural "
                "reasoning and standard compliance."
            )
            outcome = f"Explain core concepts, lifecycle principles, and standard methodologies for {skill_name}."
            activities = [
                f"Study standard technical documentation, RFCs, and architecture patterns for {skill_name}.",
                f"Diagram system architecture and data flows reflecting {skill_name} best practices.",
            ]
            project = (
                f"Author a design document or comprehensive technical specification integrating {skill_name}."
            )
            criteria = f"Pass conceptual self-assessments and articulate operational trade-offs for {skill_name}."

        elif phase_type == "core_technical":
            duration = "2 – 3 Weeks"
            rationale = (
                f"Mandatory technical skill for '{target_occupation}'. Industry requisitions demand "
                "hands-on implementation fluency."
            )
            outcome = f"Build, test, and deploy functional modules implementing {skill_name} in production."
            activities = [
                f"Implement hands-on laboratory exercises and pipelines utilizing {skill_name}.",
                f"Write unit and integration test suites validating edge-case behavior for {skill_name}.",
            ]
            project = (
                f"Develop an end-to-end functional pipeline or service incorporating {skill_name} with automated CI/CD."
            )
            criteria = f"Deliver documented, working code with >80% test coverage implementing {skill_name}."

        elif phase_type == "practical_deepening":
            duration = "1 – 2 Weeks"
            rationale = (
                f"Candidate exhibits related background ({sim_score:.0%} similarity), but direct "
                f"canonical evidence for '{skill_name}' is incomplete."
            )
            outcome = f"Demonstrate production-grade application of {skill_name} bridging previous experience."
            activities = [
                f"Refactor existing code or projects to use standardized {skill_name} interfaces.",
                f"Profile performance bottlenecks and apply optimization techniques for {skill_name}.",
            ]
            project = (
                f"Integrate {skill_name} into an existing portfolio project and document performance metrics."
            )
            criteria = "Demonstrate public code repository commit or portfolio case study showcasing practical mastery."

        else:  # advanced_optional
            duration = "1 – 2 Weeks"
            rationale = (
                f"Optional specialization skill for '{target_occupation}' that distinguishes high-tier candidates."
            )
            outcome = f"Integrate advanced patterns, cloud tooling, or extensions for {skill_name}."
            activities = [
                f"Explore enterprise configurations, scalability patterns, and extensions of {skill_name}.",
                f"Review open-source production implementations utilizing {skill_name}.",
            ]
            project = (
                f"Implement a proof-of-concept demonstrating advanced capabilities of {skill_name}."
            )
            criteria = "Successfully execute a proof-of-concept and document enterprise deployment patterns."

        resource_categories = [
            {
                "category": "Official Documentation & Standards",
                "recommended_search": f"{skill_name} official documentation architecture guide",
            },
            {
                "category": "Hands-on Practice & Sandboxes",
                "recommended_search": f"{skill_name} tutorial open source project examples",
            },
            {
                "category": "Industry Best Practices",
                "recommended_search": f"{skill_name} production best practices enterprise deployment",
            },
        ]

        return RoadmapItem(
            skill_name=skill_name,
            esco_uri=esco_uri or None,
            current_status=status,  # type: ignore
            priority=priority,      # type: ignore
            importance_rationale=rationale,
            learning_outcome=outcome,
            suggested_activities=activities,
            practical_project=project,
            estimated_duration_weeks=duration,
            prerequisites=prerequisites,
            completion_criteria=criteria,
            resource_categories=resource_categories,
        )

    @staticmethod
    def _load_resource_catalog(resources_path: Path | None = None) -> dict[str, list[dict[str, Any]]]:
        """Load existing learning resource catalog grouped by normalized skill name."""
        default_path = (
            Path(__file__).resolve().parents[2]
            / "Datasets"
            / "Learning_Resources"
            / "Processed"
            / "Learning_Resources.csv"
        )
        path = resources_path or default_path
        catalog: dict[str, list[dict[str, Any]]] = {}
        if not path.exists():
            return catalog
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                sk = str(row.get("Skill_Name") or "").strip()
                title = str(row.get("Course_Title") or "").strip()
                url = str(row.get("Course_URL") or "").strip()
                if not sk or not title:
                    continue
                catalog.setdefault(sk.casefold(), []).append(
                    {
                        "resource_id": str(row.get("Resource_Id") or ""),
                        "title": title,
                        "provider": str(row.get("Provider") or ""),
                        "difficulty": str(row.get("Difficulty") or ""),
                        "duration_hours": str(row.get("Duration_Hours") or ""),
                        "url": url or None,
                        "verification_status": "unverified_offline",
                    }
                )
        return catalog

    def generate_job_roadmap(
        self,
        matching_result: dict[str, Any],
        job_requirements: dict[str, Any],
        *,
        max_items_per_stage: int = 5,
        resources_path: Path | None = None,
    ) -> dict[str, Any]:
        """Generate a prioritized, job-specific learning roadmap from Phase 3 & Phase 4 outputs."""
        job_id = job_requirements.get("job_id") or matching_result.get("job_id")
        job_title = job_requirements.get("job_title") or matching_result.get("job_title") or "Target Role"
        domain = job_requirements.get("domain") or "other"
        catalog = self._load_resource_catalog(resources_path)

        missing_req = sorted(
            list(matching_result.get("missing_required_skills") or []),
            key=lambda x: str(x.get("requirement") or ""),
        )
        partial = sorted(
            list(matching_result.get("partial_matches") or []),
            key=lambda x: (-float(x.get("assigned_credit") or 0.0), str(x.get("target_requirement") or "")),
        )
        missing_pref = sorted(
            list(matching_result.get("missing_preferred_skills") or []),
            key=lambda x: str(x.get("requirement") or ""),
        )

        def _build_jd_item(
            skill_name: str,
            esco_uri: str | None,
            status: str,
            priority: str,
            phase_type: str,
            evidence: str = "",
            sim_score: float = 0.0,
        ) -> dict[str, Any]:
            item = self._build_roadmap_item(
                skill_name=skill_name,
                esco_uri=esco_uri or "",
                status=status,
                priority=priority,
                target_occupation=job_title,
                phase_type=phase_type,
                sim_score=sim_score,
            )
            matched_res = catalog.get(skill_name.casefold(), [])[:3]
            if hasattr(item, "model_dump"):
                item_dict = item.model_dump()
            elif hasattr(item, "to_dict"):
                item_dict = item.to_dict()
            else:
                from dataclasses import asdict, is_dataclass
                item_dict = asdict(item) if is_dataclass(item) else dict(item)
            return {
                **item_dict,
                "learning_resources": matched_res,
                "has_verified_resources": False,
                "source_evidence": evidence,
            }

        stages: list[dict[str, Any]] = []
        seen: set[str] = set()

        # Stage 1: Critical Required Skill Gaps
        s1_items: list[dict[str, Any]] = []
        for req in missing_req:
            nm = str(req.get("requirement") or "").strip()
            if not nm or nm.casefold() in seen:
                continue
            seen.add(nm.casefold())
            s1_items.append(
                _build_jd_item(
                    nm,
                    req.get("esco_uri"),
                    "missing",
                    "essential_core",
                    "core_essential",
                    str(req.get("source_evidence") or ""),
                )
            )
            if len(s1_items) >= max_items_per_stage:
                break
        if s1_items:
            stages.append(
                {
                    "stage_number": 1,
                    "title": f"Stage 1: Critical Required Skills for {job_title}",
                    "objective": "Close mandatory JD skill gaps before applying.",
                    "items": s1_items,
                }
            )

        # Stage 2: Partial & ESCO-Related Skill Strengthening
        s2_items: list[dict[str, Any]] = []
        for pm in partial:
            nm = str(pm.get("target_requirement") or "").strip()
            if not nm or nm.casefold() in seen:
                continue
            seen.add(nm.casefold())
            rel = pm.get("graph_relationship") or "partial_semantic_alignment"
            ev = f"Candidate '{pm.get('candidate_skill')}' -> '{nm}' ({rel}, credit={pm.get('assigned_credit')})"
            s2_items.append(
                _build_jd_item(
                    nm,
                    pm.get("esco_uri"),
                    "partial",
                    "partial_gap_upgrade",
                    "partial_bridge",
                    ev,
                    float(pm.get("assigned_credit") or 0.0),
                )
            )
            if len(s2_items) >= max_items_per_stage:
                break
        if s2_items:
            stages.append(
                {
                    "stage_number": len(stages) + 1,
                    "title": "Stage 2: Upgrade Partial & Related Skills",
                    "objective": "Bridge partially matched or ESCO-adjacent competencies to full JD proficiency.",
                    "items": s2_items,
                }
            )

        # Stage 3: Preferred & Differentiating Skills
        s3_items: list[dict[str, Any]] = []
        for pref in missing_pref:
            nm = str(pref.get("requirement") or "").strip()
            if not nm or nm.casefold() in seen:
                continue
            seen.add(nm.casefold())
            s3_items.append(
                _build_jd_item(
                    nm,
                    pref.get("esco_uri"),
                    "missing",
                    "advanced_optional",
                    "advanced_optional",
                    str(pref.get("source_evidence") or ""),
                )
            )
            if len(s3_items) >= max_items_per_stage:
                break
        if s3_items:
            stages.append(
                {
                    "stage_number": len(stages) + 1,
                    "title": f"Stage {len(stages) + 1}: Preferred & Differentiating Competencies",
                    "objective": "Develop nice-to-have JD skills to strengthen candidacy.",
                    "items": s3_items,
                }
            )

        # Stage 4: Role-Specific Applied Project & Verification
        focus_skills = [it["skill_name"] for st in stages for it in st["items"]][:4]
        stages.append(
            {
                "stage_number": len(stages) + 1,
                "title": f"Stage {len(stages) + 1}: {job_title} Applied Portfolio & Verification",
                "objective": f"Demonstrate integrated {domain} execution aligned to '{job_title}'.",
                "items": [
                    {
                        "skill_name": f"{job_title} Capstone",
                        "esco_uri": None,
                        "current_status": "milestone",
                        "priority": "capstone_verification",
                        "practical_project": (
                            f"Build and test an end-to-end {domain} artifact for '{job_title}' "
                            + (f"incorporating {', '.join(focus_skills)}." if focus_skills else "aligned to core JD responsibilities.")
                        ),
                        "completion_criteria": "Working repository with automated tests, architecture README, and reproducible setup.",
                        "learning_resources": [],
                        "has_verified_resources": False,
                    }
                ],
            }
        )

        return {
            "mode": "job_description_roadmap",
            "job_id": job_id,
            "job_title": job_title,
            "domain": domain,
            "total_stages": len(stages),
            "total_learning_items": sum(len(s["items"]) for s in stages),
            "stages": stages,
            "resource_policy": {
                "verified_online_count": 0,
                "verification_note": "Catalog resources are marked unverified_offline; no URLs or prerequisites were fabricated.",
            },
            "disclaimers": ROADMAP_DISCLAIMERS,
        }

