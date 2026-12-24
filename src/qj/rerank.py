from __future__ import annotations

from pathlib import Path
from typing import Any

DEFAULT_RERANK_MODEL = "BAAI/bge-reranker-v2-m3-int8"
_RERANKERS: dict[str, "Reranker"] = {}


class Reranker:
    """Lazy wrapper around FastEmbed's local cross-encoder reranker."""

    def __init__(
        self, model_name: str = DEFAULT_RERANK_MODEL, cache_dir: str | None = None
    ) -> None:
        self.model_name = model_name
        self.cache_dir = cache_dir
        self._model = None
        self._error: str | None = None

    def _load(self):
        if self._model is not None:
            return self._model
        if self._error is not None:
            raise RuntimeError(self._error)
        try:
            from fastembed.rerank.cross_encoder import TextCrossEncoder
        except Exception as exc:
            self._error = f"fastembed reranker 不可用: {exc}"
            raise RuntimeError(self._error) from exc
        try:
            kwargs: dict[str, Any] = {"model_name": self.model_name}
            if self.cache_dir:
                Path(self.cache_dir).mkdir(parents=True, exist_ok=True)
                kwargs["cache_dir"] = str(self.cache_dir)
            self._model = TextCrossEncoder(**kwargs)
        except Exception as exc:
            self._error = f"无法加载重排模型 {self.model_name}: {exc}"
            raise RuntimeError(self._error) from exc
        return self._model

    def rerank(self, query: str, documents: list[str]) -> list[float]:
        if not documents:
            return []
        model = self._load()
        return [float(score) for score in model.rerank(query, documents)]


def get_reranker(
    model_name: str = DEFAULT_RERANK_MODEL, cache_dir: str | None = None
) -> Reranker:
    key = f"{model_name}|{cache_dir or ''}"
    reranker = _RERANKERS.get(key)
    if reranker is None:
        reranker = Reranker(model_name, cache_dir=cache_dir)
        _RERANKERS[key] = reranker
    return reranker
