from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .answer import answer_question
from .config import load_config
from .evaluation import _norm, _term_check, load_jsonl
from .llm import make_client

_JUDGE_SYSTEM = """你是严格的引文核查员。请判断【回答】中的每一条事实陈述是否都能由【引用片段】直接支持。
允许同义改写、合理概括和重述数字；不允许引入引用片段中没有的事实、数字、因果或推断。
如果回答只有拒答或没有事实陈述，supported 为 true。
只输出 JSON 对象，不要输出 Markdown：{"supported": true 或 false, "unsupported_claims": ["..."]}"""

_JSON_RE = re.compile(r"\{[\s\S]*\}")


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * weight


def _citations_text(citations: list[dict[str, Any]]) -> str:
    return "\n".join(
        str(item.get("text") or item.get("snippet") or "") for item in citations
    )


def _parse_judge(raw: str) -> dict[str, Any] | None:
    text = str(raw or "").strip()
    match = _JSON_RE.search(text)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def judge_answer(
    client: Any,
    question: str,
    answer: str,
    citations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Ask the configured model whether the cited evidence supports the answer."""

    blocks: list[str] = []
    for item in citations:
        text = str(item.get("text") or item.get("snippet") or "")
        if len(text) > 1600:
            text = text[:1600] + "\n…（截断）"
        meta: list[str] = []
        if item.get("title"):
            meta.append(f"标题：{item['title']}")
        if item.get("source"):
            meta.append(f"来源：{item['source']}")
        if item.get("heading"):
            meta.append(f"章节：{item['heading']}")
        if item.get("t_start") is not None:
            meta.append(f"时间：@{item['t_start']}")
        header = " | ".join(meta)
        blocks.append(
            f"[qj:{int(item['chunk_id'])}]" + (f" {header}" if header else "") + f"\n{text}"
        )
    messages = [
        {"role": "system", "content": _JUDGE_SYSTEM},
        {
            "role": "user",
            "content": f"问题：{question}\n\n回答：{answer}\n\n引用片段：\n\n"
            + "\n\n".join(blocks),
        },
    ]
    try:
        raw = client.complete(messages, max_tokens=1024)
    except Exception as exc:
        return {"supported": None, "error": f"{type(exc).__name__}: {exc}"}
    data = _parse_judge(raw)
    if data is None:
        return {
            "supported": None,
            "error": "无法解析引用核查结果",
            "raw": str(raw)[:500],
        }
    supported = data.get("supported")
    if isinstance(supported, str):
        lowered = supported.strip().lower()
        supported = True if lowered in {"true", "yes", "1", "是"} else (
            False if lowered in {"false", "no", "0", "否"} else None
        )
    if not isinstance(supported, bool):
        supported = None
    return {
        "supported": supported,
        "unsupported_claims": data.get("unsupported_claims") or [],
    }


def _expected_times(question: dict[str, Any]) -> list[float]:
    values = question.get("expect_times") or (
        [question["expect_time"]] if question.get("expect_time") is not None else []
    )
    return [float(value) for value in values]


def _cite_time_matches(
    citations: list[dict[str, Any]], expected: float, tolerance: float
) -> bool:
    for item in citations:
        if item.get("t_start") is None or item.get("t_end") is None:
            continue
        if (
            float(item["t_start"]) - tolerance
            <= expected
            <= float(item["t_end"]) + tolerance
        ):
            return True
    return False


def _rate(rows: list[dict[str, Any]], key: str) -> float | None:
    if not rows:
        return None
    return round(sum(1 for row in rows if row.get(key)) / len(rows), 4)


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    answerable = [row for row in rows if not row["must_abstain"]]
    abstain = [row for row in rows if row["must_abstain"]]
    answered = [row for row in answerable if row["status"] == "answered"]
    all_answered = [row for row in rows if row["status"] == "answered"]
    citation_rows = [
        row for row in all_answered if row.get("citation_ids_valid") is not None
    ]
    judged = [row for row in rows if row.get("judge_supported") is not None]
    latencies = [float(row["latency_ms"]) for row in rows if row.get("latency_ms") is not None]
    citations_total = sum(int(row.get("citation_count") or 0) for row in citation_rows)
    citations_valid = sum(
        int(row.get("citation_count") or 0)
        for row in citation_rows
        if row.get("citation_ids_valid")
    )
    return {
        "n": len(rows),
        "answerable": len(answerable),
        "must_abstain": len(abstain),
        "answer_accuracy": _rate(answerable, "answer_ok"),
        "answered_rate": _rate(answerable, "answered"),
        "abstain_accuracy": _rate(abstain, "abstain_ok"),
        "false_answer_rate": _rate(abstain, "false_answer"),
        "citation_count": citations_total,
        "citation_ids_valid_rate": round(citations_valid / citations_total, 4)
        if citations_total
        else None,
        "citation_complete_answer_rate": _rate(citation_rows, "citation_ids_valid"),
        "citation_support_rate": _rate(answered, "citation_support"),
        "source_accuracy": _rate(
            [row for row in answered if row.get("source_ok") is not None],
            "source_ok",
        ),
        "timestamp_accuracy": _rate(
            [row for row in answered if row.get("timestamp_ok") is not None],
            "timestamp_ok",
        ),
        "judge_faithfulness": _rate(judged, "judge_supported"),
        "judged": len(judged),
        "fallback_answers": sum(
            1 for row in rows if row.get("note") in {"semantic_fallback", "query_rewritten"}
        ),
        "query_rewrite_answers": sum(1 for row in rows if row.get("query_variants")),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1)
        if latencies
        else None,
        "p50_latency_ms": round(_percentile(latencies, 0.5), 1) if latencies else None,
        "p95_latency_ms": round(_percentile(latencies, 0.95), 1) if latencies else None,
    }


def evaluate_answers(
    workspace: Path,
    questions_path: Path,
    *,
    top: int = 10,
    time_tolerance: float = 2.0,
    config: dict[str, Any] | None = None,
    client: Any | None = None,
    judge: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """Run the full cited-answer pipeline over a JSONL question set."""

    questions = load_jsonl(questions_path)
    if limit is not None:
        questions = questions[: max(0, int(limit))]
    cfg = dict(config if config is not None else load_config(workspace))
    if client is None:
        client = make_client(cfg)
    if client is None:
        raise RuntimeError("没有配置问答模型；请先设置接口、模型和凭据环境变量")

    rows: list[dict[str, Any]] = []
    started_all = time.perf_counter()
    for index, question in enumerate(questions, 1):
        qid = str(question.get("id") or f"q{index}")
        text = str(question.get("question") or "")
        any_terms = list(question.get("answer_contains") or [])
        all_terms = list(question.get("answer_all") or [])
        with_terms = bool(any_terms or all_terms)
        must_abstain = bool(question.get("must_abstain", False))
        source_req = question.get("source_contains")
        expected_times = _expected_times(question)

        started = time.perf_counter()
        result = answer_question(
            workspace,
            text,
            top=top,
            collection=question.get("collection"),
            client=client,
            config=cfg,
        )
        wall_ms = (time.perf_counter() - started) * 1000.0
        status = str(result.get("status") or "")
        answer = str(result.get("answer") or "")
        citations = list(result.get("citations") or [])
        results = list(result.get("results") or [])
        citations_ids = [int(item["chunk_id"]) for item in citations]
        evidence_ids = {int(item["chunk_id"]) for item in results}
        citation_ids_valid = bool(citations) and all(
            chunk_id in evidence_ids for chunk_id in citations_ids
        )
        cited_text = _citations_text(citations)

        answer_ok: bool | None = None
        citation_support: bool | None = None
        source_ok: bool | None = None
        timestamp_ok: bool | None = None
        if not must_abstain:
            answer_ok = status == "answered" and (
                _term_check(answer, any_terms, all_terms) if with_terms else True
            )
            if status == "answered":
                if with_terms:
                    citation_support = citation_ids_valid and _term_check(
                        cited_text, any_terms, all_terms
                    )
                if source_req:
                    wanted = _norm(str(source_req))
                    source_ok = citation_ids_valid and any(
                        wanted in _norm(str(item.get("source") or ""))
                        for item in citations
                    )
                if expected_times:
                    timestamp_ok = citation_ids_valid and all(
                        _cite_time_matches(citations, expected, time_tolerance)
                        for expected in expected_times
                    )
        else:
            source_ok = None
            citation_support = None
            timestamp_ok = None

        judge_result: dict[str, Any] = {}
        if judge and status == "answered":
            judge_result = judge_answer(client, text, answer, citations)

        abstain_ok = must_abstain and status == "abstained"
        false_answer = must_abstain and status == "answered"
        rows.append(
            {
                "id": qid,
                "category": question.get("category") or "base",
                "question": text,
                "must_abstain": must_abstain,
                "status": status,
                "answer": answer,
                "answer_ok": answer_ok,
                "abstain_ok": abstain_ok if must_abstain else None,
                "false_answer": false_answer if must_abstain else None,
                "answered": status == "answered",
                "citation_ids": citations_ids,
                "citation_count": len(citations_ids),
                "citation_ids_valid": citation_ids_valid if status == "answered" else None,
                "citation_support": citation_support,
                "source_ok": source_ok,
                "timestamp_ok": timestamp_ok,
                "judge_supported": judge_result.get("supported"),
                "judge_unsupported_claims": judge_result.get("unsupported_claims"),
                "judge_error": judge_result.get("error"),
                "results": [int(item["chunk_id"]) for item in results],
                "note": result.get("note"),
                "query_variants": list(result.get("query_variants") or []),
                "model": result.get("model"),
                "latency_ms": result.get("latency_ms"),
                "wall_ms": round(wall_ms, 1),
                "message": result.get("message"),
            }
        )

    categories: dict[str, Any] = {}
    for category in sorted({str(row["category"]) for row in rows}):
        categories[category] = _summarize(
            [row for row in rows if row["category"] == category]
        )
    report = {
        "questions_file": str(questions_path),
        "top": top,
        "judge": bool(judge),
        "model": getattr(client, "model", None),
        "config": {
            "answer_rerank": bool(cfg.get("answer_rerank", False)),
            "answer_query_rewrite": bool(cfg.get("answer_query_rewrite", True)),
            "answer_semantic_loose": bool(cfg.get("answer_semantic_loose", True)),
            "answer_semantic_floor": cfg.get("answer_semantic_floor", 0.4),
            "answer_semantic_rerank_min": cfg.get("answer_semantic_rerank_min", -3.0),
            "rerank": bool(cfg.get("rerank", False)),
        },
        "wall_seconds": round(time.perf_counter() - started_all, 1),
        "summary": _summarize(rows),
        "categories": categories,
        "questions": rows,
    }
    return report
