"""Performance and resource benchmarking for Road2Hire RAG (Phase 16)."""

from __future__ import annotations

import ctypes
import os
import statistics
import time
from pathlib import Path
from typing import Any

from AI.RAG.hybrid_retriever import HybridRetriever
from AI.RAG.index_builder import DEFAULT_INDEX_DIR
from AI.RAG.prompt_builder import build_grounded_prompt


def _get_process_rss_mb() -> float | None:
    """Measure current process working-set RAM in MB (Windows ctypes or /proc fallback)."""
    try:
        if os.name == "nt":
            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]
            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                return round(pmc.WorkingSetSize / (1024 * 1024), 2)
    except Exception:
        pass
    return None


def _summarize_series(vals: list[float]) -> dict[str, float]:
    if not vals:
        return {"mean": 0.0, "median": 0.0, "p95": 0.0, "std": 0.0}
    s = sorted(vals)
    p95_idx = min(len(s) - 1, int(round(0.95 * (len(s) - 1))))
    return {
        "mean": round(statistics.mean(s), 2),
        "median": round(statistics.median(s), 2),
        "p95": round(s[p95_idx], 2),
        "std": round(statistics.pstdev(s), 2) if len(s) > 1 else 0.0,
    }


def run_performance_benchmark(
    retriever: HybridRetriever,
    queries: list[str],
    *,
    index_dir: Path = DEFAULT_INDEX_DIR,
    top_k: int = 4,
) -> dict[str, Any]:
    """Benchmark warm retrieval, prompt construction, index storage, and process RAM."""
    ret_lats: list[float] = []
    prompt_lats: list[float] = []
    est_tokens: list[float] = []

    for q in queries:
        t0 = time.perf_counter()
        res = retriever.retrieve(q, mode="hybrid", top_k=top_k)
        ret_lats.append((time.perf_counter() - t0) * 1000.0)

        t1 = time.perf_counter()
        pkg = build_grounded_prompt(q, res.get("results") or [], max_chunks=top_k)
        prompt_lats.append((time.perf_counter() - t1) * 1000.0)
        est_tokens.append(float(pkg.get("estimated_tokens") or 0))

    storage_bytes = {}
    if index_dir.is_dir():
        for fname in ("faiss_index.bin", "chunk_mapping.json", "index_metadata.json"):
            p = index_dir / fname
            if p.is_file():
                storage_bytes[fname] = p.stat().st_size

    return {
        "sample_queries": len(queries),
        "warm_retrieval_ms": _summarize_series(ret_lats),
        "prompt_construction_ms": _summarize_series(prompt_lats),
        "estimated_prompt_tokens": _summarize_series(est_tokens),
        "index_storage_bytes": storage_bytes,
        "index_storage_total_mb": round(sum(storage_bytes.values()) / (1024 * 1024), 2),
        "process_working_set_mb": _get_process_rss_mb(),
    }
