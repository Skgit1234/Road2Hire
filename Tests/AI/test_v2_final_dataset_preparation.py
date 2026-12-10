"""Synthetic unit and integration tests for the V2 Final master dataset pipeline."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import openpyxl

from AI.Dataset_Preparation.prepare_final_v2_dataset import run_final_preparation
from AI.Dataset_Preparation.v2_cleaning import audit_record_pii, recursive_redact


class _FakeTaxonomy:
    """Lightweight deterministic ESCO taxonomy stub for synthetic tests."""

    def __init__(self) -> None:
        self.skills = {
            "http://data.europa.eu/esco/skill/py": SimpleNamespace(preferred_label="Python"),
            "http://data.europa.eu/esco/skill/sql": SimpleNamespace(preferred_label="SQL"),
            "http://data.europa.eu/esco/skill/ml": SimpleNamespace(preferred_label="Machine learning"),
            "http://data.europa.eu/esco/skill/doc": SimpleNamespace(preferred_label="Docker"),
        }
        self.occupations = {
            "http://data.europa.eu/esco/occupation/ds": SimpleNamespace(preferred_label="Data Scientist"),
        }
        self.skill_groups = {}
        self.occupation_to_skills = {
            "http://data.europa.eu/esco/occupation/ds": [
                {"skill_uri": "http://data.europa.eu/esco/skill/py", "relation_type": "essential"},
                {"skill_uri": "http://data.europa.eu/esco/skill/ml", "relation_type": "essential"},
            ]
        }
        self.skill_relations = {}
        self.broader_skills = {}
        self._label_map = {
            "python": ("http://data.europa.eu/esco/skill/py", "Python"),
            "sql": ("http://data.europa.eu/esco/skill/sql", "SQL"),
            "machine learning": ("http://data.europa.eu/esco/skill/ml", "Machine learning"),
            "docker": ("http://data.europa.eu/esco/skill/doc", "Docker"),
        }

    def find_skill(self, name: str):
        key = name.strip().lower()
        if key in self._label_map:
            uri, label = self._label_map[key]
            return SimpleNamespace(concept_uri=uri, preferred_label=label)
        return None

    def find_occupation(self, title: str):
        if "data" in title.strip().lower():
            return SimpleNamespace(
                concept_uri="http://data.europa.eu/esco/occupation/ds",
                preferred_label="Data Scientist",
            )
        return None


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")


def _build_synthetic_datasets_dir(base: Path) -> Path:
    ds = base / "Datasets"
    resumes = []
    for i in range(6):
        resumes.append(
            {
                "personal_info": {
                    "name": f"Test User {i}",
                    "email": f"user{i}@example.com",
                    "phone": "+1-555-010-2000",
                    "location": "123 Maple Street, Testville",
                },
                "summary": f"Engineer user{i}@example.com with Python and SQL experience.",
                "skills": {"technical": ["Python", "SQL", "Docker"], "languages": ["English"]},
                "experience": [
                    {
                        "title": "Software Engineer",
                        "company": "Acme Corp",
                        "dates": "2020-2024",
                        "responsibilities": ["Built APIs at https://github.com/testuser"],
                        "technical_environment": ["Python", "Docker"],
                    }
                ],
                "education": [{"degree": "B.S. Computer Science", "institution": "Test Univ", "dates": "2016-2020"}],
                "projects": [{"name": "Analytics App", "description": "Built ML pipeline", "url": "https://example.org/proj"}],
                "certifications": "AWS Certified",
            }
        )
    # Add 1 duplicate resume and 1 empty/corrupt resume for quarantine testing
    resumes.append(resumes[0])
    resumes.append({"personal_info": {"name": "Empty"}, "skills": {}})
    _write_jsonl(ds / "master_resumes.jsonl", resumes)

    jobs = []
    domains = ["software_development", "data_science_analytics", "ai_ml", "cloud_devops", "cybersecurity", "qa_testing"]
    titles = [
        "Junior Software Engineer",
        "Data Analyst",
        "Senior Machine Learning Engineer",
        "Cloud DevOps Engineer",
        "Security Engineer",
        "QA Automation Engineer",
    ]
    for idx, (title, dom) in enumerate(zip(titles, domains)):
        jobs.append(
            {
                "id": f"sj_{idx}",
                "title": title,
                "company": "Example Org",
                "description": f"Looking for {title} skilled in Python, SQL, Docker, Machine Learning.",
                "domain_hint": dom,
                "experience_years_hint": 2 + idx,
            }
        )
    # Duplicate job
    jobs.append(jobs[0])
    (ds / "scraped_jobs.json").parent.mkdir(parents=True, exist_ok=True)
    (ds / "scraped_jobs.json").write_text(json.dumps(jobs), encoding="utf-8")

    # Minimal learning resources (>=100 entries for validation gate)
    lr_rows = ["skill,title,provider,url,type,level,duration"]
    for i in range(105):
        lr_rows.append(f"Python,Course {i},TestProvider,https://example.com/c{i},course,beginner,2h")
    lr_path = ds / "Learning_Resources" / "Processed" / "Learning_Resources.csv"
    lr_path.parent.mkdir(parents=True, exist_ok=True)
    lr_path.write_text("\n".join(lr_rows) + "\n", encoding="utf-8")

    # Minimal ONET skill mapping CSV
    onet_path = ds / "ESCO_ONET" / "Mappings" / "ONET_Skill_Mapping.csv"
    onet_path.parent.mkdir(parents=True, exist_ok=True)
    onet_path.write_text("onet_code,skill_name,esco_uri\n15-1252.00,Python,http://data.europa.eu/esco/skill/py\n", encoding="utf-8")

    return ds


def test_recursive_pii_redaction_cleans_nested_fields() -> None:
    record = {
        "name": "Alex Example",
        "nested": {
            "summary": "Contact alex@example.com or +1-555-234-5678 at https://linkedin.com/in/alex-example",
            "items": ["123 Oak Street, Springfield", "Built Python 3.12 ETL"],
        },
    }
    cleaned, stats = recursive_redact(record, known_names=["Alex Example"])
    assert cleaned["name"] == "[REDACTED_NAME]"
    assert "[REDACTED_EMAIL]" in cleaned["nested"]["summary"]
    assert "[REDACTED_PHONE]" in cleaned["nested"]["summary"]
    assert "[REDACTED_URL]" in cleaned["nested"]["summary"]
    assert "Python 3.12 ETL" in cleaned["nested"]["items"][1]
    assert stats["emails"] >= 1
    assert audit_record_pii(cleaned) == {"emails": 0, "social_urls": 0, "phones": 0, "addresses": 0, "known_names": 0}


def test_final_v2_pipeline_synthetic_end_to_end_and_deterministic(tmp_path: Path) -> None:
    ds_dir = _build_synthetic_datasets_dir(tmp_path)
    out_dir = tmp_path / "V2_Final"
    taxonomy = _FakeTaxonomy()

    res1 = run_final_preparation(
        out_root=out_dir,
        datasets_dir=ds_dir,
        taxonomy=taxonomy,
        sample_pool_size=24,
        target_pairs=18,
        seed=42,
    )
    assert res1["validation"]["passed"], res1["validation"]["errors"]
    checksums_1 = (out_dir / "metadata" / "checksums.sha256").read_bytes()

    res2 = run_final_preparation(
        out_root=out_dir,
        datasets_dir=ds_dir,
        taxonomy=taxonomy,
        sample_pool_size=24,
        target_pairs=18,
        seed=42,
    )
    assert res2["validation"]["passed"], res2["validation"]["errors"]
    checksums_2 = (out_dir / "metadata" / "checksums.sha256").read_bytes()
    assert checksums_1 == checksums_2

    # Check 2D disjoint splits
    splits = json.loads((out_dir / "splits" / "provisional_splits.json").read_text(encoding="utf-8"))
    cand_map = splits["candidate_splits"]
    job_map = splits["job_splits"]
    assert set(cand_map.values()) <= {"train", "val", "test"}
    assert set(job_map.values()) <= {"train", "val", "test"}
    for split_name in ("train", "val", "test"):
        c_in = {k for k, v in cand_map.items() if v == split_name}
        j_in = {k for k, v in job_map.items() if v == split_name}
        assert not (c_in & {k for k, v in cand_map.items() if v != split_name})
        assert not (j_in & {k for k, v in job_map.items() if v != split_name})

    # Check feature schema has >=13 features
    feature_schema = json.loads((out_dir / "metadata" / "feature_schema.json").read_text(encoding="utf-8"))
    assert len(feature_schema["features"]) >= 13

    # Check workbook sheets and data validations
    wb = openpyxl.load_workbook(out_dir / "annotations" / "readiness_annotation.xlsx")
    assert len(wb.sheetnames) == 7
    ws = wb["Candidate-JD Annotations"]
    assert ws.max_row > 1
    assert len(ws.data_validations.dataValidation) >= 2
    wb.close()

    # Verify overwrite protection when human annotations exist
    readiness_jsonl = out_dir / "readiness" / "readiness_labels.jsonl"
    rows = [json.loads(line) for line in readiness_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows[0]["human_readiness_label"] = "Job Ready"
    readiness_jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    import pytest
    with pytest.raises(RuntimeError, match="Refusing to overwrite completed human readiness annotations"):
        run_final_preparation(
            out_root=out_dir,
            datasets_dir=ds_dir,
            taxonomy=taxonomy,
            sample_pool_size=24,
            target_pairs=18,
            seed=42,
        )
