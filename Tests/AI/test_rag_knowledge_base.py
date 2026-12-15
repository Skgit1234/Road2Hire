"""Automated tests for Phase 11 RAG Knowledge Base Preparation."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from AI.RAG import (
    RAG_KB_SCHEMA_VERSION,
    build_knowledge_base,
    chunk_text,
    clean_text,
    deduplicate_documents,
    detect_pii_signals,
    is_license_reusable,
    make_chunk_id,
    make_doc_id,
    process_documents,
    validate_knowledge_chunk,
    validate_knowledge_document,
)


def _sample_doc(**overrides):
    base = {
        "doc_id": make_doc_id("official_documentation", "https://docs.python.org/3/", "Python Docs"),
        "title": "Python Docs",
        "text": "Python is a general-purpose programming language with rich standard libraries.",
        "source_name": "Python Software Foundation",
        "source_ref": "https://docs.python.org/3/",
        "source_type": "official_documentation",
        "domain": "software_development",
        "skills": ["Python"],
        "esco_uris": [],
        "license": "PSF-2.0",
        "verification_status": "verified",
    }
    base.update(overrides)
    return base


def test_schema_validation_for_documents_and_chunks() -> None:
    doc = _sample_doc()
    assert validate_knowledge_document(doc) == []

    bad_doc = _sample_doc(source_type="invalid_type", domain="bad_domain", title="   ")
    errs = validate_knowledge_document(bad_doc)
    assert len(errs) >= 3

    chunk = {
        "doc_id": doc["doc_id"],
        "chunk_id": make_chunk_id(doc["doc_id"], 0),
        "chunk_index": 0,
        "token_count": 12,
        "title": doc["title"],
        "text": doc["text"],
        "source_name": doc["source_name"],
        "source_ref": doc["source_ref"],
        "source_type": doc["source_type"],
        "domain": doc["domain"],
        "skills": doc["skills"],
        "esco_uris": doc["esco_uris"],
        "license": doc["license"],
        "verification_status": doc["verification_status"],
    }
    assert validate_knowledge_chunk(chunk) == []
    assert validate_knowledge_chunk({**chunk, "token_count": 0, "chunk_index": -1})


def test_text_cleaning_and_duplicate_removal() -> None:
    raw = "<p>Hello &amp; welcome\u00a0to   Python.</p>\r\n\r\n\r\nLine two."
    assert clean_text(raw) == "Hello & welcome to Python.\n\nLine two."

    d1 = _sample_doc()
    d2 = _sample_doc(text="  Python is a general-purpose   programming language with rich standard libraries. ")
    d3 = _sample_doc(title="FastAPI Docs", source_ref="https://fastapi.tiangolo.com/", text="FastAPI docs.")
    unique, removed = deduplicate_documents([d1, d2, d3])
    assert removed == 1
    assert len(unique) == 2


def test_chunking_respects_max_tokens_and_overlap() -> None:
    long_sentences = " ".join(
        f"Sentence number {i} explains Python, Docker, Kubernetes, and SQL engineering practices."
        for i in range(40)
    )
    chunks = chunk_text(long_sentences, max_tokens=80, overlap_tokens=16, tokenizer=None)
    assert len(chunks) > 2
    for ch in chunks:
        assert ch["token_count"] <= 80
        assert ch["text"].strip()


def test_licensing_verification_and_privacy_filtering() -> None:
    valid = _sample_doc()
    unverified = _sample_doc(
        title="Unverified Course",
        source_ref="https://example.com/course",
        source_type="learning_resource",
        verification_status="unverified",
    )
    restricted = _sample_doc(
        title="Proprietary Guide",
        source_ref="internal://proprietary",
        license="Proprietary - All Rights Reserved",
    )
    with_email = _sample_doc(
        title="Candidate Note",
        source_ref="note://1",
        text="Contact candidate at alex.candidate@example.com for details.",
    )
    with_phone = _sample_doc(
        title="Candidate Phone",
        source_ref="note://2",
        text="Call +1 (555) 123-4567 regarding interview.",
    )
    invalid = {"title": "Broken"}

    assert is_license_reusable("MIT") is True
    assert is_license_reusable("Restricted Internal") is False
    assert detect_pii_signals(with_email["text"]) == ["email"]
    assert detect_pii_signals(with_phone["text"]) == ["phone"]

    docs, chunks, stats = process_documents(
        [valid, unverified, restricted, with_email, with_phone, invalid],
        tokenizer=None,
    )
    assert len(docs) == 1
    assert len(chunks) >= 1
    assert stats["excluded_unverified"] == 1
    assert stats["excluded_license"] == 1
    assert stats["excluded_pii"] == 2
    assert stats["excluded_invalid"] == 1


def test_deterministic_build_and_missing_sources_graceful_handling(tmp_path: Path) -> None:
    fake_tax = SimpleNamespace(
        occupations={
            "http://data.europa.eu/esco/occupation/1": SimpleNamespace(
                concept_uri="http://data.europa.eu/esco/occupation/1",
                preferred_label="Software developer",
                isco_group="2512",
                description="Develops and tests software applications.",
                alt_labels=["Software engineer"],
            )
        },
        skills={
            "http://data.europa.eu/esco/skill/py": SimpleNamespace(
                concept_uri="http://data.europa.eu/esco/skill/py",
                preferred_label="Python (computer programming)",
                skill_type="knowledge",
                reuse_level="sector-specific",
                description="Programming in Python.",
                definition="",
                scope_note="",
                alt_labels=["Python"],
            )
        },
        occupation_to_skills={
            "http://data.europa.eu/esco/occupation/1": [
                {
                    "skill_uri": "http://data.europa.eu/esco/skill/py",
                    "skill_label": "Python (computer programming)",
                    "relation_type": "essential",
                }
            ]
        },
        skill_to_occupations={
            "http://data.europa.eu/esco/skill/py": [
                {"occupation_label": "Software developer"}
            ]
        },
        skill_relations={},
        broader_skills={},
        narrower_skills={},
    )

    out1 = tmp_path / "kb1"
    out2 = tmp_path / "kb2"
    missing_csv = tmp_path / "does_not_exist.csv"

    r1 = build_knowledge_base(
        output_dir=out1,
        taxonomy=fake_tax,  # type: ignore[arg-type]
        learning_resources_csv=missing_csv,
        use_minilm_tokenizer=False,
    )
    r2 = build_knowledge_base(
        output_dir=out2,
        taxonomy=fake_tax,  # type: ignore[arg-type]
        learning_resources_csv=missing_csv,
        use_minilm_tokenizer=False,
    )

    assert r1["metadata"]["schema_version"] == RAG_KB_SCHEMA_VERSION
    assert r1["metadata"]["files"] == r2["metadata"]["files"]

    # Verify source attribution on persisted JSONL records
    doc_lines = (out1 / "documents.jsonl").read_text(encoding="utf-8").strip().splitlines()
    chunk_lines = (out1 / "chunks.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(doc_lines) == r1["stats"]["processing"]["verified_documents"]
    assert len(chunk_lines) == r1["stats"]["processing"]["total_chunks"]
    for line in doc_lines:
        rec = json.loads(line)
        assert validate_knowledge_document(rec) == []
        assert rec["verification_status"] == "verified"
        assert is_license_reusable(rec["license"])


def test_learning_resources_csv_filters_unverified_rows(tmp_path: Path) -> None:
    csv_path = tmp_path / "Learning_Resources.csv"
    csv_path.write_text(
        "Resource_Id,Skill_Name,Category,Provider,Course_Title,Difficulty,Duration_Hours,Certificate,Course_URL,License,Verified\n"
        "1,Python,Software,Python.org,Python Tutorial,Beginner,5,No,https://docs.python.org/3/tutorial/,PSF-2.0,true\n"
        "2,Docker,Cloud,Unknown,Unverified Course,Beginner,3,No,http://insecure.example.com,Unknown,false\n",
        encoding="utf-8",
    )
    out = tmp_path / "kb_lr"
    res = build_knowledge_base(
        output_dir=out,
        include_esco=False,
        learning_resources_csv=csv_path,
        catalogs_dir=tmp_path / "no_catalogs",
        use_minilm_tokenizer=False,
    )
    assert res["stats"]["learning_resources_csv"] == {
        "total_rows": 2,
        "verified_rows": 1,
        "unverified_rows": 1,
    }
    assert res["stats"]["processing"]["excluded_unverified"] == 1


def test_phase11b_catalog_enrichment_dedup_url_and_url_verified_filter(tmp_path: Path) -> None:
    cat_dir = tmp_path / "catalogs"
    cat_dir.mkdir()
    (cat_dir / "official_docs.json").write_text(
        json.dumps(
            [
                _sample_doc(
                    title="Python Docs A",
                    source_ref="https://docs.python.org/3/",
                    metadata={"url_verified": True, "content_origin": "external_official"},
                ),
                _sample_doc(
                    title="Python Docs Duplicate URL",
                    source_ref="https://docs.python.org/3",
                    metadata={"url_verified": True, "content_origin": "external_official"},
                ),
                _sample_doc(
                    title="Broken URL Resource",
                    source_ref="https://example.com/missing-404",
                    metadata={"url_verified": False, "content_origin": "external_official"},
                ),
            ]
        ),
        encoding="utf-8",
    )
    (cat_dir / "project_recommendations.json").write_text(
        json.dumps(
            [
                _sample_doc(
                    title="Portfolio Project: FastAPI Service",
                    source_ref="road2hire://projects/sw/01",
                    source_type="project_recommendation",
                    domain="software_development",
                    skills=["FastAPI", "Python"],
                    license="Road2Hire Curated / ESCO-Derived (CC-BY-4.0)",
                    metadata={"content_origin": "synthesized_guidance", "difficulty": "beginner"},
                )
            ]
        ),
        encoding="utf-8",
    )

    out = tmp_path / "kb_11b"
    res = build_knowledge_base(
        output_dir=out,
        include_esco=False,
        catalogs_dir=cat_dir,
        learning_resources_csv=tmp_path / "missing.csv",
        use_minilm_tokenizer=False,
    )
    proc = res["stats"]["processing"]
    assert proc["duplicate_urls_removed"] == 1
    assert proc["excluded_unverified"] == 1
    assert "project_recommendation" in res["stats"]["documents_by_source_type"]


def test_phase11b_real_catalogs_cover_all_six_domains_and_zero_duplicate_urls() -> None:
    from AI.RAG import DEFAULT_CATALOGS_DIR

    expected_domains = {
        "software_development",
        "ai_ml",
        "data_science_analytics",
        "cloud_devops",
        "cybersecurity",
        "qa_testing",
    }
    seen_urls: set[str] = set()
    domains_found: set[str] = set()
    for p in sorted(DEFAULT_CATALOGS_DIR.glob("*.json")):
        items = json.loads(p.read_text(encoding="utf-8"))
        for it in items:
            assert validate_knowledge_document({**it, "doc_id": make_doc_id(it["source_type"], it["source_ref"], it["title"])}) == []
            domains_found.add(it["domain"])
            ref = str(it["source_ref"]).strip()
            if ref.startswith(("https://", "http://")):
                norm = ref.rstrip("/").casefold()
                assert norm not in seen_urls, f"Duplicate URL in catalogs: {ref}"
                seen_urls.add(norm)
    assert expected_domains <= domains_found
