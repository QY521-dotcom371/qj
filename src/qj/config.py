from __future__ import annotations

import json
from pathlib import Path
from typing import Any

QJ_DIR = ".qj"

DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    "embed": True,
    "embed_model": "BAAI/bge-small-zh-v1.5",
    "chunk_tokens": 512,
    "chunk_overlap": 64,
    "chunk_max_time_span": 60.0,
    "min_vector_score": 0.5,
    "embed_cache": ".qj/models",
    "rerank": False,
    "rerank_model": "BAAI/bge-reranker-v2-m3-int8",
    "rerank_top_n": 10,
    "answer_rerank": False,
    "answer_query_rewrite": True,
    "answer_semantic_loose": True,
    "answer_semantic_floor": 0.4,
    "answer_semantic_rerank_min": -3.0,
    "whisper_model": "small",
    "whisper_language": "zh",
    "whisper_device": "cpu",
    "whisper_compute_type": "int8",
    "whisper_cache": ".qj/models/whisper",
    "whisper_initial_prompt": "以下是一段中文讲解，可能包含技术术语和英文缩写。",
    "video_ocr": True,
    "video_frame_interval": 5.0,
    "video_ocr_min_chars": 6,
    "video_ocr_min_score": 0.5,
    "video_ocr_dedupe_seconds": 20.0,
    "video_simplify": True,
    "hf_endpoint": "",
    "inject_targets": ["AGENTS.md"],
    "skill": True,
    "llm_base_url": "",
    "llm_model": "",
    "llm_api_key_env": "QJ_LLM_API_KEY",
    "llm_auth_mode": "bearer",
    # Synonyms used only for retrieval; the original question is preserved
    # for the answer prompt and for display.
    "query_aliases": {
        "青简": "QJ",
        "向量模型": "embedding模型",
        "开源协议": "开源许可证",
    },
}


def qj_dir(workspace: Path) -> Path:
    return workspace / QJ_DIR


def config_path(workspace: Path) -> Path:
    return qj_dir(workspace) / "config.json"


def ensure_workspace(workspace: Path) -> Path:
    workspace = workspace.resolve()
    qj_dir(workspace).mkdir(parents=True, exist_ok=True)
    return workspace


def load_config(workspace: Path) -> dict[str, Any]:
    path = config_path(workspace)
    merged = dict(DEFAULT_CONFIG)
    if path.exists():
        try:
            merged.update(json.loads(path.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            pass
    return merged


def save_config(workspace: Path, cfg: dict[str, Any]) -> None:
    path = config_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
