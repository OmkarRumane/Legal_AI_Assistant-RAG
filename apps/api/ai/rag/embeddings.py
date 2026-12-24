"""Local text embeddings (FastEmbed): contract text is embedded on this machine."""

import threading
from functools import lru_cache

from fastembed import TextEmbedding

from apps.api.core.config import settings


_load_lock = threading.Lock()


@lru_cache(maxsize=1)
def _load() -> TextEmbedding:
    return TextEmbedding(model_name=settings.embedding_model, cache_dir="data/models")


def _model() -> TextEmbedding:
    with _load_lock:
        return _load()


def embed_passages(texts: list[str]) -> list[list[float]]:
    return [vector.tolist() for vector in _model().passage_embed(texts)]


def embed_query(text: str) -> list[float]:
    return next(iter(_model().query_embed(text))).tolist()
