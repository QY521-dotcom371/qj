from __future__ import annotations

from pathlib import Path

import numpy as np

DEFAULT_EMBED_MODEL = "BAAI/bge-small-zh-v1.5"
BATCH_SIZE = 32

_EMBEDDERS: dict[str, "Embedder"] = {}


class EmbeddingUnavailable(RuntimeError):
    pass


class Embedder:
    """Lazy wrapper around FastEmbed's local ONNX text embeddings."""

    def __init__(
        self, model_name: str = DEFAULT_EMBED_MODEL, cache_dir: str | None = None
    ) -> None:
        self.model_name = model_name
        self.cache_dir = cache_dir
        self._model = None
        self._error: str | None = None

    def _load(self):
        if self._model is not None:
            return self._model
        if self._error is not None:
            raise EmbeddingUnavailable(self._error)
        try:
            from fastembed import TextEmbedding
        except Exception as exc:  # ImportError or missing native libs
            self._error = f"fastembed 不可用: {exc}"
            raise EmbeddingUnavailable(self._error) from exc
        try:
            kwargs: dict = {"model_name": self.model_name}
            if self.cache_dir:
                Path(self.cache_dir).mkdir(parents=True, exist_ok=True)
                kwargs["cache_dir"] = str(self.cache_dir)
            self._model = TextEmbedding(**kwargs)
        except Exception as exc:
            # Remember the failure for this process so adding a directory of
            # many files does not retry a failing model download every time.
            self._error = f"无法加载嵌入模型 {self.model_name}: {exc}"
            raise EmbeddingUnavailable(self._error) from exc
        return self._model

    def embed(self, texts: list[str], *, kind: str = "passage") -> list[list[float]]:
        """Embed texts; `kind` is "passage" (documents) or "query" (search)."""
        if not texts:
            return []
        model = self._load()
        method_name = "query_embed" if kind == "query" else "passage_embed"
        embed_fn = getattr(model, method_name, None) or model.embed
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = texts[start : start + BATCH_SIZE]
            for vector in embed_fn(batch):
                arr = np.asarray(vector, dtype="float32")
                norm = float(np.linalg.norm(arr))
                if norm > 0:
                    arr = arr / norm
                vectors.append(arr.tolist())
        return vectors


def get_embedder(
    model_name: str = DEFAULT_EMBED_MODEL, cache_dir: str | None = None
) -> Embedder:
    """Process-wide cache so the ONNX model loads at most once per model+cache."""
    key = f"{model_name}|{cache_dir or ''}"
    embedder = _EMBEDDERS.get(key)
    if embedder is None:
        embedder = Embedder(model_name, cache_dir=cache_dir)
        _EMBEDDERS[key] = embedder
    return embedder
