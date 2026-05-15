"""Shared Pinecone wrapper used by both ingestion (writes) and the API (reads)."""

from __future__ import annotations

import logging
from typing import Any

from pinecone import Pinecone

from shared.config import settings
from shared.embeddings import EMBEDDING_DIMENSION

logger = logging.getLogger("picky.shared.pinecone")

UPSERT_BATCH_SIZE = 100
DELETE_BATCH_SIZE = 100


class PineconeClient:
    def __init__(self) -> None:
        self._pc = Pinecone(api_key=settings.PINECONE_API_KEY)
        self._index = self._pc.Index(settings.PINECONE_INDEX_NAME)

    def verify_index(self) -> None:
        """Confirm the index exists and warn on dimension mismatch.

        Run at service startup so a misconfigured index fails loud and early
        rather than later when an upsert returns a vague error.
        """
        stats = self._index.describe_index_stats()
        reported_dim = stats.get("dimension") if isinstance(stats, dict) else getattr(
            stats, "dimension", None
        )
        if reported_dim is not None and reported_dim != EMBEDDING_DIMENSION:
            logger.warning(
                "Pinecone index %r reports dimension %s but EMBEDDING_DIMENSION is %s. "
                "Upserts will fail until this is resolved.",
                settings.PINECONE_INDEX_NAME,
                reported_dim,
                EMBEDDING_DIMENSION,
            )
        else:
            logger.info(
                "Pinecone index %r verified (dimension=%s)",
                settings.PINECONE_INDEX_NAME,
                reported_dim,
            )

    def upsert(self, vectors: list[dict]) -> None:
        if not vectors:
            return
        for i in range(0, len(vectors), UPSERT_BATCH_SIZE):
            batch = vectors[i : i + UPSERT_BATCH_SIZE]
            self._index.upsert(vectors=batch)

    def delete(self, ids: list[str]) -> None:
        if not ids:
            return
        for i in range(0, len(ids), DELETE_BATCH_SIZE):
            batch = ids[i : i + DELETE_BATCH_SIZE]
            self._index.delete(ids=batch)

    def query(
        self,
        embedding: list[float],
        top_k: int,
        filter: dict | None = None,
    ) -> list[dict]:
        result = self._index.query(
            vector=embedding,
            top_k=top_k,
            filter=filter,
            include_metadata=True,
        )
        matches = result.get("matches") if isinstance(result, dict) else result.matches
        out: list[dict] = []
        for m in matches or []:
            if isinstance(m, dict):
                out.append(
                    {
                        "id": m.get("id"),
                        "score": m.get("score"),
                        "metadata": m.get("metadata") or {},
                    }
                )
            else:
                out.append(
                    {
                        "id": m.id,
                        "score": m.score,
                        "metadata": dict(m.metadata or {}),
                    }
                )
        return out

    def stats(self) -> dict[str, Any]:
        result = self._index.describe_index_stats()
        if isinstance(result, dict):
            return result
        return result.to_dict() if hasattr(result, "to_dict") else dict(result)

    # Exposed for the smoke test only — production code paths should not reach
    # into the underlying SDK index handle.
    @property
    def raw_index(self):
        return self._index
