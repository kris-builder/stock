import logging
import math
import os
from collections.abc import Sequence
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)
VECTOR_DIMENSIONS = 1024


class Embeddings(Protocol):
    def embed(self, texts: list[str]) -> Sequence[Sequence[float]]: ...


def vector_literal(values: Sequence[float]) -> str:
    if len(values) != VECTOR_DIMENSIONS:
        raise ValueError(f"Expected {VECTOR_DIMENSIONS} embedding dimensions")
    if any(not math.isfinite(value) for value in values):
        raise ValueError("Embedding contains a non-finite component")
    scale = max(map(abs, values))
    if scale == 0:
        raise ValueError("Cosine distance requires a nonzero vector")
    return "[" + ",".join(str(value / scale) for value in values) + "]"


class OpenAIEmbeddings:
    def __init__(self, api_key: str, base_url: str, model: str, dimensions: int):
        if dimensions != VECTOR_DIMENSIONS:
            raise ValueError(f"EMBEDDING_DIMENSIONS must match vector({VECTOR_DIMENSIONS})")
        self.api_key = api_key
        self.url = base_url.rstrip("/") + "/embeddings"
        self.model = model
        self.dimensions = dimensions

    @classmethod
    def from_environment(cls):
        key = os.getenv("EMBEDDING_API_KEY", "").strip()
        if not key:
            return None
        return cls(
            key,
            os.getenv("EMBEDDING_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            os.getenv("EMBEDDING_MODEL", "text-embedding-v3"),
            int(os.getenv("EMBEDDING_DIMENSIONS", str(VECTOR_DIMENSIONS))),
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        with httpx.Client(timeout=10) as client:
            for start in range(0, len(texts), 10):
                # Long tables are stored intact. Bound the input sent to the embedding gateway.
                batch = [text[:4000] for text in texts[start:start + 10]]
                response = client.post(
                    self.url,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={"model": self.model, "dimensions": self.dimensions, "input": batch},
                )
                response.raise_for_status()
                items = sorted(response.json()["data"], key=lambda item: item["index"])
                if [item["index"] for item in items] != list(range(len(batch))):
                    raise ValueError("Incomplete embedding response")
                vectors.extend(item["embedding"] for item in items)
        return vectors


def embed_literals(provider: Embeddings | None, texts: list[str]) -> list[str | None]:
    if provider is None:
        return [None] * len(texts)
    try:
        vectors = provider.embed(texts)
        if len(vectors) != len(texts):
            raise ValueError("Unexpected number of embeddings")
        return [vector_literal(vector) for vector in vectors]
    except (httpx.HTTPError, KeyError, TypeError, ValueError, OverflowError) as exc:
        logger.warning("Announcement embedding unavailable (%s); using full-text retrieval", type(exc).__name__)
        return [None] * len(texts)
