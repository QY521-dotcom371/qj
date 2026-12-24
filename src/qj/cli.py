from __future__ import annotations

import json as jsonlib
import sys
from pathlib import Path
from typing import Optional

import typer

from . import __version__
from .config import ensure_workspace, load_config, save_config
from .inject import inject_workspace, refresh_injection
from .render import write_index_md
from .service import embed_missing, index_source, iter_sources, search_workspace
from .store import Store

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="QJ — 本地优先的工作区知识库（给 AI agent 用的私有资料层）",
)
models_app = typer.Typer(add_completion=False, help="本地模型缓存（embedding / rerank / whisper）")


@app.command()
def version() -> None:
    """显示版本。"""
    typer.echo(f"qj {__version__}")


def _ws(workspace: str) -> Path:
    return Path(workspace).expanduser().resolve()


def _require_init(ws: Path) -> None:
    if not (ws / ".qj" / "qj.db").exists():
        typer.echo("未初始化：缺少 .qj/qj.db，请先运行 `qj init`", err=True)
        raise typer.Exit(code=2)


def _fmt_sec(seconds: float | None) -> str:
    if seconds is None:
        return ""
    total = int(round(float(seconds)))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


@app.command()
def init(workspace: str = typer.Option(".", "--workspace", "-w", help="工作区目录")) -> None:
    """初始化 .qj/ 配置与数据库。"""
    ws = ensure_workspace(_ws(workspace))
    cfg = load_config(ws)
    save_config(ws, cfg)
    store = Store(ws)
    try:
        write_index_md(ws, store, cfg)
        stats = store.stats()
    finally:
        store.close()
    typer.echo(f"已初始化 QJ 工作区: {ws}")
    typer.echo(f"知识库: {ws / '.qj' / 'qj.db'}（当前 {stats['docs']} 篇文档）")
    typer.echo("下一步: qj add <文件|目录|URL>，然后 qj inject")


@app.command()
def add(
    sources: list[str] = typer.Argument(..., help="文件、目录或 URL"),
    collection: str = typer.Option("default", "--collection", "-c", help="知识库集合名"),
    no_embed: bool = typer.Option(False, "--no-embed", help="只建全文索引，不计算向量"),
    force: bool = typer.Option(False, "--force", help="内容未变也重新索引"),
    workspace: str = typer.Option(".", "--workspace", "-w"),
) -> None:
    """摄入 md / txt / pdf / docx / URL。"""
    ws = ensure_workspace(_ws(workspace))
    _require_init(ws)
    failures = 0
    for raw in sources:
        try:
            items = iter_sources(raw)
        except Exception as exc:
            typer.echo(f"[错误] {raw}: {exc}", err=True)
            failures += 1
            continue
        if not items:
            typer.echo(f"[跳过] {raw}: 没有支持的格式")
            continue
        for item in items:
            try:
                res = index_source(
                    ws,
                    item,
                    collection=collection,
                    use_embed=not no_embed,
                    force=force,
                )
            except Exception as exc:
                typer.echo(f"[错误] {item}: {exc}", err=True)
                failures += 1
                continue
            if res["status"] == "skipped":
                typer.echo(f"[未变] {item}  ({res['chunks']} 片段)")
            else:
                extra = ""
                if res.get("embed_error"):
                    extra = f"  警告: 未计算向量（{res['embed_error']}）"
                typer.echo(
                    f"[入库] {res['title']} — {res['chunks']} 片段, {res['vectors']} 向量{extra}"
                )
    if failures:
        raise typer.Exit(code=1)


def _print_sync_result(result: dict, prefix: str = "") -> None:
    indexed = result.get("indexed", [])
    removed = result.get("removed", [])
    missing = result.get("missing", [])
    failed = result.get("failed", [])
    skipped = result.get("skipped", [])
    unchanged = int(result.get("unchanged", 0)) + len(skipped)
    pieces = [
        f"检查 {result.get('scanned', 0)} 份",
        f"更新 {len(indexed)} 份",
        f"未变 {unchanged} 份",
        f"移除 {len(removed)} 份",
    ]
    if missing:
        pieces.append(f"找不到 {len(missing)} 份")
    if failed:
        pieces.append(f"失败 {len(failed)} 份")
    typer.echo(f"{prefix}[同步] " + " · ".join(pieces))
    for item in indexed:
        title = item.get("title") or item.get("source")
        typer.echo(f"   更新: {title} — {item.get('chunks', 0)} 片段")
    for item in removed:
        typer.echo(f"   移除: {item.get('title') or item.get('source')}")
    for item in missing:
        typer.echo(f"   找不到（保留旧索引）: {item.get('title') or item.get('source')}")
    for item in failed:
        typer.echo(f"   [错误] {item.get('source')}: {item.get('error')}", err=True)


@app.command()
def sync(
    paths: Optional[list[str]] = typer.Argument(
        None, help="额外扫描的文件或目录（新文件会收录）"
    ),
    workspace: str = typer.Option(".", "--workspace", "-w"),
    no_embed: bool = typer.Option(False, "--no-embed", help="重建时不算向量"),
    keep_missing: bool = typer.Option(
        False, "--keep-missing", help="源文件找不到时保留旧索引，不自动移除"
    ),
    json_output: bool = typer.Option(False, "--json", help="输出 JSON"),
) -> None:
    """检查资料更新：重建变化的文件，移除已删除的文件。"""
    ws = _ws(workspace)
    _require_init(ws)
    from .maintenance import sync_workspace

    result = sync_workspace(
        ws,
        use_embed=not no_embed,
        prune=not keep_missing,
        scan_paths=list(paths) if paths else None,
    )
    if json_output:
        typer.echo(jsonlib.dumps(result, ensure_ascii=False, indent=2))
    else:
        _print_sync_result(result)
    if result["failed"]:
        raise typer.Exit(code=1)


@app.command()
def watch(
    paths: Optional[list[str]] = typer.Argument(
        None, help="额外监视的文件或目录（新文件会收录）"
    ),
    workspace: str = typer.Option(".", "--workspace", "-w"),
    interval: float = typer.Option(5.0, "--interval", help="轮询间隔（秒）"),
    no_embed: bool = typer.Option(False, "--no-embed", help="重建时不算向量"),
    keep_missing: bool = typer.Option(
        False, "--keep-missing", help="源文件找不到时保留旧索引，不自动移除"
    ),
    once: bool = typer.Option(False, "--once", help="只检查一轮后退出"),
) -> None:
    """持续看护资料变化；可按 Ctrl+C 退出。"""
    ws = _ws(workspace)
    _require_init(ws)
    from .maintenance import sync_workspace
    import time

    typer.echo(f"开始看护: {ws}（间隔 {interval:g}s，Ctrl+C 退出）")
    failed_any = False
    while True:
        result = sync_workspace(
            ws,
            use_embed=not no_embed,
            prune=not keep_missing,
            scan_paths=list(paths) if paths else None,
        )
        _print_sync_result(result, prefix=time.strftime("%H:%M:%S") + " ")
        failed_any = bool(result["failed"])
        if once:
            break
        try:
            time.sleep(max(0.2, float(interval)))
        except KeyboardInterrupt:
            typer.echo("\n已停止看护。")
            return
    if once and failed_any:
        raise typer.Exit(code=1)


@app.command()
def search(
    query: str = typer.Argument(..., help="查询文本"),
    top: int = typer.Option(5, "--top", "-k", help="返回条数"),
    collection: Optional[str] = typer.Option(None, "--collection", "-c", help="只看某个集合"),
    fts_only: bool = typer.Option(False, "--fts-only", help="只用全文检索（不加载嵌入模型）"),
    json_output: bool = typer.Option(False, "--json", help="输出 JSON"),
    workspace: str = typer.Option(".", "--workspace", "-w"),
) -> None:
    """检索知识库（全文 + 向量混合）。"""
    ws = _ws(workspace)
    _require_init(ws)
    result = search_workspace(
        ws,
        query,
        top=top,
        collection=collection,
        fts_only=fts_only,
    )
    if json_output:
        typer.echo(jsonlib.dumps(result, ensure_ascii=False, indent=2))
        return
    if result.get("note"):
        typer.echo(f"# note: {result['note']}")
    if not result["results"]:
        typer.echo("未找到相关内容。")
        return
    for index, item in enumerate(result["results"], start=1):
        where = f" p.{item['page']}" if item.get("page") else ""
        if item.get("t_start") is not None:
            t_start = _fmt_sec(item["t_start"])
            t_end = _fmt_sec(item.get("t_end"))
            where += f" @{t_start}" + (f"–{t_end}" if t_end and t_end != t_start else "")
        heading = f" § {item['heading']}" if item.get("heading") else ""
        typer.echo(
            f"[{index}] score={item['score']:.4f} chunk#{item['chunk_id']} "
            f"{item['title']}{heading}{where}"
        )
        typer.echo(f"    {item['snippet']}")


@app.command()
def status(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """查看知识库状态。"""
    ws = _ws(workspace)
    _require_init(ws)
    cfg = load_config(ws)
    store = Store(ws)
    try:
        stats = store.stats()
        model = cfg.get("embed_model", "")
        data = {
            "workspace": str(ws),
            "db": str(ws / ".qj" / "qj.db"),
            "embed_model": model,
            "embed_enabled": bool(cfg.get("embed", True)),
            "vectors_for_model": store.count_vectors(model),
            "docs": stats["docs"],
            "chunks": stats["chunks"],
            "collections": stats["collections"],
            "updated_at": stats["updated_at"],
        }
    finally:
        store.close()
    if json_output:
        typer.echo(jsonlib.dumps(data, ensure_ascii=False, indent=2))
        return
    typer.echo(f"工作区: {ws}")
    typer.echo(
        f"文档: {data['docs']}  片段: {data['chunks']}  向量: {data['vectors_for_model']} "
        f"（模型：{model or '-'}，embed={data['embed_enabled']}）"
    )
    typer.echo(f"集合: {', '.join(data['collections']) or '-'}  最后更新: {data['updated_at'] or '-'}")


@app.command()
def embed(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    collection: Optional[str] = typer.Option(None, "--collection", "-c"),
) -> None:
    """为缺少向量的片段补算本地 embedding。"""
    ws = _ws(workspace)
    _require_init(ws)
    result = embed_missing(ws, collection=collection)
    if result["error"]:
        typer.echo(f"[警告] 向量计算失败: {result['error']}", err=True)
        raise typer.Exit(code=1)
    store = Store(ws)
    try:
        write_index_md(ws, store)
    finally:
        store.close()
    refresh_injection(ws)
    typer.echo(f"模型: {result['model']}；本次计算 {result['embedded']} 个向量")


@app.command()
def inject(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    command: str = typer.Option("qj", "--command", help="写进指令里的 qj 命令（可以是绝对路径）"),
    skill: bool = typer.Option(True, "--skill/--no-skill", help="同时安装 .dsh/skills/qj/SKILL.md"),
    mcp: bool = typer.Option(False, "--mcp", help="同时把 QJ MCP server 写入当前 DSH profile 的 cordis.patch.yml"),
    mcp_profile_dir: str = typer.Option("", "--mcp-profile-dir", help="DSH profile 目录；默认取 DSH_PROFILE_DIR"),
    remove: bool = typer.Option(False, "--remove", help="移除 QJ 注入块与 skill"),
) -> None:
    """把知识库接入工作区：幂等写入 AGENTS.md 标记块（+ skill/MCP）。"""
    ws = ensure_workspace(_ws(workspace))
    touched = inject_workspace(ws, command=command, install_skill=skill, remove=remove)
    action = "已移除" if remove else "已写入"
    for path in touched:
        typer.echo(f"{action}: {path}")
    if mcp:
        from .dsh import install_dsh_mcp

        result = install_dsh_mcp(
            ws,
            profile_dir=mcp_profile_dir or None,
            command=None if command == "qj" else command,
            remove=remove,
        )
        if result.get("ok"):
            typer.echo(f"{action} DSH MCP: {result.get('patch')}")
        else:
            typer.echo(
                f"DSH MCP 未修改: {result.get('reason') or result.get('error')}",
                err=True,
            )


@app.command()
def ui(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8765, "--port"),
    no_browser: bool = typer.Option(False, "--no-browser"),
) -> None:
    """启动本地 Web UI（青简）演示（浏览器打开）。"""
    ws = _ws(workspace)
    _require_init(ws)
    from .ui_server import run_ui

    typer.echo(f"青简 · 把散页，收成一卷: http://{host}:{port}/  （Ctrl+C 退出）")
    run_ui(ws, host=host, port=port, open_browser=not no_browser)


@app.command()
def desktop(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8765, "--port"),
    no_browser: bool = typer.Option(False, "--no-browser"),
) -> None:
    """用桌面窗口启动青简（Edge/Chrome 的 app 模式；找不到则回退到浏览器）。"""
    ws = _ws(workspace)
    _require_init(ws)
    from .ui_server import run_ui

    typer.echo(f"青简 · 把散页，收成一卷: http://{host}:{port}/  （Ctrl+C 退出）")
    run_ui(ws, host=host, port=port, open_browser=not no_browser, desktop=True)


@app.command()
def serve(
    workspace: str = typer.Option(".", "--workspace", "-w"),
) -> None:
    """以 MCP stdio 服务运行（给 DSH / Claude Code 等 MCP 客户端调用）。"""
    ws = _ws(workspace)
    _require_init(ws)
    from .mcp_server import run_stdio

    run_stdio(ws)


@app.command("eval")
def eval_cmd(
    questions: str = typer.Argument("eval/questions.jsonl", help="JSONL 问题集"),
    workspace: str = typer.Option(".", "--workspace", "-w"),
    top: int = typer.Option(5, "--top", "-k", help="每条问题取前 k 个片段"),
    time_tolerance: float = typer.Option(2.0, "--time-tolerance", help="时间戳允许误差（秒）"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """运行检索评测：命中率、引用就绪度、拒答、时间戳准确率。"""
    ws = _ws(workspace)
    _require_init(ws)
    path = Path(questions)
    if not path.exists():
        typer.echo(f"问题集不存在: {path}", err=True)
        raise typer.Exit(code=2)
    from .evaluation import evaluate_questions

    report = evaluate_questions(ws, path, top=top, time_tolerance=time_tolerance)
    if json_output:
        typer.echo(jsonlib.dumps(report, ensure_ascii=False, indent=2))
        return
    for row in report["questions"]:
        status = "PASS" if row["passed"] else "FAIL"
        bits: list[str] = []
        if row.get("top1_support") is not None:
            bits.append(f"top1={row['top1_support']}")
        if row.get("timestamp_ok") is not None:
            bits.append(f"ts={row['timestamp_ok']}")
        if row.get("must_abstain"):
            bits.append(f"abstained={row['abstained']}")
        if row.get("note"):
            bits.append(f"note={row['note']}")
        typer.echo(f"[{status}] {row['id']}  {' '.join(bits)}".rstrip())
        if not row["passed"]:
            typer.echo(f"      Q: {row['question']}")
    s = report["summary"]
    typer.echo(
        f"\nN={s['n']}  hit@k={s['hit_at_k']}  source={s['source_hit_at_k']}  "
        f"answer@k={s['answer_in_topk']}  top1={s['top1_support']}  "
        f"citation_ready={s['citation_ready']}  abstain={s['abstain_accuracy']}  "
        f"ts={s['timestamp_accuracy']}  avg_ms={s['avg_latency_ms']}"
    )


@app.command("eval-answers")
def eval_answers_cmd(
    questions: str = typer.Argument(
        "eval/answer_questions.jsonl", help="答案级评测 JSONL 问题集"
    ),
    workspace: str = typer.Option(".", "--workspace", "-w"),
    top: int = typer.Option(10, "--top", "-k", help="每次问答取前 k 个片段"),
    judge: bool = typer.Option(
        False, "--judge", help="额外调用模型检查回答是否被所引片段支持（更慢）"
    ),
    limit: Optional[int] = typer.Option(None, "--limit", help="只跑前 N 题"),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="写入 JSON 报告"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """运行答案级评测：回答正确率、拒答、引用忠实度与延迟。"""
    ws = _ws(workspace)
    _require_init(ws)
    path = Path(questions)
    if not path.exists():
        typer.echo(f"问题集不存在: {path}", err=True)
        raise typer.Exit(code=2)
    from .answer_eval import evaluate_answers

    try:
        report = evaluate_answers(
            ws, path, top=top, judge=judge, limit=limit
        )
    except RuntimeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2)
    if output:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_text(
            jsonlib.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    if json_output:
        typer.echo(jsonlib.dumps(report, ensure_ascii=False, indent=2))
        return
    for row in report["questions"]:
        if row["must_abstain"]:
            status = "PASS" if row["abstain_ok"] else (
                "FALSE" if row["false_answer"] else "SKIP"
            )
        else:
            status = "PASS" if row["answer_ok"] else "FAIL"
        bits: list[str] = [f"status={row['status']}"]
        if row.get("note"):
            bits.append(f"note={row['note']}")
        if row.get("citation_support") is not None:
            bits.append(f"cite_support={row['citation_support']}")
        if row.get("judge_supported") is not None:
            bits.append(f"judge={row['judge_supported']}")
        typer.echo(
            f"[{status}] {row['id']}  {' '.join(bits)}  ms={row.get('latency_ms')}"
        )
        if row.get("query_variants"):
            typer.echo(f"      variants={row['query_variants']}")
    s = report["summary"]
    typer.echo(
        f"\nN={s['n']} answer={s['answer_accuracy']} answered={s['answered_rate']} "
        f"abstain={s['abstain_accuracy']} false_answer={s['false_answer_rate']} "
        f"cite_support={s['citation_support_rate']} "
        f"judge_faithfulness={s['judge_faithfulness']} "
        f"avg_ms={s['avg_latency_ms']} p95_ms={s['p95_latency_ms']}"
    )


@app.command("verify-answers")
def verify_answers_cmd(
    answers: str = typer.Argument(..., help="JSONL：id + citations[{chunk_id, quote}]"),
    workspace: str = typer.Option(".", "--workspace", "-w"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """校验回答引用：所引用的每个 chunk 是否真的包含该引文。"""
    ws = _ws(workspace)
    _require_init(ws)
    path = Path(answers)
    if not path.exists():
        typer.echo(f"回答文件不存在: {path}", err=True)
        raise typer.Exit(code=2)
    from .evaluation import verify_answers

    report = verify_answers(ws, path)
    if json_output:
        typer.echo(jsonlib.dumps(report, ensure_ascii=False, indent=2))
        return
    for item in report["answers"]:
        status = "PASS" if item["passed"] else "FAIL"
        typer.echo(f"[{status}] {item['id']}")
        for citation in item["citations"]:
            mark = "OK" if citation["found"] else "MISSING"
            typer.echo(
                f"    chunk#{citation['chunk_id']} [{mark}] quote={citation['quote']!r} "
                f"heading={citation.get('heading')} t={citation.get('t_start')}..{citation.get('t_end')}"
            )
    typer.echo(f"\n{report['summary']}")


@app.command("doctor")
def doctor_cmd(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """检查工作区、模型、问答凭据与 DSH MCP 注入状态。"""
    import os

    from .dsh import MCP_BEGIN, default_profile_dir
    from .models import model_status
    from .ui_server import _build_status

    ws = _ws(workspace)
    status = _build_status(ws)
    model_info = model_status(ws)
    cfg = load_config(ws)
    key_env = str(cfg.get("llm_api_key_env") or "QJ_LLM_API_KEY")
    profile = default_profile_dir()
    patch = profile / "cordis.patch.yml" if profile else None
    mcp_block = bool(
        patch is not None
        and patch.exists()
        and MCP_BEGIN in patch.read_text(encoding="utf-8", errors="replace")
    )
    report = {
        "workspace": str(ws),
        "initialized": (ws / ".qj" / "qj.db").exists(),
        "version": status.get("version"),
        "docs": status.get("docs"),
        "chunks": status.get("chunks"),
        "stale": status.get("stale"),
        "missing": status.get("missing"),
        "injection": status.get("injection"),
        "llm": {
            "base_url": str(cfg.get("llm_base_url") or ""),
            "model": str(cfg.get("llm_model") or ""),
            "auth_mode": str(cfg.get("llm_auth_mode") or "bearer"),
            "api_key_env": key_env,
            "api_key_present": bool(os.environ.get(key_env)),
        },
        "models": model_info,
        "dsh_mcp": {
            "profile": str(profile) if profile else "",
            "patch": str(patch) if patch else "",
            "qj_block": mcp_block,
        },
    }
    if json_output:
        typer.echo(jsonlib.dumps(report, ensure_ascii=False, indent=2))
        return
    typer.echo(f"workspace: {report['workspace']} (initialized={report['initialized']})")
    typer.echo(f"index: {report['docs']} docs / {report['chunks']} chunks, stale={report['stale']}, missing={report['missing']}")
    inj = report["injection"] or {}
    typer.echo(f"injection: AGENTS={inj.get('agents_block')} skill={inj.get('skill')}")
    llm = report["llm"]
    typer.echo(
        f"llm: model={llm['model'] or '(unset)'} auth={llm['auth_mode']} "
        f"{llm['api_key_env']}={'set' if llm['api_key_present'] else 'missing'}"
    )
    for name in ("embed", "rerank", "whisper"):
        item = model_info.get(name) or {}
        typer.echo(
            f"model.{name}: exists={item.get('exists')} files={item.get('files', 0)} "
            f"bytes={item.get('bytes', 0)}"
        )
    typer.echo(f"dsh_mcp: block={mcp_block} patch={report['dsh_mcp']['patch']}")


@models_app.command("pull")
def models_pull(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    embed: bool = typer.Option(True, "--embed/--no-embed"),
    rerank: bool = typer.Option(True, "--rerank/--no-rerank"),
    whisper: bool = typer.Option(True, "--whisper/--no-whisper"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """预先下载本地模型缓存，方便之后离线使用。"""
    from .models import pull_models

    result = pull_models(_ws(workspace), embed=embed, rerank=rerank, whisper=whisper)
    if json_output:
        typer.echo(jsonlib.dumps(result, ensure_ascii=False, indent=2))
    else:
        labels = {
            "embed": "embedding",
            "rerank": "rerank",
            "whisper": "whisper",
            "ocr": "OCR",
        }
        for name, item in result.items():
            if item.get("ok"):
                model = item.get("model") or name
                cache = item.get("cache") or ""
                typer.echo(f"[就绪] {labels.get(name, name)}: {model} · {cache}")
            else:
                typer.echo(f"[失败] {labels.get(name, name)}: {item.get('error')}", err=True)
    failed = any(
        item is not None and not item.get("ok")
        for item in result.values()
    )
    if failed:
        raise typer.Exit(code=1)


@models_app.command("status")
def models_status(
    workspace: str = typer.Option(".", "--workspace", "-w"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """查看本地模型缓存位置与大小。"""
    from .models import model_status

    report = model_status(_ws(workspace))
    if json_output:
        typer.echo(jsonlib.dumps(report, ensure_ascii=False, indent=2))
        return
    for name, item in report.items():
        if "exists" in item:
            exists = "存在" if item["exists"] else "缺失"
            mb = round(int(item.get("bytes") or 0) / (1024 * 1024), 1)
            typer.echo(
                f"{name}: {item.get('model')} · {exists} · {item.get('files', 0)} 文件 · {mb} MB · {item.get('path')}"
            )
        else:
            typer.echo(f"{name}: {item.get('model')} · {item.get('cache')}")


app.add_typer(models_app, name="models")


def _configure_stdio() -> None:
    """Keep CLI output robust for Unicode content on Windows code pages."""

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def main() -> None:
    _configure_stdio()
    app()
