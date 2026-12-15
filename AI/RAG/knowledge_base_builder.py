"""Deterministic RAG Knowledge Base builder for Road2Hire (Phase 11)."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from AI.RAG.document_processor import (
    DEFAULT_MAX_CHUNK_TOKENS,
    DEFAULT_MINILM_MODEL_NAME,
    DEFAULT_OVERLAP_TOKENS,
    get_minilm_tokenizer,
    make_doc_id,
    process_documents,
)
from AI.RAG.knowledge_schema import RAG_KB_SCHEMA_VERSION, is_license_reusable
from AI.Skill_Extraction.esco_taxonomy import ESCOTaxonomy, get_esco_taxonomy

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_KB_OUTPUT_DIR = PROJECT_ROOT / "Datasets" / "Knowledge_Base"
DEFAULT_CATALOGS_DIR = Path(__file__).resolve().parent / "catalogs"
DEFAULT_LEARNING_RESOURCES_CSV = (
    PROJECT_ROOT / "Datasets" / "Learning_Resources" / "Processed" / "Learning_Resources.csv"
)

ESCO_LICENSE = "ESCO Open Data (European Commission)"
ROAD2HIRE_PATHWAY_LICENSE = "Road2Hire Curated / ESCO-Derived (CC-BY-4.0)"

_DOMAIN_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ai_ml", ("machine learning", "deep learning", "artificial intelligence", "neural network", "natural language processing", "computer vision", "mlops", "scikit-learn", "pytorch", "tensorflow")),
    ("data_science_analytics", ("data science", "data scientist", "data analyst", "analytics", "business intelligence", "etl", "data warehouse", "pandas", "numpy", "statistics", "data mining")),
    ("cloud_devops", ("devops", "cloud", "kubernetes", "docker", "terraform", "ci/cd", "site reliability", "container", "infrastructure as code", "ansible", "jenkins", "linux administration")),
    ("cybersecurity", ("cybersecurity", "security", "penetration", "cryptography", "owasp", "vulnerability", "incident response", "network security", "information security", "cissp")),
    ("qa_testing", ("quality assurance", "software testing", "test automation", "pytest", "playwright", "selenium", "unit test", "integration test", "regression testing", "qa")),
    ("software_development", ("software", "programming", "python", "java", "javascript", "typescript", "sql", "postgresql", "database", "web", "api", "fastapi", "git", "backend", "frontend", "algorithm", "data structure")),
)

# Small, curated, 100% verified official technical documentation references
CURATED_OFFICIAL_DOCS: tuple[dict[str, Any], ...] = (
    {
        "title": "Python 3 Official Documentation",
        "text": (
            "Python 3 official language reference, standard library documentation, and tutorials "
            "covering data structures, typing, asyncio, packaging, and testing."
        ),
        "source_name": "Python Software Foundation",
        "source_ref": "https://docs.python.org/3/",
        "source_type": "official_documentation",
        "domain": "software_development",
        "skills": ["Python"],
        "esco_uris": [],
        "license": "PSF-2.0",
        "verification_status": "verified",
    },
    {
        "title": "FastAPI Official Documentation",
        "text": (
            "FastAPI framework documentation for building Python REST APIs with type hints, "
            "Pydantic validation, dependency injection, OpenAPI schemas, and async endpoints."
        ),
        "source_name": "FastAPI",
        "source_ref": "https://fastapi.tiangolo.com/",
        "source_type": "official_documentation",
        "domain": "software_development",
        "skills": ["FastAPI", "Python", "REST API"],
        "esco_uris": [],
        "license": "MIT",
        "verification_status": "verified",
    },
    {
        "title": "PostgreSQL Official Documentation",
        "text": (
            "PostgreSQL relational database documentation covering SQL querying, indexing, "
            "transactions, JSONB storage, schema design, and query optimization."
        ),
        "source_name": "PostgreSQL Global Development Group",
        "source_ref": "https://www.postgresql.org/docs/",
        "source_type": "official_documentation",
        "domain": "software_development",
        "skills": ["PostgreSQL", "SQL"],
        "esco_uris": [],
        "license": "PostgreSQL License",
        "verification_status": "verified",
    },
    {
        "title": "Git Official Reference Documentation",
        "text": (
            "Git distributed version control reference covering branching, merging, rebasing, "
            "diff inspection, and collaborative repository workflows."
        ),
        "source_name": "Git SCM",
        "source_ref": "https://git-scm.com/doc",
        "source_type": "official_documentation",
        "domain": "software_development",
        "skills": ["Git"],
        "esco_uris": [],
        "license": "GPL-2.0",
        "verification_status": "verified",
    },
    {
        "title": "Scikit-learn User Guide",
        "text": (
            "Scikit-learn documentation for supervised and unsupervised machine learning, "
            "cross-validation, pipelines, preprocessing, gradient boosting, and model evaluation."
        ),
        "source_name": "Scikit-learn",
        "source_ref": "https://scikit-learn.org/stable/user_guide.html",
        "source_type": "official_documentation",
        "domain": "ai_ml",
        "skills": ["Scikit-learn", "Machine Learning", "Python"],
        "esco_uris": [],
        "license": "BSD-3-Clause",
        "verification_status": "verified",
    },
    {
        "title": "PyTorch Official Documentation",
        "text": (
            "PyTorch deep learning framework documentation covering tensors, autograd, "
            "neural network modules, training loops, and model serialization."
        ),
        "source_name": "PyTorch",
        "source_ref": "https://pytorch.org/docs/stable/index.html",
        "source_type": "official_documentation",
        "domain": "ai_ml",
        "skills": ["PyTorch", "Deep Learning", "Machine Learning"],
        "esco_uris": [],
        "license": "BSD-3-Clause",
        "verification_status": "verified",
    },
    {
        "title": "SHAP Explainability Documentation",
        "text": (
            "SHAP (SHapley Additive exPlanations) documentation for tree explainers, "
            "additive feature attributions, waterfall plots, and model interpretability."
        ),
        "source_name": "SHAP",
        "source_ref": "https://shap.readthedocs.io/en/latest/",
        "source_type": "official_documentation",
        "domain": "ai_ml",
        "skills": ["Machine Learning", "Python"],
        "esco_uris": [],
        "license": "MIT",
        "verification_status": "verified",
    },
    {
        "title": "Pandas User Guide",
        "text": (
            "Pandas data analysis library documentation covering DataFrames, indexing, "
            "data cleaning, grouping, time series, and tabular I/O."
        ),
        "source_name": "Pandas",
        "source_ref": "https://pandas.pydata.org/docs/",
        "source_type": "official_documentation",
        "domain": "data_science_analytics",
        "skills": ["Pandas", "Python"],
        "esco_uris": [],
        "license": "BSD-3-Clause",
        "verification_status": "verified",
    },
    {
        "title": "NumPy Official Documentation",
        "text": (
            "NumPy scientific computing documentation covering ndarray operations, "
            "broadcasting, linear algebra, and numerical vectorization."
        ),
        "source_name": "NumPy",
        "source_ref": "https://numpy.org/doc/stable/",
        "source_type": "official_documentation",
        "domain": "data_science_analytics",
        "skills": ["NumPy", "Python"],
        "esco_uris": [],
        "license": "BSD-3-Clause",
        "verification_status": "verified",
    },
    {
        "title": "Docker Official Documentation",
        "text": (
            "Docker containerization documentation covering Dockerfiles, multi-stage builds, "
            "container networking, volumes, and Docker Compose."
        ),
        "source_name": "Docker",
        "source_ref": "https://docs.docker.com/",
        "source_type": "official_documentation",
        "domain": "cloud_devops",
        "skills": ["Docker", "Linux"],
        "esco_uris": [],
        "license": "Apache-2.0",
        "verification_status": "verified",
    },
    {
        "title": "Kubernetes Official Documentation",
        "text": (
            "Kubernetes container orchestration documentation covering pods, deployments, "
            "services, ingress, RBAC, and cluster operations."
        ),
        "source_name": "Cloud Native Computing Foundation (Kubernetes)",
        "source_ref": "https://kubernetes.io/docs/home/",
        "source_type": "official_documentation",
        "domain": "cloud_devops",
        "skills": ["Kubernetes", "Docker"],
        "esco_uris": [],
        "license": "CC-BY-4.0",
        "verification_status": "verified",
    },
    {
        "title": "Terraform Documentation",
        "text": (
            "Terraform infrastructure-as-code documentation covering HCL configuration, "
            "providers, state management, modules, and plan/apply workflows."
        ),
        "source_name": "HashiCorp",
        "source_ref": "https://developer.hashicorp.com/terraform/docs",
        "source_type": "official_documentation",
        "domain": "cloud_devops",
        "skills": ["Terraform", "AWS"],
        "esco_uris": [],
        "license": "MPL-2.0",
        "verification_status": "verified",
    },
    {
        "title": "OWASP Top 10 Web Application Security Risks",
        "text": (
            "OWASP Top 10 standard awareness document covering broken access control, "
            "cryptographic failures, injection, insecure design, and security misconfiguration."
        ),
        "source_name": "OWASP Foundation",
        "source_ref": "https://owasp.org/www-project-top-ten/",
        "source_type": "official_documentation",
        "domain": "cybersecurity",
        "skills": ["Cybersecurity"],
        "esco_uris": [],
        "license": "CC-BY-SA-4.0",
        "verification_status": "verified",
    },
    {
        "title": "NIST Cybersecurity Framework",
        "text": (
            "NIST Cybersecurity Framework guidance organized around Govern, Identify, Protect, "
            "Detect, Respond, and Recover functions for managing cybersecurity risk."
        ),
        "source_name": "NIST",
        "source_ref": "https://www.nist.gov/cyberframework",
        "source_type": "official_documentation",
        "domain": "cybersecurity",
        "skills": ["Cybersecurity"],
        "esco_uris": [],
        "license": "Public Domain (US Government)",
        "verification_status": "verified",
    },
    {
        "title": "Pytest Official Documentation",
        "text": (
            "Pytest Python testing framework documentation covering fixtures, parametrization, "
            "mocking, markers, and automated regression test suites."
        ),
        "source_name": "Pytest",
        "source_ref": "https://docs.pytest.org/en/stable/",
        "source_type": "official_documentation",
        "domain": "qa_testing",
        "skills": ["Pytest", "Python"],
        "esco_uris": [],
        "license": "MIT",
        "verification_status": "verified",
    },
    {
        "title": "Playwright Python Documentation",
        "text": (
            "Playwright end-to-end browser automation documentation covering locators, "
            "assertions, network interception, and cross-browser testing."
        ),
        "source_name": "Microsoft Playwright",
        "source_ref": "https://playwright.dev/python/docs/intro",
        "source_type": "official_documentation",
        "domain": "qa_testing",
        "skills": ["Playwright", "Python"],
        "esco_uris": [],
        "license": "Apache-2.0",
        "verification_status": "verified",
    },
)

CURATED_CAREER_PATHWAYS: tuple[dict[str, Any], ...] = (
    {
        "title": "Career Pathway: Software Engineering",
        "text": (
            "Core software engineering progression starts with programming fundamentals, "
            "version control (Git), relational databases (SQL/PostgreSQL), automated testing, "
            "and REST API design (FastAPI/Django), advancing to distributed systems and architecture."
        ),
        "source_name": "Road2Hire Career Pathways",
        "source_ref": "road2hire://pathways/software_development",
        "source_type": "career_pathway",
        "domain": "software_development",
        "skills": ["Python", "SQL", "Git", "FastAPI", "PostgreSQL"],
        "esco_uris": [],
        "license": ROAD2HIRE_PATHWAY_LICENSE,
        "verification_status": "verified",
    },
    {
        "title": "Career Pathway: AI and Machine Learning Engineering",
        "text": (
            "AI/ML engineering progression builds on Python, linear algebra, and data manipulation "
            "before moving to supervised modeling (Scikit-learn), deep learning (PyTorch), "
            "leakage-free evaluation, model explainability (SHAP), and production ML deployment."
        ),
        "source_name": "Road2Hire Career Pathways",
        "source_ref": "road2hire://pathways/ai_ml",
        "source_type": "career_pathway",
        "domain": "ai_ml",
        "skills": ["Python", "Machine Learning", "Scikit-learn", "PyTorch", "Deep Learning"],
        "esco_uris": [],
        "license": ROAD2HIRE_PATHWAY_LICENSE,
        "verification_status": "verified",
    },
    {
        "title": "Career Pathway: Data Science and Analytics",
        "text": (
            "Data science and analytics progression pairs SQL querying and statistical reasoning "
            "with Python data analysis (Pandas, NumPy), data cleaning, exploratory visualization, "
            "and reproducible analytical reporting."
        ),
        "source_name": "Road2Hire Career Pathways",
        "source_ref": "road2hire://pathways/data_science_analytics",
        "source_type": "career_pathway",
        "domain": "data_science_analytics",
        "skills": ["SQL", "Python", "Pandas", "NumPy"],
        "esco_uris": [],
        "license": ROAD2HIRE_PATHWAY_LICENSE,
        "verification_status": "verified",
    },
    {
        "title": "Career Pathway: Cloud and DevOps Engineering",
        "text": (
            "Cloud and DevOps progression combines Linux and Git proficiency with containerization "
            "(Docker), orchestration (Kubernetes), CI/CD automation, infrastructure as code "
            "(Terraform), and cloud platform operations."
        ),
        "source_name": "Road2Hire Career Pathways",
        "source_ref": "road2hire://pathways/cloud_devops",
        "source_type": "career_pathway",
        "domain": "cloud_devops",
        "skills": ["Linux", "Docker", "Kubernetes", "Terraform", "CI/CD", "AWS"],
        "esco_uris": [],
        "license": ROAD2HIRE_PATHWAY_LICENSE,
        "verification_status": "verified",
    },
    {
        "title": "Career Pathway: Cybersecurity Engineering",
        "text": (
            "Cybersecurity progression builds on networking, operating systems, and secure coding "
            "(OWASP Top 10) before advancing to threat modeling, vulnerability management, "
            "cloud security controls, and risk frameworks such as NIST CSF."
        ),
        "source_name": "Road2Hire Career Pathways",
        "source_ref": "road2hire://pathways/cybersecurity",
        "source_type": "career_pathway",
        "domain": "cybersecurity",
        "skills": ["Cybersecurity", "Linux", "Python"],
        "esco_uris": [],
        "license": ROAD2HIRE_PATHWAY_LICENSE,
        "verification_status": "verified",
    },
    {
        "title": "Career Pathway: Quality Assurance and Test Automation",
        "text": (
            "QA and test automation progression starts with test design, regression planning, "
            "and API verification, advancing to unit/integration frameworks (Pytest), browser "
            "automation (Playwright/Selenium), and CI test pipeline integration."
        ),
        "source_name": "Road2Hire Career Pathways",
        "source_ref": "road2hire://pathways/qa_testing",
        "source_type": "career_pathway",
        "domain": "qa_testing",
        "skills": ["Pytest", "Playwright", "Python", "CI/CD"],
        "esco_uris": [],
        "license": ROAD2HIRE_PATHWAY_LICENSE,
        "verification_status": "verified",
    },
)


def classify_rag_domain(text: str) -> str:
    """Classify text into one of Road2Hire's prioritized tech domains."""
    blob = (text or "").casefold()
    for domain, keywords in _DOMAIN_RULES:
        if any(kw in blob for kw in keywords):
            return domain
    return "general_tech"


def _is_prioritized_occupation(occ: Any) -> bool:
    isco = str(getattr(occ, "isco_group", "") or "")
    if isco.startswith(("25", "35", "133")):
        return True
    blob = f"{getattr(occ, 'preferred_label', '')} {getattr(occ, 'description', '')}".casefold()
    return any(
        kw in blob
        for _, kws in _DOMAIN_RULES
        for kw in kws
    )


def _extract_esco_documents(taxonomy: ESCOTaxonomy) -> list[dict[str, Any]]:
    """Build knowledge documents from prioritized ESCO occupations, skills, and relations."""
    docs: list[dict[str, Any]] = []
    linked_skill_uris: set[str] = set()

    # 1. Prioritized ESCO Occupations + occupation-skill pathways
    for occ_uri in sorted(taxonomy.occupations):
        occ = taxonomy.occupations[occ_uri]
        if not _is_prioritized_occupation(occ):
            continue
        rels = taxonomy.occupation_to_skills.get(occ_uri, [])
        essential = sorted({r["skill_label"] for r in rels if r.get("relation_type") == "essential"})
        optional = sorted({r["skill_label"] for r in rels if r.get("relation_type") == "optional"})
        for r in rels:
            if r.get("skill_uri"):
                linked_skill_uris.add(r["skill_uri"])

        parts = [f"Occupation: {occ.preferred_label}."]
        if occ.isco_group:
            parts.append(f"ISCO Group: {occ.isco_group}.")
        if occ.description:
            parts.append(occ.description.strip())
        if occ.alt_labels:
            parts.append(f"Alternative titles: {', '.join(occ.alt_labels[:8])}.")
        if essential:
            parts.append(f"Essential ESCO skills: {', '.join(essential[:25])}.")
        if optional:
            parts.append(f"Optional ESCO skills: {', '.join(optional[:20])}.")

        full_text = " ".join(parts)
        domain = classify_rag_domain(f"{occ.preferred_label} {occ.description}")
        docs.append(
            {
                "doc_id": make_doc_id("esco_occupation", occ.concept_uri, occ.preferred_label),
                "title": f"ESCO Occupation: {occ.preferred_label}",
                "text": full_text,
                "source_name": "ESCO v1.x Occupations",
                "source_ref": occ.concept_uri,
                "source_type": "esco_occupation",
                "domain": domain,
                "skills": (essential + optional)[:25],
                "esco_uris": [occ.concept_uri],
                "license": ESCO_LICENSE,
                "verification_status": "verified",
            }
        )

    # 2. Linked ESCO Skills + Skill Relationships
    for skill_uri in sorted(linked_skill_uris):
        skill = taxonomy.skills.get(skill_uri)
        if skill is None:
            continue
        occ_names = sorted(
            {o["occupation_label"] for o in taxonomy.skill_to_occupations.get(skill_uri, [])}
        )
        parts = [f"Skill: {skill.preferred_label} ({skill.skill_type})."]
        if skill.description:
            parts.append(skill.description.strip())
        if skill.definition:
            parts.append(skill.definition.strip())
        if skill.scope_note:
            parts.append(skill.scope_note.strip())
        if skill.alt_labels:
            parts.append(f"Alternative labels: {', '.join(skill.alt_labels[:8])}.")
        if occ_names:
            parts.append(f"Associated occupations: {', '.join(occ_names[:10])}.")

        full_text = " ".join(parts)
        domain = classify_rag_domain(f"{skill.preferred_label} {skill.description}")
        docs.append(
            {
                "doc_id": make_doc_id("esco_skill", skill.concept_uri, skill.preferred_label),
                "title": f"ESCO Skill: {skill.preferred_label}",
                "text": full_text,
                "source_name": "ESCO v1.x Skills",
                "source_ref": skill.concept_uri,
                "source_type": "esco_skill",
                "domain": domain,
                "skills": [skill.preferred_label],
                "esco_uris": [skill.concept_uri],
                "license": ESCO_LICENSE,
                "verification_status": "verified",
            }
        )

        # Skill relationships document when broader/narrower/related links exist
        rel_items = taxonomy.skill_relations.get(skill_uri, [])
        broader = [taxonomy.skills[u].preferred_label for u in taxonomy.broader_skills.get(skill_uri, []) if u in taxonomy.skills]
        narrower = [taxonomy.skills[u].preferred_label for u in taxonomy.narrower_skills.get(skill_uri, []) if u in taxonomy.skills]
        related_labels = sorted(
            {taxonomy.skills[r["related_uri"]].preferred_label for r in rel_items if r.get("related_uri") in taxonomy.skills}
        )
        if broader or narrower or related_labels:
            rel_parts = [f"Skill relationships for {skill.preferred_label}."]
            if broader:
                rel_parts.append(f"Broader concepts: {', '.join(sorted(set(broader))[:10])}.")
            if narrower:
                rel_parts.append(f"Narrower concepts: {', '.join(sorted(set(narrower))[:10])}.")
            if related_labels:
                rel_parts.append(f"Related ESCO skills: {', '.join(related_labels[:15])}.")
            docs.append(
                {
                    "doc_id": make_doc_id("esco_relationship", f"{skill.concept_uri}#relations", skill.preferred_label),
                    "title": f"ESCO Skill Relationships: {skill.preferred_label}",
                    "text": " ".join(rel_parts),
                    "source_name": "ESCO v1.x Skill Relations",
                    "source_ref": f"{skill.concept_uri}#relations",
                    "source_type": "esco_relationship",
                    "domain": domain,
                    "skills": [skill.preferred_label] + related_labels[:10],
                    "esco_uris": [skill.concept_uri],
                    "license": ESCO_LICENSE,
                    "verification_status": "verified",
                }
            )

    return docs


def _load_learning_resource_documents(
    csv_path: Path | None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Load Learning_Resources.csv safely, marking unverified rows for exclusion."""
    summary = {"total_rows": 0, "verified_rows": 0, "unverified_rows": 0}
    if csv_path is None or not csv_path.is_file():
        return [], summary

    docs: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fp:
        reader = csv.DictReader(fp)
        for idx, row in enumerate(reader):
            summary["total_rows"] += 1
            title = str(row.get("Course_Title") or "").strip()
            skill = str(row.get("Skill_Name") or "").strip()
            provider = str(row.get("Provider") or "").strip()
            url = str(row.get("Course_URL") or "").strip()
            license_val = str(row.get("License") or "").strip()
            verified_flag = str(row.get("Verified") or "").strip().casefold()

            has_valid_url = url.startswith("https://")
            is_verified = (
                bool(title and skill and provider and has_valid_url)
                and is_license_reusable(license_val)
                and verified_flag in ("true", "1", "yes", "verified")
            )
            status = "verified" if is_verified else "unverified"
            if is_verified:
                summary["verified_rows"] += 1
            else:
                summary["unverified_rows"] += 1

            docs.append(
                {
                    "doc_id": make_doc_id("learning_resource", url or f"row:{idx}", title or f"Resource {idx}"),
                    "title": title or f"Unverified Resource {idx}",
                    "text": (
                        f"Learning resource for {skill}: {title} provided by {provider}. "
                        f"Difficulty: {row.get('Difficulty') or 'unspecified'}."
                    ),
                    "source_name": provider or "Learning_Resources.csv",
                    "source_ref": url or f"{csv_path.name}#row={idx}",
                    "source_type": "learning_resource",
                    "domain": classify_rag_domain(f"{skill} {title} {row.get('Category') or ''}"),
                    "skills": [skill] if skill else [],
                    "esco_uris": [],
                    "license": license_val or "unverified",
                    "verification_status": status,
                }
            )
    return docs, summary


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for block in iter(lambda: fp.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as fp:
        for rec in records:
            fp.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")


def _load_json_catalogs(
    catalogs_dir: Path | None,
) -> tuple[list[dict[str, Any]], dict[str, int], set[str]]:
    """Load curated JSON catalogs from catalogs_dir, returning docs, file counts, and loaded filenames."""
    if catalogs_dir is None or not catalogs_dir.is_dir():
        return [], {}, set()
    docs: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    loaded_names: set[str] = set()
    for p in sorted(catalogs_dir.glob("*.json")):
        try:
            items = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(items, list):
            continue
        loaded_names.add(p.name)
        counts[p.stem] = len(items)
        for item in items:
            if not isinstance(item, dict):
                continue
            copy_doc = dict(item)
            if (
                not copy_doc.get("doc_id")
                and copy_doc.get("source_type")
                and copy_doc.get("source_ref")
                and copy_doc.get("title")
            ):
                copy_doc["doc_id"] = make_doc_id(
                    str(copy_doc["source_type"]),
                    str(copy_doc["source_ref"]),
                    str(copy_doc["title"]),
                )
            docs.append(copy_doc)
    return docs, counts, loaded_names


def build_knowledge_base(
    *,
    output_dir: Path | str = DEFAULT_KB_OUTPUT_DIR,
    taxonomy: ESCOTaxonomy | None = None,
    learning_resources_csv: Path | str | None = DEFAULT_LEARNING_RESOURCES_CSV,
    catalogs_dir: Path | str | None = DEFAULT_CATALOGS_DIR,
    include_esco: bool = True,
    max_chunk_tokens: int = DEFAULT_MAX_CHUNK_TOKENS,
    overlap_tokens: int = DEFAULT_OVERLAP_TOKENS,
    use_minilm_tokenizer: bool = True,
) -> dict[str, Any]:
    """Build the Phase 11/11B RAG knowledge base deterministically under output_dir."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    raw_docs: list[dict[str, Any]] = []
    lr_path = Path(learning_resources_csv) if learning_resources_csv is not None else None
    cat_path = Path(catalogs_dir) if catalogs_dir is not None else None

    if include_esco:
        try:
            tax = taxonomy if taxonomy is not None else get_esco_taxonomy()
            raw_docs.extend(_extract_esco_documents(tax))
        except FileNotFoundError:
            # Graceful handling if ESCO directory is absent
            pass

    lr_docs, lr_summary = _load_learning_resource_documents(lr_path)
    raw_docs.extend(lr_docs)

    catalog_docs, catalog_counts, loaded_catalog_names = _load_json_catalogs(cat_path)
    raw_docs.extend(catalog_docs)

    if "official_docs.json" not in loaded_catalog_names:
        for doc in CURATED_OFFICIAL_DOCS:
            copy_doc = dict(doc)
            copy_doc["doc_id"] = make_doc_id(copy_doc["source_type"], copy_doc["source_ref"], copy_doc["title"])
            raw_docs.append(copy_doc)

    if "career_pathways.json" not in loaded_catalog_names:
        for doc in CURATED_CAREER_PATHWAYS:
            copy_doc = dict(doc)
            copy_doc["doc_id"] = make_doc_id(copy_doc["source_type"], copy_doc["source_ref"], copy_doc["title"])
            raw_docs.append(copy_doc)

    # Deduplicate external HTTP URLs before processing (keeping first verified occurrence)
    seen_urls: set[str] = set()
    url_deduped_docs: list[dict[str, Any]] = []
    duplicate_urls_removed = 0
    for doc in raw_docs:
        ref = str(doc.get("source_ref") or "").strip()
        if ref.startswith(("https://", "http://")):
            ref_key = ref.rstrip("/").casefold()
            if ref_key in seen_urls:
                duplicate_urls_removed += 1
                continue
            seen_urls.add(ref_key)
        url_deduped_docs.append(doc)

    tokenizer = get_minilm_tokenizer(local_files_only=True) if use_minilm_tokenizer else None
    trusted_docs, chunks, proc_stats = process_documents(
        url_deduped_docs,
        max_tokens=max_chunk_tokens,
        overlap_tokens=overlap_tokens,
        tokenizer=tokenizer,
    )
    proc_stats["duplicate_urls_removed"] = duplicate_urls_removed

    domain_dist = dict(sorted(Counter(d["domain"] for d in trusted_docs).items()))
    source_type_dist = dict(sorted(Counter(d["source_type"] for d in trusted_docs).items()))
    chunk_domain_dist = dict(sorted(Counter(c["domain"] for c in chunks).items()))
    chunk_source_type_dist = dict(sorted(Counter(c["source_type"] for c in chunks).items()))

    docs_path = out_dir / "documents.jsonl"
    chunks_path = out_dir / "chunks.jsonl"
    manifest_path = out_dir / "source_manifest.json"
    stats_path = out_dir / "kb_stats.json"
    meta_path = out_dir / "metadata.json"

    _write_jsonl(docs_path, trusted_docs)
    _write_jsonl(chunks_path, chunks)

    source_manifest = {
        "schema_version": RAG_KB_SCHEMA_VERSION,
        "sources": [
            {
                "source_name": "ESCO v1.x Taxonomy & Knowledge Graph",
                "source_type": "esco_occupation / esco_skill / esco_relationship",
                "license": ESCO_LICENSE,
                "verification_status": "verified",
                "included": include_esco,
            },
            {
                "source_name": "Learning_Resources.csv",
                "source_type": "learning_resource",
                "path": str(lr_path) if lr_path else None,
                "total_rows": lr_summary["total_rows"],
                "verified_rows": lr_summary["verified_rows"],
                "excluded_unverified_rows": lr_summary["unverified_rows"],
            },
            {
                "source_name": "Curated Phase 11B JSON Catalogs",
                "catalogs_dir": str(cat_path) if cat_path else None,
                "catalog_record_counts": catalog_counts,
            },
        ],
    }
    manifest_path.write_text(
        json.dumps(source_manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    kb_stats = {
        "schema_version": RAG_KB_SCHEMA_VERSION,
        "processing": proc_stats,
        "learning_resources_csv": lr_summary,
        "catalog_input_counts": catalog_counts,
        "documents_by_domain": domain_dist,
        "documents_by_source_type": source_type_dist,
        "chunks_by_domain": chunk_domain_dist,
        "chunks_by_source_type": chunk_source_type_dist,
        "max_chunk_tokens": max_chunk_tokens,
        "overlap_tokens": overlap_tokens,
        "tokenizer_used": DEFAULT_MINILM_MODEL_NAME if tokenizer is not None else "wordpiece_approx_fallback",
    }
    stats_path.write_text(
        json.dumps(kb_stats, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    metadata = {
        "schema_version": RAG_KB_SCHEMA_VERSION,
        "kb_version": "1.1.0",
        "files": {
            "documents.jsonl": {"sha256": _sha256_file(docs_path), "record_count": len(trusted_docs)},
            "chunks.jsonl": {"sha256": _sha256_file(chunks_path), "record_count": len(chunks)},
            "source_manifest.json": {"sha256": _sha256_file(manifest_path)},
            "kb_stats.json": {"sha256": _sha256_file(stats_path)},
        },
    }
    meta_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    return {
        "output_dir": str(out_dir),
        "metadata": metadata,
        "stats": kb_stats,
        "manifest": source_manifest,
    }


if __name__ == "__main__":
    result = build_knowledge_base()
    print(json.dumps(result["stats"], indent=2))
