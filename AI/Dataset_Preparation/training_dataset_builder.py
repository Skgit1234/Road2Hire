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

    # Build bipartite adjacency over candidate_groups and job_groups
    c_to_j: dict[str, set[str]] = {c: set() for c in c_groups}
    j_to_c: dict[str, set[str]] = {j: set() for j in j_groups}
    edge_counts: dict[tuple[str, str], int] = {}
    for rec in records:
        cg = _cand_group(str(rec["candidate_id"]))
        jg = _job_group(str(rec["job_id"]))
        c_to_j[cg].add(jg)
        j_to_c[jg].add(cg)
        edge_counts[(cg, jg)] = edge_counts.get((cg, jg), 0) + 1

    # Connected components
    seen_c: set[str] = set()
    seen_j: set[str] = set()
    components: list[tuple[set[str], set[str], int]] = []
    for cg in c_groups:
        if cg in seen_c:
            continue
        comp_c, comp_j = set(), set()
        stack: list[tuple[str, str]] = [("c", cg)]
        seen_c.add(cg)
        while stack:
            kind, node = stack.pop()
            if kind == "c":
                comp_c.add(node)
                for jn in sorted(c_to_j[node]):
                    if jn not in seen_j:
                        seen_j.add(jn)
                        stack.append(("j", jn))
            else:
                comp_j.add(node)
                for cn in sorted(j_to_c[node]):
                    if cn not in seen_c:
                        seen_c.add(cn)
                        stack.append(("c", cn))
        comp_edges = sum(edge_counts[(c, j)] for c in comp_c for j in c_to_j[c] if j in comp_j)
        components.append((comp_c, comp_j, comp_edges))

    c_assign: dict[str, str] = {}
    j_assign: dict[str, str] = {}

    total_edges = len(records)
    target_val = max(1, int(round(total_edges * val_ratio))) if total_edges >= 6 else 0
    target_test = max(1, int(round(total_edges * test_ratio))) if total_edges >= 6 else 0
    assigned_counts = {"val": 0, "test": 0}

    # 1. Pack small connected components whole (zero cross-partition loss!)
    small_comps = [comp for comp in components if comp[2] <= 25]
    rng.shuffle(small_comps)
    small_comps.sort(key=lambda x: x[2])

    for comp_c, comp_j, comp_e in small_comps:
        if assigned_counts["val"] + comp_e <= target_val:
            split_choice = "val"
        elif assigned_counts["test"] + comp_e <= target_test:
            split_choice = "test"
        else:
            continue
        for c in comp_c:
            c_assign[c] = split_choice
        for j in comp_j:
            j_assign[j] = split_choice
        assigned_counts[split_choice] += comp_e

    # 2. For remaining unassigned groups, grow cohesive bipartite neighborhoods for val and test
    def _grow_split_block(split_name: str, needed: int) -> None:
        if needed <= 0:
            return
        unassigned_c = sorted(c for c in c_groups if c not in c_assign)
        if not unassigned_c:
            return
        # Start from lowest-degree unassigned candidate group to minimize cut edges
        unassigned_c.sort(key=lambda c: (len(c_to_j[c]), c))
        seed_c = unassigned_c[0]
        blk_c: set[str] = {seed_c}
        blk_j: set[str] = {j for j in c_to_j[seed_c] if j not in j_assign}
        current_edges = sum(edge_counts[(c, j)] for c in blk_c for j in c_to_j[c] if j in blk_j)

        while current_edges < needed:
            # Find unassigned candidate or job that adds the most internal edges with fewest external cuts
            best_cand = None
            best_score = -10**9
            for j in sorted(blk_j):
                for cn in sorted(j_to_c[j]):
                    if cn in c_assign or cn in blk_c:
                        continue
                    gain = sum(edge_counts[(cn, j2)] for j2 in c_to_j[cn] if j2 in blk_j)
                    new_js = [j2 for j2 in c_to_j[cn] if j2 not in j_assign and j2 not in blk_j]
                    score = gain * 3 - len(new_js)
                    if score > best_score:
                        best_score = score
                        best_cand = ("c", cn)
            for c in sorted(blk_c):
                for jn in sorted(c_to_j[c]):
                    if jn in j_assign or jn in blk_j:
                        continue
                    gain = sum(edge_counts[(c2, jn)] for c2 in j_to_c[jn] if c2 in blk_c)
                    new_cs = [c2 for c2 in j_to_c[jn] if c2 not in c_assign and c2 not in blk_c]
                    score = gain * 3 - len(new_cs)
                    if score > best_score:
                        best_score = score
                        best_cand = ("j", jn)

            if best_cand is None:
                rem_c = [c for c in unassigned_c if c not in blk_c]
                if not rem_c:
                    break
                best_cand = ("c", rem_c[0])

            kind, node = best_cand
            if kind == "c":
                blk_c.add(node)
                for j2 in c_to_j[node]:
                    if j2 not in j_assign and current_edges < needed:
                        blk_j.add(j2)
            else:
                blk_j.add(node)
                for c2 in j_to_c[node]:
                    if c2 not in c_assign and current_edges < needed:
                        blk_c.add(c2)
            current_edges = sum(edge_counts[(c, j)] for c in blk_c for j in c_to_j[c] if j in blk_j)
            if len(blk_c) + len(blk_j) >= len(c_groups) + len(j_groups):
                break

        for c in blk_c:
            c_assign[c] = split_name
        for j in blk_j:
            j_assign[j] = split_name
        assigned_counts[split_name] += current_edges

    if assigned_counts["val"] < target_val:
        _grow_split_block("val", target_val - assigned_counts["val"])
    if assigned_counts["test"] < target_test:
        _grow_split_block("test", target_test - assigned_counts["test"])

    for c in c_groups:
        c_assign.setdefault(c, "train")
    for j in j_groups:
        j_assign.setdefault(j, "train")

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
        s: dict(Counter((r.get("readiness_label") or "unlabeled") for r in rows))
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


def prepare_authorized_578_artifacts(
    v2_final_root: Path,
    *,
    seed: int = 42,
    reference_year: int = 2026,
    matcher: HybridJobMatcher | None = None,
) -> dict[str, Any]:
    """Generate deterministic features and frozen 2D splits for the 578 authorized pairs."""
    cands = {
        c["candidate_id"]: c
        for c in (
            json.loads(line)
            for line in (v2_final_root / "candidates" / "candidates.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    jobs = {
        j["job_id"]: j
        for j in (
            json.loads(line)
            for line in (v2_final_root / "jobs" / "job_descriptions.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    pairs = [
        json.loads(line)
        for line in (v2_final_root / "readiness" / "readiness_labels.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    match_engine = matcher or HybridJobMatcher()
    parsed_jd_cache: dict[str, dict[str, Any]] = {}
    feature_rows: list[dict[str, Any]] = []
    seen_pairs: set[str] = set()

    for rec in sorted(pairs, key=lambda x: str(x["pair_id"])):
        pid = str(rec["pair_id"])
        if pid in seen_pairs:
            raise ValueError(f"Duplicate pair_id in readiness_labels.jsonl: {pid}")
        seen_pairs.add(pid)
        cid = str(rec["candidate_id"])
        jid = str(rec["job_id"])
        cand = cands[cid]
        job = jobs[jid]

        if jid not in parsed_jd_cache:
            parsed_jd_cache[jid] = parse_job_description(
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
            raise ValueError(f"Feature validation failed for {pid}: {errs}")

        feature_rows.append(
            {
                "pair_id": pid,
                "candidate_id": cid,
                "job_id": jid,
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

    feat_out = v2_final_root / "features" / "readiness_578_features.jsonl"
    _write_jsonl(feat_out, feature_rows)
    feat_sha256 = hashlib.sha256(feat_out.read_bytes()).hexdigest()

    split_res = split_readiness_dataset_2d(
        pairs, candidates_by_id=cands, jobs_by_id=jobs, seed=seed
    )
    if not split_res["leakage_checks"]["passed"]:
        raise RuntimeError(f"Split leakage detected: {split_res['leakage_checks']}")

    frozen_splits = {
        "frozen_pre_model_selection": True,
        "strategy": split_res["strategy"],
        "seed": seed,
        "target_ratios": split_res["target_ratios"],
        "actual_ratios": split_res["actual_ratios"],
        "retained_counts": split_res["retained_counts"],
        "excluded_cross_partition_count": split_res["excluded_cross_partition_count"],
        "leakage_checks": split_res["leakage_checks"],
        "pair_splits": {
            r["pair_id"]: s
            for s, rows in split_res["partitions"].items()
            for r in rows
        },
        "excluded_pair_ids": [p["pair_id"] for p in split_res["excluded_cross_partition_pairs"]],
    }
    split_out = v2_final_root / "splits" / "frozen_readiness_578_splits.json"
    _write_json(split_out, frozen_splits)

    missing_counts = {
        name: sum(1 for row in feature_rows if row["missing_feature_flags"][name])
        for name in JOB_READINESS_FEATURE_NAMES
    }
    gkf = build_group_kfold_cv_splits(pairs, n_splits=5, seed=seed)
    prov_path = export_auxiliary_provenance_manifest(v2_final_root, pairs_count=len(pairs))
    return {
        "feature_count": len(feature_rows),
        "features_path": str(feat_out),
        "features_sha256": feat_sha256,
        "missing_value_counts": missing_counts,
        "frozen_splits_path": str(split_out),
        "retained_counts": split_res["retained_counts"],
        "actual_ratios": split_res["actual_ratios"],
        "excluded_cross_partition_count": split_res["excluded_cross_partition_count"],
        "leakage_checks": split_res["leakage_checks"],
        "candidate_group_kfold_5_sizes": gkf["fold_sizes"],
        "provenance_report_path": str(prov_path),
    }


def build_group_kfold_cv_splits(
    records: list[dict[str, Any]],
    *,
    n_splits: int = 5,
    seed: int = 42,
) -> dict[str, Any]:
    """Candidate-disjoint K-fold CV partitioner retaining 100% of pairs for CV comparison."""
    rng = random.Random(seed)
    cands = sorted({str(r["candidate_id"]) for r in records})
    rng.shuffle(cands)
    cand_to_fold = {cid: idx % n_splits for idx, cid in enumerate(cands)}
    folds: dict[int, list[str]] = {k: [] for k in range(n_splits)}
    for r in sorted(records, key=lambda x: str(x["pair_id"])):
        folds[cand_to_fold[str(r["candidate_id"])]].append(str(r["pair_id"]))
    return {
        "strategy": f"candidate_disjoint_{n_splits}fold_cv",
        "retained_total": len(records),
        "fold_sizes": {str(k): len(v) for k, v in folds.items()},
        "pair_to_fold": {pid: f for f, pids in folds.items() for pid in pids},
    }


def export_auxiliary_provenance_manifest(v2_final_root: Path, *, pairs_count: int) -> Path:
    """Record strict separation between genuine human labels, legacy labels, and heuristics."""
    legacy_path = v2_final_root / "legacy" / "legacy_occupation_readiness_71.jsonl"
    legacy_count = (
        sum(1 for l in legacy_path.read_text(encoding="utf-8").splitlines() if l.strip())
        if legacy_path.exists()
        else 0
    )
    match_path = v2_final_root / "matching" / "candidate_job_pairs.jsonl"
    ext_heuristic_count = 0
    if match_path.exists():
        with match_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if '"heuristic_external"' in line:
                    ext_heuristic_count += 1

    manifest = {
        "human_jd_readiness_target": {
            "path": "readiness/readiness_labels.jsonl",
            "total_pairs": pairs_count,
            "completed_human_labels": 0,
            "ground_truth_status": "pending_team_review",
        },
        "legacy_human_occupation_readiness": {
            "path": "legacy/legacy_occupation_readiness_71.jsonl",
            "record_count": legacy_count,
            "label_type": "genuine_human_occupation_conditioned",
            "usable_for_jd_readiness_ground_truth": False,
            "reason": "Labels reflect occupation-level readiness, not JD-specific requirements.",
        },
        "external_compatibility_heuristics": {
            "path": "matching/candidate_job_pairs.jsonl",
            "record_count": ext_heuristic_count,
            "label_type": "heuristic_external_compatibility",
            "usable_for_jd_readiness_ground_truth": False,
            "reason": "Compatibility scores are heuristic retrieval/matching signals, not readiness labels.",
        },
    }
    out_path = v2_final_root / "metadata" / "label_provenance_report.json"
    _write_json(out_path, manifest)
    return out_path


def main(argv: list[str] | None = None) -> int:
    import argparse
    from AI.Dataset_Preparation.annotation_importer import import_and_validate_annotations

    parser = argparse.ArgumentParser(description="Road2Hire Phase 6 Training Dataset Builder")
    parser.add_argument("--v2-final-root", type=Path, default=Path("Datasets/Processed/V2_Final"))
    parser.add_argument("--prepare-578", action="store_true", help="Generate 578 features and freeze 2D splits.")
    parser.add_argument("--workbooks", type=Path, nargs="+", help="Completed annotation workbook(s) to import.")
    parser.add_argument("--authorized", action="store_true", help="Confirm internal dataset usage authorization.")
    parser.add_argument("--min-samples", type=int, default=100)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    if args.prepare_578:
        res = prepare_authorized_578_artifacts(args.v2_final_root, seed=args.seed)
        print(json.dumps(res, indent=2))
        return 0

    if args.workbooks:
        ann_report = import_and_validate_annotations(args.workbooks)
        cands = {
            c["candidate_id"]: c
            for c in (
                json.loads(line)
                for line in (args.v2_final_root / "candidates" / "candidates.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
        }
        jobs = {
            j["job_id"]: j
            for j in (
                json.loads(line)
                for line in (args.v2_final_root / "jobs" / "job_descriptions.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
        }
        res = build_training_ready_dataset(
            cands,
            jobs,
            ann_report,
            out_root=args.v2_final_root,
            min_samples=args.min_samples,
            authorized=args.authorized,
            seed=args.seed,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("training_ready") else 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
