# Road2Hire — AI/RAG (Phase 11: Knowledge Base Preparation)

Independent RAG knowledge base preparation module for Road2Hire.

## Scope (Phases 11, 11B, 12, 13)
- Prepares a verified, deterministic, MiniLM-compatible retrieval corpus under `Datasets/Knowledge_Base/` (git-ignored).
- Generates 384-dimensional normalized `float32` MiniLM embeddings and persists an exact `faiss.IndexFlatIP` vector index under `Datasets/Knowledge_Base/index/` (git-ignored).
- Provides a hybrid retrieval engine combining FAISS semantic search and BM25 keyword retrieval via Reciprocal Rank Fusion (`k_rrf = 60`), optional bounded ESCO query expansion, and metadata filtering.
- Does **not** modify existing resume/JD/readiness pipelines, models, Backend, or Frontend.

## Modules
- `knowledge_schema.py`: Canonical document & chunk schema (`1.0.0`), PII detection, license-reusability checks, and verification validators.
- `document_processor.py`: Text cleaning, deterministic `doc_id` / `chunk_id` generation, deduplication, MiniLM-compatible chunking (`max_tokens=220`, `overlap_tokens=32`), and trust filtering.
- `knowledge_base_builder.py`: Integrates ESCO v1.x occupations/skills/relationships, `Learning_Resources.csv`, and curated Phase 11B catalogs (`AI/RAG/catalogs/`).
- `embedding_generator.py`: Reuses the cached `sentence-transformers/all-MiniLM-L6-v2` model to generate validated 384-dim `float32` L2-normalized embeddings.
- `vector_store.py`: Exact cosine-similarity `FAISSVectorStore` (`IndexFlatIP`) with checksum verification and staleness detection (`StaleIndexError`).
- `index_builder.py`: End-to-end index builder (`build_vector_index`), loader (`load_vector_index`), and `search_knowledge_base()` helper.
- `keyword_retriever.py`: `BM25KeywordRetriever` with technical-term-preserving tokenization (`C++`, `C#`, `CI/CD`, `.NET`, `Node.js`).
- `query_processor.py`: Optional bounded ESCO & verified alias query expansion (`process_query`).
- `hybrid_retriever.py`: `HybridRetriever` with `semantic`, `keyword`, and `hybrid` (RRF) modes, metadata filtering, and `insufficient_evidence` handling.
- `llm_client.py`: Local Ollama HTTP API client (`OllamaClient`) targeting `llama3.2:3b` (`http://localhost:11434`, `num_ctx=4096`, `temperature=0.2`, `max_tokens=512`).
- `prompt_builder.py`: Citation-tagged grounded prompt builder (`build_grounded_prompt`) with context-budget enforcement and prompt-injection detection.
- `response_generator.py`: End-to-end `RAGResponseGenerator` and `generate_rag_answer()` connecting `HybridRetriever` → `PromptBuilder` → `OllamaClient` → `validate_citations()`.
- `context_builder.py`: Read-only assessment context extractor (`extract_assessment_context`) with PII stripping, deterministic intent routing (`classify_intent`), and personalized retrieval query builder.
- `conversation_manager.py`: In-memory session-isolated `ConversationManager` with bounded history, follow-up resolution, and automatic stale-history clearing on assessment change.
- `career_assistant.py`: `PersonalizedCareerAssistant` supporting general & assessment-aware Q&A, deterministic assessment/SHAP explanations, structured personalized roadmaps, and factual consistency validation.
- `rag_schema.py`: Unified canonical response schema (`1.0.0`), strict JSON sanitization (`NaN`/`Infinity` -> `null`), and roadmap/response validators.
- `rag_pipeline.py`: Thread-safe `RAGPipeline`, `get_rag_pipeline()`, and `answer_career_query()` public entry points.
- `cli.py`: Interactive terminal chatbot (`python -m AI.RAG.cli`) supporting Mode 1 (General) and Mode 2 (Personalized with Resume PDF + JD).
- `INTEGRATION.md`: Backend (Member 2) & Frontend (Member 3) integration contract.

## Terminal Chatbot Usage
```powershell
# Mode 1: General Career Assistant
.\.venv\Scripts\python.exe -m AI.RAG.cli

# Mode 2: Personalized Career Assistant
.\.venv\Scripts\python.exe -m AI.RAG.cli --resume "path\to\resume.pdf"
```
Supported commands: `/help`, `/assessment`, `/roadmap`, `/reset`, `/newjob`, `/exit`.

## Evaluation Notebook
Open `Notebooks/Road2Hire_RAG_Evaluation.ipynb` (loads cached Phase 16 results from `Datasets/Knowledge_Base/evaluation/results/`).

## Licensing & Known Limitations
- **ESCO Data**: European Commission ESCO Open Data; non-commercial/educational attribution retained.
- **Llama 3.2 3B**: Meta Llama 3.2 Community License Agreement (Sept 25, 2024); retain *"Built with Llama"* attribution.
- **Known Limitations**: CPU-only `llama3.2:3b` generation takes ~16–38s per turn; independent human semantic evaluation via `human_review_template.csv` remains pending.

## Local Ollama & Llama 3.2 3B Setup
1. Install Ollama locally and pull `llama3.2:3b` (`ollama pull llama3.2:3b`).
2. Ensure Ollama is serving at `http://localhost:11434`. If Ollama is unavailable, `RAGResponseGenerator` degrades gracefully (`status="llm_unavailable"`) and returns the verified retrieved sources.
3. **License & Attribution**: Uses Meta Llama 3.2 (`llama3.2:3b`, Q4_K_M GGUF) under the **Llama 3.2 Community License Agreement** (September 25, 2024). Retain the license notice and *"Built with Llama"* attribution when redistributing or deploying.
4. **Performance Note (CPU-only)**: On Intel Core i5-12500H (16 GB RAM, 100% CPU), `llama3.2:3b` runs at ~13–14.5 tokens/sec (~19–37s per grounded response with `top_k=4`).

## Generate RAG Answers
```python
from AI.RAG import generate_rag_answer
res = generate_rag_answer("How should I learn Docker and Kubernetes?", top_k=4)
print(res["answer"])
```

## Build Locally
```powershell
.\.venv\Scripts\python.exe -m AI.RAG.knowledge_base_builder
.\.venv\Scripts\python.exe -m AI.RAG.index_builder
```

## Outputs (`Datasets/Knowledge_Base/`)
- `documents.jsonl`
- `chunks.jsonl`
- `source_manifest.json`
- `kb_stats.json`
- `metadata.json` (deterministic SHA-256 checksums)
