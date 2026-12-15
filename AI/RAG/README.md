# Road2Hire — AI/RAG (Phase 11: Knowledge Base Preparation)

Independent RAG knowledge base preparation module for Road2Hire.

## Scope (Phase 11)
- Prepares a verified, deterministic, MiniLM-compatible retrieval corpus under `Datasets/Knowledge_Base/` (git-ignored).
- Does **not** modify existing resume/JD/readiness pipelines, models, Backend, or Frontend.
- Retrieval/vector indexing (Phase 12) is intentionally out of scope here.

## Modules
- `knowledge_schema.py`: Canonical document & chunk schema (`1.0.0`), PII detection, license-reusability checks, and verification validators.
- `document_processor.py`: Text cleaning, deterministic `doc_id` / `chunk_id` generation, deduplication, MiniLM-compatible chunking (`max_tokens=220`, `overlap_tokens=32`), and trust filtering.
- `knowledge_base_builder.py`: Integrates ESCO v1.x occupations/skills/relationships, `Learning_Resources.csv` (excluding unverified rows), curated official technical documentation, and Road2Hire career pathways.

## Build Locally
```powershell
.\.venv\Scripts\python.exe -m AI.RAG.knowledge_base_builder
```

## Outputs (`Datasets/Knowledge_Base/`)
- `documents.jsonl`
- `chunks.jsonl`
- `source_manifest.json`
- `kb_stats.json`
- `metadata.json` (deterministic SHA-256 checksums)
