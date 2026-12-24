import json
import shutil
import time
import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from qj.cli import app as cli_app
from qj.ui_server import create_app

runner = CliRunner()


def _make_ws() -> Path:
    base = Path(__file__).resolve().parent / ".tmp"
    base.mkdir(exist_ok=True)
    ws = base / f"ui-{uuid.uuid4().hex[:10]}"
    ws.mkdir()
    return ws


def _wait_job(client: TestClient, job_id: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    data = {}
    while time.time() < deadline:
        data = client.get(f"/api/jobs/{job_id}").json()
        if data.get("status") in ("done", "error"):
            return data
        time.sleep(0.2)
    return data


def test_ui_api_end_to_end():
    ws = _make_ws()
    try:
        doc = ws / "note.md"
        doc.write_text("# 测试笔记\n\nQJ 是一个本地知识库工具，使用 SQLite 存储索引。\n", encoding="utf-8")
        r = runner.invoke(cli_app, ["init", "--workspace", str(ws)])
        assert r.exit_code == 0, r.output
        r = runner.invoke(cli_app, ["add", str(doc), "--workspace", str(ws), "--no-embed"])
        assert r.exit_code == 0, r.output

        cfg_path = ws / ".qj" / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["embed"] = False
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        client = TestClient(create_app(ws))
        assert client.get("/").status_code == 200
        status = client.get("/api/status").json()
        assert status["docs"] == 1
        docs = client.get("/api/docs").json()
        assert docs["count"] == 1
        doc_id = docs["docs"][0]["id"]

        detail = client.get(f"/api/docs/{doc_id}").json()
        assert detail["chunk_count"] >= 1 and detail["chunks"]
        scoped = client.post(
            "/api/search",
            json={"query": "SQLite 存储索引", "top": 3, "doc_id": doc_id},
        ).json()
        assert scoped["count"] >= 1
        misses = client.post(
            "/api/search",
            json={"query": "SQLite 存储索引", "top": 3, "doc_id": doc_id + 999},
        ).json()
        assert misses["count"] == 0
        original = client.get(f"/api/docs/{doc_id}/file")
        assert original.status_code == 200
        assert "SQLite" in original.text

        result = client.post("/api/search", json={"query": "SQLite 存储索引", "top": 3}).json()
        assert result["count"] >= 1
        chunk_id = result["results"][0]["chunk_id"]
        chunk = client.get(f"/api/chunk/{chunk_id}").json()
        assert "SQLite" in chunk["text"]

        patched = client.post("/api/config", json={"rerank": False, "rerank_top_n": 8}).json()
        assert patched["rerank"] is False and patched["rerank_top_n"] == 8

        second = ws / "second.txt"
        second.write_text("第二份资料：可供上传测试的条目。\n", encoding="utf-8")
        response = client.post("/api/ingest", json={"path": str(second), "no_embed": True})
        assert response.status_code == 200, response.text
        job = _wait_job(client, response.json()["job_id"])
        assert job["status"] == "done", job

        upload = client.post(
            "/api/upload",
            files={"file": ("upload.md", b"# Upload\n\nQJ upload test content.\n", "text/markdown")},
        )
        assert upload.status_code == 200, upload.text
        job = _wait_job(client, upload.json()["job_id"])
        assert job["status"] == "done", job

        assert client.get("/api/docs").json()["count"] == 3

        snippet = client.get("/api/mcp-snippet").json()
        assert "qj_search" in snippet["tools"]
        assert "serve" in snippet["snippet"]

        injected = client.post("/api/inject").json()
        assert any("AGENTS.md" in item for item in injected["touched"])
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_ui_sync_and_reindex():
    ws = _make_ws()
    try:
        doc = ws / "note.md"
        doc.write_text("# 旧版\n\n第一版内容。\n", encoding="utf-8")
        r = runner.invoke(cli_app, ["init", "--workspace", str(ws)])
        assert r.exit_code == 0, r.output
        r = runner.invoke(cli_app, ["add", str(doc), "--workspace", str(ws), "--no-embed"])
        assert r.exit_code == 0, r.output

        cfg_path = ws / ".qj" / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["embed"] = False
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        client = TestClient(create_app(ws))
        docs = client.get("/api/docs").json()["docs"]
        doc_id = docs[0]["id"]
        assert docs[0]["state"] == "fresh"

        doc.write_text("# 新版\n\n现在这里有一句新版本的话。\n", encoding="utf-8")
        status = client.get("/api/status").json()
        assert status["stale"] == 1
        detail = client.get(f"/api/docs/{doc_id}").json()
        assert detail["state"] == "changed"

        sync = client.post("/api/sync", json={}).json()
        job = _wait_job(client, sync["job_id"])
        assert job["status"] == "done", job
        assert job["kind"] == "sync"
        assert len(job["result"]["indexed"]) == 1
        detail = client.get(f"/api/docs/{doc_id}").json()
        assert detail["state"] == "fresh"
        assert "新版本" in "\n".join(chunk["text"] for chunk in detail["chunks"])

        reindex = client.post(f"/api/docs/{doc_id}/reindex")
        assert reindex.status_code == 200, reindex.text
        job = _wait_job(client, reindex.json()["job_id"])
        assert job["status"] == "done", job

        doc.unlink()
        status = client.get("/api/status").json()
        assert status["missing"] == 1
        sync = client.post("/api/sync", json={}).json()
        job = _wait_job(client, sync["job_id"])
        assert job["status"] == "done", job
        assert len(job["result"]["removed"]) == 1
        assert client.get("/api/docs").json()["count"] == 0
        assert client.get("/api/status").json()["missing"] == 0
    finally:
        shutil.rmtree(ws, ignore_errors=True)
