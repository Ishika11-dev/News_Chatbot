"""
Jina AI Cloud Embeddings Client
-------------------------------
Provides a resilient LangChain-compatible Embeddings implementation with:
1. Real token tracking (captures 'usage.total_tokens' from API responses)
2. Retry-After header handling on HTTP 429 rate limits
3. Transient-only retries with exponential backoff and randomized jitter
4. Fast failure on non-transient client errors (400, 401, 403, 404)
"""

import random
import time
from typing import Any, Dict, List, Optional

import requests
from langchain_core.embeddings import Embeddings

from app.config import settings
from app.utils.logger import logger

_embeddings: Optional["RobustJinaEmbeddings"] = None


class RobustJinaEmbeddings(Embeddings):
    """
    Resilient Jina AI Embeddings client with retry handling and token accounting.
    """

    def __init__(
        self,
        api_key: str,
        model_name: str = "jina-embeddings-v3",
        max_retries: int = 4,
        timeout: int = 30,
        endpoint: str = "https://api.jina.ai/v1/embeddings",
    ):
        self.api_key = api_key.strip() if api_key else ""
        self.model_name = (model_name or "jina-embeddings-v3").strip()
        self.max_retries = max_retries
        self.timeout = timeout
        self.endpoint = endpoint
        self.session = requests.Session()

        # Token metrics
        self.total_tokens_used: int = 0
        self.last_batch_tokens: int = 0

    def _call_api_with_retry(
        self, texts: List[str], task: Optional[str] = None
    ) -> List[List[float]]:
        if not texts:
            return []

        payload: Dict[str, Any] = {
            "model": self.model_name,
            "input": texts,
        }
        if task:
            payload["task"] = task

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

        last_error: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self.session.post(
                    self.endpoint,
                    json=payload,
                    headers=headers,
                    timeout=self.timeout,
                )

                # 1. Non-transient client errors (400, 401, 403, 404) -> Fail fast immediately
                if response.status_code in (400, 401, 403, 404):
                    raise RuntimeError(
                        f"Jina API non-transient error {response.status_code}: {response.text}"
                    )

                # 2. Rate limit (HTTP 429) -> Respect Retry-After header with jitter
                if response.status_code == 429:
                    retry_after_hdr = response.headers.get("Retry-After")
                    if retry_after_hdr:
                        try:
                            wait_seconds = float(retry_after_hdr) + random.uniform(0.5, 1.5)
                        except ValueError:
                            wait_seconds = (2.0 ** attempt) + random.uniform(0.5, 1.5)
                    else:
                        wait_seconds = (2.0 ** attempt) + random.uniform(0.5, 1.5)

                    if attempt < self.max_retries:
                        logger.warning(
                            f"[Jina Rate Limit 429] Waiting {wait_seconds:.2f}s before retry "
                            f"(attempt {attempt + 1}/{self.max_retries})..."
                        )
                        time.sleep(wait_seconds)
                        continue
                    raise RuntimeError(
                        f"Jina rate limit exceeded after {self.max_retries} retries: {response.text}"
                    )

                # 3. Transient server errors (500, 502, 503, 504) -> Exponential backoff + jitter
                if response.status_code in (500, 502, 503, 504):
                    wait_seconds = (2.0 ** attempt) + random.uniform(0.5, 1.5)
                    if attempt < self.max_retries:
                        logger.warning(
                            f"[Jina Server Error {response.status_code}] Retrying in {wait_seconds:.2f}s "
                            f"(attempt {attempt + 1}/{self.max_retries})..."
                        )
                        time.sleep(wait_seconds)
                        continue
                    raise RuntimeError(
                        f"Jina server error {response.status_code}: {response.text}"
                    )

                response.raise_for_status()
                data = response.json()

                if "data" not in data:
                    raise RuntimeError(f"Malformed Jina response (missing 'data'): {data}")

                # Real token tracking from Jina API usage metadata
                usage = data.get("usage", {})
                batch_tokens = usage.get("total_tokens", 0)
                self.last_batch_tokens = batch_tokens
                self.total_tokens_used += batch_tokens

                # Sort embeddings by index to preserve input order
                sorted_items = sorted(
                    data["data"], key=lambda item: item.get("index", 0)
                )
                return [item["embedding"] for item in sorted_items]

            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                last_error = e
                wait_seconds = (2.0 ** attempt) + random.uniform(0.5, 1.5)
                if attempt < self.max_retries:
                    logger.warning(
                        f"[Jina Network Issue] {e.__class__.__name__}. Retrying in {wait_seconds:.2f}s "
                        f"(attempt {attempt + 1}/{self.max_retries})..."
                    )
                    time.sleep(wait_seconds)
                    continue
                raise RuntimeError(
                    f"Jina network connection failed after {self.max_retries} retries: {e}"
                )

        raise RuntimeError(
            f"Jina API failed after {self.max_retries} retries: {last_error}"
        )

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        """Embeds document chunks using Jina v3 passage task for retrieval."""
        task = "retrieval.passage" if "v3" in self.model_name else None
        return self._call_api_with_retry(texts, task=task)

    def embed_query(self, text: str) -> List[float]:
        """Embeds a single query string using Jina v3 query task for retrieval."""
        task = "retrieval.query" if "v3" in self.model_name else None
        results = self._call_api_with_retry([text], task=task)
        return results[0] if results else []


def get_embeddings() -> RobustJinaEmbeddings:
    """Initializes and returns the singleton RobustJinaEmbeddings client."""
    global _embeddings
    if _embeddings is not None:
        return _embeddings

    _embeddings = RobustJinaEmbeddings(
        api_key=settings.JINA_API_KEY,
        model_name=(settings.EMBEDDING_MODEL_NAME or "jina-embeddings-v3").strip(),
    )
    return _embeddings
