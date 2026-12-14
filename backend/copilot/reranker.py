import logging
import math
import os
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)

DEFAULT_RERANK_BASE_URL = "https://dashscope.aliyuncs.com/compatible-api/v1"
DEFAULT_RERANK_MODEL = "qwen3-rerank"


class Reranker(Protocol):
    def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]: ...


class OpenAICompatibleReranker:
    def __init__(self, api_key: str, base_url: str = DEFAULT_RERANK_BASE_URL, model: str = DEFAULT_RERANK_MODEL):
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.model = model

    @classmethod
    def from_env(cls) -> "OpenAICompatibleReranker | None":
        key = (os.getenv("RERANK_API_KEY") or os.getenv("EMBEDDING_API_KEY") or "").strip()
        if not key:
            return None
        return cls(
            api_key=key,
            base_url=os.getenv("RERANK_BASE_URL", DEFAULT_RERANK_BASE_URL),
            model=os.getenv("RERANK_MODEL", DEFAULT_RERANK_MODEL),
        )

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
        if not documents or top_n <= 0:
            return []
        url = f"{self.base_url}/reranks"
        with httpx.Client(timeout=10) as client:
            response = client.post(
                url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "query": query,
                    "documents": documents,
                    "top_n": top_n,
                },
            )
            response.raise_for_status()
            data = response.json()

        if not isinstance(data, dict):
            raise ValueError("Rerank response must be a JSON object")

        raw_results = data.get("results")
        if raw_results is None and isinstance(data.get("output"), dict):
            raw_results = data["output"].get("results")
        if not isinstance(raw_results, list):
            raise ValueError("Rerank response missing results list")

        parsed: list[tuple[int, float]] = []
        seen_indices: set[int] = set()
        for item in raw_results:
            if not isinstance(item, dict):
                raise ValueError("Rerank result item must be an object")
            idx = item["index"]
            score = item["relevance_score"]
            if isinstance(idx, bool) or not isinstance(idx, int) or not (0 <= idx < len(documents)):
                raise ValueError(f"Invalid rerank document index: {idx!r}")
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(float(score)):
                raise ValueError(f"Invalid rerank relevance_score: {score!r}")
            if idx not in seen_indices:
                seen_indices.add(idx)
                parsed.append((idx, float(score)))

        parsed.sort(key=lambda pair: pair[1], reverse=True)
        return parsed[:top_n]


def rerank_safely(
    reranker: Reranker | None, query: str, documents: list[str], top_n: int
) -> list[tuple[int, float]] | None:
    if reranker is None or not documents or top_n <= 0:
        return None
    try:
        results = reranker.rerank(query, documents, top_n)
        if not results:
            return None
        validated: list[tuple[int, float]] = []
        seen: set[int] = set()
        for idx, score in results:
            if isinstance(idx, bool) or not isinstance(idx, int) or not (0 <= idx < len(documents)):
                raise ValueError(f"Invalid rerank document index: {idx!r}")
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(float(score)):
                raise ValueError(f"Invalid rerank relevance_score: {score!r}")
            if idx not in seen:
                seen.add(idx)
                validated.append((idx, float(score)))
        validated.sort(key=lambda pair: pair[1], reverse=True)
        return validated[:top_n] if validated else None
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Announcement reranker unavailable (%s); falling back to RRF order", type(exc).__name__)
        return None
