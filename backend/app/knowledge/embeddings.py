"""Text embeddings from the Ollama server that already runs the AI brain."""

from __future__ import annotations

import math
from typing import Protocol

import httpx

from app.ai.providers.ollama_provider import ollama_headers
from app.core.exceptions import AppError


class EmbeddingError(AppError):
    status_code = 503
    code = "embedding_unavailable"


class Embedder(Protocol):
    model: str

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Unit-length vectors, one per text, in order."""
        ...

    async def aclose(self) -> None: ...


def normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    if norm == 0:
        raise EmbeddingError("The embedding model returned an all-zero vector.")
    return [x / norm for x in vector]


class OllamaEmbedder:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        timeout: float,
        batch_size: int,
        keep_alive: str = "10m",
        api_key: str | None = None,
    ) -> None:
        self.model = model
        self.batch_size = batch_size
        self.keep_alive = keep_alive
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), timeout=timeout, headers=ollama_headers(api_key)
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            try:
                response = await self._client.post(
                    "/api/embed",
                    json={"model": self.model, "input": batch, "keep_alive": self.keep_alive, "truncate": True},
                )
            except httpx.TimeoutException as exc:
                raise EmbeddingError(f"The embedding model '{self.model}' timed out.") from exc
            except httpx.HTTPError as exc:
                raise EmbeddingError(f"Cannot reach Ollama for embeddings: {exc.__class__.__name__}.") from exc
            if response.status_code == 404:
                raise EmbeddingError(
                    f"Embedding model '{self.model}' is not installed. Run: ollama pull {self.model}",
                    details={"model": self.model},
                )
            if response.status_code >= 400:
                raise EmbeddingError(
                    f"Ollama refused the embedding request (HTTP {response.status_code}).",
                    details={"model": self.model},
                )
            data = response.json().get("embeddings")
            if not isinstance(data, list) or len(data) != len(batch):
                raise EmbeddingError("Ollama returned an unexpected embedding response.")
            vectors.extend(normalize([float(x) for x in v]) for v in data)
        return vectors

    async def aclose(self) -> None:
        await self._client.aclose()
