"""SQLite cosine-similarity vector store with strict cutoff filtering."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from pydantic import BaseModel

from backend.core.rag.embedder import EmbeddingError, EmbeddingProvider

logger = logging.getLogger(__name__)

PROVIDER_VECTOR_COLUMNS: dict[str, str] = {
    "ollama": "embedding_ollama_json",
    "gemini": "embedding_gemini_json",
}
ALLOWED_VECTOR_COLUMNS = frozenset(PROVIDER_VECTOR_COLUMNS.values())


def vector_column_for_provider(provider: str) -> str:
    """Map an active LLM provider identifier to its baked SQLite embedding column."""
    normalized = provider.strip().lower()
    if normalized not in PROVIDER_VECTOR_COLUMNS:
        raise ValueError(
            f"Unsupported vector store provider {provider!r}; "
            f"expected one of {sorted(PROVIDER_VECTOR_COLUMNS)}."
        )
    return PROVIDER_VECTOR_COLUMNS[normalized]


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Compute cosine similarity between two numeric vectors safely."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    a = np.asarray(vec_a, dtype=np.float64)
    b = np.asarray(vec_b, dtype=np.float64)
    norm_a = float(np.linalg.norm(a))
    norm_b = float(np.linalg.norm(b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return float(np.dot(a, b) / (norm_a * norm_b))


class RunbookSearchResult(BaseModel):
    """Single retrieved chunk passing the similarity cutoff."""

    chunk_id: str
    doc_id: str
    title: str
    section: str
    content: str
    score: float
    provider: str
    vector_column: str


class SQLiteVectorStore:
    """Read-only cosine similarity search over runbook_chunks dual-embedding columns."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        default_cutoff: float = 0.75,
    ) -> None:
        self.db_path = Path(db_path)
        self.default_cutoff = float(default_cutoff)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def count_embeddings(self) -> dict[str, int]:
        """Return counts of total chunks and populated vectors for each provider."""
        if not self.db_path.exists():
            return {"total": 0, "ollama": 0, "gemini": 0}
        conn = self._connect()
        try:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN embedding_ollama_json IS NOT NULL THEN 1 ELSE 0 END) AS ollama,
                    SUM(CASE WHEN embedding_gemini_json IS NOT NULL THEN 1 ELSE 0 END) AS gemini
                FROM runbook_chunks
                """
            ).fetchone()
            return {
                "total": int(row["total"] or 0),
                "ollama": int(row["ollama"] or 0),
                "gemini": int(row["gemini"] or 0),
            }
        finally:
            conn.close()

    def search_by_vector(
        self,
        query_vector: Sequence[float],
        *,
        provider: str = "ollama",
        top_k: int = 4,
        similarity_cutoff: float | None = None,
    ) -> list[RunbookSearchResult]:
        """Rank baked chunks by cosine similarity and strictly drop scores below cutoff."""
        if top_k < 1:
            raise ValueError("top_k must be >= 1")
        cutoff = self.default_cutoff if similarity_cutoff is None else float(similarity_cutoff)
        column = vector_column_for_provider(provider)
        assert column in ALLOWED_VECTOR_COLUMNS

        if not self.db_path.exists() or not query_vector:
            return []

        conn = self._connect()
        try:
            # Column name is strictly whitelisted via PROVIDER_VECTOR_COLUMNS.
            rows = conn.execute(
                f"""
                SELECT chunk_id, doc_id, title, section, content, {column} AS embedding_json
                FROM runbook_chunks
                WHERE {column} IS NOT NULL
                """
            ).fetchall()
        finally:
            conn.close()

        scored: list[RunbookSearchResult] = []
        for row in rows:
            raw_json = row["embedding_json"]
            if not raw_json:
                continue
            try:
                doc_vec = json.loads(raw_json)
            except json.JSONDecodeError:
                logger.warning("Skipping corrupt embedding JSON in chunk %s", row["chunk_id"])
                continue
            if not isinstance(doc_vec, list):
                continue

            sim = cosine_similarity(query_vector, doc_vec)
            # Strict hallucination guard: discard every chunk below similarity_cutoff.
            if sim < cutoff:
                continue
            scored.append(
                RunbookSearchResult(
                    chunk_id=row["chunk_id"],
                    doc_id=row["doc_id"],
                    title=row["title"],
                    section=row["section"],
                    content=row["content"],
                    score=round(sim, 4),
                    provider=provider.strip().lower(),
                    vector_column=column,
                )
            )

        scored.sort(key=lambda item: (-item.score, item.chunk_id))
        return scored[:top_k]

    async def search(
        self,
        query: str,
        *,
        embedder: EmbeddingProvider,
        top_k: int = 4,
        similarity_cutoff: float | None = None,
    ) -> list[RunbookSearchResult]:
        """Embed a query with the active embedder and perform cutoff-filtered search."""
        cleaned = query.strip()
        if not cleaned:
            return []

        counts = self.count_embeddings()
        if counts.get(embedder.provider_name, 0) == 0:
            logger.info(
                "No baked embeddings populated for provider '%s' (%s); returning empty RAG results.",
                embedder.provider_name,
                embedder.vector_column,
            )
            return []

        if not embedder.is_configured:
            raise EmbeddingError(
                f"Embedder '{embedder.provider_name}' is not configured at runtime."
            )

        query_vec = await embedder.embed_query(cleaned)
        return self.search_by_vector(
            query_vec,
            provider=embedder.provider_name,
            top_k=top_k,
            similarity_cutoff=similarity_cutoff,
        )
