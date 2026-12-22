"""Domain-agnostic RAG embedding and SQLite vector search primitives."""

from backend.core.rag.embedder import (
    DualEmbedder,
    EmbeddingProvider,
    GeminiEmbedder,
    OllamaEmbedder,
    resolve_embedder_for_provider,
)
from backend.core.rag.vector_store import (
    RunbookSearchResult,
    SQLiteVectorStore,
    cosine_similarity,
    vector_column_for_provider,
)

__all__ = [
    "DualEmbedder",
    "EmbeddingProvider",
    "GeminiEmbedder",
    "OllamaEmbedder",
    "RunbookSearchResult",
    "SQLiteVectorStore",
    "cosine_similarity",
    "resolve_embedder_for_provider",
    "vector_column_for_provider",
]
