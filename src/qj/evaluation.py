from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .service import search_workspace
from .store import Store

_WS_RE = re.compile(r"\s+")


def _norm(text: str | None) -> str:
    return _WS_RE.sub(" ", text or "").strip().lower().replace("\\", "/")


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{lineno} JSON 无效: {exc}") from exc
    return rows


def _has_terms(question: dict[str, Any]) -> bool:
    return bool(question.get("answer_contains") or question.get("answer_all"))


def _term_check(text: str, any_terms: list[str], all_terms: list[str]) -> bool:
    normalized = _norm(text)
    if any_terms and not any(_norm(term) in normalized for term in any_terms):
        return False
    if all_terms and not all(_norm(term) in normalized for term in all_terms):
        return False
    return True


def evaluate_questions(
    workspace: Path,
    questions_path: Path,
    *,
    top: int = 5,
    time_tolerance: float = 2.0,
) -> dict[str, Any]:
    """Retrieval-level evaluation of a JSONL question set.

    Metrics are computed without an LLM: answer terms must appear in top-k
    chunks, a single chunk must support a citation, and timestamps must fall
    inside returned time ranges. Abstain questions expect zero results.
    """
    questions = load_jsonl(questions_path)
    rows: list[dict[str, Any]] = []
    latencies: list[float] = []

    for question in questions:
        qid = str(question.get("id") or f"q{len(rows) + 1}")
        text = str(question.get("question") or "")
        any_terms = list(question.get("answer_contains") or [])
        all_terms = list(question.get("answer_all") or [])
        must_abstain = bool(question.get("must_abstain", False))
        source_req = question.get("source_contains")
        expected_times = question.get("expect_times") or (
            [question["expect_time"]] if question.get("expect_time") is not None else []
        )
        with_terms = _has_terms(question)

        started = time.perf_counter()
        data = search_workspace(
            workspace,
            text,
            top=top,
            collection=question.get("collection"),
            fts_only=bool(question.get("fts_only", False)),
        )
        latency_ms = (time.perf_counter() - started) * 1000.0
        latencies.append(latency_ms)
        results = data.get("results", [])
        abstained = len(results) == 0

        union_text = "\n".join(str(item.get("text") or "") for item in results)
        terms_in_topk = _term_check(union_text, any_terms, all_terms) if with_terms else None

        source_hit: bool | None = None
        if source_req:
            wanted = _norm(str(source_req))
            source_hit = any(
                wanted in _norm(str(item.get("source") or "")) for item in results
            )

        best = None
        if with_terms:
            for item in results:
                if _term_check(str(item.get("text") or ""), any_terms, all_terms):
                    best = item
                    break

        top1 = results[0] if results else None
        top1_support = (
            _term_check(str(top1.get("text") or ""), any_terms, all_terms)
            if (with_terms and top1 is not None)
            else None
        )

        timestamp_ok: bool | None = None
        if expected_times:
            timestamp_ok = True
            for expected in expected_times:
                covered = any(
                    item.get("t_start") is not None
                    and item.get("t_end") is not None
                    and float(item["t_start"]) - time_tolerance
                    <= float(expected)
                    <= float(item["t_end"]) + time_tolerance
                    for item in results
                )
                timestamp_ok = timestamp_ok and covered

        if must_abstain:
            passed = abstained
        else:
            passed = (
                not abstained
                and (terms_in_topk if with_terms else True)
                and (source_hit if source_req else True)
            )

        rows.append(
            {
                "id": qid,
                "question": text,
                "passed": passed,
                "abstained": abstained,
                "must_abstain": must_abstain,
                "terms_in_topk": terms_in_topk,
                "source_hit": source_hit,
                "top1_support": top1_support,
                "citation_ready": bool(best) if with_terms else None,
                "best_citation_chunk": int(best["chunk_id"]) if best else None,
                "best_citation_source": best.get("source") if best else None,
                "timestamp_ok": timestamp_ok,
                "latency_ms": round(latency_ms, 1),
                "note": data.get("note"),
                "top_chunks": [int(item["chunk_id"]) for item in results[:3]],
            }
        )

    non_abstain = [row for row in rows if not row["must_abstain"]]
    abstain_rows = [row for row in rows if row["must_abstain"]]
    with_terms_rows = [row for row in non_abstain if row["terms_in_topk"] is not None]
    with_source_rows = [row for row in non_abstain if row["source_hit"] is not None]
    with_ts_rows = [row for row in rows if row["timestamp_ok"] is not None]

    def rate(items: list[dict[str, Any]], key: str) -> float | None:
        return round(sum(1 for item in items if item[key]) / len(items), 4) if items else None

    summary = {
        "n": len(rows),
        "hit_at_k": rate(non_abstain, "passed"),
        "source_hit_at_k": rate(with_source_rows, "source_hit"),
        "answer_in_topk": rate(with_terms_rows, "terms_in_topk"),
        "top1_support": rate(with_terms_rows, "top1_support"),
        "citation_ready": rate(with_terms_rows, "citation_ready"),
        "abstain_accuracy": rate(abstain_rows, "passed"),
        "timestamp_accuracy": rate(with_ts_rows, "timestamp_ok"),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
    }
    return {
        "questions_file": str(questions_path),
        "top": top,
        "time_tolerance": time_tolerance,
        "summary": summary,
        "questions": rows,
    }


def verify_answers(workspace: Path, answers_path: Path) -> dict[str, Any]:
    """Check that each cited chunk really contains the claimed quote.

    JSONL rows: {"id": "...", "citations": [{"chunk_id": 1, "quote": "..."}]}
    or {"id": "...", "must_abstain": true, "citations": []}.
    """
    answers = load_jsonl(answers_path)
    store = Store(workspace)
    rows: list[dict[str, Any]] = []
    total = 0
    faithful = 0
    try:
        for index, answer in enumerate(answers, 1):
            aid = str(answer.get("id") or f"a{index}")
            must_abstain = bool(answer.get("must_abstain", False))
            citations = list(answer.get("citations") or [])
            if must_abstain:
                rows.append(
                    {
                        "id": aid,
                        "must_abstain": True,
                        "passed": len(citations) == 0,
                        "citations": [],
                    }
                )
                continue
            checks: list[dict[str, Any]] = []
            for citation in citations:
                chunk_id = citation.get("chunk_id")
                quote = str(citation.get("quote") or "")
                chunk = store.get_chunk(int(chunk_id)) if chunk_id is not None else None
                found = bool(chunk and quote and _norm(quote) in _norm(str(chunk["text"])))
                total += 1
                faithful += 1 if found else 0
                checks.append(
                    {
                        "chunk_id": chunk_id,
                        "quote": quote,
                        "found": found,
                        "heading": chunk["heading"] if chunk else None,
                        "source": chunk["source"] if chunk else None,
                        "t_start": chunk["t_start"] if chunk else None,
                        "t_end": chunk["t_end"] if chunk else None,
                    }
                )
            passed = bool(checks) and all(check["found"] for check in checks)
            rows.append(
                {"id": aid, "must_abstain": False, "passed": passed, "citations": checks}
            )
    finally:
        store.close()
    return {
        "answers_file": str(answers_path),
        "summary": {
            "n": len(rows),
            "citations": total,
            "faithful_citations": faithful,
            "citation_faithfulness": round(faithful / total, 4) if total else None,
            "passed": sum(1 for row in rows if row["passed"]),
        },
        "answers": rows,
    }
