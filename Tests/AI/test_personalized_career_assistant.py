"""Automated mocked tests for Phase 15 Personalized AI Career Assistant."""

from __future__ import annotations

import copy
import hashlib
from unittest.mock import patch

import numpy as np

from AI.RAG import (
    EMBEDDING_DIMENSION,
    BM25KeywordRetriever,
    ConversationManager,
    FAISSVectorStore,
    HybridRetriever,
    OllamaClient,
    PersonalizedCareerAssistant,
    build_personalized_retrieval_query,
    classify_intent,
    extract_assessment_context,
    validate_assessment_consistency,
)


class _StubEncoder:
    def encode(
        self,
        texts: list[str],
        batch_size: int = 64,
        show_progress_bar: bool = False,
        convert_to_numpy: bool = True,
        normalize_embeddings: bool = True,
    ) -> np.ndarray:
        vecs = np.zeros((len(texts), EMBEDDING_DIMENSION), dtype=np.float32)
        for i, txt in enumerate(texts):
            cf = txt.casefold()
            if "docker" in cf or "kubernetes" in cf or "terraform" in cf:
                vecs[i, 0] += 3.0
            if "python" in cf or "fastapi" in cf:
                vecs[i, 1] += 3.0
            if "pytest" in cf or "interview" in cf:
                vecs[i, 2] += 3.0
            digest = hashlib.sha256(cf.encode("utf-8")).digest()
            slot = 16 + (digest[0] % 64)
            vecs[i, slot] += 0.25
        if normalize_embeddings:
            norms = np.linalg.norm(vecs, axis=1, keepdims=True)
            vecs = (vecs / norms).astype(np.float32)
        return vecs


def _sample_chunks() -> list[dict]:
    return [
        {
            "chunk_id": "doc_dk::chunk_0000",
            "doc_id": "doc_dk",
            "chunk_index": 0,
            "token_count": 20,
            "title": "Skill Learning Sequence: Containers to Kubernetes Sequence",
            "text": "Learn Docker containers before Kubernetes Pods and Deployments.",
            "source_name": "Road2Hire Curated Career Guidance",
            "source_ref": "road2hire://skill_sequences/cloud_devops/02",
            "source_type": "skill_sequence",
            "domain": "cloud_devops",
            "skills": ["Docker", "Kubernetes"],
            "esco_uris": [],
            "license": "Road2Hire Curated / ESCO-Derived (CC-BY-4.0)",
            "verification_status": "verified",
            "metadata": {"content_origin": "synthesized_guidance"},
        },
        {
            "chunk_id": "doc_proj::chunk_0000",
            "doc_id": "doc_proj",
            "chunk_index": 0,
            "token_count": 18,
            "title": "Portfolio Project (Intermediate): Kubernetes Deployment with Health Probes",
            "text": "Build a Kubernetes Deployment with Docker and Terraform.",
            "source_name": "Road2Hire Curated Career Guidance",
            "source_ref": "road2hire://projects/cloud_devops/04",
            "source_type": "project_recommendation",
            "domain": "cloud_devops",
            "skills": ["Kubernetes", "Docker", "Terraform"],
            "esco_uris": [],
            "license": "Road2Hire Curated / ESCO-Derived (CC-BY-4.0)",
            "verification_status": "verified",
            "metadata": {"content_origin": "synthesized_guidance"},
        },
        {
            "chunk_id": "doc_py::chunk_0000",
            "doc_id": "doc_py",
            "chunk_index": 0,
            "token_count": 16,
            "title": "Microsoft Learn: Python for Beginners",
            "text": "Free structured Python learning path for beginners.",
            "source_name": "Microsoft Learn",
            "source_ref": "https://learn.microsoft.com/en-us/training/paths/beginner-python/",
            "source_type": "learning_resource",
            "domain": "software_development",
            "skills": ["Python"],
            "esco_uris": [],
            "license": "CC-BY-4.0",
            "verification_status": "verified",
            "metadata": {"content_origin": "external_free_resource"},
        },
    ]


def _make_retriever() -> HybridRetriever:
    enc = _StubEncoder()
    chunks = _sample_chunks()
    vecs = enc.encode([f"{c['title']}: {c['text']}" for c in chunks])
    vstore = FAISSVectorStore.build(
        chunks,
        vecs,
        kb_version="1.1.0",
        kb_chunks_sha256="abc",
        embedding_model_config={"model_name": "stub", "dimension": EMBEDDING_DIMENSION},
    )
    bm25 = BM25KeywordRetriever(chunks)
    return HybridRetriever(vector_store=vstore, keyword_retriever=bm25, model=enc)


def _sample_assessment(*, abstain: bool = False) -> dict:
    return {
        "schema_version": "2.0.0",
        "analysis_mode": "job_description",
        "status": "success_with_warnings",
        "candidate_profile": {
            "candidate_id": "PRIVATE_CAND_999",
            "name": "Alex Private",
            "email": "alex@private.example",
            "phone": "555-0199",
            "experience": [{"company": "Secret Corp", "description": "Raw resume text"}],
        },
        "job_requirements": {
            "job_title": "DevOps Engineer",
            "domain": "cloud_devops",
            "seniority": "unspecified",
            "required_skills": [
                {"normalized_name": "Python"},
                {"normalized_name": "Docker"},
                {"normalized_name": "Kubernetes"},
            ],
            "preferred_skills": [{"normalized_name": "Terraform"}],
            "experience_requirements": {"min_years": 3.0, "max_years": None},
            "education_requirements": {"minimum_level": None, "fields_of_study": [], "is_required": None},
        },
        "skill_gap": {
            "job_title": "DevOps Engineer",
            "matched_skills": [{"requirement": "Python"}],
            "partial_matches": [],
            "missing_required_skills": [{"requirement": "Docker"}, {"requirement": "Kubernetes"}],
            "missing_preferred_skills": [{"requirement": "Terraform"}],
            "required_coverage": 0.3333,
            "preferred_coverage": 0.0,
            "overall_skill_compatibility": 0.25,
        },
        "readiness_prediction": {
            "enabled": True,
            "experimental": True,
            "production_active": False,
            "status": "abstained_ood" if abstain else "reliable_experimental",
            "should_abstain": abstain,
            "abstention_reasons": ["Out-of-distribution input"] if abstain else [],
            "predicted_class": None if abstain else "Developing",
            "class_probabilities": {} if abstain else {"Developing": 0.85, "Job Ready": 0.05, "Not Ready": 0.10},
            "evidence_completeness": 0.45 if abstain else 0.9,
        },
        "ood_diagnostics": {
            "is_ood": abstain,
            "evidence_completeness": 0.45 if abstain else 0.9,
            "ood_reasons": ["Low completeness"] if abstain else [],
        },
        "shap_explanation": {
            "human_readable_summary": "Top supporting factor: essential_skill_coverage (+1.20).",
            "top_positive_factors": [("essential_skill_coverage", 1.2)],
            "top_negative_factors": [("missing_essential_count", -1.5)],
        },
        "learning_roadmap": {
            "job_title": "DevOps Engineer",
            "domain": "cloud_devops",
            "total_stages": 2,
            "total_learning_items": 3,
            "stages": [{"stage_number": 1, "title": "Stage 1", "learning_items": [{"skill_name": "Docker"}]}],
        },
        "warnings": ["Candidate experience years unavailable."],
        "limitations": ["Experimental readiness model only."],
    }


def test_context_extraction_readonly_privacy_and_missing_values() -> None:
    raw = _sample_assessment()
    snapshot = copy.deepcopy(raw)
    ctx = extract_assessment_context(raw)
    assert raw == snapshot  # Never mutated
    assert ctx is not None
    assert ctx["job_title"] == "DevOps Engineer"
    assert ctx["preferred_coverage"] == 0.0
    assert ctx["education_requirements"]["minimum_level"] is None

    serialized = str(ctx)
    for pii in ("PRIVATE_CAND_999", "Alex Private", "alex@private.example", "555-0199", "Secret Corp", "Raw resume text"):
        assert pii not in serialized


def test_personalized_query_construction_and_intent_routing() -> None:
    ctx = extract_assessment_context(_sample_assessment())
    assert classify_intent("Create a 4-week roadmap for my target job.", has_assessment=True) == "roadmap_request"
    assert classify_intent("Explain the SHAP factors influencing my score.", has_assessment=True) == "shap_explanation"
    q, flt = build_personalized_retrieval_query("How can I improve my skills?", ctx, "missing_skills")
    assert "Docker" in q and "Kubernetes" in q
    assert flt == {"domain": "cloud_devops"}


def test_deterministic_readiness_abstention_and_shap_consistency() -> None:
    client = OllamaClient()
    assistant = PersonalizedCareerAssistant(retriever=_make_retriever(), llm_client=client)

    with patch.object(client, "generate") as mock_gen:
        # Abstained readiness must clearly report abstention without calling LLM
        ab_res = assistant.ask("Why did I receive this readiness assessment?", assessment=_sample_assessment(abstain=True))
        assert ab_res["status"] == "success"
        assert "ABSTAINED" in ab_res["answer"]
        assert "not be treated as a reliable" in ab_res["answer"]

        # SHAP explanation must match exact values without calling LLM
        sh_res = assistant.ask("Explain the factors influencing my prediction.", assessment=_sample_assessment(abstain=False))
        assert "essential_skill_coverage (+1.2000)" in sh_res["answer"]
        mock_gen.assert_not_called()

    assert validate_assessment_consistency("You are definitely Job Ready.", extract_assessment_context(_sample_assessment(abstain=True)))


def test_structured_roadmap_followup_session_isolation_and_replacement() -> None:
    client = OllamaClient()
    assistant = PersonalizedCareerAssistant(retriever=_make_retriever(), llm_client=client)

    s1 = assistant.conversations.create_session(assessment=_sample_assessment())
    s2 = assistant.conversations.create_session()  # Isolated general session

    with patch.object(
        client,
        "generate",
        return_value={
            "status": "success",
            "text": "Start with Docker and Kubernetes [S1] and build a project [S2].",
            "model": "llama3.2:3b",
            "usage": {"prompt_tokens": 150, "completion_tokens": 20, "total_tokens": 170},
            "timings": {"wall_latency_ms": 50.0},
            "error": None,
        },
    ):
        r1 = assistant.ask("Create a four-week roadmap. I can study 2 hours daily.", session_id=s1)
        assert r1["status"] == "success"
        assert r1["structured_roadmap"] is not None
        assert r1["structured_roadmap"]["target_role"] == "DevOps Engineer"
        assert "4 weeks" in r1["structured_roadmap"]["estimated_duration"]
        assert "2 hours daily" in r1["structured_roadmap"]["study_time_assumptions"]

        # Follow-up in s1 inherits missing skills
        f_res = assistant.ask("Suggest a project using those skills.", session_id=s1)
        assert f_res["used_assessment_context"] is True

        # s2 remains isolated with zero assessment context
        g_res = assistant.ask("Suggest beginner Python learning resources.", session_id=s2)
        assert g_res["used_assessment_context"] is False

    # Replacing assessment clears stale history in s1
    new_ass = _sample_assessment()
    new_ass["job_requirements"]["job_title"] = "ML Engineer"
    new_ass["skill_gap"]["missing_required_skills"] = [{"requirement": "PyTorch"}]
    assistant.conversations.set_assessment(s1, new_ass)
    assert assistant.conversations.get_session(s1)["history"] == []


def test_ollama_unavailable_fallback_and_insufficient_evidence() -> None:
    client = OllamaClient()
    assistant = PersonalizedCareerAssistant(retriever=_make_retriever(), llm_client=client)

    # Insufficient evidence without assessment
    insuff = assistant.ask("What is the best recipe for sourdough pizza crust?")
    assert insuff["status"] == "insufficient_evidence"

    # Deterministic roadmap succeeds without calling Ollama; non-roadmap LLM query falls back cleanly
    with patch.object(
        client,
        "generate",
        return_value={
            "status": "unavailable",
            "text": "",
            "model": "llama3.2:3b",
            "usage": {},
            "timings": {"wall_latency_ms": 5.0},
            "error": "Connection refused",
        },
    ) as mock_gen:
        rm_down = assistant.ask("Create a 30-day roadmap for Docker and Kubernetes.", assessment=_sample_assessment())
        mock_gen.assert_not_called()
        assert rm_down["status"] == "success"
        assert rm_down["structured_roadmap"] is not None
        assert "30 days" in rm_down["structured_roadmap"]["estimated_duration"]

        llm_down = assistant.ask("What free learning resources do you recommend for Docker?", assessment=_sample_assessment())
        assert llm_down["status"] == "llm_unavailable"
