"""Import, validate, and compute agreement metrics for human readiness annotations."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import openpyxl

from openpyxl.styles import Font
from openpyxl.worksheet.datavalidation import DataValidation

VALID_READINESS_LABELS = ("Job Ready", "Developing", "Not Ready")
_VALID_LABEL_SET = set(VALID_READINESS_LABELS)
_BIAS_FORBIDDEN_COLS = {
    "sampling_strategy",
    "sampling_bucket",
    "heuristic_label_strength",
    "heuristic_final_score",
    "overall_skill_compatibility",
    "suggested_label",
}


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


def import_and_validate_annotations(workbook_path: Path | list[Path]) -> dict[str, Any]:
    """Read-only import and validation of one or more readiness annotation workbooks.

    Preserves all raw rows, detects duplicate (Pair ID, Reviewer ID) reviews,
    excludes missing/invalid/unadjudicated-conflict rows from validated_records,
    and computes inter-reviewer agreement on double-annotated overlap pairs.
    """
    paths = [workbook_path] if isinstance(workbook_path, Path) else list(workbook_path)
    if not paths:
        raise ValueError("At least one workbook path must be provided.")

    grouped_by_pair: dict[str, list[dict[str, Any]]] = {}
    seen_pair_reviewer: set[tuple[str, str]] = set()
    duplicate_reviews: list[dict[str, Any]] = []
    invalid_rows: list[dict[str, Any]] = []
    total_raw_rows = 0

    for path in paths:
        if not path.exists():
            raise FileNotFoundError(f"Annotation workbook not found: {path}")

        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            if "Candidate-JD Annotations" not in wb.sheetnames:
                raise ValueError(f"Workbook {path} missing 'Candidate-JD Annotations' sheet.")
            ws = wb["Candidate-JD Annotations"]
            rows_iter = ws.iter_rows(values_only=True)
            header = next(rows_iter, None)
            if not header:
                raise ValueError(f"Workbook {path} 'Candidate-JD Annotations' sheet has no header.")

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
                raise ValueError(f"Workbook {path} missing required columns: {missing_cols}")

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


def generate_reviewer_workbooks(
    master_workbook_path: Path,
    out_dir: Path,
) -> dict[str, Any]:
    """Create bias-free reviewer-specific workbooks preserving stable IDs and overlaps."""
    if not master_workbook_path.exists():
        raise FileNotFoundError(f"Master workbook not found: {master_workbook_path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    src_wb = openpyxl.load_workbook(master_workbook_path, read_only=True, data_only=True)
    try:
        ws_src = src_wb["Candidate-JD Annotations"]
        all_rows = list(ws_src.iter_rows(values_only=True))
        header = list(all_rows[0])
        for col in header:
            if col and str(col).strip().casefold() in _BIAS_FORBIDDEN_COLS:
                raise ValueError(f"Bias-inducing column detected in source workbook: {col}")

        rev_idx = header.index("Reviewer ID")
        lbl_idx = header.index("Human Readiness Label")
        status_idx = header.index("Review Status")

        instr_rows = (
            list(src_wb["Annotation Instructions"].iter_rows(values_only=True))
            if "Annotation Instructions" in src_wb.sheetnames
            else []
        )
        def_rows = (
            list(src_wb["Label Definitions & Examples"].iter_rows(values_only=True))
            if "Label Definitions & Examples" in src_wb.sheetnames
            else []
        )

        by_reviewer: dict[str, list[tuple[Any, ...]]] = {}
        for row in all_rows[1:]:
            if not any(cell is not None and str(cell).strip() for cell in row):
                continue
            rev = str(row[rev_idx] or "").strip()
            if rev:
                by_reviewer.setdefault(rev, []).append(row)
    finally:
        src_wb.close()

    summary: dict[str, Any] = {}
    lbl_col_letter = openpyxl.utils.get_column_letter(lbl_idx + 1)
    status_col_letter = openpyxl.utils.get_column_letter(status_idx + 1)

    for reviewer, rev_rows in sorted(by_reviewer.items()):
        wb_out = openpyxl.Workbook()
        ws_instr = wb_out.active
        ws_instr.title = "Annotation Instructions"
        for r in instr_rows:
            ws_instr.append(list(r))
        ws_instr.append([])
        ws_instr.append(["Blind-Review Policy", "Heuristic sampling buckets, matching scores, and AI suggestions are intentionally omitted."])

        ws_ann = wb_out.create_sheet("Candidate-JD Annotations")
        ws_ann.append(header)
        for c_i in range(1, len(header) + 1):
            ws_ann.cell(row=1, column=c_i).font = Font(bold=True)
        for r in rev_rows:
            ws_ann.append(list(r))

        max_r = len(rev_rows) + 1
        dv_lbl = DataValidation(type="list", formula1='"Job Ready,Developing,Not Ready"', allow_blank=True)
        dv_status = DataValidation(type="list", formula1='"pending_review,completed,needs_adjudication,adjudicated"', allow_blank=True)
        ws_ann.add_data_validation(dv_lbl)
        ws_ann.add_data_validation(dv_status)
        if max_r >= 2:
            dv_lbl.add(f"{lbl_col_letter}2:{lbl_col_letter}{max_r}")
            dv_status.add(f"{status_col_letter}2:{status_col_letter}{max_r}")

        if def_rows:
            ws_def = wb_out.create_sheet("Label Definitions & Examples")
            for r in def_rows:
                ws_def.append(list(r))

        out_path = out_dir / f"readiness_annotation_{reviewer}.xlsx"
        wb_out.save(out_path)
        wb_out.close()
        summary[reviewer] = {"path": str(out_path), "row_count": len(rev_rows)}

    return summary
