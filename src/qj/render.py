from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .config import load_config


def _rel(workspace: Path, source: str) -> str:
    if source.startswith(("http://", "https://")):
        return source
    try:
        rel = Path(source).resolve().relative_to(workspace.resolve())
        return str(rel).replace("\\", "/")
    except ValueError:
        return source


def render_index_md(workspace: Path, store) -> str:
    cfg = load_config(workspace)
    docs = store.list_docs()
    stats = store.stats()
    model = cfg.get("embed_model", "")
    vectors_for_model = store.count_vectors(model)
    now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    lines = [
        "# 工作区知识库索引（QJ 自动生成，勿手改）",
        "",
        f"- 生成时间：{now}",
        f"- 文档：{stats['docs']}，片段：{stats['chunks']}，向量：{vectors_for_model}（模型：{model}）",
        "",
        "## 文档",
        "",
    ]
    if not docs:
        lines.append("（暂无文档。运行 `qj add <文件|目录|URL>` 添加。）")
    for doc in docs:
        src = _rel(workspace, doc["source"])
        title = (doc["title"] or "").replace("[", "\\[").replace("]", "\\]")
        lines.append(
            f"- [{title}](<{src}>) — {doc['kind']} · {doc['chunk_count']} 片段 · "
            f"`{doc['collection']}` · 更新于 {doc['updated_at']}"
        )
    lines.append("")
    return "\n".join(lines) + "\n"


def write_index_md(workspace: Path, store, cfg=None) -> Path:
    path = workspace / ".qj" / "INDEX.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_index_md(workspace, store), encoding="utf-8")
    return path
