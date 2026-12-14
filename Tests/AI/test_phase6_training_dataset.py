"""Automated tests for Phase 6 Annotation Import, 2D Splitting & Training Dataset Prep."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import networkx as nx
import openpyxl

from AI.Dataset_Preparation.annotation_importer import (
    compute_cohens_kappa,
    generate_reviewer_workbooks,
    import_and_validate_annotations,
)
from AI.Dataset_Preparation.training_dataset_builder import (
    INITIAL_TRAINING_FEATURE_NAMES,
    build_group_kfold_cv_splits,
    build_training_ready_dataset,
    split_readiness_dataset_2d,
)
from AI.Feature_Engineering import LEAKAGE_FORBIDDEN_KEYS
from AI.Job_Matching import HybridJobMatcher


def _build_synthetic_workbook(path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Candidate-JD Annotations"
    ws.append(
        [
            "Pair ID",
            "Candidate ID",
            "Job ID",
            "Human Readiness Label",
            "Reviewer ID",
            "Review Status",
            "Adjudicated Final Label",
        ]
    )
    labels = ["Job Ready", "Developing", "Not Ready"]
    # 12 valid unanimous pairs across 12 distinct candidates and 12 distinct jobs
    for i in range(12):
        ws.append([f"p_{i}", f"c_{i}", f"j_{i}", labels[i % 3], "reviewer_1", "completed", None])
    # Duplicate review for p_0 by reviewer_1 (should be flagged & skipped)
    ws.append(["p_0", "c_0", "j_0", "Not Ready", "reviewer_1", "completed", None])
    # Agreement overlap on p_1 by reviewer_2 (matches p_1's Developing)
    ws.append(["p_1", "c_1", "j_1", "Developing", "reviewer_2", "completed", None])
    # Resolved disagreement on p_12 (reviewer_1=Job Ready, reviewer_2=Developing, adjudicated=Developing)
    ws.append(["p_12", "c_12", "j_12", "Job Ready", "reviewer_1", "adjudicated", "Developing"])
    ws.append(["p_12", "c_12", "j_12", "Developing", "reviewer_2", "adjudicated", "Developing"])
    # Unresolved disagreement on p_13 (must be excluded)
    ws.append(["p_13", "c_13", "j_13", "Job Ready", "reviewer_1", "needs_adjudication", None])
    ws.append(["p_13", "c_13", "j_13", "Not Ready", "reviewer_2", "needs_adjudication", None])
    # Missing label on p_14 (must be excluded)
    ws.append(["p_14", "c_14", "j_14", None, "reviewer_1", "pending_review", None])
    # Invalid label on p_15 (must be excluded)
    ws.append(["p_15", "c_15", "j_15", "Maybe Ready", "reviewer_3", "completed", None])

    ws_adj = wb.create_sheet("Disagreement Resolution")
    ws_adj.append(["Pair ID", "Adjudicated Final Label"])
    ws_adj.append(["p_12", "Developing"])

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    wb.close()


def test_annotation_import_validation_agreement_and_preservation(tmp_path: Path) -> None:
    wb_path = tmp_path / "readiness_annotation.xlsx"
    _build_synthetic_workbook(wb_path)
    before_bytes = hashlib.sha256(wb_path.read_bytes()).hexdigest()

    report = import_and_validate_annotations(wb_path)
    after_bytes = hashlib.sha256(wb_path.read_bytes()).hexdigest()
    assert before_bytes == after_bytes  # Workbook never modified

    # Validated: p_0..p_11 (12) + p_12 (1 resolved) = 13
    assert report["quality_summary"]["validated_count"] == 13
    assert report["quality_summary"]["duplicate_review_count"] == 1
    assert report["quality_summary"]["invalid_row_count"] == 1
    # Excluded: p_13 (unresolved disagreement) + p_14 (missing) = 2
    assert report["quality_summary"]["excluded_count"] == 2
    assert report["agreement_metrics"]["overlap_labeled_count"] == 3
    assert report["agreement_metrics"]["raw_agreement"] == round(1 / 3, 4)
    assert report["agreement_metrics"]["disagreement_count"] == 2
    assert report["agreement_metrics"]["resolved_disagreement_count"] == 1
    assert compute_cohens_kappa([("Job Ready", "Job Ready"), ("Developing", "Not Ready")]) is not None


def test_2d_split_isolation_including_near_duplicate_hashes() -> None:
    records = [
        {"pair_id": f"p_{i}", "candidate_id": f"c_{i}", "job_id": f"j_{i}", "readiness_label": ["Job Ready", "Developing", "Not Ready"][i % 3]}
        for i in range(18)
    ]
    # c_0 and c_1 share identical content_hash -> must stay in the same split
    cands = {f"c_{i}": {"content_hash": "same_cand" if i in (0, 1) else f"ch_{i}"} for i in range(18)}
    jobs = {f"j_{i}": {"content_hash": f"jh_{i}"} for i in range(18)}
    res = split_readiness_dataset_2d(records, candidates_by_id=cands, jobs_by_id=jobs, seed=42)
    assert res["leakage_checks"]["passed"] is True
    assert res["leakage_checks"]["candidate_overlap"] == 0
    assert res["leakage_checks"]["job_overlap"] == 0
    assert res["leakage_checks"]["content_hash_overlap"] == 0


def test_training_ready_builder_pending_guard_and_deterministic_outputs(tmp_path: Path) -> None:
    wb_path = tmp_path / "readiness_annotation.xlsx"
    _build_synthetic_workbook(wb_path)
    report = import_and_validate_annotations(wb_path)

    cands = {
        f"c_{i}": {
            "candidate_id": f"c_{i}",
            "skills": ["Python", "SQL"],
            "experience_duration_years": float(i % 5 + 1),
            "education_level": "Bachelor's",
            "seniority": "mid",
            "previous_roles": ["Software Engineer"],
            "certifications": [],
        }
        for i in range(13)
    }
    jobs = {
        f"j_{i}": {
            "job_id": f"j_{i}",
            "job_title": "Software Engineer",
            "domain": "software_development",
            "seniority": "mid",
            "required_skills": [{"original_mention": "Python", "normalized_name": "Python", "esco_skill_uri": None, "requirement_category": "required", "source_evidence": "req", "mapping_method": "unmapped"}],
            "preferred_skills": [],
            "unclassified_skills": [],
            "alternative_requirement_groups": [],
            "experience_requirements": {"min_years": 2.0, "max_years": None, "raw_mentions": [], "skill_specific": [], "negated_mentions": []},
            "education_requirements": {"minimum_level": "Bachelor's", "fields_of_study": [], "raw_mentions": [], "is_required": True},
            "certifications": [],
            "extraction_status": "completed",
        }
        for i in range(13)
    }

    # 1. Pending guard when unauthorized or below min_samples
    pending = build_training_ready_dataset(
        cands, jobs, report, out_root=tmp_path / "out1", min_samples=100, authorized=False
    )
    assert pending["status"] == "pending"
    assert pending["training_ready"] is False
    assert not (tmp_path / "out1").exists()

    # 2. Authorized synthetic build twice -> identical checksums & zero leakage
    stub_matcher = HybridJobMatcher(graph=SimpleNamespace(graph=nx.MultiDiGraph()), embedder=lambda ls: {})
    r1 = build_training_ready_dataset(
        cands, jobs, report, out_root=tmp_path / "out2", min_samples=10, authorized=True, matcher=stub_matcher
    )
    r2 = build_training_ready_dataset(
        cands, jobs, report, out_root=tmp_path / "out2", min_samples=10, authorized=True, matcher=stub_matcher
    )
    assert r1["training_ready"] is True
    assert r1["checksums_sha256"] == r2["checksums_sha256"]

    feat_lines = [
        json.loads(l)
        for l in (Path(r1["written_dir"]) / "features.jsonl").read_text(encoding="utf-8").splitlines()
        if l.strip()
    ]
    assert len(feat_lines) == 13
    assert feat_lines[0]["initial_9_feature_names"] == list(INITIAL_TRAINING_FEATURE_NAMES)
    assert "ood_distance_feature" not in INITIAL_TRAINING_FEATURE_NAMES
    assert not (set(feat_lines[0]["features"].keys()) & LEAKAGE_FORBIDDEN_KEYS)


def test_reviewer_workbook_split_and_multi_workbook_import(tmp_path: Path) -> None:
    wb_path = tmp_path / "readiness_annotation.xlsx"
    _build_synthetic_workbook(wb_path)
    rev_dir = tmp_path / "reviewers"
    summary = generate_reviewer_workbooks(wb_path, rev_dir)
    assert set(summary.keys()) == {"reviewer_1", "reviewer_2", "reviewer_3"}
    paths = [Path(summary[k]["path"]) for k in ("reviewer_1", "reviewer_2", "reviewer_3")]
    merged_report = import_and_validate_annotations(paths)
    assert merged_report["quality_summary"]["validated_count"] == 13
    assert merged_report["agreement_metrics"]["overlap_labeled_count"] == 3

    gkf = build_group_kfold_cv_splits(merged_report["validated_records"], n_splits=5, seed=42)
    assert gkf["retained_total"] == 13
    assert sum(gkf["fold_sizes"].values()) == 13
