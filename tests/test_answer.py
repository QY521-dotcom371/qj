import json
import re
import shutil
import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from qj.answer import answer_question, stream_answer, validate_answer_text
from qj.cli import app as cli_app
from qj.llm import OpenAICompatibleClient, llm_settings
from qj.service import normalize_query, search_workspace
from qj.store import Store
from qj.ui_server import create_app

runner = CliRunner()


def _make_ws() -> Path:
    base = Path(__file__).resolve().parent / ".tmp"
    base.mkdir(exist_ok=True)
    ws = base / f"answer-{uuid.uuid4().hex[:10]}"
    ws.mkdir()
    return ws


def _prepare_workspace() -> tuple[Path, int]:
    ws = _make_ws()
    doc = ws / "note.md"
    doc.write_text(
        "# 测试笔记\n\nQJ 是一个本地知识库工具，使用 SQLite 存储索引。\n",
        encoding="utf-8",
    )
    result = runner.invoke(cli_app, ["init", "--workspace", str(ws)])
    assert result.exit_code == 0, result.output
    result = runner.invoke(
        cli_app, ["add", str(doc), "--workspace", str(ws), "--no-embed"]
    )
    assert result.exit_code == 0, result.output
    cfg_path = ws / ".qj" / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["embed"] = False
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    store = Store(ws)
    try:
        chunk_id = int(store.conn.execute("SELECT id FROM chunks LIMIT 1").fetchone()[0])
    finally:
        store.close()
    return ws, chunk_id


class FakeClient:
    model = "fake-model"

    def __init__(self, answer: str | None = None, tokens: list[str] | None = None):
        self.answer = answer
        self.tokens = tokens or []
        self.messages: list[dict] | None = None

    def complete(self, messages, *, max_tokens=None):
        self.messages = messages
        if self.answer is None:
            raise AssertionError("model should not have been called")
        return self.answer

    def stream(self, messages, *, max_tokens=None):
        self.messages = messages
        yield from self.tokens


def test_answer_question_returns_cited_answer():
    ws, chunk_id = _prepare_workspace()
    try:
        fake = FakeClient(f"QJ 使用 SQLite 存储索引。[qj:{chunk_id}]")
        result = answer_question(ws, "SQLite 存储索引", client=fake)
        assert result["status"] == "answered"
        assert result["answer"].endswith(f"[qj:{chunk_id}]")
        assert result["citations"][0]["chunk_id"] == chunk_id
        assert result["results"]
        assert fake.messages
        assert "资料证据" in fake.messages[1]["content"]
        assert f"[qj:{chunk_id}]" in fake.messages[1]["content"]
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_answer_question_rejects_unknown_citation_and_abstains_on_no_evidence():
    ws, chunk_id = _prepare_workspace()
    try:
        fake = FakeClient("这是没有证据的说法。[qj:999999]")
        result = answer_question(ws, "SQLite 存储索引", client=fake)
        assert result["status"] == "unverified"
        assert result["answer"] == ""
        assert result["citations"] == []
        assert result["results"]

        # No retrieval hit: must abstain without asking the model.
        fake_empty = FakeClient()
        result = answer_question(ws, "火星基地的门禁密码是什么", client=fake_empty)
        assert result["status"] == "abstained"
        assert result["answer"]
        assert result["citations"] == []
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_answer_eval_summarizes_answers_and_abstention(monkeypatch):
    ws, _ = _prepare_workspace()
    try:
        questions = ws / "answer_eval.jsonl"
        questions.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "id": "ea",
                            "question": "alpha",
                            "answer_contains": ["42"],
                            "source_contains": "doc.md",
                        },
                        ensure_ascii=False,
                    ),
                    json.dumps(
                        {"id": "eb", "question": "zzz", "must_abstain": True},
                        ensure_ascii=False,
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        import qj.answer_eval as eval_mod

        def fake_answer(workspace, query, **kwargs):
            if query == "alpha":
                return {
                    "status": "answered",
                    "answer": "alpha 42 [qj:7]",
                    "citations": [{"chunk_id": 7, "text": "alpha 42", "source": "doc.md"}],
                    "results": [{"chunk_id": 7, "text": "alpha 42", "source": "doc.md"}],
                    "latency_ms": 12.0,
                    "note": None,
                    "query_variants": [],
                }
            return {
                "status": "abstained",
                "answer": "资料中未找到足够依据。",
                "citations": [],
                "results": [],
                "latency_ms": 8.0,
                "note": "low_confidence",
                "query_variants": [],
            }

        monkeypatch.setattr(eval_mod, "answer_question", fake_answer)
        report = eval_mod.evaluate_answers(ws, questions, client=object())
        summary = report["summary"]
        assert summary["answer_accuracy"] == 1.0
        assert summary["citation_support_rate"] == 1.0
        assert summary["citation_ids_valid_rate"] == 1.0
        assert summary["source_accuracy"] == 1.0
        assert summary["abstain_accuracy"] == 1.0
        assert summary["false_answer_rate"] == 0.0
        assert summary["n"] == 2
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_answer_uses_reranked_semantic_fallback_before_query_rewrite(monkeypatch):
    ws, _ = _prepare_workspace()
    try:
        import qj.answer as answer_module

        def fake_fallback(*args, **kwargs):
            return {
                "query": kwargs.get("query") or args[1],
                "top": kwargs.get("top", 5),
                "collection": kwargs.get("collection"),
                "count": 1,
                "results": [
                    {
                        "chunk_id": 424242,
                        "text": "红烧肉需要先焯水。",
                        "snippet": "红烧肉需要先焯水。",
                        "title": "测试菜谱",
                        "heading": "红烧肉",
                        "source": "food.md",
                    }
                ],
                "note": "semantic_fallback",
                "top_vector_score": 0.47,
            }

        monkeypatch.setattr(answer_module, "_semantic_fallback_search", fake_fallback)
        fake = FakeClient("红烧肉需要先焯水。[qj:424242]")
        result = answer_question(ws, "怎样做东坡肉", client=fake)
        assert result["status"] == "answered"
        assert result["note"] == "semantic_fallback"
        assert result["query_variants"] == []
        assert [c["chunk_id"] for c in result["citations"]] == [424242]
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_answer_rewrites_query_only_when_retrieval_is_weak():
    ws, _ = _prepare_workspace()
    try:
        doc = ws / "food.md"
        doc.write_text("红烧肉的做法：五花肉先焯水，再加冰糖慢炖。\n", encoding="utf-8")
        result = runner.invoke(
            cli_app, ["add", str(doc), "--workspace", str(ws), "--no-embed"]
        )
        assert result.exit_code == 0, result.output

        class RewriteClient:
            model = "fake-model"

            def __init__(self):
                self.rewrite_calls = 0
                self.answer_calls = 0

            def complete(self, messages, *, max_tokens=None):
                if "检索查询改写器" in messages[0]["content"]:
                    self.rewrite_calls += 1
                    return '["红烧肉 做法"]'
                self.answer_calls += 1
                found = re.search(r"\[qj:(\d+)\]", messages[1]["content"])
                if not found:
                    return "资料中未找到足够依据。"
                return f"红烧肉需要先焯水。[qj:{found.group(1)}]"

        client = RewriteClient()
        result = answer_question(ws, "怎样做东坡肉", client=client)
        assert result["status"] == "answered"
        assert result["query_variants"] == ["红烧肉 做法"]
        assert client.rewrite_calls == 1
        assert client.answer_calls == 1
        assert result["citations"]
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_fts_query_variant_ignores_optional_particle():
    ws, _ = _prepare_workspace()
    try:
        doc = ws / "art.md"
        doc.write_text("这里有一张生成图片作品的记录。\n", encoding="utf-8")
        result = runner.invoke(
            cli_app, ["add", str(doc), "--workspace", str(ws), "--no-embed"]
        )
        assert result.exit_code == 0, result.output
        exact = search_workspace(ws, "生成图片", top=3, rerank=False)
        loose = search_workspace(ws, "生成的图片", top=3, rerank=False)
        assert exact["count"] >= 1
        assert loose["count"] >= 1
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_answer_skips_expensive_rerank_by_default(monkeypatch):
    ws, chunk_id = _prepare_workspace()
    try:
        cfg_path = ws / ".qj" / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["rerank"] = True
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        calls = {"count": 0}

        def fake_get_reranker(*args, **kwargs):
            calls["count"] += 1
            raise AssertionError("answer path should not call the slow reranker")

        import qj.rerank as rerank_module

        monkeypatch.setattr(rerank_module, "get_reranker", fake_get_reranker)
        fake = FakeClient(f"QJ 使用 SQLite 存储索引。[qj:{chunk_id}]")
        result = answer_question(ws, "SQLite 存储索引", client=fake)
        assert result["status"] == "answered"
        assert calls["count"] == 0
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_answer_question_falls_back_when_model_not_configured():
    ws, _ = _prepare_workspace()
    try:
        result = answer_question(ws, "SQLite 存储索引")
        assert result["status"] == "not_configured"
        assert result["results"]
        assert result["answer"] == ""
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_answer_question_keeps_evidence_when_model_errors():
    ws, _ = _prepare_workspace()
    try:
        class BrokenClient:
            model = "broken-model"

            def complete(self, messages, *, max_tokens=None):
                raise RuntimeError("upstream unavailable")

        result = answer_question(ws, "SQLite 存储索引", client=BrokenClient())
        assert result["status"] == "error"
        assert result["results"]
        assert result["answer"] == ""
        assert "upstream unavailable" in result["error"]
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_answer_validation_accepts_clear_abstention_without_citations():
    evidence = [{"chunk_id": 7, "text": "x"}]
    assert validate_answer_text("资料中未找到足够依据。", evidence)["status"] == "abstained"
    assert validate_answer_text("没有引用但有事实", evidence)["status"] == "unverified"


def test_answer_stream_yields_tokens_and_final_answer():
    ws, chunk_id = _prepare_workspace()
    try:
        fake = FakeClient(tokens=["QJ 使用 SQLite", f" 存储索引。[qj:{chunk_id}]"])
        events = list(stream_answer(ws, "SQLite 存储索引", client=fake))
        assert events[0][0] == "evidence"
        assert any(event == "token" for event, _ in events)
        done = events[-1]
        assert done[0] == "done"
        assert done[1]["status"] == "answered"
        assert done[1]["citations"][0]["chunk_id"] == chunk_id
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_dsh_account_and_bearer_auth_headers(monkeypatch):
    seen: dict[str, str] = {}

    class FakeResponse:
        headers = {"Content-Type": "application/json"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"choices":[{"message":{"content":"OK"}}]}'

    def fake_urlopen(request, timeout=None):
        seen.clear()
        seen.update({key.lower(): value for key, value in request.header_items()})
        return FakeResponse()

    monkeypatch.setattr("qj.llm.urllib.request.urlopen", fake_urlopen)
    client = OpenAICompatibleClient(
        "https://api.deepseek.com/v1",
        "deepseek-flash",
        api_key="account-token",
        auth_mode="dsh-account",
    )
    assert client.complete([{"role": "user", "content": "ping"}]) == "OK"
    assert seen.get("x-dsh-auth-token") == "account-token"
    assert "authorization" not in seen

    client = OpenAICompatibleClient(
        "https://example.invalid/v1", "model", api_key="api-key"
    )
    assert client.complete([{"role": "user", "content": "ping"}]) == "OK"
    assert seen.get("authorization") == "Bearer api-key"
    assert "x-dsh-auth-token" not in seen


def test_llm_settings_never_expose_key(monkeypatch):
    monkeypatch.setenv("QJ_LLM_TEST_KEY", "super-secret-value")
    settings = llm_settings(
        {
            "llm_base_url": "http://127.0.0.1:11434/v1",
            "llm_model": "local-model",
            "llm_api_key_env": "QJ_LLM_TEST_KEY",
        }
    )
    assert settings["api_key_configured"] is True
    assert settings["configured"] is True
    assert "super-secret-value" not in json.dumps(settings, ensure_ascii=False)
    assert "api_key" not in settings


def test_ui_ask_endpoint_and_model_config(monkeypatch):
    ws, chunk_id = _prepare_workspace()
    try:
        monkeypatch.setenv("QJ_LLM_TEST_KEY", "fake-key")
        client = TestClient(create_app(ws))
        saved = client.post(
            "/api/config",
            json={
                "llm_base_url": "http://127.0.0.1:11434/v1",
                "llm_model": "fake-model",
                "llm_api_key_env": "QJ_LLM_TEST_KEY",
            },
        ).json()
        assert saved["llm_configured"] is True
        assert saved["llm_key_configured"] is True
        assert "fake-key" not in json.dumps(saved, ensure_ascii=False)

        def fake_complete(self, messages, *, max_tokens=None):
            return f"QJ 使用 SQLite 存储索引。[qj:{chunk_id}]"

        def fake_stream(self, messages, *, max_tokens=None):
            yield "QJ 使用 SQLite"
            yield f" 存储索引。[qj:{chunk_id}]"

        monkeypatch.setattr(OpenAICompatibleClient, "complete", fake_complete)
        monkeypatch.setattr(OpenAICompatibleClient, "stream", fake_stream)
        result = client.post(
            "/api/ask", json={"query": "SQLite 存储索引", "top": 3}
        ).json()
        assert result["status"] == "answered"
        assert result["citations"][0]["chunk_id"] == chunk_id
        assert result["citations"][0]["source_rel"] == "note.md"

        check = client.post("/api/llm/test").json()
        assert check["ok"] is True
        assert check["model"] == "fake-model"

        stream = client.post(
            "/api/ask/stream", json={"query": "SQLite 存储索引", "top": 3}
        )
        assert stream.status_code == 200
        assert "event: evidence" in stream.text
        assert "event: done" in stream.text
        assert '"status": "answered"' in stream.text
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_query_aliases_apply_retrieval_synonyms():
    cfg = {
        "query_aliases": {
            "青简": "QJ",
            "向量模型": "embedding模型",
            "开源协议": "开源许可证",
        }
    }
    assert (
        normalize_query("青简默认用哪个向量模型？", cfg)
        == "QJ默认用哪个embedding模型？"
    )
    assert normalize_query("青简的开源协议是什么？", cfg) == "QJ的开源许可证是什么？"


def test_sessions_store_crud_and_message_cascade():
    ws = _make_ws()
    try:
        result = runner.invoke(cli_app, ["init", "--workspace", str(ws)])
        assert result.exit_code == 0, result.output
        store = Store(ws)
        try:
            sid = store.create_session(collection=None)
            store.append_message(sid, "user", "第一次提问")
            store.append_message(sid, "assistant", "回答", meta={"status": "answered"})
            session = store.get_session(sid)
            messages = store.list_messages(sid)
            assert session is not None
            assert session["title"] == "第一次提问"
            assert session["message_count"] == 2
            assert [item["role"] for item in messages] == ["user", "assistant"]
            assert messages[1]["meta"]["status"] == "answered"
            assert store.update_session(sid, collection="default") is True
            assert store.get_session(sid)["collection"] == "default"
            assert store.list_sessions()
            assert store.delete_session(sid) is True
            assert store.get_session(sid) is None
            assert store.list_messages(sid) == []
        finally:
            store.close()
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_sessions_search_matches_title_and_messages():
    ws = _make_ws()
    try:
        result = runner.invoke(cli_app, ["init", "--workspace", str(ws)])
        assert result.exit_code == 0, result.output
        store = Store(ws)
        try:
            first = store.create_session(title="Alpha notes")
            store.append_message(first, "user", "关于 SQLite 存储索引的讨论")
            second = store.create_session(title="Beta plan")
            store.append_message(second, "user", "HTTP API notes")
            assert [item["id"] for item in store.list_sessions(query="alpha")] == [first]
            found = store.list_sessions(query="sqlite")
            assert found and found[0]["id"] == first
            assert "SQLite" in (found[0].get("match_snippet") or "")
            assert [item["id"] for item in store.list_sessions(query="HTTP")] == [second]
            assert "match_snippet" in store.list_sessions()[0]
        finally:
            store.close()
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_ui_session_keeps_history_and_contextualizes_followup(monkeypatch):
    ws, chunk_id = _prepare_workspace()
    try:
        monkeypatch.setenv("QJ_LLM_TEST_KEY", "fake-key")
        api_client = TestClient(create_app(ws))
        api_client.post(
            "/api/config",
            json={
                "llm_base_url": "http://127.0.0.1:11434/v1",
                "llm_model": "fake-model",
                "llm_api_key_env": "QJ_LLM_TEST_KEY",
            },
        )
        session = api_client.post("/api/sessions", json={}).json()["session"]
        calls = []

        def fake_complete(self, messages, *, max_tokens=None):
            calls.append(messages)
            if "对话检索改写器" in messages[0]["content"]:
                return "SQLite 存储索引"
            return f"QJ 使用 SQLite 存储索引。[qj:{chunk_id}]"

        monkeypatch.setattr(OpenAICompatibleClient, "complete", fake_complete)
        first = api_client.post(
            "/api/ask",
            json={"query": "SQLite 存储索引", "session_id": session["id"]},
        ).json()
        assert first["status"] == "answered"
        assert first["session_id"] == session["id"]
        second = api_client.post(
            "/api/ask",
            json={"query": "那它是什么？", "session_id": session["id"]},
        ).json()
        assert second["status"] == "answered"
        assert second["retrieval_query"] == "SQLite 存储索引"
        assert second["session_id"] == session["id"]

        detail = api_client.get(f"/api/sessions/{session['id']}").json()
        roles = [item["role"] for item in detail["messages"]]
        assert roles == ["user", "assistant", "user", "assistant"]
        assert detail["messages"][2]["content"] == "那它是什么？"
        assert detail["messages"][1]["meta"]["status"] == "answered"
        assert any("对话检索改写器" in call[0]["content"] for call in calls)
        answer_prompts = [
            call for call in calls
            if "资料证据" in call[1]["content"] and "对话历史" in call[1]["content"]
        ]
        assert answer_prompts
        listed = api_client.get("/api/sessions").json()["sessions"]
        assert listed[0]["message_count"] == 4
        assert listed[0]["title"] == "SQLite 存储索引"
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_session_collection_scopes_answer_evidence(monkeypatch):
    ws, default_chunk = _prepare_workspace()
    try:
        other_doc = ws / "other.md"
        other_doc.write_text(
            "# 另一个集合\n\n另一集合的 SQLite 存储索引说明。\n", encoding="utf-8"
        )
        add = runner.invoke(
            cli_app,
            [
                "add",
                str(other_doc),
                "--collection",
                "other",
                "--workspace",
                str(ws),
                "--no-embed",
            ],
        )
        assert add.exit_code == 0, add.output
        store = Store(ws)
        try:
            other_chunk = int(
                store.conn.execute(
                    "SELECT c.id FROM chunks c JOIN docs d ON d.id = c.doc_id "
                    "WHERE d.collection = 'other' LIMIT 1"
                ).fetchone()[0]
            )
        finally:
            store.close()

        monkeypatch.setenv("QJ_LLM_TEST_KEY", "fake-key")
        api_client = TestClient(create_app(ws))
        api_client.post(
            "/api/config",
            json={
                "llm_base_url": "http://127.0.0.1:11434/v1",
                "llm_model": "fake-model",
                "llm_api_key_env": "QJ_LLM_TEST_KEY",
            },
        )

        def fake_complete(self, messages, *, max_tokens=None):
            content = messages[1]["content"]
            found = re.search(r"\[qj:(\d+)\]", content)
            return f"这是索引说明。[qj:{found.group(1)}]" if found else "资料中未找到足够依据。"

        monkeypatch.setattr(OpenAICompatibleClient, "complete", fake_complete)
        for collection, expected_chunk in (("default", default_chunk), ("other", other_chunk)):
            session = api_client.post(
                "/api/sessions", json={"collection": collection}
            ).json()["session"]
            result = api_client.post(
                "/api/ask",
                json={"query": "SQLite 存储索引", "session_id": session["id"]},
            ).json()
            assert result["status"] == "answered"
            assert result["collection"] == collection
            assert result["citations"][0]["chunk_id"] == expected_chunk
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_ui_config_exposes_llm_state_not_key(monkeypatch):
    ws, _ = _prepare_workspace()
    try:
        monkeypatch.setenv("QJ_LLM_TEST_KEY", "not-shown")
        client = TestClient(create_app(ws))
        client.post(
            "/api/config",
            json={
                "llm_base_url": "http://127.0.0.1:11434/v1",
                "llm_model": "fake-model",
                "llm_api_key_env": "QJ_LLM_TEST_KEY",
                "llm_auth_mode": "dsh-account",
            },
        )
        payload = client.get("/api/config").json()
        assert payload["llm_base_url"] == "http://127.0.0.1:11434/v1"
        assert payload["llm_model"] == "fake-model"
        assert payload["llm_auth_mode"] == "dsh-account"
        assert payload["llm_key_configured"] is True
        assert "not-shown" not in json.dumps(payload, ensure_ascii=False)
    finally:
        shutil.rmtree(ws, ignore_errors=True)
