"""Orchestrator for the Road2Hire Final Master V2 AI/ML dataset pipeline.

Produces a versioned, deterministic, leakage-safe master dataset under
``Datasets/Processed/V2_Final/`` without modifying original datasets,
``Datasets/Processed/V2_Prepared/``, or saved models.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import openpyxl

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from AI.Dataset_Preparation.v2_builders import (  # noqa: E402
    build_candidates,
    build_jobs,
    build_matching_pairs,
    build_readiness_and_workbook,
    build_splits,
    build_taxonomy_and_resources,
)
from AI.Dataset_Preparation.v2_cleaning import (  # noqa: E402
    SOURCE_LICENSING,
    audit_record_pii,
)
from AI.Skill_Extraction.esco_taxonomy import get_esco_taxonomy  # noqa: E402

DATASET_VERSION = "2.0.0"
DEFAULT_DATASETS_DIR = PROJECT_ROOT / "Datasets"
DEFAULT_OUT_ROOT = DEFAULT_DATASETS_DIR / "Processed" / "V2_Final"
VALID_ESCO_PREFIX = "http://data.europa.eu/esco/"
VALID_READINESS_LABELS = {"Job Ready", "Developing", "Not Ready"}
VALID_PAIR_LABEL_TYPES = {
    "human_verified_match",
    "heuristic_external",
    "unlabeled_candidate_jd",
    "human_verified_non_match",
}
EXPECTED_WORKBOOK_SHEETS = [
    "Annotation Instructions",
    "Candidate-JD Annotations",
    "Label Definitions & Examples",
    "Reviewer Assignments",
    "Disagreement Resolution",
    "Progress & Distribution",
    "Data Quality Summary",
]


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if not path.exists():
        return records
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped:
                records.append(json.loads(stripped))
    return records


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False, sort_keys=True)
        fh.write("\n")


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)


def _is_valid_esco_uri(uri: Any) -> bool:
    return isinstance(uri, str) and uri.startswith(VALID_ESCO_PREFIX)


def validate_v2_final(out_root: Path) -> dict[str, Any]:
    """Run all structural, referential, leakage, and privacy quality gates."""
    errors: list[str] = []
    warnings: list[str] = []

    candidates = _read_jsonl(out_root / "candidates" / "candidates.jsonl")
    jobs = _read_jsonl(out_root / "jobs" / "job_descriptions.jsonl")
    pairs = _read_jsonl(out_root / "matching" / "candidate_job_pairs.jsonl")
    readiness = _read_jsonl(out_root / "readiness" / "readiness_labels.jsonl")
    resources = _read_jsonl(out_root / "resources" / "learning_resources.jsonl")

    cand_ids: set[str] = set()
    dup_cands = 0
    invalid_cand_uris = 0
    pii_hits = {"emails": 0, "phones": 0, "urls": 0, "addresses": 0}

    for c in candidates:
        cid = c.get("candidate_id")
        if not cid or not c.get("source_id"):
            errors.append(f"Candidate missing candidate_id or source_id: {cid}")
        elif cid in cand_ids:
            dup_cands += 1
        cand_ids.add(str(cid))

        for uri in c.get("esco_skill_ids") or []:
            if not _is_valid_esco_uri(uri):
                invalid_cand_uris += 1

        hits = audit_record_pii(c)
        for key in pii_hits:
            pii_hits[key] += hits.get(key, 0)

    if dup_cands:
        errors.append(f"Duplicate candidate_ids found: {dup_cands}")
    if invalid_cand_uris:
        errors.append(f"Invalid candidate ESCO URIs found: {invalid_cand_uris}")
    if any(v > 0 for v in pii_hits.values()):
        errors.append(f"Residual PII detected in candidates: {pii_hits}")

    job_ids: set[str] = set()
    dup_jobs = 0
    invalid_job_uris = 0
    for j in jobs:
        jid = j.get("job_id")
        if not jid or not j.get("job_title"):
            errors.append(f"Job missing job_id or job_title: {jid}")
        elif jid in job_ids:
            dup_jobs += 1
        job_ids.add(str(jid))

        occ_uri = j.get("esco_occupation_id")
        if occ_uri is not None and not _is_valid_esco_uri(occ_uri):
            invalid_job_uris += 1
        for uri in j.get("esco_skill_ids") or []:
            if not _is_valid_esco_uri(uri):
                invalid_job_uris += 1

        j_hits = audit_record_pii(j)
        for key in pii_hits:
            if j_hits.get(key, 0) > 0:
                warnings.append(f"Job {jid} had residual pattern {key}={j_hits[key]}")

    if dup_jobs:
        errors.append(f"Duplicate job_ids found: {dup_jobs}")
    if invalid_job_uris:
        errors.append(f"Invalid job ESCO URIs found: {invalid_job_uris}")

    pair_ids: set[str] = set()
    missing_pair_fks = 0
    invalid_pair_types = 0
    for p in pairs:
        pid = p.get("pair_id")
        if not pid or pid in pair_ids:
            errors.append(f"Invalid or duplicate pair_id: {pid}")
        pair_ids.add(str(pid))
        if p.get("candidate_id") not in cand_ids or p.get("job_id") not in job_ids:
            missing_pair_fks += 1
        if p.get("label_type") not in VALID_PAIR_LABEL_TYPES:
            invalid_pair_types += 1

    if missing_pair_fks:
        errors.append(f"Matching pairs with broken FKs: {missing_pair_fks}")
    if invalid_pair_types:
        errors.append(f"Matching pairs with invalid label_type: {invalid_pair_types}")

    readiness_ids: set[str] = set()
    missing_readiness_fks = 0
    invalid_readiness_labels = 0
    for r in readiness:
        rid = r.get("pair_id")
        if not rid or rid in readiness_ids:
            errors.append(f"Invalid or duplicate readiness pair_id: {rid}")
        readiness_ids.add(str(rid))
        if r.get("candidate_id") not in cand_ids or r.get("job_id") not in job_ids:
            missing_readiness_fks += 1
        lbl = r.get("human_readiness_label")
        if lbl is not None and lbl not in VALID_READINESS_LABELS:
            invalid_readiness_labels += 1

    if missing_readiness_fks:
        errors.append(f"Readiness records with broken FKs: {missing_readiness_fks}")
    if invalid_readiness_labels:
        errors.append(f"Readiness records with invalid labels: {invalid_readiness_labels}")

    splits_path = out_root / "splits" / "provisional_splits.json"
    split_overlap = 0
    split_fk_errors = 0
    if not splits_path.exists():
        errors.append("Missing splits/provisional_splits.json")
    else:
        splits_data = json.loads(splits_path.read_text(encoding="utf-8"))
        cand_map = splits_data.get("candidate_splits", {})
        job_map = splits_data.get("job_splits", {})
        pair_map = splits_data.get("pair_splits", {})

        c_sets = {s: {cid for cid, sp in cand_map.items() if sp == s} for s in ("train", "val", "test")}
        j_sets = {s: {jid for jid, sp in job_map.items() if sp == s} for s in ("train", "val", "test")}
        for a, b in [("train", "val"), ("train", "test"), ("val", "test")]:
            split_overlap += len(c_sets[a] & c_sets[b])
            split_overlap += len(j_sets[a] & j_sets[b])
        split_fk_errors += len(set(cand_map.keys()) - cand_ids)
        split_fk_errors += len(set(job_map.keys()) - job_ids)
        split_fk_errors += len(set(pair_map.keys()) - pair_ids)
        for p in pairs:
            pid = p["pair_id"]
            if pid in pair_map:
                sp = pair_map[pid]
                if cand_map.get(p["candidate_id"]) != sp or job_map.get(p["job_id"]) != sp:
                    split_overlap += 1

    if split_overlap:
        errors.append(f"Candidate or job overlap across splits: {split_overlap}")
    if split_fk_errors:
        errors.append(f"Split IDs missing from master tables: {split_fk_errors}")

    wb_path = out_root / "annotations" / "readiness_annotation.xlsx"
    wb_sheets_ok = False
    wb_rows = 0
    wb_validations = 0
    if not wb_path.exists():
        errors.append("Missing annotations/readiness_annotation.xlsx")
    else:
        wb = openpyxl.load_workbook(wb_path, read_only=False)
        wb_sheets_ok = wb.sheetnames == EXPECTED_WORKBOOK_SHEETS
        if not wb_sheets_ok:
            errors.append(f"Unexpected workbook sheets: {wb.sheetnames}")
        if "Candidate-JD Annotations" in wb.sheetnames:
            ws = wb["Candidate-JD Annotations"]
            wb_rows = max(0, ws.max_row - 1)
            wb_validations = len(ws.data_validations.dataValidation)
            if wb_rows == 0:
                errors.append("Workbook Candidate-JD Annotations sheet has 0 data rows")
            if wb_validations < 2:
                errors.append(f"Workbook expected >=2 data validations, found {wb_validations}")
        wb.close()

    unverified_only = all(
        r.get("verification_status") == "unverified_offline" for r in resources
    )
    if len(resources) < 100:
        errors.append(f"Expected >=100 learning resources, found {len(resources)}")
    if not unverified_only:
        errors.append("Learning resources must be marked unverified_offline")

    return {
        "schema_version": DATASET_VERSION,
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "checks": {
            "candidate_count": len(candidates),
            "job_count": len(jobs),
            "matching_pair_count": len(pairs),
            "readiness_pair_count": len(readiness),
            "learning_resource_count": len(resources),
            "candidate_pii_hits": pii_hits,
            "split_overlap_count": split_overlap,
            "split_fk_errors": split_fk_errors,
            "workbook_sheets_valid": wb_sheets_ok,
            "workbook_data_rows": wb_rows,
            "workbook_data_validations": wb_validations,
        },
    }


def compute_checksums(out_root: Path) -> dict[str, str]:
    """Compute deterministic SHA-256 checksums for all JSON, JSONL, and MD artifacts."""
    checksums: dict[str, str] = {}
    candidates = sorted(
        p
        for p in out_root.rglob("*")
        if p.is_file()
        and p.suffix in {".jsonl", ".json", ".md"}
        and p.relative_to(out_root).as_posix() != "metadata/checksums.sha256"
    )
    for file_path in candidates:
        rel = file_path.relative_to(out_root).as_posix()
        digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
        checksums[rel] = digest

    lines = [f"{digest}  {rel}" for rel, digest in sorted(checksums.items())]
    _write_text(out_root / "metadata" / "checksums.sha256", "\n".join(lines) + "\n")
    return checksums


def _build_feature_schema() -> dict[str, Any]:
    return {
        "schema_version": DATASET_VERSION,
        "target_label": {
            "name": "human_readiness_label",
            "allowed_values": ["Job Ready", "Developing", "Not Ready"],
            "nullable_before_annotation": True,
        },
        "features": [
            {
                "name": "essential_skill_coverage",
                "type": "float",
                "range": [0.0, 1.0],
                "description": "Fraction of required/essential JD skills matched by candidate.",
            },
            {
                "name": "optional_skill_coverage",
                "type": "float",
                "range": [0.0, 1.0],
                "nullable": True,
                "description": "Fraction of preferred/optional JD skills matched (null if JD lists none).",
            },
            {
                "name": "semantic_similarity_score",
                "type": "float",
                "range": [0.0, 1.0],
                "description": "Cosine similarity between candidate profile and JD embeddings.",
            },
            {
                "name": "graph_proximity_score",
                "type": "float",
                "range": [0.0, 1.0],
                "description": "ESCO knowledge-graph proximity between candidate and JD skills.",
            },
            {
                "name": "missing_essential_count",
                "type": "integer",
                "minimum": 0,
                "description": "Count of unmatched essential/required skills.",
            },
            {
                "name": "missing_optional_count",
                "type": "integer",
                "minimum": 0,
                "description": "Count of unmatched optional/preferred skills.",
            },
            {
                "name": "total_candidate_skills",
                "type": "integer",
                "minimum": 0,
                "description": "Total deduplicated skills extracted for candidate.",
            },
            {
                "name": "experience_years",
                "type": "float",
                "minimum": 0.0,
                "nullable": True,
                "description": "Estimated years of candidate professional experience.",
            },
            {
                "name": "experience_gap",
                "type": "float",
                "nullable": True,
                "description": "Candidate experience_years minus JD years_required.",
            },
            {
                "name": "education_match",
                "type": "float",
                "range": [0.0, 1.0],
                "nullable": True,
                "description": "Alignment between candidate education and JD education requirements.",
            },
            {
                "name": "seniority_match",
                "type": "float",
                "range": [0.0, 1.0],
                "nullable": True,
                "description": "Alignment between candidate seniority and JD seniority level.",
            },
            {
                "name": "domain_match",
                "type": "integer",
                "allowed_values": [0, 1],
                "description": "1 if candidate inferred domain matches JD domain, else 0.",
            },
            {
                "name": "ood_distance_feature",
                "type": "float",
                "minimum": 0.0,
                "description": "Distance to in-distribution training centroid for OOD flagging.",
            },
        ],
    }


def _build_data_dictionary() -> str:
    return """# Road2Hire V2 Final Master Dataset — Data Dictionary

Version: `2.0.0`

## 1. `candidates/candidates.jsonl`
- `candidate_id` (string, PK): Deterministic ID (`cand_<source>_<hash>`).
- `source_id` (string): Source collection key (see `source_licensing_manifest.json`).
- `is_synthetic` (boolean): `true` for synthetic profiles, `false` for real/external records.
- `normalized_skills` (array[string]): Deduplicated canonical ESCO/normalized skill labels.
- `original_skill_mentions` (array[string]): Raw skill strings preserved from source.
- `esco_skill_uris` (array[string]): Validated ESCO skill URIs (`http://data.europa.eu/esco/...`).
- `unmapped_skills` (array[string]): Skills without an ESCO URI match.
- `work_experience` (array[object]): Redacted experience entries (`title`, `level`, `dates`, `responsibilities`, `technical_environment`).
- `experience_duration_years` (float | null): Known years of experience, or `null` if unavailable.
- `previous_roles` (array[string]): Job titles extracted from experience.
- `seniority` (string): Inferred seniority (`entry`, `junior`, `mid`, `senior`, `unknown`).
- `education` (array[object]): Redacted education entries (`degree`, `dates`, `achievements`).
- `education_level` (string | null): Highest inferred degree level or `null`.
- `education_discipline` (string | null): Inferred field of study or `null`.
- `certifications` (array[string]): Redacted certifications.
- `projects` (array[object]): Redacted project entries (`name`, `description`, `technologies`, `role`, `impact`).
- `technical_tools` (array[string]): Technical tools/environments.
- `professional_summary` (string | null): PII-redacted summary text.
- `content_hash` (string): Deterministic SHA-256 prefix for deduplication.
- `data_quality_flags` (array[string]): Quality annotations (e.g., `missing_experience`).
- `privacy_review_status` (string): Automated PII cleaning status (`automated_redaction_applied`).
- `licensing_status` (string): License classification from `source_licensing_manifest.json`.

## 2. `jobs/job_descriptions.jsonl`
- `job_id` (string, PK): Deterministic ID (`job_<source>_<hash>`).
- `job_title` (string): Job title.
- `cleaned_description` (string): Normalized job description text.
- `job_domain` (string): Inferred domain (`software_development`, `data_science_analytics`, `ai_ml`, `cloud_devops`, `cybersecurity`, `qa_testing`, `other`).
- `seniority_level` (string): Inferred seniority (`entry`, `junior`, `mid`, `senior`, `unknown`).
- `required_skills` (array[string]): Essential/required skills where reliably available.
- `preferred_skills` (array[string]): Optional/preferred skills where reliably available.
- `ambiguous_skill_mentions` (array[string]): Unclassified skill mentions.
- `experience_requirements` (string | float | null): Required years or text requirement.
- `education_requirements` (string | null): Education requirement text.
- `certifications` (array[string]): Required certifications if explicitly present.
- `responsibilities` (array[string]): Extracted responsibilities if explicitly present.
- `esco_occupation_uri` (string | null): ESCO occupation URI when grounded.
- `esco_skill_uris` (array[string]): Grounded ESCO skill URIs.
- `supporting_requirement_evidence` (array[string]): Grounding provenance notes.
- `source_id` (string): Source collection key.
- `content_hash` (string): Deterministic SHA-256 prefix.
- `licensing_status` (string): License classification.
- `extraction_status` (string): `grounded_external` or `pending_phase3_jd_extraction`.
- `data_quality_flags` (array[string]): Quality flags.

## 3. `matching/candidate_job_pairs.jsonl`
- `pair_id` (string, PK): Deterministic pair ID (`pair_<hash>`).
- `candidate_id` (string, FK -> `candidates.jsonl`).
- `job_id` (string, FK -> `job_descriptions.jsonl`).
- `label_type` (string): `human_verified_match`, `heuristic_external_match`, `unlabelled_sample_pool`, or `human_verified_non_match`.
- `sampling_bucket` (string): Sampling stratum (`strong_overlap`, `partial_overlap`, `borderline`, `weak_overlap`, or `external_positive`).
- `skill_overlap_score` (float): Heuristic skill overlap ratio used strictly for sampling/provenance, NOT a readiness label.
- `source_id` (string): Provenance source.
- `provenance_note` (string): Explicit explanation of label origin.

## 4. `readiness/readiness_labels.jsonl` & `annotations/readiness_annotation.xlsx`
- `pair_id` (string, PK), `candidate_id` (string, FK), `job_id` (string, FK).
- `human_readiness_label` (`Job Ready` | `Developing` | `Not Ready` | `null` prior to human annotation).
- `annotation_justification`, `supporting_evidence`, `reviewer_id`, `review_status`, `adjudicated_final_label`.
"""


def _build_dataset_card(summary: dict[str, Any]) -> str:
    return f"""# Road2Hire V2 Final Master Dataset — Dataset Card

- **Version:** `{DATASET_VERSION}`
- **Deterministic Build:** Yes (seed `42`, sorted iteration, fixed metadata)
- **Candidates:** `{summary['candidate_count']}` (quarantined: `{summary['candidate_quarantined']}`)
- **Job Descriptions:** `{summary['job_count']}` (quarantined: `{summary['job_quarantined']}`)
- **Candidate–JD Matching Pairs:** `{summary['matching_pair_count']}`
- **Readiness Annotation Pool:** `{summary['readiness_pair_count']}` pairs (human labels currently `null` pending review)
- **Legacy Occupation Readiness Records:** `{summary['legacy_readiness_count']}` (archived separately under `legacy/`)
- **Learning Resources:** `{summary['learning_resource_count']}` (all marked `verification_status="unverified_offline"`)

## Intended Use & Limitations
- Designed for Road2Hire V2 resume–JD matching, skill-gap analysis, readiness modeling (once human annotation completes), and learning roadmap generation.
- **Privacy Limitation:** Automated regex and field-level PII redaction removes emails, phone numbers, URLs, addresses, and explicit name fields, but cannot guarantee 100% removal of unstructured personal references inside free text. Manual spot-checking is required before external sharing.
- **Licensing Caution:** Records from `scraped_jobs` and `external_matching` carry restricted/unverified redistribution status and must not be redistributed publicly without license clearance.
- **Provisional Splits:** Candidate-disjoint AND job-disjoint 70/15/15 splits are provided for leakage-free evaluation; final training splits must be regenerated after human readiness annotation is completed.
"""


def _build_annotation_guidelines() -> str:
    return """# Road2Hire V2 — Human Readiness Annotation Guidelines

## Readiness Labels
1. **Job Ready**: Candidate satisfies all or nearly all essential/required skills, meets experience and seniority expectations, and has only minor optional gaps.
2. **Developing**: Candidate demonstrates foundational or partial skill alignment (e.g., core domain overlap or transferable skills) but is missing key essential skills or required experience.
3. **Not Ready**: Candidate lacks core required skills and domain/experience alignment for the target job description.

## Review & Adjudication Protocol
- Each pair in `Candidate-JD Records` is assigned to `Reviewer_1`, `Reviewer_2`, or `Reviewer_3`.
- Overlap pairs (~18%) are double-annotated independently to measure inter-annotator agreement (Cohen's kappa).
- Disagreements are resolved in the `Disagreement Resolution` sheet into `adjudicated_final_label`.
- Reviewers must cite `Supporting Evidence` from the candidate skills/experience and job requirements, and provide an `Annotation Justification`.
"""


def run_final_preparation(
    out_root: Path | None = None,
    datasets_dir: Path | None = None,
    taxonomy: Any = None,
    *,
    sample_pool_size: int = 600,
    target_pairs: int = 600,
    seed: int = 42,
    force_overwrite_annotations: bool = False,
) -> dict[str, Any]:
    """Execute the complete deterministic V2 Final dataset preparation pipeline."""
    resolved_datasets = datasets_dir or DEFAULT_DATASETS_DIR
    resolved_out = out_root or DEFAULT_OUT_ROOT
    resolved_out.mkdir(parents=True, exist_ok=True)

    resolved_taxonomy = taxonomy if taxonomy is not None else get_esco_taxonomy()

    candidates, cand_stats = build_candidates(
        resolved_out, resolved_taxonomy, resolved_datasets
    )
    jobs, job_stats = build_jobs(resolved_out, resolved_taxonomy, resolved_datasets)
    pairs, pair_stats = build_matching_pairs(
        resolved_out,
        candidates,
        jobs,
        resolved_datasets,
        sample_pool_size=sample_pool_size,
        seed=seed,
    )
    readiness_records, readiness_stats = build_readiness_and_workbook(
        resolved_out,
        candidates,
        jobs,
        pairs,
        resolved_datasets,
        target_pairs=target_pairs,
        seed=seed,
        force_overwrite_annotations=force_overwrite_annotations,
    )
    tax_res_stats = build_taxonomy_and_resources(
        resolved_out, resolved_taxonomy, resolved_datasets
    )
    split_stats = build_splits(
        resolved_out, candidates, jobs, pairs, seed=seed
    )

    summary = {
        "candidate_count": len(candidates),
        "candidate_quarantined": (
            cand_stats.get("duplicates_quarantined", 0)
            + cand_stats.get("empty_quarantined", 0)
            + cand_stats.get("pii_quarantined", 0)
        ),
        "job_count": len(jobs),
        "job_quarantined": job_stats.get("duplicates_quarantined", 0) + job_stats.get("invalid_quarantined", 0),
        "matching_pair_count": len(pairs),
        "readiness_pair_count": len(readiness_records),
        "legacy_readiness_count": readiness_stats.get("legacy_occupation_labels", 0),
        "learning_resource_count": tax_res_stats.get("resources", {}).get("total_catalog_count", 0),
    }

    _write_json(
        resolved_out / "metadata" / "source_licensing_manifest.json",
        {
            "schema_version": DATASET_VERSION,
            "sources": SOURCE_LICENSING,
            "counts": {
                "candidates_by_source": cand_stats.get("by_source", {}),
                "jobs_by_source": job_stats.get("by_source", {}),
            },
        },
    )

    _write_json(
        resolved_out / "metadata" / "feature_schema.json",
        _build_feature_schema(),
    )
    _write_text(
        resolved_out / "metadata" / "data_dictionary.md",
        _build_data_dictionary(),
    )
    _write_text(
        resolved_out / "metadata" / "dataset_card.md",
        _build_dataset_card(summary),
    )
    _write_text(
        resolved_out / "metadata" / "annotation_guidelines.md",
        _build_annotation_guidelines(),
    )

    validation = validate_v2_final(resolved_out)
    _write_json(resolved_out / "metadata" / "validation_report.json", validation)

    _write_json(
        resolved_out / "metadata" / "privacy_audit.json",
        {
            "schema_version": DATASET_VERSION,
            "candidate_pii_hits_after_cleaning": validation["checks"]["candidate_pii_hits"],
            "redacted_candidate_fields": cand_stats.get("pii_redactions", {}),
            "automated_pii_limitations": [
                "Regex and key-based redaction cannot guarantee 100% detection of unstructured names or locations inside narrative text.",
                "Manual review is required before any external release or cloud upload.",
            ],
        },
    )

    manifest = {
        "schema_version": DATASET_VERSION,
        "seed": seed,
        "deterministic": True,
        "summary": summary,
        "candidate_stats": cand_stats,
        "job_stats": job_stats,
        "matching_stats": pair_stats,
        "readiness_stats": readiness_stats,
        "taxonomy_and_resources": tax_res_stats,
        "splits": split_stats,
        "validation_passed": validation["passed"],
    }
    _write_json(resolved_out / "metadata" / "dataset_manifest.json", manifest)

    checksums = compute_checksums(resolved_out)
    return {
        "out_root": str(resolved_out),
        "manifest": manifest,
        "validation": validation,
        "checksum_count": len(checksums),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build the Road2Hire V2 Final Master Dataset."
    )
    parser.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT)
    parser.add_argument("--datasets-dir", type=Path, default=DEFAULT_DATASETS_DIR)
    parser.add_argument("--sample-pool-size", type=int, default=600)
    parser.add_argument("--target-pairs", type=int, default=600)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    result = run_final_preparation(
        out_root=args.out_root,
        datasets_dir=args.datasets_dir,
        sample_pool_size=args.sample_pool_size,
        target_pairs=args.target_pairs,
        seed=args.seed,
    )
    print(
        json.dumps(
            {
                "validation_passed": result["validation"]["passed"],
                "errors": result["validation"]["errors"],
                "checks": result["validation"]["checks"],
                "checksum_count": result["checksum_count"],
            },
            indent=2,
        )
    )
    return 0 if result["validation"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
