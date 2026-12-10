"""Phase 2 V2 Dataset Preparation Script for Road2Hire.

Reads existing local/tracked datasets in read-only mode, removes duplicates and
personal identifiers (PII), validates identifiers, separates usable data into:
  1. Datasets/Processed/V2_Prepared/resume_jd_matching/
  2. Datasets/Processed/V2_Prepared/readiness_classification/
  3. Datasets/Processed/V2_Prepared/taxonomy_and_resources/

Never modifies or overwrites original datasets, never invents labels, and never
treats external retrieval scores as career readiness labels.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATASETS_DIR = PROJECT_ROOT / "Datasets"
OUT_ROOT = DATASETS_DIR / "Processed" / "V2_Prepared"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"\+?\d[\d\-\s()]{7,}\d")
URL_PII_RE = re.compile(r"https?://(?:www\.)?(?:linkedin\.com|github\.com)/\S+", re.IGNORECASE)


def _strip_text_pii(text: str) -> str:
    """Redact email addresses, phone-like strings, and personal profile URLs."""
    cleaned = EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    cleaned = URL_PII_RE.sub("[REDACTED_URL]", cleaned)
    cleaned = PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    return cleaned


def prepare_resume_jd_matching(out_dir: Path) -> dict[str, Any]:
    """Prepare deduplicated, PII-free resumes and job descriptions plus external manifest."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stats: dict[str, Any] = {}

    # 1. master_resumes.jsonl -> resumes_clean.jsonl
    mr_path = DATASETS_DIR / "master_resumes.jsonl"
    resumes_out = out_dir / "resumes_clean.jsonl"
    mr_raw_count = 0
    mr_dups = 0
    mr_written = 0
    seen_hashes: set[str] = set()

    if mr_path.exists():
        with mr_path.open("r", encoding="utf-8") as fin, resumes_out.open(
            "w", encoding="utf-8"
        ) as fout:
            for idx, line in enumerate(fin):
                if not line.strip():
                    continue
                mr_raw_count += 1
                rec = json.loads(line)

                # Deduplicate on core career content (excluding personal_info)
                core = {
                    "skills": rec.get("skills") or [],
                    "experience": rec.get("experience") or [],
                    "education": rec.get("education") or [],
                    "projects": rec.get("projects") or [],
                    "certifications": rec.get("certifications") or [],
                }
                content_hash = hashlib.sha256(
                    json.dumps(core, sort_keys=True, ensure_ascii=False).encode("utf-8")
                ).hexdigest()
                if content_hash in seen_hashes:
                    mr_dups += 1
                    continue
                seen_hashes.add(content_hash)

                personal_info = rec.get("personal_info") or {}
                summary_raw = (
                    personal_info.get("summary", "")
                    if isinstance(personal_info, dict)
                    else ""
                )
                clean_rec = {
                    "candidate_id": f"mr_{idx}",
                    "content_hash": content_hash[:16],
                    "summary": _strip_text_pii(str(summary_raw or "")),
                    **core,
                    "provenance": "Datasets/master_resumes.jsonl",
                    "pii_stripped": True,
                }
                fout.write(json.dumps(clean_rec, ensure_ascii=False) + "\n")
                mr_written += 1

    stats["master_resumes"] = {
        "raw_count": mr_raw_count,
        "duplicates_removed": mr_dups,
        "clean_count": mr_written,
        "output_file": str(resumes_out.relative_to(PROJECT_ROOT)),
    }

    # 2. scraped_jobs.json -> jobs_clean.jsonl
    sj_path = DATASETS_DIR / "scraped_jobs.json"
    jobs_out = out_dir / "jobs_clean.jsonl"
    sj_raw_count = 0
    sj_dup_id = 0
    sj_dup_desc = 0
    sj_invalid = 0
    sj_written = 0
    seen_job_ids: set[str] = set()
    seen_desc_hashes: set[str] = set()

    if sj_path.exists():
        raw_jobs = json.loads(sj_path.read_text(encoding="utf-8"))
        sj_raw_count = len(raw_jobs)
        with jobs_out.open("w", encoding="utf-8") as fout:
            for item in raw_jobs:
                if not isinstance(item, dict):
                    sj_invalid += 1
                    continue
                job_id = str(item.get("id") or "").strip()
                title = str(item.get("title") or "").strip()
                desc = str(item.get("description") or "").strip()
                if not job_id or not title or not desc:
                    sj_invalid += 1
                    continue
                if job_id in seen_job_ids:
                    sj_dup_id += 1
                    continue
                desc_hash = hashlib.sha256(
                    " ".join(desc.casefold().split()).encode("utf-8")
                ).hexdigest()
                if desc_hash in seen_desc_hashes:
                    sj_dup_desc += 1
                    continue

                seen_job_ids.add(job_id)
                seen_desc_hashes.add(desc_hash)

                clean_job = {
                    "job_id": job_id,
                    "title": title,
                    "description": desc,
                    "description_hash": desc_hash[:16],
                    "company": item.get("company"),
                    "location": item.get("location"),
                    "seniority_level": item.get("seniority_level"),
                    "employment_type": item.get("employment_type"),
                    "job_function": item.get("job_function"),
                    "industry": item.get("industry"),
                    "role_family_hint": item.get("role_family_hint"),
                    "domain_hint": item.get("domain_hint"),
                    "experience_years_hint": item.get("experience_years_hint"),
                    "remote_hint": item.get("remote_hint"),
                    "provenance": "Datasets/scraped_jobs.json",
                }
                fout.write(json.dumps(clean_job, ensure_ascii=False) + "\n")
                sj_written += 1

    stats["scraped_jobs"] = {
        "raw_count": sj_raw_count,
        "invalid_removed": sj_invalid,
        "duplicate_id_removed": sj_dup_id,
        "duplicate_description_removed": sj_dup_desc,
        "clean_count": sj_written,
        "output_file": str(jobs_out.relative_to(PROJECT_ROOT)),
    }

    # 3. Validate existing Processed External_Job_Resume_Matching (avoid duplicating 164 MB)
    ext_summary_path = (
        DATASETS_DIR
        / "Processed"
        / "External_Job_Resume_Matching"
        / "external_dataset_summary.json"
    )
    ext_manifest: dict[str, Any] = {
        "source_dir": "Datasets/Processed/External_Job_Resume_Matching",
        "available": ext_summary_path.exists(),
        "is_ground_truth_binary_match": False,
        "is_career_readiness_data": False,
        "usage_note": (
            "Contains positive-only heuristic retrieval pairs (weak/medium/strong_positive). "
            "Do NOT treat unmatched (candidate, job) pairs as negative labels and do NOT "
            "use final_score/label_strength as career readiness labels."
        ),
    }
    if ext_summary_path.exists():
        ext_manifest["summary"] = json.loads(ext_summary_path.read_text(encoding="utf-8"))

    manifest_out = out_dir / "external_matching_manifest.json"
    manifest_out.write_text(json.dumps(ext_manifest, indent=2), encoding="utf-8")
    stats["external_matching_manifest"] = str(manifest_out.relative_to(PROJECT_ROOT))

    return stats


def prepare_readiness_classification(out_dir: Path) -> dict[str, Any]:
    """Separate labeled vs unlabeled readiness records without PII or annotator leakage."""
    out_dir.mkdir(parents=True, exist_ok=True)
    xlsx_path = DATASETS_DIR / "Processed" / "readiness_annotation.xlsx"
    labeled_out = out_dir / "readiness_labeled_clean.jsonl"
    unlabeled_out = out_dir / "readiness_unlabeled_withheld.jsonl"

    if not xlsx_path.exists():
        return {"available": False}

    df = pd.read_excel(xlsx_path)
    labeled_count = 0
    unlabeled_count = 0
    label_dist: dict[str, int] = {}
    seen_evidence: set[tuple[str, str, str, str]] = set()
    duplicate_evidence = 0

    with labeled_out.open("w", encoding="utf-8") as flab, unlabeled_out.open(
        "w", encoding="utf-8"
    ) as funlab:
        for _, row in df.iterrows():
            label = row.get("readiness_label")
            is_labeled = pd.notna(label) and str(label).strip() != ""
            rec = {
                "annotation_id": str(row.get("annotation_id") or ""),
                "candidate_id": str(row.get("candidate_id") or ""),
                "target_occupation_title": str(row.get("target_occupation_title") or ""),
                "target_occupation_uri": str(row.get("target_occupation_uri") or ""),
                "skills": "" if pd.isna(row.get("skills")) else str(row.get("skills")),
                "experience_summary": (
                    ""
                    if pd.isna(row.get("experience_summary"))
                    else _strip_text_pii(str(row.get("experience_summary")))
                ),
                "projects_summary": (
                    ""
                    if pd.isna(row.get("projects_summary"))
                    else _strip_text_pii(str(row.get("projects_summary")))
                ),
                "education_summary": (
                    ""
                    if pd.isna(row.get("education_summary"))
                    else _strip_text_pii(str(row.get("education_summary")))
                ),
                "reviewer_status": (
                    "" if pd.isna(row.get("reviewer_status")) else str(row.get("reviewer_status"))
                ),
                "provenance": "Datasets/Processed/readiness_annotation.xlsx",
            }
            if is_labeled:
                ev_key = (
                    rec["skills"],
                    rec["experience_summary"],
                    rec["projects_summary"],
                    rec["education_summary"],
                )
                if ev_key in seen_evidence:
                    duplicate_evidence += 1
                seen_evidence.add(ev_key)
                lbl_str = str(label).strip()
                rec["readiness_label"] = lbl_str
                label_dist[lbl_str] = label_dist.get(lbl_str, 0) + 1
                flab.write(json.dumps(rec, ensure_ascii=False) + "\n")
                labeled_count += 1
            else:
                funlab.write(json.dumps(rec, ensure_ascii=False) + "\n")
                unlabeled_count += 1

    return {
        "available": True,
        "raw_count": int(len(df)),
        "labeled_count": labeled_count,
        "unlabeled_count": unlabeled_count,
        "duplicate_labeled_evidence": duplicate_evidence,
        "label_distribution": label_dist,
        "labeled_file": str(labeled_out.relative_to(PROJECT_ROOT)),
        "unlabeled_file": str(unlabeled_out.relative_to(PROJECT_ROOT)),
    }


def prepare_taxonomy_and_resources(out_dir: Path) -> dict[str, Any]:
    """Validate and index taxonomy, ESCO/O*NET mappings, and learning resource catalogs."""
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {"resources": {}}

    checks = [
        ("Skill_Taxonomy", DATASETS_DIR / "Skill_Taxonomy" / "Processed" / "Skill_Taxonomy.csv"),
        ("ESCO_Skill_Mapping", DATASETS_DIR / "ESCO_ONET" / "Mappings" / "ESCO_Skill_Mapping.csv"),
        ("ONET_Skill_Mapping", DATASETS_DIR / "ESCO_ONET" / "Mappings" / "ONET_Skill_Mapping.csv"),
        ("Learning_Resources", DATASETS_DIR / "Learning_Resources" / "Processed" / "Learning_Resources.csv"),
    ]
    for name, path in checks:
        if path.exists():
            df = pd.read_csv(path, low_memory=False)
            manifest["resources"][name] = {
                "path": str(path.relative_to(PROJECT_ROOT)),
                "rows": int(len(df)),
                "columns": list(df.columns),
                "duplicate_rows": int(df.duplicated().sum()),
                "null_counts": {k: int(v) for k, v in df.isna().sum().items() if v > 0},
            }
        else:
            manifest["resources"][name] = {"path": str(path.relative_to(PROJECT_ROOT)), "rows": 0, "missing": True}

    esco_raw_dir = DATASETS_DIR / "Skill_Taxonomy" / "Raw" / "ESCO"
    manifest["esco_raw_csv_count"] = len(list(esco_raw_dir.glob("*.csv"))) if esco_raw_dir.exists() else 0

    out_file = out_dir / "taxonomy_resource_manifest.json"
    out_file.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def run_preparation() -> dict[str, Any]:
    """Execute full Phase 2 dataset preparation and write summary manifest."""
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    summary = {
        "resume_jd_matching": prepare_resume_jd_matching(OUT_ROOT / "resume_jd_matching"),
        "readiness_classification": prepare_readiness_classification(OUT_ROOT / "readiness_classification"),
        "taxonomy_and_resources": prepare_taxonomy_and_resources(OUT_ROOT / "taxonomy_and_resources"),
    }
    summary_path = OUT_ROOT / "v2_preparation_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    result = run_preparation()
    print(json.dumps(result, indent=2))
