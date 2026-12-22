"""Dual embedding adapters for Ollama (nomic-embed-text) and Gemini (gemini-embedding-001)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence

import httpx


class EmbeddingError(RuntimeError):
    """Raised when an embedding provider request fails or returns invalid vectors."""


class EmbeddingProvider(ABC):
    """Abstract interface for runtime query/document embedding generation."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Canonical provider identifier ('ollama' or 'gemini')."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Embedding model identifier."""

    @property
    @abstractmethod
    def vector_column(self) -> str:
        """SQLite vector column name paired with this embedder."""

    @property
    def is_configured(self) -> bool:
        """Whether this embedder has required runtime configuration."""
        return True

    @abstractmethod
    async def embed_query(self, text: str) -> list[float]:
        """Embed a search query with provider-appropriate task prefix/type."""

    @abstractmethod
    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed one or more document chunks with provider-appropriate task prefix/type."""


class OllamaEmbedder(EmbeddingProvider):
    """Local / Tailscale Ollama embedder using nomic-embed-text task prefixes."""

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "nomic-embed-text",
        *,
        timeout_sec: float = 15.0,
        query_prefix: str = "search_query: ",
        document_prefix: str = "search_document: ",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._model = model
        self.timeout_sec = timeout_sec
        self.query_prefix = query_prefix
        self.document_prefix = document_prefix
        self._transport = transport

    @property
    def provider_name(self) -> str:
        return "ollama"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def vector_column(self) -> str:
        return "embedding_ollama_json"

    async def _embed_batch(self, inputs: Sequence[str]) -> list[list[float]]:
        if not inputs:
            return []
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_sec,
                transport=self._transport,
            ) as client:
                resp = await client.post(
                    "/api/embed",
                    json={"model": self._model, "input": list(inputs)},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    embeddings = data.get("embeddings")
                    if isinstance(embeddings, list) and len(embeddings) == len(inputs):
                        return [[float(x) for x in vec] for vec in embeddings]

                # Legacy Ollama endpoint fallback (/api/embeddings)
                results: list[list[float]] = []
                for item in inputs:
                    single = await client.post(
                        "/api/embeddings",
                        json={"model": self._model, "prompt": item},
                    )
                    if single.status_code >= 400:
                        raise EmbeddingError(
                            f"Ollama embedding HTTP {single.status_code}: {single.text[:240]}"
                        )
                    vec = single.json().get("embedding")
                    if not isinstance(vec, list) or not vec:
                        raise EmbeddingError("Ollama /api/embeddings returned empty vector.")
                    results.append([float(x) for x in vec])
                return results
        except EmbeddingError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            raise EmbeddingError(f"Ollama embedding request failed: {exc}") from exc

    async def embed_query(self, text: str) -> list[float]:
        prefixed = f"{self.query_prefix}{text.strip()}"
        vectors = await self._embed_batch([prefixed])
        return vectors[0]

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        prefixed = [f"{self.document_prefix}{t.strip()}" for t in texts]
        return await self._embed_batch(prefixed)


class GeminiEmbedder(EmbeddingProvider):
    """Cloud Google Gemini embedder using gemini-embedding-001."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gemini-embedding-001",
        *,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_sec: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
        self._model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_sec = timeout_sec
        self._transport = transport

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def vector_column(self) -> str:
        return "embedding_gemini_json"

    @property
    def is_configured(self) -> bool:
        return self.api_key is not None

    async def _embed_single(self, text: str, task_type: str) -> list[float]:
        if not self.api_key:
            raise EmbeddingError(
                "GEMINI_API_KEY is not configured; Gemini embeddings are unavailable."
            )
        url = f"{self.base_url}/models/{self._model}:embedContent"
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }
        payload = {
            "model": f"models/{self._model}",
            "content": {"parts": [{"text": text.strip()}]},
            "taskType": task_type,
        }
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_sec,
                transport=self._transport,
            ) as client:
                resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code >= 400:
                    raise EmbeddingError(
                        f"Gemini embedding HTTP {resp.status_code}: {resp.text[:240]}"
                    )
                values = resp.json().get("embedding", {}).get("values")
                if not isinstance(values, list) or not values:
                    raise EmbeddingError("Gemini embedContent returned empty vector.")
                return [float(x) for x in values]
        except EmbeddingError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            raise EmbeddingError(f"Gemini embedding request failed: {exc}") from exc

    async def embed_query(self, text: str) -> list[float]:
        return await self._embed_single(text, task_type="RETRIEVAL_QUERY")

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [
            await self._embed_single(t, task_type="RETRIEVAL_DOCUMENT") for t in texts
        ]


class DualEmbedder:
    """Selects the matching runtime embedder for the active LLM provider."""

    def __init__(
        self,
        *,
        ollama: EmbeddingProvider | None = None,
        gemini: EmbeddingProvider | None = None,
    ) -> None:
        self.ollama = ollama
        self.gemini = gemini

    def select(self, active_provider: str) -> EmbeddingProvider:
        normalized = active_provider.strip().lower()
        if normalized == "gemini":
            if self.gemini is not None:
                return self.gemini
            raise EmbeddingError("Gemini embedder is not registered.")
        if normalized == "ollama":
            if self.ollama is not None:
                return self.ollama
            raise EmbeddingError("Ollama embedder is not registered.")
        raise ValueError(f"Unsupported embedding provider: {active_provider!r}")


def resolve_embedder_for_provider(
    active_provider: str,
    *,
    ollama_base_url: str = "http://localhost:11434",
    ollama_embed_model: str = "nomic-embed-text",
    gemini_api_key: str | None = None,
    gemini_embed_model: str = "gemini-embedding-001",
) -> EmbeddingProvider:
    """Convenience factory returning the embedder matched to active_provider."""
    normalized = active_provider.strip().lower()
    if normalized == "gemini":
        return GeminiEmbedder(api_key=gemini_api_key, model=gemini_embed_model)
    if normalized == "ollama":
        return OllamaEmbedder(base_url=ollama_base_url, model=ollama_embed_model)
    raise ValueError(f"Unsupported embedding provider: {active_provider!r}")
