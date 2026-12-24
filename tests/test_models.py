import shutil
import uuid
from pathlib import Path

import qj.models as models


def test_pull_models_respects_selected_components(monkeypatch):
    base = Path(__file__).resolve().parent / ".tmp"
    base.mkdir(exist_ok=True)
    ws = base / f"models-{uuid.uuid4().hex[:10]}"
    ws.mkdir()
    try:
        calls = []

        def fake_embed(cfg, workspace):
            calls.append("embed")
            return {"model": "e", "cache": "c", "ok": True}

        def fake_rerank(cfg, workspace):
            calls.append("rerank")
            return {"model": "r", "cache": "c", "ok": True}

        def fake_whisper(cfg, workspace):
            calls.append("whisper")
            return {"model": "w", "cache": "c", "ok": True}

        monkeypatch.setattr(models, "_warm_embed", fake_embed)
        monkeypatch.setattr(models, "_warm_rerank", fake_rerank)
        monkeypatch.setattr(models, "_warm_whisper", fake_whisper)

        report = models.pull_models(ws, embed=True, rerank=False, whisper=False)
        assert calls == ["embed"]
        assert report["embed"]["ok"] is True
        assert report["ocr"]["ok"] is True
        assert "rerank" not in report
        assert "whisper" not in report

        calls.clear()
        report = models.pull_models(ws, embed=False, rerank=True, whisper=True)
        assert calls == ["rerank", "whisper"]
        assert report["rerank"]["ok"] is True
        assert report["whisper"]["ok"] is True
    finally:
        shutil.rmtree(ws, ignore_errors=True)
