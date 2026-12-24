from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .answer import answer_question, check_llm_connection, stream_answer
from .config import load_config, save_config
from .ingest import AUDIO_SUFFIXES, VIDEO_SUFFIXES
from .inject import inject_workspace
from .llm import llm_settings
from .maintenance import doc_state, state_counts, sync_workspace
from .service import index_source, iter_sources, search_workspace
from .store import Store

UI_DIR = Path(__file__).resolve().parent / "ui"
MEDIA_SUFFIXES = set(VIDEO_SUFFIXES) | set(AUDIO_SUFFIXES)

PUBLIC_CONFIG_KEYS = (
    "embed",
    "embed_model",
    "embed_cache",
    "rerank",
    "rerank_model",
    "rerank_top_n",
    "answer_rerank",
    "answer_query_rewrite",
    "answer_semantic_loose",
    "min_vector_score",
    "chunk_tokens",
    "chunk_overlap",
    "chunk_max_time_span",
    "whisper_model",
    "whisper_language",
    "whisper_initial_prompt",
    "whisper_cache",
    "video_ocr",
    "video_frame_interval",
    "video_ocr_min_chars",
    "video_ocr_min_score",
    "video_simplify",
    "hf_endpoint",
    "inject_command",
    "llm_base_url",
    "llm_model",
    "llm_api_key_env",
    "llm_auth_mode",
)


class SearchRequest(BaseModel):
    query: str
    top: int = 6
    collection: str | None = None
    doc_id: int | None = None


class AskRequest(BaseModel):
    query: str
    top: int = 10
    collection: str | None = None
    doc_id: int | None = None
    session_id: int | None = None


class SessionCreate(BaseModel):
    title: str | None = None
    collection: str | None = None


class SessionPatch(BaseModel):
    title: str | None = None
    collection: str | None = None


class IngestRequest(BaseModel):
    path: str
    collection: str = "default"
    no_embed: bool = False
    force: bool = False


class ConfigPatch(BaseModel):
    rerank: bool | None = None
    rerank_top_n: int | None = None
    answer_rerank: bool | None = None
    answer_query_rewrite: bool | None = None
    answer_semantic_loose: bool | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_api_key_env: str | None = None
    llm_auth_mode: str | None = None


class SyncRequest(BaseModel):
    prune: bool = True
    use_embed: bool = True


class JobManager:
    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.jobs: dict[str, dict[str, Any]] = {}
        self._add_lock = threading.Lock()
        self._ingest_lock = threading.Lock()

    def submit(
        self,
        items: list[str],
        *,
        label: str,
        collection: str = "default",
        use_embed: bool = True,
        force: bool = False,
    ) -> str:
        job_id = uuid.uuid4().hex[:12]
        job: dict[str, Any] = {
            "id": job_id,
            "kind": "ingest",
            "label": label,
            "items": len(items),
            "status": "queued",
            "message": "排队中",
            "created_at": time.time(),
            "started_at": None,
            "finished_at": None,
            "result": None,
            "error": None,
        }
        with self._add_lock:
            self.jobs[job_id] = job
        threading.Thread(
            target=self._run,
            args=(job_id, list(items), collection, use_embed, force),
            daemon=True,
        ).start()
        return job_id

    def _run(
        self,
        job_id: str,
        items: list[str],
        collection: str,
        use_embed: bool,
        force: bool,
    ) -> None:
        job = self.jobs[job_id]
        job["status"] = "running"
        job["started_at"] = time.time()
        job["message"] = "解析 / 转写 / OCR / 向量化中…"
        results: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        try:
            with self._ingest_lock:
                for item in items:
                    try:
                        results.append(
                            index_source(
                                self.workspace,
                                item,
                                collection=collection,
                                use_embed=use_embed,
                                force=force,
                            )
                        )
                    except Exception as exc:  # keep going; report per-item errors
                        errors.append({"source": item, "error": str(exc)})
            job["result"] = {
                "items": results,
                "errors": errors,
                "total_chunks": sum(int(item.get("chunks", 0)) for item in results),
                "total_vectors": sum(int(item.get("vectors", 0)) for item in results),
            }
            if results:
                job["status"] = "done"
                job["message"] = "完成" + (f"（{len(errors)} 项失败）" if errors else "")
            else:
                job["status"] = "error"
                job["error"] = "；".join(err["error"] for err in errors) or "没有可索引的内容"
                job["message"] = "失败"
        except Exception as exc:
            job["status"] = "error"
            job["error"] = str(exc)
            job["message"] = "失败"
        finally:
            job["finished_at"] = time.time()

    def submit_sync(
        self,
        *,
        label: str = "检查更新",
        use_embed: bool = True,
        prune: bool = True,
    ) -> str:
        job_id = uuid.uuid4().hex[:12]
        job: dict[str, Any] = {
            "id": job_id,
            "kind": "sync",
            "label": label,
            "items": 0,
            "status": "queued",
            "message": "排队中",
            "created_at": time.time(),
            "started_at": None,
            "finished_at": None,
            "result": None,
            "error": None,
        }
        with self._add_lock:
            self.jobs[job_id] = job
        threading.Thread(
            target=self._run_sync,
            args=(job_id, use_embed, prune),
            daemon=True,
        ).start()
        return job_id

    def _run_sync(self, job_id: str, use_embed: bool, prune: bool) -> None:
        job = self.jobs[job_id]
        job["status"] = "running"
        job["started_at"] = time.time()
        job["message"] = "检查资料更新中…"
        try:
            with self._ingest_lock:
                result = sync_workspace(
                    self.workspace, use_embed=use_embed, prune=prune
                )
            job["result"] = result
            job["status"] = "done"
            job["message"] = "完成"
        except Exception as exc:
            job["status"] = "error"
            job["error"] = str(exc)
            job["message"] = "失败"
        finally:
            job["finished_at"] = time.time()

    def get(self, job_id: str) -> dict[str, Any] | None:
        job = self.jobs.get(job_id)
        if job is None:
            return None
        result = dict(job)
        started = result.get("started_at") or result.get("created_at") or time.time()
        ended = result.get("finished_at") or time.time()
        result["elapsed_s"] = round(max(0.0, ended - started), 1)
        return result


def _rel(workspace: Path, source: str) -> str:
    try:
        return str(Path(source).resolve().relative_to(workspace)).replace("\\", "/")
    except Exception:
        return source


def _public_config(cfg: dict[str, Any]) -> dict[str, Any]:
    data = {key: cfg.get(key) for key in PUBLIC_CONFIG_KEYS}
    settings = llm_settings(cfg)
    data["llm_configured"] = settings["configured"]
    data["llm_key_configured"] = settings["api_key_configured"]
    return data


def _annotate_results(workspace: Path, items: list[dict[str, Any]]) -> None:
    for item in items:
        item["source_rel"] = _rel(workspace, str(item.get("source") or ""))


def _sse_event(event: str, data: dict[str, Any]) -> str:
    return (
        f"event: {event}\n"
        f"data: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"
    )


def _build_status(workspace: Path) -> dict[str, Any]:
    cfg = load_config(workspace)
    model = str(cfg.get("embed_model") or "")
    store = Store(workspace)
    try:
        stats = store.stats()
        vectors_for_model = store.count_vectors(model)
        docs_rows = store.list_docs()
    finally:
        store.close()
    counts = state_counts(
        {int(doc["id"]): doc_state(workspace, doc) for doc in docs_rows}
    )
    agents_block = False
    try:
        agents_path = workspace / "AGENTS.md"
        agents_block = agents_path.exists() and "<!-- QJ:BEGIN -->" in agents_path.read_text(
            encoding="utf-8"
        )
    except Exception:
        agents_block = False
    skill = (workspace / ".dsh" / "skills" / "qj" / "SKILL.md").exists()
    return {
        "name": "qj",
        "version": __version__,
        "workspace": str(workspace),
        "docs": stats["docs"],
        "chunks": stats["chunks"],
        "vectors": stats["vectors"],
        "vectors_for_model": vectors_for_model,
        "embed_model": model,
        "embed": bool(cfg.get("embed", True)),
        "rerank": bool(cfg.get("rerank", False)),
        "whisper_model": str(cfg.get("whisper_model") or ""),
        "collections": stats["collections"],
        "updated_at": stats["updated_at"],
        "stale": counts["changed"],
        "missing": counts["missing"],
        "remote": counts["remote"],
        "injection": {"agents_block": agents_block, "skill": skill},
    }


def _mcp_snippet(workspace: Path) -> dict[str, Any]:
    from .dsh import mcp_entry

    return {
        "server": "qj",
        "tools": ["qj_search", "qj_fetch", "qj_status", "qj_list_docs"],
        "snippet": mcp_entry(workspace),
    }


def _history_from_messages(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
    history: list[dict[str, str]] = []
    for message in messages:
        role = message.get("role")
        content = str(message.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            history.append({"role": role, "content": content})
    return history


def _persist_session_turn(
    workspace: Path, session_id: int, query: str, result: dict[str, Any]
) -> None:
    store = Store(workspace)
    try:
        store.append_message(session_id, "user", query)
        answer = str(result.get("answer") or result.get("message") or "").strip()
        store.append_message(session_id, "assistant", answer, meta=result)
    finally:
        store.close()


def create_app(workspace: Path) -> FastAPI:
    ws = Path(workspace).resolve()
    if not (ws / ".qj" / "qj.db").exists():
        raise RuntimeError("工作区尚未初始化：缺少 .qj/qj.db")
    jobs = JobManager(ws)
    app = FastAPI(title="青简 UI", version=__version__, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(UI_DIR / "index.html", media_type="text/html; charset=utf-8")

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        return _build_status(ws)

    def _session_collection(store: Store, raw: str | None) -> str | None:
        value = str(raw or "").strip()
        if not value:
            return None
        if value not in set(store.stats()["collections"]):
            raise HTTPException(status_code=400, detail="资料集合不存在")
        return value

    @app.get("/api/sessions")
    def list_sessions(q: str = "") -> dict[str, Any]:
        store = Store(ws)
        try:
            return {"sessions": store.list_sessions(query=q)}
        finally:
            store.close()

    @app.post("/api/sessions")
    def create_session(req: SessionCreate) -> dict[str, Any]:
        store = Store(ws)
        try:
            collection = _session_collection(store, req.collection)
            title = str(req.title or "").strip()[:80]
            session_id = store.create_session(title=title, collection=collection)
            session = store.get_session(session_id)
        finally:
            store.close()
        return {"session": session}

    @app.get("/api/sessions/{session_id}")
    def session_detail(session_id: int) -> dict[str, Any]:
        store = Store(ws)
        try:
            session = store.get_session(session_id)
            if session is None:
                raise HTTPException(status_code=404, detail="会话不存在")
            messages = store.list_messages(session_id)
        finally:
            store.close()
        return {"session": session, "messages": messages}

    @app.patch("/api/sessions/{session_id}")
    def update_session(session_id: int, patch: SessionPatch) -> dict[str, Any]:
        store = Store(ws)
        try:
            if store.get_session(session_id) is None:
                raise HTTPException(status_code=404, detail="会话不存在")
            payload = patch.model_dump(exclude_unset=True)
            changes: dict[str, Any] = {}
            if "collection" in payload:
                changes["collection"] = _session_collection(store, payload["collection"])
            if "title" in payload:
                changes["title"] = str(payload["title"] or "").strip()[:80]
            if changes:
                store.update_session(session_id, **changes)
            session = store.get_session(session_id)
        finally:
            store.close()
        return {"session": session}

    @app.delete("/api/sessions/{session_id}")
    def remove_session(session_id: int) -> dict[str, Any]:
        store = Store(ws)
        try:
            if not store.delete_session(session_id):
                raise HTTPException(status_code=404, detail="会话不存在")
        finally:
            store.close()
        return {"ok": True}

    def _ask_session_context(
        session_id: int | None, fallback_collection: str | None
    ) -> tuple[dict[str, Any] | None, str | None, list[dict[str, str]]]:
        if session_id is None:
            return None, fallback_collection, []
        store = Store(ws)
        try:
            session = store.get_session(session_id)
            if session is None:
                raise HTTPException(status_code=404, detail="会话不存在")
            messages = store.list_messages(session_id)
        finally:
            store.close()
        return session, session.get("collection"), _history_from_messages(messages)

    @app.get("/api/config")
    def get_config() -> dict[str, Any]:
        return _public_config(load_config(ws))

    @app.post("/api/config")
    def set_config(patch: ConfigPatch) -> dict[str, Any]:
        cfg = load_config(ws)
        if patch.rerank is not None:
            cfg["rerank"] = bool(patch.rerank)
        if patch.rerank_top_n is not None:
            cfg["rerank_top_n"] = max(1, min(50, int(patch.rerank_top_n)))
        if patch.answer_rerank is not None:
            cfg["answer_rerank"] = bool(patch.answer_rerank)
        if patch.answer_query_rewrite is not None:
            cfg["answer_query_rewrite"] = bool(patch.answer_query_rewrite)
        if patch.answer_semantic_loose is not None:
            cfg["answer_semantic_loose"] = bool(patch.answer_semantic_loose)
        if patch.llm_base_url is not None:
            cfg["llm_base_url"] = str(patch.llm_base_url).strip()[:500]
        if patch.llm_model is not None:
            cfg["llm_model"] = str(patch.llm_model).strip()[:200]
        if patch.llm_api_key_env is not None:
            cfg["llm_api_key_env"] = str(patch.llm_api_key_env).strip()[:100] or "QJ_LLM_API_KEY"
        if patch.llm_auth_mode is not None:
            mode = str(patch.llm_auth_mode).strip().lower()
            cfg["llm_auth_mode"] = mode if mode in {"bearer", "dsh-account"} else "bearer"
        save_config(ws, cfg)
        return _public_config(cfg)

    @app.get("/api/docs")
    def docs() -> dict[str, Any]:
        store = Store(ws)
        try:
            rows = store.list_docs()
            items = [
                {
                    "id": int(row["id"]),
                    "title": row["title"],
                    "source": row["source"],
                    "source_rel": _rel(ws, row["source"]),
                    "kind": row["kind"],
                    "collection": row["collection"],
                    "chunks": int(row["chunk_count"]),
                    "state": doc_state(ws, row),
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
                for row in rows
            ]
        finally:
            store.close()
        items.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
        return {"count": len(items), "docs": items}

    @app.get("/api/docs/{doc_id}")
    def doc_detail(doc_id: int) -> dict[str, Any]:
        store = Store(ws)
        try:
            doc = store.get_doc_by_id(doc_id)
            if doc is None:
                raise HTTPException(status_code=404, detail="资料不存在")
            chunks = store.list_chunks(doc_id)
        finally:
            store.close()
        return {
            "id": int(doc["id"]),
            "title": doc["title"],
            "source": doc["source"],
            "source_rel": _rel(ws, doc["source"]),
            "kind": doc["kind"],
            "collection": doc["collection"],
            "created_at": doc["created_at"],
            "updated_at": doc["updated_at"],
            "state": doc_state(ws, doc),
            "chunk_count": len(chunks),
            "chunks": [
                {
                    "chunk_id": int(row["id"]),
                    "ord": int(row["ord"]),
                    "heading": row["heading"] or "",
                    "page": row["page"],
                    "t_start": row["t_start"],
                    "t_end": row["t_end"],
                    "tokens": int(row["tokens"]),
                    "text": row["text"],
                }
                for row in chunks
            ],
        }

    @app.post("/api/docs/{doc_id}/reindex")
    def reindex_doc(doc_id: int) -> dict[str, Any]:
        store = Store(ws)
        try:
            doc = store.get_doc_by_id(doc_id)
        finally:
            store.close()
        if doc is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        if doc_state(ws, doc) == "missing":
            raise HTTPException(
                status_code=409,
                detail="原文件不在了，检查更新时会把它移出书架",
            )
        job_id = jobs.submit(
            [str(doc["source"])],
            label=f"重建 {doc['title']}",
            collection=str(doc["collection"]),
            force=True,
        )
        return {"job_id": job_id}

    @app.post("/api/sync")
    def sync(req: SyncRequest | None = None) -> dict[str, Any]:
        options = req or SyncRequest()
        job_id = jobs.submit_sync(
            label="检查更新",
            use_embed=options.use_embed,
            prune=options.prune,
        )
        return {"job_id": job_id}

    @app.get("/api/docs/{doc_id}/file")
    def doc_file(doc_id: int) -> Response:
        store = Store(ws)
        try:
            doc = store.get_doc_by_id(doc_id)
        finally:
            store.close()
        if doc is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        source = str(doc["source"])
        if source.startswith(("http://", "https://")):
            return RedirectResponse(source, status_code=302)
        path = Path(source)
        if not path.is_absolute():
            path = ws / path
        try:
            resolved = path.resolve()
        except Exception as exc:
            raise HTTPException(status_code=404, detail="原文件不在原来的位置了") from exc
        if not resolved.is_file():
            raise HTTPException(status_code=404, detail="原文件不在原来的位置了")
        media_type = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
        return FileResponse(resolved, media_type=media_type)

    @app.post("/api/search")
    def search(req: SearchRequest) -> dict[str, Any]:
        query = req.query.strip()
        if not query:
            raise HTTPException(status_code=400, detail="查询不能为空")
        result = search_workspace(
            ws,
            query,
            top=max(1, min(20, int(req.top))),
            collection=req.collection,
            doc_id=req.doc_id,
        )
        for item in result.get("results", []):
            item["source_rel"] = _rel(ws, str(item.get("source") or ""))
        return result

    @app.post("/api/ask")
    def ask(req: AskRequest) -> dict[str, Any]:
        query = req.query.strip()
        if not query:
            raise HTTPException(status_code=400, detail="查询不能为空")
        session, collection, history = _ask_session_context(
            req.session_id, req.collection
        )
        result = answer_question(
            ws,
            query,
            top=max(1, min(12, int(req.top))),
            collection=collection,
            doc_id=req.doc_id,
            history=history,
        )
        _annotate_results(ws, list(result.get("results") or []))
        _annotate_results(ws, list(result.get("citations") or []))
        if session is not None:
            result["session_id"] = int(session["id"])
            _persist_session_turn(ws, int(session["id"]), query, result)
        return result

    @app.post("/api/ask/stream")
    def ask_stream(req: AskRequest) -> StreamingResponse:
        query = req.query.strip()
        if not query:
            raise HTTPException(status_code=400, detail="查询不能为空")
        top = max(1, min(12, int(req.top)))
        session, collection, history = _ask_session_context(
            req.session_id, req.collection
        )

        def generate():
            try:
                for event, data in stream_answer(
                    ws,
                    query,
                    top=top,
                    collection=collection,
                    doc_id=req.doc_id,
                    history=history,
                ):
                    if event in ("evidence", "done"):
                        data = dict(data)
                        _annotate_results(ws, list(data.get("results") or []))
                        _annotate_results(ws, list(data.get("citations") or []))
                    if event == "done" and session is not None:
                        data = dict(data)
                        data["session_id"] = int(session["id"])
                        _persist_session_turn(ws, int(session["id"]), query, data)
                    yield _sse_event(event, data)
            except Exception as exc:
                yield _sse_event(
                    "done",
                    {
                        "query": query,
                        "status": "error",
                        "answer": "",
                        "citations": [],
                        "results": [],
                        "message": "调用问答时出错。",
                        "error": str(exc),
                    },
                )

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/llm/test")
    def llm_test() -> dict[str, Any]:
        return check_llm_connection(load_config(ws))

    @app.get("/api/chunk/{chunk_id}")
    def chunk(chunk_id: int) -> dict[str, Any]:
        store = Store(ws)
        try:
            row = store.get_chunk(chunk_id)
        finally:
            store.close()
        if row is None:
            raise HTTPException(status_code=404, detail="片段不存在")
        return {
            "chunk_id": int(row["id"]),
            "doc_id": int(row["doc_id"]),
            "text": row["text"],
            "heading": row["heading"] or "",
            "page": row["page"],
            "t_start": row["t_start"],
            "t_end": row["t_end"],
            "source": row["source"],
            "source_rel": _rel(ws, row["source"]),
            "title": row["title"],
            "kind": row["kind"],
            "collection": row["collection"],
        }

    @app.post("/api/ingest")
    def ingest(req: IngestRequest) -> dict[str, Any]:
        path = req.path.strip()
        if not path:
            raise HTTPException(status_code=400, detail="路径不能为空")
        try:
            items = iter_sources(path)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not items:
            raise HTTPException(status_code=400, detail="没有找到支持的文件")
        label = Path(path).name or path
        job_id = jobs.submit(
            items,
            label=label,
            collection=req.collection,
            use_embed=not req.no_embed,
            force=req.force,
        )
        return {"job_id": job_id, "count": len(items)}

    @app.post("/api/upload")
    async def upload(file: UploadFile = File(...)) -> dict[str, Any]:
        raw_name = Path(file.filename or "upload").name
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw_name).strip() or "upload"
        upload_dir = ws / ".qj" / "uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        dest = upload_dir / name
        try:
            with dest.open("wb") as handle:
                while True:
                    data = await file.read(1024 * 1024)
                    if not data:
                        break
                    handle.write(data)
        finally:
            await file.close()
        job_id = jobs.submit([str(dest)], label=f"上传 {name}")
        return {"job_id": job_id, "filename": name}

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> dict[str, Any]:
        data = jobs.get(job_id)
        if data is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        return data

    @app.post("/api/inject")
    def inject() -> dict[str, Any]:
        cfg = load_config(ws)
        command = str(cfg.get("inject_command") or "qj")
        touched = inject_workspace(ws, command=command, install_skill=True)
        return {"touched": touched, "status": _build_status(ws)}

    @app.get("/api/mcp-snippet")
    def mcp_snippet() -> dict[str, Any]:
        return _mcp_snippet(ws)

    @app.get("/api/media")
    def media(path: str, request: Request) -> Response:
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = ws / candidate
        try:
            resolved = candidate.resolve()
        except Exception as exc:
            raise HTTPException(status_code=404, detail="文件不存在") from exc
        if not resolved.is_relative_to(ws):
            raise HTTPException(status_code=403, detail="只能访问工作区内的媒体文件")
        if not resolved.is_file():
            raise HTTPException(status_code=404, detail="文件不存在")
        if resolved.suffix.lower() not in MEDIA_SUFFIXES:
            raise HTTPException(status_code=415, detail="不支持的媒体类型")

        size = resolved.stat().st_size
        start, end = 0, max(0, size - 1)
        status_code = 200
        range_header = request.headers.get("range")
        if range_header:
            match = re.match(r"bytes=(\d*)-(\d*)$", range_header.strip())
            if not match:
                raise HTTPException(status_code=416, detail="Range 无效")
            if match.group(1):
                start = int(match.group(1))
                if match.group(2):
                    end = min(int(match.group(2)), size - 1)
            elif match.group(2):
                suffix = int(match.group(2))
                start = max(0, size - suffix)
            if start > end or start >= size:
                return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
            status_code = 206

        length = end - start + 1

        def iter_file():
            with resolved.open("rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    block = handle.read(min(65536, remaining))
                    if not block:
                        break
                    remaining -= len(block)
                    yield block

        media_type = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
        }
        if status_code == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return StreamingResponse(
            iter_file(), status_code=status_code, media_type=media_type, headers=headers
        )

    return app


def _find_app_browser() -> str | None:
    """Find a Chromium browser that supports ``--app=`` window mode."""

    candidates: list[str] = []
    if sys.platform == "win32":
        roots = [
            os.environ.get("ProgramFiles"),
            os.environ.get("ProgramFiles(x86)"),
            os.environ.get("LocalAppData"),
        ]
        for root in roots:
            if not root:
                continue
            base = Path(root)
            candidates.extend(
                [
                    str(base / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
                    str(base / "Google" / "Chrome" / "Application" / "chrome.exe"),
                ]
            )
        for name in ("msedge.exe", "chrome.exe"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
    elif sys.platform == "darwin":
        candidates.extend(
            [
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            ]
        )
    else:
        for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _open_ui_window(url: str, *, desktop: bool = False) -> None:
    if desktop:
        browser = _find_app_browser()
        if browser:
            try:
                subprocess.Popen(
                    [browser, f"--app={url}", "--window-size=1280,900"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except Exception:
                pass
    webbrowser.open(url)


def run_ui(
    workspace: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    desktop: bool = False,
) -> None:
    import uvicorn

    app = create_app(workspace)
    url = f"http://{host}:{port}/"
    if open_browser:
        threading.Timer(0.9, lambda: _open_ui_window(url, desktop=desktop)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")
