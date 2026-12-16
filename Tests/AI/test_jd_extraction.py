"""Automated tests for Phase 3 Job Description Requirement Extraction."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from AI.Job_Description_Processing import (
    JD_SCHEMA_VERSION,
    VALID_DOMAINS,
    VALID_SENIORITIES,
    parse_job_description,
    validate_jd_output,
)
from AI.Skill_Extraction.skill_extractor import get_skill_matcher


class _StubTaxonomy:
    """Lightweight deterministic ESCO taxonomy stub for fast unit testing."""

    def __init__(self) -> None:
        self._skills = {
            "python": ("http://data.europa.eu/esco/skill/py", "Python (computer programming)", "preferred"),
            "sql": ("http://data.europa.eu/esco/skill/sql", "SQL", "preferred"),
            "java": ("http://data.europa.eu/esco/skill/java", "Java (computer programming)", "alt"),
            "docker": ("http://data.europa.eu/esco/skill/docker", "Docker", "preferred"),
            "machine learning": ("http://data.europa.eu/esco/skill/ml", "machine learning", "preferred"),
            "kubernetes": ("http://data.europa.eu/esco/skill/k8s", "Kubernetes", "preferred"),
        }

    def find_skill(self, name: str):
        hit = self._skills.get(name.strip().casefold())
        if not hit:
            return None
        uri, label, _ = hit
        return SimpleNamespace(
            concept_uri=uri,
            preferred_label=label,
            skill_type="knowledge",
            reuse_level="sector-specific",
        )

    def get_skill_by_preferred_label(self, name: str):
        hit = self._skills.get(name.strip().casefold())
        if not hit or hit[2] != "preferred":
            return None
        uri, label, _ = hit
        return SimpleNamespace(concept_uri=uri, preferred_label=label)


@pytest.fixture()
def stub_env():
    vocab = [
        "Python", "Java", "SQL", "Docker", "Kubernetes", "Machine Learning",
        "FastAPI", "Playwright", "C", "R", "Go", "AWS", "GCP", "Azure",
        "CustomInternalFramework",
    ]
    matcher = get_skill_matcher(vocab)
    taxonomy = _StubTaxonomy()
    return taxonomy, matcher


def test_empty_and_invalid_inputs(stub_env) -> None:
    tax, matcher = stub_env
    empty_res = parse_job_description("   \n\t ", taxonomy=tax, matcher=matcher)
    assert empty_res["extraction_status"] == "empty_input"
    assert empty_res["schema_version"] == JD_SCHEMA_VERSION
    assert validate_jd_output(empty_res) == []

    for bad in (None, 123, ["jd"]):
        inv_res = parse_job_description(bad, taxonomy=tax, matcher=matcher)  # type: ignore[arg-type]
        assert inv_res["extraction_status"] == "invalid_input"
        assert inv_res["extraction_warnings"]
        assert validate_jd_output(inv_res) == []


def test_structured_jd_required_preferred_education_certs_and_experience(stub_env) -> None:
    tax, matcher = stub_env
    jd = """
    Senior Machine Learning Engineer

    Responsibilities:
    - Design and deploy scalable ML inference pipelines.
    - Collaborate with backend engineers on FastAPI services.

    Required Qualifications:
    - 3-5 years of experience in machine learning engineering.
    - 3+ years of Python experience and strong SQL skills.
    - Master's degree in Computer Science or Data Science required.
    - AWS Certified Machine Learning Specialty.

    Preferred Qualifications:
    - Experience with Docker and Kubernetes is a plus.
    - Familiarity with CustomInternalFramework.
    """
    res = parse_job_description(jd, job_id="jd_001", taxonomy=tax, matcher=matcher)
    assert res["extraction_status"] == "completed"
    assert res["job_title"] == "Senior Machine Learning Engineer"
    assert res["domain"] == "ai_ml"
    assert res["seniority"] == "senior"
    assert validate_jd_output(res) == []

    req_names = {s["normalized_name"] for s in res["required_skills"]}
    pref_names = {s["normalized_name"] for s in res["preferred_skills"]}
    assert {"Python", "SQL", "Machine Learning"} <= req_names
    assert {"Docker", "Kubernetes", "CustomInternalFramework"} <= pref_names

    # ESCO normalization + preserved unmapped skill
    py_entry = next(s for s in res["required_skills"] if s["normalized_name"] == "Python")
    assert py_entry["esco_skill_uri"] == "http://data.europa.eu/esco/skill/py"
    assert py_entry["mapping_method"] == "esco_preferred"

    unmapped_entry = next(s for s in res["preferred_skills"] if s["normalized_name"] == "CustomInternalFramework")
    assert unmapped_entry["esco_skill_uri"] is None
    assert unmapped_entry["mapping_method"] == "unmapped"

    # Experience range & skill-specific experience
    assert res["experience_requirements"]["min_years"] == 3.0
    assert res["experience_requirements"]["max_years"] == 5.0
    assert any(x["skill"] == "Python" and x["min_years"] == 3.0 for x in res["experience_requirements"]["skill_specific"])

    # Education & certifications
    assert res["education_requirements"]["minimum_level"] == "Master's"
    assert "Computer Science" in res["education_requirements"]["fields_of_study"]
    assert res["education_requirements"]["is_required"] is True
    assert any(c["name"] == "AWS Certified" for c in res["certifications"])
    assert len(res["responsibilities"]) == 2

    # JSON serializable
    roundtrip = json.loads(json.dumps(res))
    assert roundtrip["job_id"] == "jd_001"


def test_unstructured_jd_alternatives_negations_and_short_skill_disambiguation(stub_env) -> None:
    tax, matcher = stub_env
    jd = (
        "Junior Backend Developer. We are ready to go fast and value R&D, Option C, and C-level support. "
        "No prior experience required and no college degree required. "
        "Must have proficiency in Python or Java. "
        "This role does not require Kubernetes. "
        "Experience with Go (Golang), C, or R is desirable."
    )
    res = parse_job_description(jd, taxonomy=tax, matcher=matcher)
    assert res["extraction_status"] == "completed"
    assert res["seniority"] == "junior"
    assert res["experience_requirements"]["min_years"] is None
    assert res["experience_requirements"]["negated_mentions"]
    assert res["education_requirements"]["is_required"] is False

    all_skills = {
        s["normalized_name"]: s
        for s in (res["required_skills"] + res["preferred_skills"] + res["unclassified_skills"])
    }
    # Negated Kubernetes must not appear as required
    assert "Kubernetes" not in {s["normalized_name"] for s in res["required_skills"]}
    # Short skills Go, C, R appear from the explicit preferred sentence
    assert {"Go", "C", "R"} <= set(all_skills.keys())
    # Alternative requirement group detected ("Python or Java") without forcing both into required_skills
    assert any("Python" in g["options"] and "Java" in g["options"] for g in res["alternative_requirement_groups"])
    req_names = {s["normalized_name"] for s in res["required_skills"]}
    assert not ({"Python", "Java"} <= req_names)


def test_false_positive_short_skills_are_suppressed(stub_env) -> None:
    tax, matcher = stub_env
    jd = (
        "Operations Coordinator. We are ready to go live and move on the go. "
        "Review Option C and Appendix C with the R&D and C-suite teams."
    )
    res = parse_job_description(jd, taxonomy=tax, matcher=matcher)
    found = {
        s["normalized_name"]
        for s in (res["required_skills"] + res["preferred_skills"] + res["unclassified_skills"])
    }
    assert "Go" not in found
    assert "C" not in found
    assert "R" not in found


def test_duplicate_skill_mentions_deduplicated_preserving_highest_category(stub_env) -> None:
    tax, matcher = stub_env
    jd = """
    Data Engineer
    Preferred: Python experience is nice to have.
    Required: Must have Python and SQL.
    """
    res = parse_job_description(jd, taxonomy=tax, matcher=matcher)
    py_matches = [
        s for s in (res["required_skills"] + res["preferred_skills"] + res["unclassified_skills"])
        if s["normalized_name"].casefold() == "python"
    ]
    assert len(py_matches) == 1
    assert py_matches[0]["requirement_category"] == "required"


def test_30_diverse_synthetic_jds_schema_and_backward_compatibility(stub_env) -> None:
    tax, matcher = stub_env
    titles = [
        ("Entry-Level Software Engineer", "software_development", "entry"),
        ("Junior Data Analyst", "data_science_analytics", "junior"),
        ("Mid-Level Machine Learning Engineer", "ai_ml", "mid"),
        ("Senior DevOps Cloud Engineer", "cloud_devops", "senior"),
        ("Lead Cybersecurity Architect", "cybersecurity", "lead"),
        ("QA Automation SDET", "qa_testing", "unspecified"),
    ]
    for i in range(30):
        t, expected_dom, expected_sen = titles[i % len(titles)]
        jd = f"{t}\nRequired: Python, SQL, Docker.\nPreferred: Kubernetes.\n2-4 years of experience."
        res = parse_job_description(jd, job_id=f"syn_{i}", taxonomy=tax, matcher=matcher)
        assert validate_jd_output(res) == []
        assert res["domain"] in VALID_DOMAINS
        assert res["seniority"] in VALID_SENIORITIES
        assert res["domain"] == expected_dom
        assert res["seniority"] == expected_sen

    # Backward compatibility: existing occupation-based pipeline import still intact
    from AI.Pipeline import Road2HirePipeline
    assert hasattr(Road2HirePipeline, "run")


def test_regression_company_age_education_be_and_case_duplicates(stub_env) -> None:
    tax, _ = stub_env
    # Include both case variants in matcher vocabulary to verify case-insensitive deduplication
    matcher = get_skill_matcher(["Machine Learning", "machine learning", "Python", "Kubernetes"])
    jd = (
        "Software Engineer\n"
        "About Us: With 40 years of innovation, we will be part of your journey and may not be open to shortcuts.\n"
        "Required:\n"
        "- Machine Learning and Python.\n"
        "- 2-4 years of experience.\n"
        "Preferred:\n"
        "- machine learning in production and Kubernetes.\n"
    )
    res = parse_job_description(jd, taxonomy=tax, matcher=matcher)
    assert res["domain"] == "software_development"
    assert res["experience_requirements"]["min_years"] == 2.0
    assert res["experience_requirements"]["max_years"] == 4.0
    assert res["education_requirements"]["minimum_level"] is None
    assert res["education_requirements"]["raw_mentions"] == []
    ml_entries = [
        s for s in (res["required_skills"] + res["preferred_skills"] + res["unclassified_skills"])
        if s["normalized_name"].casefold() == "machine learning"
    ]
    assert len(ml_entries) == 1
    assert ml_entries[0]["requirement_category"] == "required"


def test_10_original_synthetic_jds_against_expected_requirements(stub_env) -> None:
    tax, matcher = stub_env
    cases = [
        ("Backend Python Engineer\nRequired: Python, SQL. 2-4 years of experience.\nPreferred: Docker.", "software_development", "unspecified", {"Python", "SQL"}, {"Docker"}, 2.0, 4.0, None),
        ("Senior Data Scientist\nRequired: Python, Machine Learning. Master's degree required. 5+ years of experience.\nPreferred: R.", "data_science_analytics", "senior", {"Python", "Machine Learning"}, {"R"}, 5.0, None, "Master's"),
        ("Junior ML Engineer\nRequired: Python, PyTorch or TensorFlow. No prior experience required.\nPreferred: Docker.", "ai_ml", "junior", {"Python"}, {"Docker"}, None, None, None),
        ("Cloud DevOps Engineer\nRequired: Docker, Kubernetes, AWS. 3+ years of experience.\nPreferred: Go.", "cloud_devops", "unspecified", {"Docker", "Kubernetes", "AWS"}, {"Go"}, 3.0, None, None),
        ("Lead Cybersecurity Engineer\nRequired: Python, AWS. CISSP certification. 6-8 years of experience.", "cybersecurity", "lead", {"Python", "AWS"}, set(), 6.0, 8.0, None),
        ("QA Automation Engineer\nRequired: Playwright, Python.\nPreferred: Docker.", "qa_testing", "unspecified", {"Playwright", "Python"}, {"Docker"}, None, None, None),
        ("Entry-Level Software Developer\nRequired: Java, SQL. Bachelor's degree required. No prior experience required.", "software_development", "entry", {"Java", "SQL"}, set(), None, None, "Bachelor's"),
        ("Mid-Level Data Analyst\nRequired: SQL, R. 2-3 years of experience.\nPreferred: Python.", "data_science_analytics", "mid", {"SQL", "R"}, {"Python"}, 2.0, 3.0, None),
        ("Senior AI Engineer\nRequired: Machine Learning, Python, Kubernetes. PhD preferred. 4+ years of experience.", "ai_ml", "senior", {"Machine Learning", "Python", "Kubernetes"}, set(), 4.0, None, "PhD"),
        ("Platform Engineer\nRequired: Go, Docker, CustomInternalFramework.\nPreferred: AWS.", "software_development", "unspecified", {"Go", "Docker", "CustomInternalFramework"}, {"AWS"}, None, None, None),
    ]
    for idx, (jd, exp_dom, exp_sen, exp_req, exp_pref, exp_min, exp_max, exp_edu) in enumerate(cases):
        res = parse_job_description(jd, job_id=f"eval_{idx}", taxonomy=tax, matcher=matcher)
        assert validate_jd_output(res) == []
        assert res["domain"] == exp_dom
        assert res["seniority"] == exp_sen
        assert exp_req <= {s["normalized_name"] for s in res["required_skills"]}
        assert exp_pref <= {s["normalized_name"] for s in res["preferred_skills"]}
        assert res["experience_requirements"]["min_years"] == exp_min
        assert res["experience_requirements"]["max_years"] == exp_max
        assert res["education_requirements"]["minimum_level"] == exp_edu


def test_single_paragraph_inline_headings_years_and_degree_phrases(stub_env) -> None:
    tax, matcher = stub_env
    jd = (
        "Senior Data Engineer. Qualifications: Master of Science in Computer Science. "
        "Years of Experience: 5 to 8 years. Required Skills: Python, SQL. "
        "Preferred Skills: Docker."
    )
    res = parse_job_description(jd, taxonomy=tax, matcher=matcher)
    assert res["experience_requirements"]["min_years"] == 5.0
    assert res["experience_requirements"]["max_years"] == 8.0
    assert res["education_requirements"]["minimum_level"] == "Master's"
    assert {"Python", "SQL"} <= {s["normalized_name"] for s in res["required_skills"]}
    assert "Docker" in {s["normalized_name"] for s in res["preferred_skills"]}


def test_concatenated_headings_title_skills_seniority_and_roadmap_capstone(stub_env) -> None:
    from AI.Job_Matching import match_resume_to_job
    from AI.Pipeline.roadmap_generator import RoadmapGenerator

    tax, matcher = stub_env
    jd = (
        "Job Title: Senior DevOps Engineer"
        "Responsibilities:Analyze cloud infrastructure and manage Kubernetes clusters."
        "Qualifications:Experience with Docker, Kubernetes, AWS, Python and SQL."
        "Preferred Qualifications:Experience with Go or CustomInternalFramework."
    )
    res = parse_job_description(jd, job_id="jd_concat", taxonomy=tax, matcher=matcher)
    assert validate_jd_output(res) == []
    assert res["job_title"] == "Senior DevOps Engineer"
    assert res["domain"] == "cloud_devops"
    assert res["seniority"] == "senior"
    assert res["responsibilities"] == ["Analyze cloud infrastructure and manage Kubernetes clusters."]

    req_names = {s["normalized_name"] for s in res["required_skills"]}
    pref_names = {s["normalized_name"] for s in res["preferred_skills"]}
    assert {"Docker", "Kubernetes", "AWS", "Python", "SQL"} <= req_names
    assert {"Go", "CustomInternalFramework"} <= pref_names

    # Verify clean job_title propagates into the learning roadmap capstone (not the full JD)
    cand = {"candidate_id": "c_concat", "skills": [{"skill": "Python"}]}
    match = match_resume_to_job(cand, res, matcher=None)
    roadmap = RoadmapGenerator().generate_job_roadmap(match, res)
    assert roadmap["job_title"] == "Senior DevOps Engineer"
    capstone_stage = roadmap["stages"][-1]
    assert "Senior DevOps Engineer" in capstone_stage["title"]
    assert "Responsibilities:" not in capstone_stage["title"]


def test_poorly_formatted_jd_no_spaces_after_colons_or_commas(stub_env) -> None:
    tax, matcher = stub_env
    jd = (
        "Backend Python Developer"
        "Required Skills:Python,SQL,FastAPI"
        "Preferred Skills:Docker,AWS"
        "Education:Bachelor's degree in Computer Science"
    )
    res = parse_job_description(jd, job_id="jd_poor", taxonomy=tax, matcher=matcher)
    assert validate_jd_output(res) == []
    assert res["job_title"] == "Backend Python Developer"
    assert {"Python", "SQL", "FastAPI"} <= {s["normalized_name"] for s in res["required_skills"]}
    assert {"Docker", "AWS"} <= {s["normalized_name"] for s in res["preferred_skills"]}
    assert res["education_requirements"]["minimum_level"] == "Bachelor's"


def test_normal_multiline_jd_preserves_title_seniority_and_classification(stub_env) -> None:
    tax, matcher = stub_env
    jd = """
    Title: Mid-Level Software Engineer

    Responsibilities:
    - Build REST APIs in Python and FastAPI.

    Qualifications:
    - 3+ years of experience with Python and SQL.

    Nice to have:
    - Docker and Kubernetes.
    """
    res = parse_job_description(jd, job_id="jd_multiline", taxonomy=tax, matcher=matcher)
    assert validate_jd_output(res) == []
    assert res["job_title"] == "Mid-Level Software Engineer"
    assert res["seniority"] == "mid"
    assert {"Python", "SQL"} <= {s["normalized_name"] for s in res["required_skills"]}
    assert {"Docker", "Kubernetes"} <= {s["normalized_name"] for s in res["preferred_skills"]}


def test_data_analyst_jd_header_numbered_sections_and_categorized_skills() -> None:
    jd = """JOB DESCRIPTION (JD)
Position: Data Analyst
Department: Data Analytics / Business Intelligence
Job Type: Full-Time
Experience: 1-3 Years
Qualification: Bachelor's Degree

1. Role Overview
Analyze business data and build dashboards.

3. Technical Skills Required
Programming & Querying:
- Python
- SQL
- Pandas
- NumPy
- Matplotlib
- Seaborn

BI & Visualization:
- Power BI or Tableau
- Microsoft Excel
- Power Query

Analytics & Statistics:
- Statistical analysis
- Hypothesis testing
- ETL
- Data cleaning
- Data transformation
- Data validation

4. Preferred Qualifications
- Experience with Airflow or dbt is a plus.
- Familiarity with cloud platforms (AWS, Azure, GCP), Git, Machine Learning, Business Intelligence, and Data Warehousing.

Tools and Technologies:
- Docker
"""
    res = parse_job_description(jd, job_id="jd_da_real")
    assert validate_jd_output(res) == []
    assert res["job_title"] == "Data Analyst"
    assert res["domain"] == "data_science_analytics"
    req_names = {s["normalized_name"] for s in res["required_skills"]}
    pref_names = {s["normalized_name"] for s in res["preferred_skills"]}
    uncl_names = {s["normalized_name"] for s in res["unclassified_skills"]}
    assert {"Python", "SQL", "Pandas", "NumPy", "Matplotlib", "Seaborn", "Microsoft Excel", "Power Query", "ETL"} <= req_names
    assert "SQL Server" not in req_names  # Overlapping substring deduplicated in favor of Microsoft SQL Server
    assert {"Airflow", "dbt", "AWS", "Azure", "GCP", "Git", "Machine Learning", "Business Intelligence", "Data Warehousing"} <= pref_names
    assert "Docker" in uncl_names and "Docker" not in req_names
    assert any({"Power BI", "Tableau"} == set(g["options"]) and g["requirement_category"] == "required" for g in res["alternative_requirement_groups"])

    # Designation / Position Title labels also supported
    assert parse_job_description("JOB POSTING\nDesignation: QA Engineer\nRequired: Pytest")["job_title"] == "QA Engineer"
    assert parse_job_description("Position Title: Cloud Architect\nRequired: AWS")["job_title"] == "Cloud Architect"


def test_requirement_precedence_and_certification_isolation() -> None:
    from AI.Job_Matching import match_resume_to_job

    jd = (
        "Position: Data Analyst\n"
        "2. Roles and Responsibilities\n"
        "Develop interactive dashboards using Power BI or Tableau.\n"
        "3. Technical Skills Required\n"
        "Python\n"
        "SQL\n"
        "Microsoft Power BI\n"
        "Tableau\n"
        "7. Preferred Qualifications\n"
        "Certification in Microsoft Power BI, Tableau, Python, or SQL.\n"
        "Experience with AWS or Azure.\n"
        "9. Tools and Technologies\n"
        "Python, SQL, Power BI, Tableau\n"
    )
    res = parse_job_description(jd, job_id="jd_prec")
    assert validate_jd_output(res) == []

    req_names = [s["normalized_name"] for s in res["required_skills"]]
    pref_names = [s["normalized_name"] for s in res["preferred_skills"]]
    uncl_names = [s["normalized_name"] for s in res["unclassified_skills"]]

    # Required skills must never be downgraded by later preferred/unclassified/certification mentions
    for sk in ("Python", "SQL", "Power BI", "Tableau"):
        assert sk in req_names
        assert sk not in pref_names
        assert sk not in uncl_names

    # No duplicate requirement entries across sections
    assert len(req_names) == len(set(req_names))

    # Certification mention recorded in certifications, not as a Python/SQL technical alt group
    assert any("Certification in Microsoft Power BI" in c["name"] for c in res["certifications"])
    assert not any(
        set(g["options"]) == {"Python", "SQL"}
        for g in res["alternative_requirement_groups"]
    )
    # Responsibilities "Power BI or Tableau" alt group preserved as unclassified,
    # and preferred "AWS or Azure" alt group preserved as preferred
    assert any(
        set(g["options"]) == {"Power BI", "Tableau"} and g["requirement_category"] == "unclassified"
        for g in res["alternative_requirement_groups"]
    )
    assert any(
        set(g["options"]) == {"AWS", "Azure"} and g["requirement_category"] == "preferred"
        for g in res["alternative_requirement_groups"]
    )

    # Matching: Python only on resume -> 1/4 required (0.25), 0/1 preferred (0.0), no duplicate scoring
    match_res = match_resume_to_job({"skills": ["Python"]}, res)
    assert match_res["required_coverage"] == 0.25
    assert match_res["preferred_coverage"] == 0.0
    assert len(match_res["missing_required_skills"]) == 3
    assert {m["requirement"] for m in match_res["missing_required_skills"]} == {"SQL", "Power BI", "Tableau"}
