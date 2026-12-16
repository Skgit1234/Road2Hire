# Road2Hire — AI/RAG (Phase 11: Knowledge Base Preparation)

Independent RAG knowledge base preparation module for Road2Hire.

## Scope (Phases 11, 11B, 12)
- Prepares a verified, deterministic, MiniLM-compatible retrieval corpus under `Datasets/Knowledge_Base/` (git-ignored).
- Generates 384-dimensional normalized `float32` MiniLM embeddings and persists an exact `faiss.IndexFlatIP` vector index under `Datasets/Knowledge_Base/index/` (git-ignored).
- Does **not** modify existing resume/JD/readiness pipelines, models, Backend, or Frontend.

## Modules
- `knowledge_schema.py`: Canonical document & chunk schema (`1.0.0`), PII detection, license-reusability checks, and verification validators.
- `document_processor.py`: Text cleaning, deterministic `doc_id` / `chunk_id` generation, deduplication, MiniLM-compatible chunking (`max_tokens=220`, `overlap_tokens=32`), and trust filtering.
- `knowledge_base_builder.py`: Integrates ESCO v1.x occupations/skills/relationships, `Learning_Resources.csv`, and curated Phase 11B catalogs (`AI/RAG/catalogs/`).
- `embedding_generator.py`: Reuses the cached `sentence-transformers/all-MiniLM-L6-v2` model to generate validated 384-dim `float32` L2-normalized embeddings.
- `vector_store.py`: Exact cosine-similarity `FAISSVectorStore` (`IndexFlatIP`) with checksum verification and staleness detection (`StaleIndexError`).
- `index_builder.py`: End-to-end index builder (`build_vector_index`), loader (`load_vector_index`), and `search_knowledge_base()` helper.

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
