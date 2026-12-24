from __future__ import annotations

import os
import re
import shutil
import subprocess
import uuid
import warnings
from pathlib import Path
from typing import Any

from .chunk import Block

_OCR_ENGINE = None
_WHISPER_MODELS: dict[tuple, Any] = {}

MEDIA_DEFAULTS: dict[str, Any] = {
    "whisper_model": "small",
    "whisper_language": "zh",
    "whisper_device": "cpu",
    "whisper_compute_type": "int8",
    "whisper_cache": ".qj/models/whisper",
    "whisper_initial_prompt": "以下是一段中文讲解，可能包含技术术语和英文缩写。",
    "video_ocr": True,
    "video_frame_interval": 5.0,
    "video_ocr_min_chars": 6,
    "video_ocr_min_score": 0.5,
    "video_ocr_dedupe_seconds": 20.0,
    "video_simplify": True,
    "hf_endpoint": "",
}

_SIMPLIFIER = None


def _to_simplified(text: str) -> str:
    """Normalize Traditional Chinese ASR output to Simplified (best effort)."""
    global _SIMPLIFIER
    if _SIMPLIFIER is None:
        try:
            from opencc import OpenCC

            _SIMPLIFIER = OpenCC("t2s")
        except Exception:
            _SIMPLIFIER = False
    if _SIMPLIFIER:
        return _SIMPLIFIER.convert(text)
    return text


def _resolve_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    resolved = dict(MEDIA_DEFAULTS)
    if cfg:
        for key in MEDIA_DEFAULTS:
            if key in cfg:
                resolved[key] = cfg[key]
    return resolved


def _prepare_hf(cfg: dict[str, Any]) -> None:
    endpoint = str(cfg.get("hf_endpoint") or "").strip()
    if endpoint:
        os.environ.setdefault("HF_ENDPOINT", endpoint)


# --------------------------------------------------------------------- ASR


def _whisper_model(cfg: dict[str, Any], workspace: Path):
    from faster_whisper import WhisperModel

    cache = Path(str(cfg.get("whisper_cache") or ".qj/models/whisper")).expanduser()
    if not cache.is_absolute():
        cache = workspace / cache
    cache.mkdir(parents=True, exist_ok=True)
    key = (
        cfg["whisper_model"],
        cfg["whisper_device"],
        cfg["whisper_compute_type"],
        str(cache),
    )
    if key not in _WHISPER_MODELS:
        _WHISPER_MODELS[key] = WhisperModel(
            cfg["whisper_model"],
            device=cfg["whisper_device"],
            compute_type=cfg["whisper_compute_type"],
            download_root=str(cache),
        )
    return _WHISPER_MODELS[key]


def _ts(seconds: float) -> str:
    total = int(round(float(seconds)))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def transcribe(path: Path, cfg: dict[str, Any], workspace: Path) -> list[Block]:
    _prepare_hf(cfg)
    model = _whisper_model(cfg, workspace)
    language = cfg.get("whisper_language") or None
    if language in ("auto", ""):
        language = None
    initial_prompt = cfg.get("whisper_initial_prompt") or None
    segments, _info = model.transcribe(
        str(path),
        language=language,
        beam_size=5,
        vad_filter=False,
        condition_on_previous_text=False,
        initial_prompt=initial_prompt,
    )
    blocks: list[Block] = []
    for segment in segments:
        text = (segment.text or "").strip()
        if not text:
            continue
        no_speech = float(getattr(segment, "no_speech_prob", 0.0) or 0.0)
        avg_logprob = float(getattr(segment, "avg_logprob", 0.0) or 0.0)
        if no_speech > 0.8 and avg_logprob < -0.5:
            continue
        if cfg.get("video_simplify", True):
            text = _to_simplified(text)
        blocks.append(
            Block(
                text=f"[{_ts(float(segment.start))}] {text}",
                heading="语音转写（ASR）",
                t_start=float(segment.start),
                t_end=float(segment.end),
            )
        )
    return blocks


# --------------------------------------------------------------------- OCR


def _ffmpeg_exe() -> str:
    for name in ("ffmpeg", "ffmpeg.exe"):
        found = shutil.which(name)
        if found:
            return found
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _extract_frames(
    path: Path, out_dir: Path, interval: float, max_frames: int = 2000
) -> list[tuple[float, Path]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(out_dir / "frame_%06d.jpg")
    command = [
        _ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(path),
        "-vf",
        f"fps={1.0 / interval:.6f}",
        "-frames:v",
        str(max_frames),
        "-q:v",
        "2",
        pattern,
    ]
    # DEVNULL (not pipes) keeps this friendly to restricted sandboxes.
    proc = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 抽帧失败（exit {proc.returncode}）")
    frames: list[tuple[float, Path]] = []
    for frame in sorted(out_dir.glob("frame_*.jpg")):
        try:
            index = int(frame.stem.split("_")[-1])
        except ValueError:
            continue
        frames.append(((index - 1) * interval, frame))
    return frames


def _dhash(image_path: Path) -> int:
    from PIL import Image

    with Image.open(image_path) as image:
        small = image.convert("L").resize((9, 8))
        pixels = small.tobytes()
    bits = 0
    for row in range(8):
        for col in range(8):
            left = pixels[row * 9 + col]
            right = pixels[row * 9 + col + 1]
            bits = (bits << 1) | (1 if right > left else 0)
    return bits


def _hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _get_ocr():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR

        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _dedupe_ocr_lines(
    texts: list[str],
    timestamp: float,
    seen: dict[str, float],
    window: float,
) -> list[str]:
    """Drop repeated subtitle/watermark lines while keeping the first occurrence."""

    result: list[str] = []
    local: set[str] = set()
    for raw in texts:
        text = re.sub(r"\s+", " ", str(raw or "")).strip()
        if not text or not re.search(r"[\w\u4e00-\u9fff]", text):
            continue
        key = re.sub(r"\s+", "", text).lower()
        if key in local:
            continue
        local.add(key)
        if window > 0:
            last = seen.get(key)
            if last is not None and timestamp - last < window:
                continue
        seen[key] = timestamp
        result.append(text)
    return result


def ocr_frames(path: Path, cfg: dict[str, Any], tmp_root: Path) -> list[Block]:
    interval = float(cfg.get("video_frame_interval") or 5.0)
    min_chars = int(cfg.get("video_ocr_min_chars") or 6)
    min_score = float(cfg.get("video_ocr_min_score") or 0.5)
    dedupe = float(cfg.get("video_ocr_dedupe_seconds") or 0.0)
    tmp_dir = tmp_root / f"frames-{uuid.uuid4().hex[:8]}"
    blocks: list[Block] = []
    try:
        frames = _extract_frames(path, tmp_dir, interval)
        if not frames:
            return []
        engine = _get_ocr()
        last_hash: int | None = None
        last_text = ""
        seen_lines: dict[str, float] = {}
        for timestamp, frame_path in frames:
            current_hash = _dhash(frame_path)
            if last_hash is not None and _hamming(current_hash, last_hash) <= 4:
                continue
            last_hash = current_hash
            result, _elapse = engine(str(frame_path))
            texts: list[str] = []
            if result:
                for item in result:
                    if len(item) < 3:
                        continue
                    text = str(item[1]).strip()
                    try:
                        score = float(item[2])
                    except (TypeError, ValueError):
                        score = 0.0
                    if text and score >= min_score:
                        texts.append(text)
            texts = _dedupe_ocr_lines(texts, timestamp, seen_lines, dedupe)
            joined = "\n".join(texts).strip()
            if joined and cfg.get("video_simplify", True):
                joined = _to_simplified(joined)
            if not joined or len(joined.replace("\n", "")) < min_chars:
                continue
            if joined == last_text:
                continue
            last_text = joined
            blocks.append(
                Block(
                    text=f"[{_ts(timestamp)}]\n{joined}",
                    heading="画面文字（OCR）",
                    t_start=timestamp,
                    t_end=timestamp,
                )
            )
        return blocks
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ------------------------------------------------------------------ facade


def _head_tail_ocr_blocks(ocr_blocks: list[Block]) -> list[Block]:
    """Small synthetic blocks for opening/closing text.

    They give the retriever a natural home for questions like "这个视频的主题
    是什么" or "片尾的落款单位是什么", whose wording rarely matches the raw
    OCR chunk. The source text is still the OCR frames themselves.
    """
    if not ocr_blocks:
        return []
    ordered = sorted(ocr_blocks, key=lambda block: block.t_start or 0.0)
    head = ordered[:2]
    tail = ordered[-2:] if len(ordered) > 2 else ordered[-1:]

    def make(label: str, group: list[Block], heading: str) -> Block:
        body = "\n".join(block.text.strip() for block in group)
        starts = [block.t_start for block in group if block.t_start is not None]
        ends = [block.t_end for block in group if block.t_end is not None]
        return Block(
            text=f"{label}\n{body}",
            heading=heading,
            t_start=min(starts) if starts else None,
            t_end=max(ends) if ends else None,
        )

    return [
        make("视频开头画面文字（主题）：", head, "片头画面（OCR）"),
        make("视频片尾画面文字（可能包含落款单位）：", tail, "片尾画面（OCR）"),
    ]


def extract_media(
    path: Path,
    kind: str,
    cfg: dict[str, Any] | None = None,
    workspace: Path | None = None,
) -> list[Block]:
    """Extract ASR transcript + keyframe OCR blocks from a video/audio file."""
    resolved = _resolve_cfg(cfg)
    ws = (workspace or path.resolve().parent).resolve()
    _prepare_hf(resolved)
    blocks: list[Block] = []
    problems: list[str] = []

    if str(resolved.get("whisper_model") or "").lower() != "none":
        try:
            blocks.extend(transcribe(path, resolved, ws))
        except Exception as exc:  # no audio track / model download failure
            problems.append(f"ASR 失败: {exc}")

    if kind == "video" and resolved.get("video_ocr", True):
        tmp_root = ws / ".qj" / "tmp"
        try:
            tmp_root.mkdir(parents=True, exist_ok=True)
            ocr_blocks = ocr_frames(path, resolved, tmp_root)
            blocks.extend(ocr_blocks)
            blocks.extend(_head_tail_ocr_blocks(ocr_blocks))
        except Exception as exc:
            problems.append(f"OCR 失败: {exc}")

    if problems:
        warnings.warn("qj: " + "; ".join(problems), RuntimeWarning, stacklevel=2)
    if not blocks:
        detail = "; ".join(problems) if problems else "没有识别到语音或画面文字"
        raise ValueError(f"无法从 {path.name} 提取内容：{detail}")
    return blocks
