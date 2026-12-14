"""Leakage-safe splitting and training-ready dataset builder for Phase 6."""

from __future__ import annotations

import hashlib
import json
import random
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from AI.Feature_Engineering import (
    JOB_FEATURE_SCHEMA_VERSION,
    JOB_READINESS_FEATURE_NAMES,
    extract_job_readiness_features,
    validate_feature_payload,
)
from AI.Job_Description_Processing import parse_job_description
from AI.Job_Matching import HybridJobMatcher, match_resume_to_job

TRAINING_DATASET_VERSION = "2.0.0"

# Recommended 9-feature initial training subset (excludes ood_distance_feature & redundant combos)
INITIAL_TRAINING_FEATURE_NAMES: tuple[str, ...] = (
    "essential_skill_coverage",
    "optional_skill_coverage",
    "missing_essential_count",
    "experience_years",
    "experience_gap",
    "education_match",
    "seniority_match",
    "domain_match",
    "certification_match",
)


def split_readiness_dataset_2d(
    records: list[dict[str, Any]],
    *,
    candidates_by_id: dict[str, dict[str, Any]] | None = None,
    jobs_by_id: dict[str, dict[str, Any]] | None = None,
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
    test_ratio: float = 0.15,
    seed: int = 42,
) -> dict[str, Any]:
    """Partition labelled pairs into train/val/test with 0 candidate, job, or hash overlap."""
    rng = random.Random(seed)

    def _cand_group(cid: str) -> str:
        if candidates_by_id and cid in candidates_by_id:
            ch = candidates_by_id[cid].get("content_hash")
            if ch:
                return f"ch_{ch}"
        return f"cid_{cid}"

    def _job_group(jid: str) -> str:
        if jobs_by_id and jid in jobs_by_id:
            jh = jobs_by_id[jid].get("content_hash")
            if jh:
                return f"jh_{jh}"
        return f"jid_{jid}"

    c_groups = sorted({_cand_group(str(r["candidate_id"])) for r in records})
    j_groups = sorted({_job_group(str(r["job_id"])) for r in records})
    rng.shuffle(c_groups)
    rng.shuffle(j_groups)

    def _assign(groups: list[str]) -> dict[str, str]:
        n = len(groups)
        t_end = max(1, int(round(n * train_ratio))) if n >= 3 else n
        v_end = t_end + (max(1, int(round(n * val_ratio))) if n >= 3 else 0)
        if n >= 3 and v_end >= n:
            v_end = n - 1
            t_end = min(t_end, v_end - 1)
        out: dict[str, str] = {}
        for idx, grp in enumerate(groups):
            if idx < t_end:
                out[grp] = "train"
            elif idx < v_end:
                out[grp] = "val"
            else:
                out[grp] = "test"
        return out

    c_assign = _assign(c_groups)
    j_assign = _assign(j_groups)

    partitions: dict[str, list[dict[str, Any]]] = {"train": [], "val": [], "test": []}
    excluded_cross_partition: list[dict[str, Any]] = []

    for rec in sorted(records, key=lambda x: str(x["pair_id"])):
        cg = _cand_group(str(rec["candidate_id"]))
        jg = _job_group(str(rec["job_id"]))
        cs = c_assign[cg]
        js = j_assign[jg]
        if cs == js:
            partitions[cs].append(rec)
        else:
            excluded_cross_partition.append(
                {
                    "pair_id": rec["pair_id"],
                    "candidate_split": cs,
                    "job_split": js,
                }
            )

    # Leakage verification
    split_cids = {s: {str(r["candidate_id"]) for r in rows} for s, rows in partitions.items()}
    split_jids = {s: {str(r["job_id"]) for r in rows} for s, rows in partitions.items()}
    split_c_hashes = {s: {_cand_group(str(r["candidate_id"])) for r in rows} for s, rows in partitions.items()}
    split_j_hashes = {s: {_job_group(str(r["job_id"])) for r in rows} for s, rows in partitions.items()}

    cand_overlap = 0
    job_overlap = 0
    hash_overlap = 0
    for a, b in (("train", "val"), ("train", "test"), ("val", "test")):
        cand_overlap += len(split_cids[a] & split_cids[b])
        job_overlap += len(split_jids[a] & split_jids[b])
        hash_overlap += len(split_c_hashes[a] & split_c_hashes[b]) + len(split_j_hashes[a] & split_j_hashes[b])

    retained_total = sum(len(v) for v in partitions.values())
    actual_ratios = {
        s: round(len(rows) / retained_total, 4) if retained_total else 0.0
        for s, rows in partitions.items()
    }
    class_distributions = {
        s: dict(Counter(r["readiness_label"] for r in rows))
        for s, rows in partitions.items()
    }

    return {
        "strategy": "2D_candidate_disjoint_and_job_disjoint_with_content_hash_grouping",
        "seed": seed,
        "target_ratios": {"train": train_ratio, "val": val_ratio, "test": test_ratio},
        "actual_ratios": actual_ratios,
        "retained_counts": {s: len(rows) for s, rows in partitions.items()},
        "excluded_cross_partition_count": len(excluded_cross_partition),
        "excluded_cross_partition_pairs": excluded_cross_partition,
        "class_distributions": class_distributions,
        "leakage_checks": {
            "candidate_overlap": cand_overlap,
            "job_overlap": job_overlap,
            "content_hash_overlap": hash_overlap,
            "passed": (cand_overlap == 0 and job_overlap == 0 and hash_overlap == 0),
        },
        "partitions": partitions,
    }


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False, sort_keys=True)
        fh.write("\n")


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def build_training_ready_dataset(
    candidates_by_id: dict[str, dict[str, Any]],
    jobs_by_id: dict[str, dict[str, Any]],
    annotation_report: dict[str, Any],
    *,
    out_root: Path,
    min_samples: int = 100,
    authorized: bool = False,
    seed: int = 42,
    reference_year: int = 2026,
    jd_parser_fn: Callable[..., dict[str, Any]] | None = None,
    matcher: HybridJobMatcher | None = None,
) -> dict[str, Any]:
    """Generate versioned training-ready features and 2D disjoint splits when authorized and labelled."""
    validated = list(annotation_report.get("validated_records") or [])
    if not authorized or len(validated) < min_samples:
        reasons: list[str] = []
        if not authorized:
            reasons.append("Dataset usage authorization for restricted/external sources is unresolved.")
        if len(validated) < min_samples:
            reasons.append(
                f"Insufficient validated human labels ({len(validated)} < {min_samples} minimum)."
            )
        return {
            "status": "pending",
            "training_ready": False,
            "reasons": reasons,
            "validated_count": len(validated),
            "written_dir": None,
        }

    parse_fn = jd_parser_fn or parse_job_description
    match_engine = matcher or HybridJobMatcher()

    feature_rows: list[dict[str, Any]] = []
    skipped_missing_fk: list[str] = []
    parsed_jd_cache: dict[str, dict[str, Any]] = {}

    for rec in validated:
        cid = str(rec["candidate_id"])
        jid = str(rec["job_id"])
        cand = candidates_by_id.get(cid)
        job = jobs_by_id.get(jid)
        if cand is None or job is None:
            skipped_missing_fk.append(str(rec["pair_id"]))
            continue

        if jid not in parsed_jd_cache:
            if "required_skills" in job and "extraction_status" in job:
                parsed_jd_cache[jid] = job
            else:
                parsed_jd_cache[jid] = parse_fn(
                    str(job.get("cleaned_job_description") or job.get("description") or ""),
                    job_id=jid,
                    job_title=job.get("job_title"),
                )
        jd_req = parsed_jd_cache[jid]
        match_res = match_resume_to_job(cand, jd_req, matcher=match_engine)
        feat_payload = extract_job_readiness_features(
            cand, jd_req, match_res, reference_year=reference_year
        )
        errs = validate_feature_payload(feat_payload)
        if errs:
            raise ValueError(f"Feature validation failed for {rec['pair_id']}: {errs}")

        feature_rows.append(
            {
                "pair_id": rec["pair_id"],
                "candidate_id": cid,
                "job_id": jid,
                "readiness_label": rec["readiness_label"],
                "resolution_source": rec["resolution_source"],
                "initial_9_feature_names": list(INITIAL_TRAINING_FEATURE_NAMES),
                "initial_9_feature_vector": [
                    feat_payload["features"][k] for k in INITIAL_TRAINING_FEATURE_NAMES
                ],
                "full_20_feature_names": feat_payload["feature_names"],
                "full_20_feature_vector": feat_payload["feature_vector"],
                "features": feat_payload["features"],
                "missing_feature_flags": feat_payload["missing_feature_flags"],
            }
        )

    split_res = split_readiness_dataset_2d(
        feature_rows,
        candidates_by_id=candidates_by_id,
        jobs_by_id=jobs_by_id,
        seed=seed,
    )
    if not split_res["leakage_checks"]["passed"]:
        raise RuntimeError(f"Split leakage detected: {split_res['leakage_checks']}")

    version_dir = out_root / "training_ready" / f"v{TRAINING_DATASET_VERSION}"
    _write_jsonl(version_dir / "validated_labels.jsonl", validated)
    _write_jsonl(version_dir / "features.jsonl", feature_rows)
    for split_name in ("train", "val", "test"):
        _write_jsonl(version_dir / "splits" / f"{split_name}.jsonl", split_res["partitions"][split_name])

    split_manifest = {k: v for k, v in split_res.items() if k != "partitions"}
    _write_json(version_dir / "splits" / "split_manifest.json", split_manifest)
    _write_json(
        version_dir / "metadata" / "feature_definitions.json",
        {
            "feature_schema_version": JOB_FEATURE_SCHEMA_VERSION,
            "initial_training_feature_names": list(INITIAL_TRAINING_FEATURE_NAMES),
            "full_feature_names": list(JOB_READINESS_FEATURE_NAMES),
            "excluded_from_initial_model": ["ood_distance_feature"],
            "reference_year": reference_year,
        },
    )
    _write_json(
        version_dir / "metadata" / "class_distribution_report.json",
        {
            "overall": annotation_report.get("class_distribution", {}),
            "by_split": split_res["class_distributions"],
        },
    )
    _write_json(
        version_dir / "metadata" / "annotation_agreement_report.json",
        annotation_report.get("agreement_metrics", {}),
    )
    _write_json(
        version_dir / "metadata" / "leakage_validation_report.json",
        split_res["leakage_checks"],
    )
    _write_json(
        version_dir / "metadata" / "dataset_quality_summary.json",
        {
            **annotation_report.get("quality_summary", {}),
            "feature_rows_generated": len(feature_rows),
            "skipped_missing_fk": skipped_missing_fk,
            "retained_split_total": sum(split_res["retained_counts"].values()),
            "excluded_cross_partition_count": split_res["excluded_cross_partition_count"],
        },
    )

    checksums: dict[str, str] = {}
    for p in sorted(version_dir.rglob("*")):
        if p.is_file() and p.name != "reproducibility_manifest.json":
            rel = p.relative_to(version_dir).as_posix()
            checksums[rel] = hashlib.sha256(p.read_bytes()).hexdigest()

    _write_json(
        version_dir / "metadata" / "reproducibility_manifest.json",
        {
            "training_dataset_version": TRAINING_DATASET_VERSION,
            "feature_schema_version": JOB_FEATURE_SCHEMA_VERSION,
            "seed": seed,
            "reference_year": reference_year,
            "checksums_sha256": checksums,
        },
    )

    return {
        "status": "ready",
        "training_ready": True,
        "written_dir": str(version_dir),
        "feature_rows_generated": len(feature_rows),
        "split_summary": split_manifest,
        "checksums_sha256": checksums,
    }
