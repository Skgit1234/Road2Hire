"""Lightweight URL reachability verifier for Phase 11B curated RAG catalogs."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

USER_AGENT = "Road2Hire-RAG-LinkVerifier/1.0 (+https://github.com/Skgit1234/Road2Hire)"


def check_url(url: str, timeout: float = 10.0) -> dict[str, Any]:
    """Verify whether an HTTP/HTTPS URL resolves cleanly (status < 400)."""
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        return {"url": url, "ok": False, "status": None, "final_url": None, "error": "invalid_scheme"}

    for method in ("HEAD", "GET"):
        req = urllib.request.Request(
            url,
            method=method,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,*/*"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                return {
                    "url": url,
                    "ok": 200 <= status < 400,
                    "status": status,
                    "final_url": resp.geturl(),
                    "error": None,
                }
        except urllib.error.HTTPError as exc:
            # Some servers reject HEAD with 403/405/406 while allowing GET
            if method == "HEAD" and exc.code in (403, 405, 406, 400):
                continue
            return {
                "url": url,
                "ok": False,
                "status": exc.code,
                "final_url": getattr(exc, "url", None),
                "error": f"HTTP {exc.code}",
            }
        except Exception as exc:
            if method == "HEAD":
                continue
            return {
                "url": url,
                "ok": False,
                "status": None,
                "final_url": None,
                "error": str(exc),
            }
    return {"url": url, "ok": False, "status": None, "final_url": None, "error": "unreachable"}


def verify_catalog_urls(
    catalog_paths: list[Path],
    *,
    max_workers: int = 12,
    timeout: float = 10.0,
) -> dict[str, dict[str, Any]]:
    """Verify all unique HTTP URLs across a list of JSON catalog files."""
    urls: set[str] = set()
    for p in catalog_paths:
        if not p.is_file():
            continue
        items = json.loads(p.read_text(encoding="utf-8"))
        for item in items:
            ref = str(item.get("source_ref") or "").strip()
            if ref.startswith(("https://", "http://")):
                urls.add(ref)

    results: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(check_url, u, timeout): u for u in sorted(urls)}
        for fut in as_completed(futs):
            res = fut.result()
            results[res["url"]] = res
    return results
