"""Import, validate, and compute agreement metrics for human readiness annotations."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import openpyxl

VALID_READINESS_LABELS = ("Job Ready", "Developing", "Not Ready")
_VALID_LABEL_SET = set(VALID_READINESS_LABELS)


def compute_cohens_kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Compute unweighted Cohen's kappa over pairs of (label_a, label_b)."""
    n = len(pairs)
    if n == 0:
        return None
    agree = sum(1 for a, b in pairs if a == b)
    po = agree / n
    counts_a = Counter(a for a, _ in pairs)
    counts_b = Counter(b for _, b in pairs)
    pe = sum((counts_a[lbl] / n) * (counts_b[lbl] / n) for lbl in VALID_READINESS_LABELS)
    if pe >= 1.0:
        return 1.0 if po == 1.0 else 0.0
    return round((po - pe) / (1.0 - pe), 4)


def import_and_validate_annotations(workbook_path: Path) -> dict[str, Any]:
    """Read-only import and validation of the 7-sheet readiness annotation workbook.

    Preserves all raw rows, detects duplicate (Pair ID, Reviewer ID) reviews,
    excludes missing/invalid/unadjudicated-conflict rows from validated_records,
    and computes inter-reviewer agreement on double-annotated overlap pairs.
    """
    if not workbook_path.exists():
        raise FileNotFoundError(f"Annotation workbook not found: {workbook_path}")

    wb = openpyxl.load_workbook(workbook_path, read_only=True, data_only=True)
    try:
        if "Candidate-JD Annotations" not in wb.sheetnames:
            raise ValueError("Workbook missing 'Candidate-JD Annotations' sheet.")
        ws = wb["Candidate-JD Annotations"]
        rows_iter = ws.iter_rows(values_only=True)
        header = next(rows_iter, None)
        if not header:
            raise ValueError("Workbook 'Candidate-JD Annotations' sheet has no header.")

        col_idx = {str(name): idx for idx, name in enumerate(header) if name is not None}
        required_cols = (
            "Pair ID",
            "Candidate ID",
            "Job ID",
            "Human Readiness Label",
            "Reviewer ID",
            "Review Status",
            "Adjudicated Final Label",
        )
        missing_cols = [c for c in required_cols if c not in col_idx]
        if missing_cols:
            raise ValueError(f"Workbook missing required columns: {missing_cols}")

        # Optional Disagreement Resolution sheet lookup
        adjudicated_sheet_map: dict[str, str] = {}
        if "Disagreement Resolution" in wb.sheetnames:
            ws_adj = wb["Disagreement Resolution"]
            adj_iter = ws_adj.iter_rows(values_only=True)
            adj_hdr = next(adj_iter, None)
            if adj_hdr:
                a_idx = {str(n): i for i, n in enumerate(adj_hdr) if n is not None}
                if "Pair ID" in a_idx and "Adjudicated Final Label" in a_idx:
                    for a_row in adj_iter:
                        pid = str(a_row[a_idx["Pair ID"]] or "").strip()
                        lbl = str(a_row[a_idx["Adjudicated Final Label"]] or "").strip()
                        if pid and lbl in _VALID_LABEL_SET:
                            adjudicated_sheet_map[pid] = lbl

        grouped_by_pair: dict[str, list[dict[str, Any]]] = {}
        seen_pair_reviewer: set[tuple[str, str]] = set()
        duplicate_reviews: list[dict[str, Any]] = []
        invalid_rows: list[dict[str, Any]] = []
        total_raw_rows = 0

        for row in rows_iter:
            if not any(cell is not None and str(cell).strip() for cell in row):
                continue
            total_raw_rows += 1
            pair_id = str(row[col_idx["Pair ID"]] or "").strip()
            cand_id = str(row[col_idx["Candidate ID"]] or "").strip()
            job_id = str(row[col_idx["Job ID"]] or "").strip()
            reviewer_id = str(row[col_idx["Reviewer ID"]] or "").strip()
            raw_label = str(row[col_idx["Human Readiness Label"]] or "").strip()
            adj_label = str(row[col_idx["Adjudicated Final Label"]] or "").strip()
            status = str(row[col_idx["Review Status"]] or "").strip()

            if not pair_id or not cand_id or not job_id:
                invalid_rows.append({"reason": "missing_stable_id", "pair_id": pair_id})
                continue

            pr_key = (pair_id, reviewer_id)
            if pr_key in seen_pair_reviewer:
                duplicate_reviews.append(
                    {"pair_id": pair_id, "reviewer_id": reviewer_id, "label": raw_label}
                )
                continue
            seen_pair_reviewer.add(pr_key)

            if raw_label and raw_label not in _VALID_LABEL_SET:
                invalid_rows.append(
                    {"reason": "invalid_label", "pair_id": pair_id, "label": raw_label}
                )
                continue
            if adj_label and adj_label not in _VALID_LABEL_SET:
                invalid_rows.append(
                    {"reason": "invalid_adjudicated_label", "pair_id": pair_id, "label": adj_label}
                )
                continue

            grouped_by_pair.setdefault(pair_id, []).append(
                {
                    "pair_id": pair_id,
                    "candidate_id": cand_id,
                    "job_id": job_id,
                    "reviewer_id": reviewer_id,
                    "human_readiness_label": raw_label or None,
                    "adjudicated_final_label": adj_label or adjudicated_sheet_map.get(pair_id),
                    "review_status": status or "pending_review",
                }
            )
    finally:
        wb.close()

    validated_records: list[dict[str, Any]] = []
    excluded_records: list[dict[str, Any]] = []
    overlap_label_pairs: list[tuple[str, str]] = []
    disagreement_count = 0
    resolved_disagreement_count = 0

    for pair_id in sorted(grouped_by_pair.keys()):
        reviews = grouped_by_pair[pair_id]
        cand_id = reviews[0]["candidate_id"]
        job_id = reviews[0]["job_id"]
        labeled_reviews = [r for r in reviews if r["human_readiness_label"] is not None]
        adj_candidates = [r["adjudicated_final_label"] for r in reviews if r["adjudicated_final_label"]]

        if len(labeled_reviews) >= 2:
            overlap_label_pairs.append(
                (labeled_reviews[0]["human_readiness_label"], labeled_reviews[1]["human_readiness_label"])
            )

        distinct_labels = {r["human_readiness_label"] for r in labeled_reviews}
        if not distinct_labels and not adj_candidates:
            excluded_records.append(
                {"pair_id": pair_id, "candidate_id": cand_id, "job_id": job_id, "reason": "missing_label"}
            )
            continue

        if len(distinct_labels) > 1:
            disagreement_count += 1
            if len(set(adj_candidates)) == 1:
                resolved_disagreement_count += 1
                final_label = adj_candidates[0]
                resolution_source = "human_adjudication"
            else:
                excluded_records.append(
                    {
                        "pair_id": pair_id,
                        "candidate_id": cand_id,
                        "job_id": job_id,
                        "reason": "unresolved_disagreement",
                        "labels": sorted(distinct_labels),
                    }
                )
                continue
        else:
            final_label = adj_candidates[0] if len(set(adj_candidates)) == 1 else next(iter(distinct_labels))
            resolution_source = "adjudicated" if adj_candidates else "single_or_unanimous_review"

        validated_records.append(
            {
                "pair_id": pair_id,
                "candidate_id": cand_id,
                "job_id": job_id,
                "readiness_label": final_label,
                "resolution_source": resolution_source,
                "reviewer_count": len(labeled_reviews),
            }
        )

    class_dist = dict(Counter(r["readiness_label"] for r in validated_records))
    agree_count = sum(1 for a, b in overlap_label_pairs if a == b)
    raw_agreement = round(agree_count / len(overlap_label_pairs), 4) if overlap_label_pairs else None
    kappa = compute_cohens_kappa(overlap_label_pairs)

    return {
        "total_raw_rows": total_raw_rows,
        "unique_pairs_in_workbook": len(grouped_by_pair),
        "validated_records": validated_records,
        "excluded_records": excluded_records,
        "duplicate_reviews": duplicate_reviews,
        "invalid_rows": invalid_rows,
        "class_distribution": class_dist,
        "agreement_metrics": {
            "overlap_labeled_count": len(overlap_label_pairs),
            "raw_agreement": raw_agreement,
            "cohens_kappa": kappa,
            "disagreement_count": disagreement_count,
            "resolved_disagreement_count": resolved_disagreement_count,
        },
        "quality_summary": {
            "validated_count": len(validated_records),
            "excluded_count": len(excluded_records),
            "duplicate_review_count": len(duplicate_reviews),
            "invalid_row_count": len(invalid_rows),
        },
    }
