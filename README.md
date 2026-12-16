# Road2Hire — AI-Powered Career Readiness & RAG Guidance Platform

Road2Hire evaluates candidate resumes against target occupations or real job descriptions, detects required and preferred skill gaps over the ESCO taxonomy, generates prerequisite-aware learning roadmaps, and provides a grounded local Retrieval-Augmented Generation (RAG) career assistant powered by FAISS, BM25, MiniLM embeddings, and Ollama (`llama3.2:3b`).

> **Scope & Status Summary:** All **17 AI/ML development phases** and post-Phase-17 RAG correctness fixes are **complete (`459/459` AI regression tests passing)** under the AI/ML engineering freeze. Full-stack Backend (`FastAPI`) and Frontend (`Next.js`) live integration verification remains pending with the backend and frontend teams. Road2Hire is a final-year academic engineering prototype, not a commercially validated hiring gatekeeper.

---

## Project Overview

### Problem Statement & Objectives
Early-career technical applicants often receive opaque match scores without actionable, verifiable explanations of *which* skills are missing, *why* specific requirements failed to match, or *in what sequence* to study next. Road2Hire addresses this by combining:
1. **Transparent Hybrid Skill-Gap Assessment** across structured resumes and real-world job descriptions.
2. **Explainable Readiness Diagnostics & OOD Guardrails** (exploratory occupation model and disabled-by-default experimental job-specific model with SHAP and OOD warnings).
3. **Grounded RAG Career Guidance** citing verified official documentation, curated learning sequences, portfolio projects, and interview preparation guides without exposing candidate PII to the LLM.

### Complete System Capabilities
- **Dual Assessment Modes**: Legacy canonical ESCO occupation matching (`process_resume`) and V2 job-description-specific evaluation (`analyze_resume_for_job`).
- **6 Supported Technical Domains**: `software_development`, `ai_ml`, `data_science_analytics`, `cloud_devops`, `cybersecurity`, and `qa_testing`.
- **Interactive Career Assistant (`AI/RAG`)**: General technical Q&A, personalized skill-gap and compatibility explanations, prerequisite-aware multi-week study roadmaps (bypassing Ollama deterministically), portfolio project recommendations, and interview preparation.
- **Strict Contracts & Safety**: Draft-07 JSON schemas (`AI/Pipeline/schemas/`), strict-JSON RAG responses (`NaN`/`Infinity` converted to `null`), prompt-injection/unsupported-scope abstention, and citation/URL validation.

---

## System Architecture

```mermaid
flowchart LR
    subgraph Client["Frontend (Next.js — Pending Full Integration Verification)"]
        UI["Resume Upload, JD Input, Skill Gap, Roadmap & Assistant UI"]
    end

    subgraph Server["Backend (FastAPI + PostgreSQL — Pending Assistant Endpoint Integration)"]
        API["Backend/Api/ (REST Routes, Auth, Session Ownership, DB Persistence)"]
    end

    subgraph AI["Completed AI/ML & RAG Subsystem (Python 3.12)"]
        RES["AI/Resume_Processing<br/>PyMuPDF + Section Parser"] --> SK["AI/Skill_Extraction<br/>Shared Vocab + ESCO v1.x"]
        JD["AI/Job_Description_Processing<br/>Required / Preferred / Precedence"] --> JM["AI/Job_Matching<br/>Exact + Graph + MiniLM Semantic"]
        SK --> KG["AI/Knowledge_Graph<br/>NetworkX ESCO Graph"]
        KG --> JM
        JM --> FE["AI/Feature_Engineering + Readiness<br/>OOD + SHAP (Experimental Disabled by Default)"]
        FE --> JP["AI/Pipeline/job_pipeline.py<br/>Canonical Assessment JSON v2.0.0"]
        JP --> CB["AI/RAG/context_builder.py<br/>PII-Stripped Context + Intent Routing"]
        CB --> HR["AI/RAG/hybrid_retriever.py<br/>FAISS IndexFlatIP + BM25Okapi (RRF k=60)"]
        HR --> RA["AI/RAG/career_assistant.py<br/>Deterministic Paths / Grounded Prompting"]
        RA --> OLL["AI/RAG/llm_client.py<br/>Local Ollama llama3.2:3b (Q4_K_M)"]
        OLL --> CIT["AI/RAG/response_generator.py<br/>Citation & URL Validator -> JSON v1.0.0"]
    end

    UI <--> API
    API <--> JP
    API <--> RA
```

### Component Breakdown & Integration Status
- **Implemented & Verified (`AI/` & `Tests/AI/`)**:
  - **Resume & JD Intelligence**: PyMuPDF PDF extraction, section detection, shared curated/ESCO technical vocabulary, multi-section JD segmentation, requirement precedence (`required > preferred > unclassified`), and certification statement isolation.
  - **ESCO Taxonomy & Knowledge Graph**: `13,939` ESCO v1.x skills, `321` tech occupations, and NetworkX concept relationships (`AI/Knowledge_Graph/esco_graph.py`).
  - **Hybrid Skill Matching**: Exact lexical/alias, ESCO graph traversal, and `all-MiniLM-L6-v2` semantic similarity (`AI/Job_Matching/hybrid_jd_matcher.py`).
  - **Career Readiness, SHAP & OOD**: Legacy M4.4–M4.5 occupation classifier (`LogisticRegression` + `LinearExplainer`) and experimental Phase 7–9 job-specific `HistGradientBoostingClassifier` (disabled by default via `enable_experimental_readiness=False`).
  - **Personalized Roadmap & RAG Assistant**: Deterministic prerequisite-ordered multi-week study planner + hybrid RAG over `8,630` chunks powered by local `llama3.2:3b`.
- **Pending Full-Stack Verification (`Backend/`, `Frontend/`, `Database/`)**: FastAPI assistant route integration (`Backend/Api/assistant.py`), user-bound PostgreSQL/Redis session ownership, and Next.js live assistant UI consumption.

---

## AI/ML Implementation

1. **Legacy Occupation-Based Pipeline (`AI/Pipeline/pipeline.py` — `process_resume()`)**:
   Extracts resume skills against ESCO preferred/alternative labels, ranks candidate occupations via the knowledge graph, resolves an explicit or automatic target occupation (`TargetOccupationSelector`), evaluates essential/optional skill gaps, runs the exploratory Logistic Regression readiness model + `LinearExplainer` SHAP + empirical OOD checks, and produces Draft-07 canonical JSON (`schema_version = "1.0.0"`).
2. **Job-Specific Resume–JD Assessment Pipeline (`AI/Pipeline/job_pipeline.py` — `analyze_resume_for_job()`)**:
   - Uses shared resume/JD technical vocabulary (`load_shared_skill_vocabulary`, `SHARED_TECH_SKILL_SYNONYMS`) covering all 6 domains so BI/analytics and modern stack terms (e.g., `Power BI`, `Tableau`, `Power Query`, `ETL`, `Hypothesis Testing`, `FastAPI`, `Kubernetes`) extract symmetrically.
   - Classifies JD spans into `required_skills`, `preferred_skills`, `unclassified_skills`, `alternative_requirement_groups` (without letting preferred/unclassified alternatives drop independently required skills from the required denominator), and isolated `certifications`.
   - Scores compatibility as $0.75 \times \text{Required Coverage} + 0.25 \times \text{Preferred Coverage}$ (falling back appropriately when preferred skills are absent), preserves `None` for missing evidence instead of fabricating `0.0`, and keeps `enable_experimental_readiness=False` by default.
   - Generates a deterministic job-specific learning roadmap and lightweight knowledge-graph payload (`schema_version = "2.0.0"`).

---

## RAG Implementation (`AI/RAG/`)

- **Verified Knowledge Base (`Datasets/Knowledge_Base/`, git-ignored)**: `8,290` verified documents chunked into `8,630` MiniLM WordPiece chunks (`max_tokens = 220`, `overlap_tokens = 32`, `kb_version = "1.1.0"`), combining ESCO skills/occupations/relations with `AI/RAG/catalogs/` (`80` HTTP-verified official docs, `25` verified free learning resources after excluding `11` HTTP-404 links, `24` career pathways, `54` portfolio projects, `54` interview guides, `24` skill learning sequences) with zero PII.
- **MiniLM 384-d Embeddings & FAISS Store**: `all-MiniLM-L6-v2` generates L2-normalized `384`-dimensional `float32` vectors (`22.94 MB` index + chunk mapping) stored in exact-cosine `faiss.IndexFlatIP` with SHA-256 checksum and `StaleIndexError` validation.
- **Hybrid Retrieval + RRF**: Fuses `FAISS IndexFlatIP` semantic search (`min_semantic_score = 0.28`) with technical-token-preserving `BM25Okapi` (`C++`, `C#`, `CI/CD`, `.NET`, `Node.js`) using Reciprocal Rank Fusion (`k_rrf = 60`, `expand_esco = False` by default).
- **Local LLM Integration**: Calls local Ollama (`http://localhost:11434/api/chat`) running `llama3.2:3b` (`Q4_K_M`, `num_ctx = 4096`, `temperature = 0.2`, `max_tokens = 512`).
- **General vs. Personalized Routing & Session Isolation**:
  - `ConversationManager` maintains isolated per-session history (`max_history_turns = 6`) and tracks `last_turn_used_assessment` for pronoun follow-ups (`"How can I learn it?"`).
  - `should_use_assessment_context()` keeps general technical questions (`"What is AI?"`, `"What is Docker?"`, `"Explain weather prediction using ML"`) uncontaminated by target-job skills or assessment limitations.
  - Direct assessment answers (`missing_skills`, `compatibility_summary`, `shap_explanation`, `readiness_explanation`) and prerequisite-aware multi-week roadmaps execute deterministically without calling Ollama (working offline in `< 1 ms` to `~106 ms`).
  - Prompt injections (`abstained_safety` -> `unsupported_request`), real-time/off-domain unsupported queries (`insufficient_evidence`), fabricated `[S#]`/URL outputs, and self-admitted insufficient-evidence generations are caught and surfaced accurately.

---

## Project Structure

*(Tracked repository layout; private resumes, generated KB/index caches, frozen datasets, and intermediate artifacts are excluded via `.gitignore`.)*

```text
Road2Hire/
├── AI/
│   ├── Baseline/                       # Keyword & taxonomy baseline matchers
│   ├── Candidate_Profile/              # Structured candidate profile normalization
│   ├── Dataset_Preparation/            # V2 dataset cleaning, PII filtering & annotation prep
│   ├── Feature_Engineering/            # 20 job-specific numerical readiness features
│   ├── Job_Description_Processing/     # JD segmentation, precedence & requirement extraction
│   ├── Job_Matching/                   # Hybrid exact / ESCO graph / semantic JD matcher
│   ├── Knowledge_Graph/                # NetworkX ESCO v1.x occupational knowledge graph
│   ├── Pipeline/                       # Central orchestrators (process_resume, analyze_resume_for_job) & Draft-07 schemas
│   ├── RAG/                            # Phases 11-17 RAG engine, catalogs/, evaluation/, cli.py, INTEGRATION.md
│   ├── Readiness_Model/                # Occupation logistic regression + experimental Phase 8 HGB model, OOD & SHAP
│   ├── Resume_Processing/              # PyMuPDF extraction & resume section detection
│   ├── Semantic_Matching/              # Sentence-Transformer semantic skill similarity
│   ├── Skill_Extraction/               # Trie SkillMatcher, shared vocab/aliases & ESCO mapper
│   ├── Skill_Gap/                      # Legacy occupation essential/optional gap detector
│   └── road2hire_model.py              # Thread-safe model & taxonomy singleton
├── Backend/                            # FastAPI services, Alembic migrations, PostgreSQL models & API integration docs
├── Database/                           # SQL schema, ERD & database setup documentation
├── Datasets/                           # Taxonomy inputs & git-ignored local Knowledge_Base / V2_Final artifacts
├── Docs/                               # Consolidated AI/ML technical documentation (01-07) & Archive/
├── Frontend/                           # Next.js 16 + React 19 + Tailwind CSS web client
├── Notebooks/
│   ├── Road2Hire_Model_Training.ipynb  # Reproducible readiness model training notebook
│   └── Road2Hire_RAG_Evaluation.ipynb  # Executed Phase 16 RAG evaluation notebook
├── Tests/AI/                           # Automated pytest suite (459 passing tests)
├── README.md
└── requirements.txt                    # Root AI/ML & RAG Python dependencies
```

---

## Technology Stack

| Layer | Technologies & Verified Versions |
| :--- | :--- |
| **Runtime** | Python `3.12.5` (`.venv` verified; Python `3.10+` target) |
| **PDF & NLP / Embeddings** | `pymupdf==1.28.2`, `sentence-transformers==5.1.2` (`all-MiniLM-L6-v2`, `384`-d), `transformers`, `torch==2.14.1` |
| **Vector Index & Retrieval** | `faiss-cpu==1.16.1` (`IndexFlatIP`), `rank-bm25==0.2.2` (`BM25Okapi`), `numpy==2.5.4` |
| **Taxonomy, Graph & ML** | ESCO v1.x & US O*NET, `networkx==3.7`, `scikit-learn==1.9.1`, `joblib==1.6.0`, `shap==0.54.1` (`>=0.45.0`), `scipy==1.18.1` |
| **Local LLM Serving** | Ollama local HTTP API (`http://localhost:11434`), Meta `llama3.2:3b` (`Q4_K_M`, `num_ctx=4096`) |
| **Data, Schema & Testing** | `openpyxl==3.1.5`, `pandas==3.1.1`, `jsonschema==4.26.0` (`>=4.20.0`), `pytest==9.1.1`, Jupyter Notebook |
| **Backend & DB (Pending Final Integration)** | FastAPI `0.141.1`, SQLAlchemy `2.0.52`, Alembic `1.19.1`, PostgreSQL (`psycopg` `3.3.4`) |
| **Frontend (Pending Final Integration)** | Next.js `16.4.2`, React `19.2.8`, TypeScript `^5`, Tailwind CSS `^4`, Playwright `^1.64.0` |

---

## Installation and Runtime Setup

### 1. Tracked Source Files vs. Runtime / Generated Artifacts
- **Tracked in Git**: `AI/`, `Backend/`, `Database/`, `Frontend/`, `Docs/`, `Notebooks/`, `Tests/AI/`, `requirements.txt`.
- **Downloaded / Generated Locally (Git-Ignored)**:
  - ESCO CSV taxonomy files and local resumes (`Datasets/`).
  - Pretrained `sentence-transformers/all-MiniLM-L6-v2` model weights (cached by Hugging Face on first run).
  - Local Ollama binary and `llama3.2:3b` model weights (`~2.02 GB`).
  - Generated RAG corpus (`Datasets/Knowledge_Base/*.jsonl`) and FAISS vector index (`Datasets/Knowledge_Base/index/*`, `22.94 MB`).
- **No Retraining Needed**: Default application runtime does **not** require retraining readiness models; `enable_experimental_readiness` is `False` by default, and the legacy occupation model is already persisted.

### 2. Python Environment & Dependencies (Windows PowerShell)
```powershell
git clone https://github.com/Skgit1234/Road2Hire.git
cd Road2Hire

python -m venv .venv
.\.venv\Scripts\Activate.ps1
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3. Ollama & Local LLM Setup (Backend Host Only)
Install Ollama from https://ollama.com/download on the backend host machine, ensure it is running on `http://localhost:11434`, and pull the verified model:
```powershell
ollama pull llama3.2:3b
.\.venv\Scripts\python.exe -c "from AI.RAG import OllamaClient; print(OllamaClient().check_availability())"
```

### 4. Build the RAG Knowledge Base & FAISS Index
*(Prerequisite: ESCO v1.x datasets in `Datasets/` and cached `all-MiniLM-L6-v2` weights.)*
```powershell
.\.venv\Scripts\python.exe -m AI.RAG.knowledge_base_builder
.\.venv\Scripts\python.exe -m AI.RAG.index_builder
```

### 5. Run AI/ML Smoke & Regression Tests
*(Requires `pytest` in `.venv`, e.g., `pip install pytest` if not already installed.)*
```powershell
.\.venv\Scripts\python.exe -m pytest Tests\AI -q
.\.venv\Scripts\python.exe -m pip check
```

*(Note: Backend and Frontend server startup instructions remain in `Backend/DEVELOPMENT.md`, `Database/DATABASE_SETUP.md`, and `Frontend/README.md` while end-to-end RAG endpoint integration is completed with team members.)*

---

## Usage

### 1. Legacy Occupation-Based Pipeline (`process_resume`)
```python
from AI.Pipeline import process_resume

result = process_resume(
    resume_path="path/to/sample_resume.pdf",
    target_occupation="data engineer",
    output_format="none",
)
if result.status == "success":
    payload = result.to_canonical_dict()
    print(result.selected_occupation.occupation_label, result.readiness_prediction.predicted_class)
```

### 2. Job-Specific Resume–JD Assessment (`analyze_resume_for_job`)
```python
from pathlib import Path
from AI.Pipeline import analyze_resume_for_job

jd_text = Path("path/to/job_description.txt").read_text(encoding="utf-8-sig")
assessment = analyze_resume_for_job(
    resume_input="path/to/sample_resume.pdf",
    job_description=jd_text,
    enable_experimental_readiness=False,  # Disabled by default
)
print(assessment["job_requirements"]["job_title"], assessment["skill_gap"]["overall_skill_compatibility"])
```

### 3. Grounded RAG Career Assistant (`answer_career_query`)
```python
from AI.RAG import answer_career_query

# General technical question
general_res = answer_career_query("How should I learn Docker and Kubernetes?")
print(general_res["status"], general_res["answer"])

# Personalized roadmap from an existing assessment dictionary
roadmap_res = answer_career_query(
    "Create a 4-week learning roadmap. I can study 2 hours daily.",
    assessment=assessment,
)
print(roadmap_res["structured_roadmap"]["total_study_hours"])
```

### 4. Interactive Career Assistant CLI
```powershell
# General Career Assistant mode
.\.venv\Scripts\python.exe -m AI.RAG.cli

# Personalized Career Assistant mode using a PDF resume and UTF-8 JD file
.\.venv\Scripts\python.exe -m AI.RAG.cli --resume "path\to\sample_resume.pdf" --jd-file "path\to\job_description.txt"
```
Supported interactive commands: `/help`, `/assessment`, `/roadmap`, `/reset`, `/newjob`, `/exit`.

---

## Testing and Evaluation

*Passing automated regression tests verifies software invariants, schema contracts, and mocked failure paths; it does **not** establish production-grade predictive accuracy, complete factual entailment, or independent human clinical/hiring validation.*

| Benchmark / Suite | Scope & Conditions | Observed Results |
| :--- | :--- | :--- |
| **Full AI Regression Suite** | `.\.venv\Scripts\python.exe -m pytest Tests\AI -q` | **459 passed** in `154.13s` (`pip check` & `git diff --check` clean) |
| **RAG Held-Out Retrieval** (`Phase 16`) | `N = 106` held-out (`94` judged, `hybrid`, `k_rrf = 60`, `expand_esco = False`) | **MRR:** `0.8460`, **Recall@10:** `0.8936`, **Hit@10:** `0.9255`, **nDCG@10:** `0.8517`, **Median Latency:** `23.93 ms` |
| **RAG ESCO Expansion Ablation** (`Phase 16`) | `hybrid_esco` vs `hybrid` (paired 95% bootstrap CI, `n=1000`) | `−0.0393` MRR (`[−0.0710, −0.0149]`) → `expand_esco = False` kept as default |
| **RAG Generation Benchmark** (`Phase 16`) | `N = 15` stratified held-out (`75` cached trials, `llama3.2:3b` CPU) | `C_semantic` & `D_hybrid` reached `1.0` auto key-fact recall & citation coverage (`~16.1–16.9 s` mean total latency, `~14.8–14.9 tok/s`); **human semantic review pending** |
| **RAG Personalization & Safety** (`Phase 16` + fixes) | `N = 15` personalization scenarios + `15` safety + `10` edge checks | Roadmap structural & hour validity `1.0` (`5/5`), `0` session leakage; safety improved post-evaluation with `detect_unsupported_request()` & `admits_insufficient_evidence()` |
| **Performance Observations** (`Phase 16` & Post-17) | Intel Core i5-12500H, 100% CPU | Warm retrieval median `24.22 ms`; deterministic Q&A `0.06–0.32 ms`; offline/bypassed 4-week roadmap `71.53–100.23 ms`; LLM RAG turns `~13.6–36.6 s` |

---

## Integration

1. **AI/ML Role (Complete — Frozen at `Tests/AI` 459/459)**: Provides `process_resume()`, `analyze_resume_for_job()`, `get_rag_pipeline()`, `RAGPipeline`, and `answer_career_query()`.
2. **Backend Role (`Backend/`)**: Integrate `AI.Pipeline` and `AI.RAG` into FastAPI routes (`Backend/Api/assistant.py`), enforce user-bound `session_id` authorization (HTTP `403` on cross-user access), persist sessions across workers if scaling beyond 1 worker, and serialize concurrent CPU Ollama calls (`asyncio.Semaphore(1)`). Ollama and local model files must reside on the **backend host**.
3. **Frontend Role (`Frontend/`)**: Render markdown answers with linked `[S#]` source origins, structured multi-week roadmaps (`ordered_stages`, `ordered_weeks`, `capstone_project`), `warnings`, `limitations`, and offline fallback states. Frontend-only clients do **not** require Ollama or Python ML weights.

See [AI/RAG/INTEGRATION.md](AI/RAG/INTEGRATION.md) and [Docs/05_AI_ML_Output_and_Integration_Contract.md](Docs/05_AI_ML_Output_and_Integration_Contract.md) for exact contracts.

---

## Limitations and Governance

- **Experimental Readiness Classifier Disabled by Default**: Trained on weak-supervision labels (`0/578` genuine human JD-readiness labels) and remains opted out (`enable_experimental_readiness=False`).
- **Heuristic Compatibility & Uncalibrated Scores**: Skill compatibility scores and legacy Softmax probabilities are heuristic decision-support signals, **not** hiring probabilities or employment guarantees.
- **Scanned PDFs Unsupported Without OCR**: Image-only resumes trigger `needs_ocr` warnings rather than OCR text recovery.
- **Local CPU Inference Latency**: Grounded Ollama (`llama3.2:3b`) turns typically take `~14–37 s` on CPU; deterministic assessment Q&A (`< 1 ms`) and deterministic roadmaps (`~72–106 ms`) avoid LLM calls.
- **Citation Validation Does Not Guarantee Entailment**: `validate_citations()` checks `[S#]` tags and URLs against retrieved chunks, not complete semantic truthfulness.
- **Independent Human Review & Large Generation Eval Pending**: Blinded human scoring (`human_review_template.csv`) has not yet been completed, and generation Configs A–E covered `15` held-out queries.
- **Dataset Privacy & Licensing**: Private resumes and `Datasets/Processed/V2_Final/` training data remain git-ignored and locally restricted; retain European Commission ESCO Open Data and Meta Llama 3.2 Community License (*"Built with Llama"*) notices.
- **Pending Full-Stack Verification**: End-to-end live integration between Backend, PostgreSQL, Frontend, and the finalized RAG module remains pending.

---

## Documentation Index

### Primary Architecture & Handover Documentation (`Docs/`)
1. [01: AI/ML Architecture and Pipeline Specification](Docs/01_AI_ML_Architecture_and_Pipeline.md)
2. [02: AI/ML Research and Taxonomy Strategy](Docs/02_AI_ML_Research_and_Taxonomy.md)
3. [03: AI/ML Algorithms and Methodology](Docs/03_AI_ML_Algorithms_and_Methodology.md)
4. [04: AI/ML Model Evaluation and Limitations](Docs/04_AI_ML_Model_Evaluation_and_Limitations.md)
5. [05: AI/ML Output and Integration Contract](Docs/05_AI_ML_Output_and_Integration_Contract.md)
6. [06: Database Storage Specification](Docs/06_AI_ML_Database_Storage_Specification.md)
7. [07: AI/ML Engineering Final Handover](Docs/07_AI_ML_Final_Handover.md)

### Module, Integration & Evaluation References
- [Central AI/ML Pipeline Package (`AI/Pipeline/README.md`)](AI/Pipeline/README.md)
- [RAG Subsystem Documentation (`AI/RAG/README.md`)](AI/RAG/README.md)
- [RAG Backend & Frontend Integration Contract (`AI/RAG/INTEGRATION.md`)](AI/RAG/INTEGRATION.md)
- [Career Readiness Model Documentation (`AI/Readiness_Model/README.md`)](AI/Readiness_Model/README.md)
- [Backend API Integration Guide (`Backend/API_INTEGRATION_GUIDE.md`)](Backend/API_INTEGRATION_GUIDE.md)
- [Database Setup (`Database/DATABASE_SETUP.md`)](Database/DATABASE_SETUP.md) & [ER Diagram (`Database/ER_DIAGRAM.md`)](Database/ER_DIAGRAM.md)
- [Frontend Guide (`Frontend/README.md`)](Frontend/README.md)
- [Test Suite Guide (`Tests/README.md`)](Tests/README.md)
- [RAG Evaluation Notebook (`Notebooks/Road2Hire_RAG_Evaluation.ipynb`)](Notebooks/Road2Hire_RAG_Evaluation.ipynb)
- [Readiness Model Training Notebook (`Notebooks/Road2Hire_Model_Training.ipynb`)](Notebooks/Road2Hire_Model_Training.ipynb)
