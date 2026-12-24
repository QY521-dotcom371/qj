from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any

from .chunk import chunk_blocks
from .config import load_config
from .embed import DEFAULT_EMBED_MODEL, get_embedder
from .ingest import SUPPORTED_SUFFIXES, extract_source, looks_like_url
from .inject import refresh_injection
from .render import write_index_md
from .store import Store

_SKIP_DIRS = {
    ".qj",
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".uv-cache",
    ".pytest_cache",
}

# Directory scans skip likely-secret files; an explicit file argument is still
# honoured (the user chose it deliberately).
_SENSITIVE_NAME_RE = re.compile(
    r"(^\.env($|\.)|\.(pem|key|p12|pfx|keystore)$|api[_-]?key|secret|password|passwd|credential)",
    re.I,
)


def _apply_hf_endpoint(cfg: dict[str, Any]) -> None:
    endpoint = str(cfg.get("hf_endpoint") or "").strip()
    if endpoint:
        os.environ.setdefault("HF_ENDPOINT", endpoint)


def _resolve_embed_cache(workspace: Path, cfg: dict[str, Any]) -> str:
    """Model cache lives inside the workspace by default, so agent sandboxes
    (which only allow writes under the workspace) can still load embeddings."""
    raw = str(cfg.get("embed_cache") or ".qj/models")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = workspace / path
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def iter_sources(target: str) -> list[str]:
    if looks_like_url(target):
        return [target]
    path = Path(target).expanduser()
    if path.is_dir():
        found: list[str] = []
        for child in sorted(path.rglob("*")):
            if not child.is_file() or child.suffix.lower() not in SUPPORTED_SUFFIXES:
                continue
            rel_parts = child.relative_to(path).parts
            if any(part in _SKIP_DIRS for part in rel_parts):
                continue
            if _SENSITIVE_NAME_RE.search(child.name):
                continue
            found.append(str(child))
        return found
    return [str(path)]


def index_source(
    workspace: Path,
    source: str,
    *,
    collection: str = "default",
    use_embed: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    cfg = load_config(workspace)
    _apply_hf_endpoint(cfg)
    store = Store(workspace)
    embed_error: str | None = None
    try:
        if looks_like_url(source):
            title, kind, blocks = extract_source(source, cfg=cfg, workspace=workspace)
            key = source
            digest = hashlib.sha256(
                "\n".join(block.text for block in blocks).encode("utf-8")
            ).hexdigest()
            mtime = None
            size = None
            pages = None
        else:
            path = Path(source).expanduser().resolve()
            title, kind, blocks = extract_source(str(path), cfg=cfg, workspace=workspace)
            key = str(path)
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            stat = path.stat()
            mtime = stat.st_mtime
            size = stat.st_size
            pages = (max((block.page or 0) for block in blocks) or None) if blocks else None

        existing = store.get_doc(key, collection)
        if existing and existing["content_sha256"] == digest and not force:
            if (
                mtime is not None
                and size is not None
                and (existing["mtime"] != mtime or existing["size"] != size)
            ):
                store.update_doc_file_meta(int(existing["id"]), mtime, size)
            chunk_count = store.conn.execute(
                "SELECT COUNT(*) FROM chunks WHERE doc_id = ?", (existing["id"],)
            ).fetchone()[0]
            return {
                "source": key,
                "status": "skipped",
                "title": existing["title"],
                "doc_id": int(existing["id"]),
                "chunks": int(chunk_count),
                "vectors": 0,
                "embed_error": None,
                "kind": existing["kind"],
            }

        if not blocks:
            raise ValueError("没有可索引的文本内容")
        chunks = chunk_blocks(
            blocks,
            max_tokens=int(cfg.get("chunk_tokens", 512)),
            overlap_tokens=int(cfg.get("chunk_overlap", 64)),
            max_time_span=float(cfg.get("chunk_max_time_span", 60.0)),
        )
        if not chunks:
            raise ValueError("没有可索引的文本内容")

        vectors: list[list[float]] | None = None
        model: str | None = None
        if use_embed and cfg.get("embed", True):
            model = cfg.get("embed_model") or DEFAULT_EMBED_MODEL
            try:
                cache_dir = _resolve_embed_cache(workspace, cfg)
                vectors = get_embedder(model, cache_dir).embed(
                    [chunk.text for chunk in chunks], kind="passage"
                )
            except Exception as exc:
                vectors = None
                model = None
                embed_error = str(exc)

        doc_id = store.replace_document(
            source=key,
            collection=collection,
            kind=kind,
            title=title,
            content_sha256=digest,
            mtime=mtime,
            size=size,
            pages=pages,
            chunks=chunks,
            vectors=vectors,
            model=model,
        )
        write_index_md(workspace, store, cfg)
        refresh_injection(workspace)
        return {
            "source": key,
            "status": "indexed",
            "title": title,
            "doc_id": doc_id,
            "chunks": len(chunks),
            "vectors": len(vectors) if vectors else 0,
            "embed_error": embed_error,
            "kind": kind,
        }
    finally:
        store.close()


def make_snippet(text: str, query: str, limit: int = 280) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= limit:
        return clean
    lowered = clean.lower()
    position = -1
    for term in re.findall(r"[A-Za-z0-9_]+|[\u3400-\u4dbf\u4e00-\u9fff]{2,}", query):
        found = lowered.find(term.lower())
        if found != -1:
            position = found
            break
    if position == -1:
        return clean[:limit] + "…"
    start = max(0, position - limit // 3)
    end = min(len(clean), start + limit)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(clean) else ""
    return prefix + clean[start:end] + suffix


def normalize_query(query: str, cfg: dict[str, Any]) -> str:
    """Apply configurable retrieval-only synonyms (brand names, common terms)."""

    aliases = cfg.get("query_aliases") or {}
    if not isinstance(aliases, dict):
        return query
    normalized = query
    for source, target in sorted(aliases.items(), key=lambda item: -len(str(item[0]))):
        if source and isinstance(target, str):
            normalized = normalized.replace(str(source), target)
    return normalized


def search_workspace(
    workspace: Path,
    query: str,
    *,
    top: int = 5,
    collection: str | None = None,
    doc_id: int | None = None,
    fts_only: bool = False,
    rerank: bool | None = None,
    rerank_top_n: int | None = None,
    rerank_min_score: float | None = None,
    min_vector_score: float | None = None,
) -> dict[str, Any]:
    cfg = load_config(workspace)
    _apply_hf_endpoint(cfg)
    search_query = normalize_query(query, cfg)
    store = Store(workspace)
    try:
        fts_rows = store.fts_search(
            search_query, collection=collection, limit=30, doc_id=doc_id
        )
        vector_rows: list[dict[str, Any]] = []
        note: str | None = None
        vector_available = False
        model = cfg.get("embed_model")
        if not fts_only and cfg.get("embed", True) and model:
            if store.count_vectors(model) == 0:
                note = "no_vectors"
            else:
                try:
                    cache_dir = _resolve_embed_cache(workspace, cfg)
                    query_vec = get_embedder(model, cache_dir).embed(
                        [search_query], kind="query"
                    )[0]
                    vector_rows = store.vector_search(
                        query_vec, model, collection=collection, limit=30, doc_id=doc_id
                    )
                    vector_available = True
                except Exception as exc:
                    note = f"embedding_failed: {exc}"

        # Confidence gate:
        # * if vector search ran: reject when the top cosine is below threshold
        #   AND lexical hits are weak (no LIKE fallback, and FTS covers <2 terms
        #   or <20% of the query trigrams);
        # * lexical-only workspaces (no vectors / embedding failed) keep the
        #   previous behaviour and return FTS hits as-is.
        threshold = float(
            min_vector_score
            if min_vector_score is not None
            else cfg.get("min_vector_score", 0.5)
        )
        top_vector_score = vector_rows[0].get("vector_score") if vector_rows else None
        lexical_strong = any(str(row.get("fts_method")) == "like" for row in fts_rows)
        if not lexical_strong and fts_rows:
            max_hits = max(int(row.get("fts_terms_hit") or 0) for row in fts_rows)
            max_ratio = max(
                int(row.get("fts_terms_hit") or 0)
                / max(1, int(row.get("fts_terms_total") or 1))
                for row in fts_rows
            )
            lexical_strong = max_hits >= 2 and max_ratio >= 0.2
        if (
            vector_available
            and not lexical_strong
            and (top_vector_score is None or top_vector_score < threshold)
        ):
            if note is None and top_vector_score is not None:
                note = "low_confidence"
            return {
                "query": query,
                "top": top,
                "collection": collection,
                "count": 0,
                "results": [],
                "note": note,
                "top_vector_score": top_vector_score,
            }

        fused: dict[int, dict[str, Any]] = {}
        k = 60
        for rank, item in enumerate(fts_rows):
            entry = fused.setdefault(
                item["chunk_id"], {**item, "score": 0.0, "matched": []}
            )
            entry["score"] += 1.0 / (k + rank + 1)
            entry["matched"].append("fts")
        for rank, item in enumerate(vector_rows):
            entry = fused.setdefault(
                item["chunk_id"], {**item, "score": 0.0, "matched": []}
            )
            entry["score"] += 1.0 / (k + rank + 1)
            entry["matched"].append("vec")
            if "vector_score" in item:
                entry["vector_score"] = item["vector_score"]

        fused_items = list(fused.values())
        rerank_used = False
        rerank_enabled = bool(cfg.get("rerank", False)) if rerank is None else bool(rerank)
        if rerank_enabled and cfg.get("rerank_model") and fused_items:
            try:
                from .rerank import get_reranker

                fused_items.sort(key=lambda item: (-item["score"], item["chunk_id"]))
                rerank_n = int(
                    rerank_top_n
                    if rerank_top_n is not None
                    else cfg.get("rerank_top_n", 20)
                )
                candidates = fused_items[: max(top, rerank_n)]
                cache_dir = _resolve_embed_cache(workspace, cfg)
                scores = get_reranker(str(cfg["rerank_model"]), cache_dir).rerank(
                    search_query, [str(item["text"]) for item in candidates]
                )
                for item, score in zip(candidates, scores):
                    item["rerank_score"] = score
                candidates.sort(
                    key=lambda item: (
                        -(item.get("rerank_score") if item.get("rerank_score") is not None else float("-inf")),
                        -item["score"],
                    )
                )
                if rerank_min_score is not None:
                    candidates = [
                        item
                        for item in candidates
                        if item.get("rerank_score") is not None
                        and float(item["rerank_score"]) >= float(rerank_min_score)
                    ]
                    if not candidates:
                        note = "low_confidence"
                results = candidates[:top]
                rerank_used = True
            except Exception as exc:
                note = (note + "; " if note else "") + f"rerank_failed: {exc}"
        if not rerank_used:
            results = sorted(
                fused_items, key=lambda item: (-item["score"], item["chunk_id"])
            )[:top]
        for item in results:
            item["snippet"] = make_snippet(item["text"], query)
        return {
            "query": query,
            "top": top,
            "collection": collection,
            "count": len(results),
            "results": results,
            "note": note,
            "top_vector_score": top_vector_score,
        }
    finally:
        store.close()


def embed_missing(workspace: Path, *, collection: str | None = None) -> dict[str, Any]:
    cfg = load_config(workspace)
    _apply_hf_endpoint(cfg)
    model = cfg.get("embed_model") or DEFAULT_EMBED_MODEL
    store = Store(workspace)
    try:
        rows = store.chunks_without_vectors(model, collection)
        if not rows:
            return {"model": model, "embedded": 0, "remaining": 0, "error": None}
        try:
            cache_dir = _resolve_embed_cache(workspace, cfg)
            vectors = get_embedder(model, cache_dir).embed(
                [row["text"] for row in rows], kind="passage"
            )
        except Exception as exc:
            return {
                "model": model,
                "embedded": 0,
                "remaining": len(rows),
                "error": str(exc),
            }
        for row, vector in zip(rows, vectors):
            store.set_vector(row["id"], model, vector)
        return {
            "model": model,
            "embedded": len(vectors),
            "remaining": 0,
            "error": None,
        }
    finally:
        store.close()
