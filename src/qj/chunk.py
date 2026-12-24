from __future__ import annotations

import itertools
import re
from dataclasses import dataclass

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_SENT_RE = re.compile(r"(?<=[。！？!?；;])|(?<=\.\s)")


def estimate_tokens(text: str) -> int:
    """Rough token estimate: CJK char ~= 1 token, Latin word ~= 1.3 tokens."""
    return int(len(_CJK_RE.findall(text)) + len(_WORD_RE.findall(text)) * 1.3 + 0.5)


@dataclass
class Block:
    text: str
    heading: str = ""
    page: int | None = None
    t_start: float | None = None
    t_end: float | None = None


@dataclass
class Chunk:
    text: str
    tokens: int
    heading: str = ""
    page: int | None = None
    t_start: float | None = None
    t_end: float | None = None


def _split_into_units(text: str, max_tokens: int) -> list[str]:
    units: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if estimate_tokens(para) <= max_tokens:
            units.append(para)
            continue
        for sent in _SENT_RE.split(para):
            sent = sent.strip()
            if not sent:
                continue
            if estimate_tokens(sent) <= max_tokens:
                units.append(sent)
            else:
                for i in range(0, len(sent), max_tokens):
                    piece = sent[i : i + max_tokens].strip()
                    if piece:
                        units.append(piece)
    return units


def chunk_blocks(
    blocks: list[Block],
    max_tokens: int = 512,
    overlap_tokens: int = 64,
    max_time_span: float | None = None,
) -> list[Chunk]:
    """Chunk blocks by heading, respecting an approximate token budget.

    Each unit carries the page/time range of its source block; a chunk gets the
    min/max range over its units. That keeps citations for PDF pages and media
    timestamps at chunk granularity.
    """
    chunks: list[Chunk] = []
    for heading, group in itertools.groupby(blocks, key=lambda b: b.heading):
        units: list[tuple[str, int | None, float | None, float | None]] = []
        for block in group:
            texts = _split_into_units(block.text, max_tokens)
            for index, text in enumerate(texts):
                t_start = block.t_start if index == 0 else None
                t_end = block.t_end if index == len(texts) - 1 else None
                units.append((text, block.page, t_start, t_end))

        current: list[tuple[str, int | None, float | None, float | None]] = []
        current_tokens = 0

        def emit() -> None:
            nonlocal current, current_tokens
            text = "\n\n".join(item[0] for item in current).strip()
            if text:
                starts = [item[2] for item in current if item[2] is not None]
                ends = [item[3] for item in current if item[3] is not None]
                chunks.append(
                    Chunk(
                        text=text,
                        tokens=estimate_tokens(text),
                        heading=heading,
                        page=current[0][1],
                        t_start=min(starts) if starts else None,
                        t_end=max(ends) if ends else None,
                    )
                )
            keep: list[tuple[str, int | None, float | None, float | None]] = []
            keep_tokens = 0
            for item in reversed(current):
                item_tokens = estimate_tokens(item[0])
                if keep_tokens + item_tokens > overlap_tokens:
                    break
                keep.insert(0, item)
                keep_tokens += item_tokens
            current = keep
            current_tokens = keep_tokens

        for unit in units:
            unit_tokens = estimate_tokens(unit[0])
            split_for_time = False
            if current and max_time_span is not None:
                chunk_start = next(
                    (item[2] for item in current if item[2] is not None), None
                )
                unit_start = unit[2] if unit[2] is not None else unit[3]
                if (
                    chunk_start is not None
                    and unit_start is not None
                    and unit_start - chunk_start > max_time_span
                ):
                    split_for_time = True
            if current and (current_tokens + unit_tokens > max_tokens or split_for_time):
                emit()
            current.append(unit)
            current_tokens += unit_tokens

        if current:
            text = "\n\n".join(item[0] for item in current).strip()
            if text:
                starts = [item[2] for item in current if item[2] is not None]
                ends = [item[3] for item in current if item[3] is not None]
                chunks.append(
                    Chunk(
                        text=text,
                        tokens=estimate_tokens(text),
                        heading=heading,
                        page=current[0][1],
                        t_start=min(starts) if starts else None,
                        t_end=max(ends) if ends else None,
                    )
                )

    deduped: list[Chunk] = []
    for chunk in chunks:
        if not deduped or chunk.text != deduped[-1].text:
            deduped.append(chunk)
    return deduped
