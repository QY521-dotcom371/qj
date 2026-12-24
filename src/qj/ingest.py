from __future__ import annotations

import re
import urllib.request
from pathlib import Path
from typing import Any

from .chunk import Block

TEXT_SUFFIXES = (".md", ".markdown", ".txt", ".pdf", ".docx")
VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v")
AUDIO_SUFFIXES = (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac")
SUPPORTED_SUFFIXES = TEXT_SUFFIXES + VIDEO_SUFFIXES + AUDIO_SUFFIXES
USER_AGENT = "qj/0.1 (local knowledge base)"


def looks_like_url(value: str) -> bool:
    return value.lower().startswith(("http://", "https://"))


def read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _strip_front_matter(text: str) -> str:
    if text.startswith("---"):
        match = re.match(r"^---\s*\n.*?\n---\s*\n", text, flags=re.S)
        if match:
            return text[match.end() :]
    return text


def markdown_blocks(text: str) -> list[Block]:
    text = _strip_front_matter(text)
    blocks: list[Block] = []
    heading = ""
    buffer: list[str] = []

    def flush() -> None:
        nonlocal buffer
        body = "\n".join(buffer).strip()
        if body:
            blocks.append(Block(body, heading))
        buffer = []

    for line in text.splitlines():
        match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if match:
            flush()
            heading = match.group(2).strip()
            buffer.append(line)
        else:
            buffer.append(line)
    flush()
    if not blocks and text.strip():
        blocks.append(Block(text.strip(), ""))
    return blocks


def text_blocks(text: str) -> list[Block]:
    blocks: list[Block] = []
    for part in re.split(r"\n\s*\n", text):
        part = part.strip()
        if part:
            blocks.append(Block(part, ""))
    return blocks


def pdf_blocks(path: Path) -> tuple[str, list[Block]]:
    # pypdf (BSD-3-Clause). Deliberately not PyMuPDF: it is AGPL-3.0 and would
    # constrain redistribution of this project / a commercial build.
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    blocks: list[Block] = []
    for page_number, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            blocks.append(Block(text, "", page_number))
    title = ""
    try:
        metadata = reader.metadata
        if metadata is not None:
            title = (metadata.title or "").strip()
    except Exception:
        title = ""
    return title or path.stem, blocks


def docx_blocks(path: Path) -> tuple[str, list[Block]]:
    from docx import Document

    document = Document(str(path))
    blocks: list[Block] = []
    heading = ""
    first_heading = ""
    buffer: list[str] = []

    def flush() -> None:
        nonlocal buffer
        body = "\n".join(buffer).strip()
        if body:
            blocks.append(Block(body, heading))
        buffer = []

    for para in document.paragraphs:
        text = (para.text or "").strip()
        if not text:
            continue
        style = (para.style.name or "") if para.style is not None else ""
        if style.startswith("Heading") or style == "Title":
            flush()
            heading = text
            if not first_heading:
                first_heading = text
            buffer.append(text)
        else:
            buffer.append(text)
    flush()

    for table in document.tables:
        rows: list[str] = []
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            if any(cells):
                rows.append(" | ".join(cells))
        if rows:
            blocks.append(Block("\n".join(rows), heading))

    title = ""
    try:
        title = (document.core_properties.title or "").strip()
    except Exception:
        pass
    return title or first_heading or path.stem, blocks


def url_blocks(url: str, timeout: float = 20.0) -> tuple[str, list[Block]]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
        charset = response.headers.get_content_charset() or "utf-8"
    html_text = raw.decode(charset, errors="replace")

    import trafilatura

    extracted = trafilatura.extract(
        html_text,
        output_format="markdown",
        include_comments=False,
        include_tables=True,
    )
    if not extracted or not extracted.strip():
        raise ValueError(f"无法从网页提取正文: {url}")
    metadata = trafilatura.extract_metadata(html_text)
    title = (getattr(metadata, "title", None) or url).strip()
    return title, markdown_blocks(extracted)


def extract_source(
    source: str,
    cfg: dict[str, Any] | None = None,
    workspace: Path | None = None,
) -> tuple[str, str, list[Block]]:
    """Return (title, kind, blocks) for a file path or URL."""
    if looks_like_url(source):
        title, blocks = url_blocks(source)
        return title, "url", blocks

    path = Path(source).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"文件不存在: {source}")
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError(
            f"不支持的格式 {suffix!r}（支持: {', '.join(SUPPORTED_SUFFIXES)}）"
        )

    if suffix in VIDEO_SUFFIXES or suffix in AUDIO_SUFFIXES:
        from .video import extract_media

        kind = "video" if suffix in VIDEO_SUFFIXES else "audio"
        blocks = extract_media(path, kind, cfg=cfg, workspace=workspace)
        return path.stem, kind, blocks

    if suffix in (".md", ".markdown"):
        text = _strip_front_matter(read_text_file(path))
        title = path.stem
        for line in text.splitlines():
            match = re.match(r"^#\s+(.+?)\s*$", line)
            if match:
                title = match.group(1).strip()
                break
        return title, "md", markdown_blocks(text)

    if suffix == ".txt":
        return path.stem, "txt", text_blocks(read_text_file(path))

    if suffix == ".pdf":
        title, blocks = pdf_blocks(path)
        return title, "pdf", blocks

    title, blocks = docx_blocks(path)
    return title, "docx", blocks
