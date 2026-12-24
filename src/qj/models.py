from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import load_config
from .embed import DEFAULT_EMBED_MODEL, get_embedder
from .rerank import DEFAULT_RERANK_MODEL, get_reranker
from .service import _apply_hf_endpoint, _resolve_embed_cache


def _whisper_cache(workspace: Path, cfg: dict[str, Any]) -> Path:
    cache = Path(str(cfg.get("whisper_cache") or ".qj/models/whisper")).expanduser()
    if not cache.is_absolute():
        cache = workspace / cache
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def _warm_embed(cfg: dict[str, Any], workspace: Path) -> dict[str, Any]:
    cache = _resolve_embed_cache(workspace, cfg)
    model = str(cfg.get("embed_model") or DEFAULT_EMBED_MODEL)
    get_embedder(model, cache).embed(["qj model check"], kind="query")
    return {"model": model, "cache": cache, "ok": True}


def _warm_rerank(cfg: dict[str, Any], workspace: Path) -> dict[str, Any]:
    cache = _resolve_embed_cache(workspace, cfg)
    model = str(cfg.get("rerank_model") or DEFAULT_RERANK_MODEL)
    get_reranker(model, cache).rerank("qj", ["qj"])
    return {"model": model, "cache": cache, "ok": True}


def _warm_whisper(cfg: dict[str, Any], workspace: Path) -> dict[str, Any]:
    from faster_whisper.utils import download_model

    cache = _whisper_cache(workspace, cfg)
    model = str(cfg.get("whisper_model") or "small")
    path = download_model(model, cache_dir=str(cache))
    return {"model": model, "cache": str(cache), "path": str(path), "ok": True}


def pull_models(
    workspace: Path,
    *,
    embed: bool = True,
    rerank: bool = True,
    whisper: bool = True,
) -> dict[str, Any]:
    """Download the local model caches needed for offline QJ use."""

    cfg = load_config(workspace)
    _apply_hf_endpoint(cfg)
    results: dict[str, Any] = {}
    tasks = []
    if embed:
        tasks.append(("embed", _warm_embed))
    if rerank:
        tasks.append(("rerank", _warm_rerank))
    if whisper:
        tasks.append(("whisper", _warm_whisper))
    for name, fn in tasks:
        try:
            results[name] = fn(cfg, workspace)
        except Exception as exc:
            results[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    results["ocr"] = {"ok": True, "cache": "bundled-with-rapidocr"}
    return results


def _dir_info(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "exists": False, "files": 0, "bytes": 0}
    files = 0
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            files += 1
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return {"path": str(path), "exists": True, "files": files, "bytes": total}


def model_status(workspace: Path) -> dict[str, Any]:
    cfg = load_config(workspace)
    return {
        "embed": {
            "model": str(cfg.get("embed_model") or DEFAULT_EMBED_MODEL),
            **_dir_info(Path(_resolve_embed_cache(workspace, cfg))),
        },
        "rerank": {
            "model": str(cfg.get("rerank_model") or DEFAULT_RERANK_MODEL),
            **_dir_info(Path(_resolve_embed_cache(workspace, cfg))),
        },
        "whisper": {
            "model": str(cfg.get("whisper_model") or "small"),
            **_dir_info(_whisper_cache(workspace, cfg)),
        },
        "ocr": {"model": "rapidocr-onnxruntime", "cache": "bundled-with-rapidocr"},
    }
