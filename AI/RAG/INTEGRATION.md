# Road2Hire — RAG Backend & Frontend Integration Contract (Phase 17)

This document specifies the exact Python interfaces, JSON response contract, operational constraints, and security requirements for integrating `AI/RAG` into the FastAPI backend (`Backend/Api/assistant.py`) and Next.js frontend.

## 1. Public Python Entry Points

```python
from AI.RAG import (
    RAGPipeline,
    get_rag_pipeline,
    answer_career_query,
    validate_rag_response,
    RAG_RESPONSE_SCHEMA_VERSION,
    RAG_PIPELINE_VERSION,
)
```

### Initializing & Reusing the Pipeline
Initialize **once** at FastAPI startup (or lazily via `get_rag_pipeline()`), rather than per HTTP request, so `all-MiniLM-L6-v2` and the `8,630`-vector FAISS `IndexFlatIP` index are loaded once in memory:

```python
rag = get_rag_pipeline()
```

### Session Lifecycle & Asking Questions

```python
# 1. General question (no assessment)
res = rag.ask("How should I learn Docker and Kubernetes?")

# 2. Personalized session from an existing analyze_resume_for_job() JSON result
sid = rag.start_session(assessment=completed_assessment_json)
res1 = rag.ask("Explain my missing skills.", session_id=sid)
res2 = rag.ask("Create a four-week roadmap for those skills.", session_id=sid)

# 3. Follow-up question
res3 = rag.ask("Suggest a project using these skills.", session_id=sid)

# 4. Replace assessment when target job changes (clears stale history automatically)
rag.set_assessment(sid, new_assessment_json)

# 5. Reset or close session
rag.reset_session(sid, clear_assessment=False)
rag.close_session(sid)

# One-call convenience helper:
res = answer_career_query("How should I learn Python?", assessment=completed_assessment_json)
```

**Important:** Do **not** re-run `analyze_resume_for_job()` on every chat message. Pass the stored assessment JSON from the database/session into `start_session(assessment=...)` or `ask(..., assessment=...)`.

## 2. Canonical Response Schema (`schema_version = "1.0.0"`)

All `RAGPipeline.ask()` and `answer_career_query()` responses are strictly JSON-serializable (`NaN`/`Infinity` converted to `null`) and conform to:

```json
{
  "schema_version": "1.0.0",
  "pipeline_version": "1.0.0",
  "status": "success",
  "session_id": "sess_a1b2c3d4e5f6",
  "intent": "roadmap_request",
  "answer": "Start with Docker basics [S1] before Kubernetes...",
  "used_assessment_context": true,
  "assessment_evidence": {
    "job_title": "DevOps Engineer",
    "domain": "cloud_devops",
    "missing_required_skills": ["Docker", "Kubernetes"],
    "partial_matches": ["Linux"],
    "missing_preferred_skills": ["Terraform"]
  },
  "sources": [
    {
      "citation_id": "S1",
      "doc_id": "doc_1234567890abcdef",
      "chunk_id": "doc_1234567890abcdef::chunk_0000",
      "title": "Skill Learning Sequence: Containers to Kubernetes Sequence",
      "source_name": "Road2Hire Curated Career Guidance",
      "source_ref": "road2hire://skill_sequences/cloud_devops/02",
      "source_type": "skill_sequence",
      "origin_label": "Road2Hire Synthesized Guidance",
      "domain": "cloud_devops"
    }
  ],
  "structured_roadmap": {
    "target_role": "DevOps Engineer",
    "estimated_duration": "4 weeks (requested; estimated pacing)",
    "study_time_assumptions": "1-2 hours daily (assumed default)",
    "ordered_stages": [
      {
        "stage_number": 1,
        "title": "Stage 1: Priority Required Skills for DevOps Engineer",
        "skills_covered": ["Docker", "Kubernetes"],
        "learning_objectives": ["..."],
        "recommended_resources": [],
        "practical_exercises": ["..."],
        "milestones": ["..."]
      }
    ],
    "capstone_project": {
      "title": "DevOps Engineer End-to-End Portfolio Capstone",
      "skills_applied": ["Docker", "Kubernetes"],
      "deliverable": "..."
    },
    "advisory_disclaimer": "Advisory learning plan... does not guarantee mastery, employment, or readiness improvement."
  },
  "retrieval_metadata": {
    "mode": "hybrid",
    "top_k": 4,
    "expand_esco": false,
    "index_available": true,
    "keyword_available": true
  },
  "generation_metadata": {
    "model": "llama3.2:3b",
    "usage": {"prompt_tokens": 520, "completion_tokens": 210, "total_tokens": 730},
    "citation_validation": {
      "citations_found": ["S1"],
      "valid_citations": ["S1"],
      "invalid_citations": [],
      "fabricated_urls": [],
      "has_valid_citations": true
    },
    "safety": {"prompt_injection_detected": false, "signals": []}
  },
  "warnings": [],
  "limitations": [],
  "timings": {"context_ms": 0.1, "retrieval_ms": 24.1, "total_ms": 18200.5}
}
```

### Supported `status` Values
- `success` / `success_with_warnings`
- `insufficient_evidence` (abstained safely; no sources fabricated)
- `unsupported_request` (prompt injection or unsupported scope rejected)
- `invalid_input` (empty or oversized question)
- `llm_unavailable` / `generation_timeout` (retrieved `sources` and deterministic assessment/roadmap fallback are still returned when available)
- `kb_unavailable` / `stale_index` (direct assessment queries like SHAP/readiness/compatibility still succeed deterministically)
- `internal_error` (no internal tracebacks or local paths exposed)

## 3. Backend Integration Guidance (Member 2)

1. **Endpoint Integration (`Backend/Api/assistant.py`)**:
   - Replace the `503` stub on `POST /assistant/messages` with a call to `get_rag_pipeline().ask(...)`.
   - For personalized requests, load the authenticated user's completed assessment JSON from PostgreSQL and pass it via `assessment=...` (or attach to their session).
2. **Authentication & Session Ownership (CRITICAL)**:
   - An in-memory `session_id` alone is **NOT authorization**. The backend MUST bind `session_id` to `user.id` in backend storage/state and reject requests attempting to access another user's `session_id` with HTTP `403`.
3. **Process-Local In-Memory Sessions**:
   - `ConversationManager` stores sessions in process memory (`dict`). Multi-worker FastAPI deployments (e.g., `uvicorn --workers 4`) do **not** share in-memory sessions across workers; either run a single worker for local CPU inference or persist session turns in PostgreSQL/Redis keyed by `(user_id, session_id)`.
4. **Bounded Concurrency for Local CPU Ollama**:
   - `llama3.2:3b` on CPU runs at ~14 tokens/sec (`~16–38s` per LLM turn). Use a bounded `asyncio.Semaphore(1)` or `ThreadPoolExecutor(max_workers=1..2)` around LLM calls so concurrent requests queue cleanly without exhausting RAM or timing out (`timeout=120s`).
5. **Session Expiration & Privacy**:
   - Call `close_session(sid)` on user logout or TTL expiration. Do **not** log raw resume text, candidate PII, or full user prompts in production logs.

## 4. Frontend Rendering Guidance (Member 3)
- Render `answer` as Markdown, linking inline `[S#]` tags to the `sources` array (`title`, `source_ref`, `origin_label` distinguishing **Official Documentation** / **Verified Free Learning Resource** from **Road2Hire Synthesized Guidance**).
- When `structured_roadmap` is non-null, render `ordered_stages`, `capstone_project`, `study_time_assumptions`, and `advisory_disclaimer`.
- Surface `warnings` and `limitations` cleanly, and handle `llm_unavailable` by displaying the returned `sources` / deterministic fallback.
