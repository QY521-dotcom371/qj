import json
import shutil
import uuid
from pathlib import Path

from typer.testing import CliRunner

from qj.cli import app
from qj.ingest import extract_source
from qj.service import iter_sources

runner = CliRunner()


def _make_ws() -> Path:
    """Workspace for a test.

    Uses a plain mkdir (not pytest's tmp_path / tempfile.mkdtemp) so the
    directory stays listable under restricted Windows sandboxes where a
    0o700-mode directory creation can be denied.
    """
    base = Path(__file__).resolve().parent / ".tmp"
    base.mkdir(exist_ok=True)
    ws = base / f"ws-{uuid.uuid4().hex[:10]}"
    ws.mkdir()
    return ws


def test_end_to_end_md():
    ws = _make_ws()
    try:
        doc = ws / "notes" / "kb.md"
        doc.parent.mkdir()
        doc.write_text(
            "# 项目笔记\n\n"
            "QJ 是一个本地知识库工具。\n\n"
            "## 注入\n\n"
            "通过 AGENTS.md 注入代理，工作区拥有自己的私有资料层。\n",
            encoding="utf-8",
        )

        r = runner.invoke(app, ["init", "--workspace", str(ws)])
        assert r.exit_code == 0, r.output

        r = runner.invoke(app, ["add", str(doc), "--workspace", str(ws), "--no-embed"])
        assert r.exit_code == 0, r.output
        assert "入库" in r.output

        # re-adding unchanged content is a no-op
        r = runner.invoke(app, ["add", str(doc), "--workspace", str(ws), "--no-embed"])
        assert r.exit_code == 0, r.output
        assert "未变" in r.output

        r = runner.invoke(
            app, ["search", "知识库", "--workspace", str(ws), "--json", "--fts-only"]
        )
        assert r.exit_code == 0, r.output
        data = json.loads(r.output)
        assert data["results"], data
        assert any("本地知识库" in item["text"] for item in data["results"])
        assert data["results"][0]["source"].endswith("kb.md")

        r = runner.invoke(app, ["inject", "--workspace", str(ws)])
        assert r.exit_code == 0, r.output
        agents = (ws / "AGENTS.md").read_text(encoding="utf-8")
        assert agents.count("<!-- QJ:BEGIN -->") == 1
        assert "qj search" in agents

        # idempotent injection
        r = runner.invoke(app, ["inject", "--workspace", str(ws)])
        assert r.exit_code == 0, r.output
        agents2 = (ws / "AGENTS.md").read_text(encoding="utf-8")
        assert agents2.count("<!-- QJ:BEGIN -->") == 1
        assert agents2 == agents

        skill = ws / ".dsh" / "skills" / "qj" / "SKILL.md"
        assert skill.exists()
        assert "name: qj" in skill.read_text(encoding="utf-8")

        index = (ws / ".qj" / "INDEX.md").read_text(encoding="utf-8")
        assert "项目笔记" in index

        # adding a document refreshes the injected block automatically
        second = ws / "notes" / "second.txt"
        second.write_text("第二条资料：自动刷新注入。", encoding="utf-8")
        r = runner.invoke(app, ["add", str(second), "--workspace", str(ws), "--no-embed"])
        assert r.exit_code == 0, r.output
        agents_after = (ws / "AGENTS.md").read_text(encoding="utf-8")
        assert "2 篇文档" in agents_after
        assert "qj search" in agents_after

        r = runner.invoke(app, ["inject", "--workspace", str(ws), "--remove"])
        assert r.exit_code == 0, r.output
        agents_path = ws / "AGENTS.md"
        assert (not agents_path.exists()) or (
            "<!-- QJ:BEGIN -->" not in agents_path.read_text(encoding="utf-8")
        )
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_eval_and_verify_answers_commands():
    ws = _make_ws()
    try:
        doc = ws / "note.md"
        doc.write_text(
            "# 测试笔记\n\nQJ 是一个本地知识库工具，使用 SQLite 存储索引。\n",
            encoding="utf-8",
        )
        r = runner.invoke(app, ["init", "--workspace", str(ws)])
        assert r.exit_code == 0, r.output
        r = runner.invoke(app, ["add", str(doc), "--workspace", str(ws), "--no-embed"])
        assert r.exit_code == 0, r.output

        qfile = ws / "q.jsonl"
        qfile.write_text(
            '{"id":"q1","question":"QJ 使用什么存储索引？","answer_contains":["SQLite"],"source_contains":"note.md","fts_only":true}\n'
            '{"id":"q2","question":"火星基地的门禁密码是多少？","must_abstain":true,"fts_only":true}\n',
            encoding="utf-8",
        )
        r = runner.invoke(app, ["eval", str(qfile), "--workspace", str(ws), "--json"])
        assert r.exit_code == 0, r.output
        report = json.loads(r.output)
        assert report["summary"]["n"] == 2
        assert report["summary"]["hit_at_k"] == 1.0
        assert report["summary"]["abstain_accuracy"] == 1.0

        from qj.store import Store

        store = Store(ws)
        try:
            chunk_id = store.conn.execute("SELECT id FROM chunks LIMIT 1").fetchone()[0]
        finally:
            store.close()

        afile = ws / "a.jsonl"
        afile.write_text(
            json.dumps(
                {"id": "c1", "citations": [{"chunk_id": chunk_id, "quote": "SQLite"}]},
                ensure_ascii=False,
            )
            + "\n"
            + json.dumps(
                {
                    "id": "c2",
                    "citations": [{"chunk_id": chunk_id, "quote": "不存在的引文"}],
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        r = runner.invoke(
            app, ["verify-answers", str(afile), "--workspace", str(ws), "--json"]
        )
        assert r.exit_code == 0, r.output
        verdict = json.loads(r.output)
        assert verdict["summary"]["citations"] == 2
        assert verdict["summary"]["faithful_citations"] == 1
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_embed_cache_defaults_inside_workspace():
    from qj.config import DEFAULT_CONFIG
    from qj.service import _resolve_embed_cache

    ws = _make_ws()
    try:
        cache = _resolve_embed_cache(ws, dict(DEFAULT_CONFIG))
        assert Path(cache) == ws / ".qj" / "models"
        assert Path(cache).is_dir()
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_directory_scan_skips_secret_files():
    ws = _make_ws()
    try:
        (ws / "ok.md").write_text("# ok\n", encoding="utf-8")
        (ws / ".env").write_text("SECRET=1\n", encoding="utf-8")
        (ws / "APIKey.md").write_text("key\n", encoding="utf-8")
        (ws / "notes").mkdir()
        (ws / "notes" / "password.txt").write_text("x\n", encoding="utf-8")
        found = [Path(p).name for p in iter_sources(str(ws))]
        assert found == ["ok.md"]
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_docx_and_pdf_extraction():
    ws = _make_ws()
    try:
        from docx import Document

        docx_path = ws / "sample.docx"
        document = Document()
        document.add_heading("Docx Title", level=1)
        document.add_paragraph("alpha beta gamma docx content")
        document.save(docx_path)

        title, kind, blocks = extract_source(str(docx_path))
        assert kind == "docx"
        assert title == "Docx Title"
        assert blocks and any("docx content" in block.text for block in blocks)

        from reportlab.pdfgen import canvas

        pdf_path = ws / "sample.pdf"
        pdf = canvas.Canvas(str(pdf_path))
        pdf.drawString(72, 720, "PDF QJ content on first page")
        pdf.showPage()
        pdf.save()

        title, kind, blocks = extract_source(str(pdf_path))
        assert kind == "pdf"
        assert blocks and blocks[0].page == 1
        assert "PDF QJ content" in blocks[0].text
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_sync_and_watch_once():
    from qj.store import Store

    ws = _make_ws()
    try:
        doc = ws / "note.md"
        doc.write_text("# 旧版\n\n第一版内容。\n", encoding="utf-8")
        r = runner.invoke(app, ["init", "--workspace", str(ws)])
        assert r.exit_code == 0, r.output
        r = runner.invoke(app, ["add", str(doc), "--workspace", str(ws), "--no-embed"])
        assert r.exit_code == 0, r.output

        r = runner.invoke(app, ["sync", "--workspace", str(ws), "--no-embed"])
        assert r.exit_code == 0, r.output
        assert "更新 0 份" in r.output and "未变 1 份" in r.output

        doc.write_text("# 新版\n\n现在这里换成第二版内容。\n", encoding="utf-8")
        r = runner.invoke(app, ["sync", "--workspace", str(ws), "--no-embed"])
        assert r.exit_code == 0, r.output
        assert "更新 1 份" in r.output

        r = runner.invoke(
            app, ["watch", "--once", "--workspace", str(ws), "--no-embed"]
        )
        assert r.exit_code == 0, r.output
        assert "更新 0 份" in r.output

        doc.unlink()
        r = runner.invoke(
            app,
            ["sync", "--workspace", str(ws), "--no-embed", "--keep-missing"],
        )
        assert r.exit_code == 0, r.output
        assert "找不到 1 份" in r.output
        store = Store(ws)
        try:
            assert store.stats()["docs"] == 1
        finally:
            store.close()

        r = runner.invoke(app, ["sync", "--workspace", str(ws), "--no-embed"])
        assert r.exit_code == 0, r.output
        assert "移除 1 份" in r.output
        store = Store(ws)
        try:
            assert store.stats()["docs"] == 0
        finally:
            store.close()

        extra = ws / "extra.txt"
        extra.write_text("额外资料：新文件会被收录。", encoding="utf-8")
        r = runner.invoke(
            app, ["sync", str(extra), "--workspace", str(ws), "--no-embed"]
        )
        assert r.exit_code == 0, r.output
        assert "更新 1 份" in r.output
        store = Store(ws)
        try:
            assert store.stats()["docs"] == 1
        finally:
            store.close()
    finally:
        shutil.rmtree(ws, ignore_errors=True)
