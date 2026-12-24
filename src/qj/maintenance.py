from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import load_config
from .ingest import looks_like_url
from .inject import refresh_injection
from .render import write_index_md
from .service import index_source, iter_sources
from .store import Store


def doc_state(workspace: Path, doc: Any) -> str:
    """Return fresh / changed / missing / remote for one indexed document."""
    source = str(doc["source"])
    if looks_like_url(source):
        return "remote"
    path = Path(source).expanduser()
    if not path.is_absolute():
        path = workspace / path
    try:
        if not path.is_file():
            return "missing"
        stat = path.stat()
    except OSError:
        return "missing"
    indexed_mtime = doc["mtime"]
    indexed_size = doc["size"]
    if indexed_mtime is None or indexed_size is None:
        return "changed"
    if int(indexed_size) != int(stat.st_size):
        return "changed"
    if abs(float(indexed_mtime) - float(stat.st_mtime)) > 1e-4:
        return "changed"
    return "fresh"


def doc_state_map(workspace: Path) -> dict[int, str]:
    store = Store(workspace)
    try:
        docs = store.list_docs()
    finally:
        store.close()
    return {int(doc["id"]): doc_state(workspace, doc) for doc in docs}


def state_counts(states: dict[int, str]) -> dict[str, int]:
    counts = {"fresh": 0, "changed": 0, "missing": 0, "remote": 0}
    for state in states.values():
        if state in counts:
            counts[state] += 1
    return counts


def sync_workspace(
    workspace: Path,
    *,
    use_embed: bool = True,
    prune: bool = True,
    scan_paths: list[str] | None = None,
) -> dict[str, Any]:
    """Reconcile the index with files on disk.

    - tracked files that changed are re-indexed (content hash still decides
      whether a rebuild is actually needed);
    - tracked files that disappeared are removed when ``prune`` is true;
    - extra ``scan_paths`` are scanned for new files (added to default).
    """
    summary: dict[str, Any] = {
        "scanned": 0,
        "unchanged": 0,
        "indexed": [],
        "skipped": [],
        "removed": [],
        "missing": [],
        "failed": [],
    }
    store = Store(workspace)
    try:
        docs = store.list_docs()
    finally:
        store.close()
    summary["scanned"] = len(docs)
    known = {str(doc["source"]) for doc in docs}

    for doc in docs:
        doc_id = int(doc["id"])
        state = doc_state(workspace, doc)
        if state in ("fresh", "remote"):
            summary["unchanged"] += 1
            continue
        if state == "changed":
            try:
                result = index_source(
                    workspace,
                    str(doc["source"]),
                    collection=str(doc["collection"]),
                    use_embed=use_embed,
                    force=False,
                )
            except Exception as exc:
                summary["failed"].append(
                    {"source": str(doc["source"]), "error": str(exc)}
                )
                continue
            if result.get("status") == "indexed":
                summary["indexed"].append(result)
            else:
                summary["skipped"].append(result)
        elif state == "missing":
            if prune:
                store = Store(workspace)
                try:
                    store.delete_doc(doc_id)
                finally:
                    store.close()
                summary["removed"].append(
                    {
                        "id": doc_id,
                        "source": str(doc["source"]),
                        "title": str(doc["title"]),
                    }
                )
            else:
                summary["missing"].append(
                    {
                        "id": doc_id,
                        "source": str(doc["source"]),
                        "title": str(doc["title"]),
                    }
                )

    if scan_paths:
        seen: set[str] = set()
        for target in scan_paths:
            try:
                candidates = iter_sources(target)
            except Exception as exc:
                summary["failed"].append({"source": target, "error": str(exc)})
                continue
            for source in candidates:
                key = (
                    source
                    if looks_like_url(source)
                    else str(Path(source).expanduser().resolve())
                )
                if key in known or key in seen:
                    continue
                seen.add(key)
                try:
                    result = index_source(
                        workspace, key, use_embed=use_embed, force=False
                    )
                except Exception as exc:
                    summary["failed"].append({"source": key, "error": str(exc)})
                    continue
                known.add(key)
                if result.get("status") == "indexed":
                    summary["indexed"].append(result)
                else:
                    summary["skipped"].append(result)

    if summary["removed"]:
        try:
            store = Store(workspace)
            try:
                write_index_md(workspace, store, load_config(workspace))
            finally:
                store.close()
            refresh_injection(workspace)
        except Exception as exc:
            summary["failed"].append({"source": ".qj/INDEX.md", "error": str(exc)})
    return summary
